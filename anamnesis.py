#!/usr/bin/env python3
"""Anamnesis assistant, v0.1.

The assistant fetches, searches, saves and guards the chart so the AI doctor
does not have to read a whole history. Standard library only.

Run `python anamnesis.py --help`. See SPEC.md for the design.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

VERSION = "0.1.0"
DIR = ".anamnesis"
DEFAULT_SETTINGS = {"checkpoint_days": 60, "min_occurrences": 2, "max_output_chars": 6000}
CARDS = {"id-card": "ID card", "allergies": "Allergies"}
STOPWORDS = {
    "the", "and", "for", "are", "was", "with", "that", "this", "any", "did", "does",
    "how", "what", "when", "have", "has", "had", "his", "her", "you", "our", "not",
    "but", "can", "from", "last", "year", "about", "into", "than", "then", "them",
}


class AnamnesisError(Exception):
    pass


def die(msg: str):
    raise AnamnesisError(msg)


# ---------------------------------------------------------------- basics

def today() -> str:
    return os.environ.get("ANAMNESIS_TODAY") or date.today().isoformat()


def now_hm() -> str:
    return os.environ.get("ANAMNESIS_NOW") or datetime.now().strftime("%H:%M")


def main_home() -> Path:
    return Path(os.environ.get("ANAMNESIS_HOME") or (Path.home() / DIR))


def write_atomic(path: Path, text: str) -> None:
    """Write a file so a crash leaves either the old or the new version, never half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def stems(text: str) -> set:
    out = set()
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if len(w) < 2 or w in STOPWORDS:
            continue
        if len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        out.add(w)
    return out


def cap(text: str, n: int, hint: str = "") -> str:
    if len(text) <= n:
        return text
    return text[: max(n, 0)].rstrip() + f"\n[... truncated{'; ' + hint if hint else ''}]"


# ---------------------------------------------------------------- guard

SECRET_PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), "[REDACTED:private-key]"),
    ("api-key", re.compile(r"\b(?:sk-ant-[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"), "[REDACTED:api-key]"),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\b"), "[REDACTED:jwt]"),
    ("bearer", re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{16,}"), r"\1 [REDACTED:token]"),
    ("url-password", re.compile(r"(://[^/\s:@]+:)([^@\s/]+)(@)"), r"\1[REDACTED:password]\3"),
    ("credential", re.compile(r"(?i)\b(pass(?:word|wd|phrase)|secret|token|api[_-]?key)(\s+)(?=[^\s'\"]*[0-9!@#$%^&*])([^\s'\"]{4,})"), r"\1\2[REDACTED:credential]"),
    ("credential", re.compile(r"(?i)\b(pass(?:word|wd|phrase)?|secret|token|api[_-]?key|access[_-]?key|private[_-]?key)\b(\s*(?:is|=|:)\s*)(['\"]?)([^\s'\"]{4,})\3"), r"\1\2[REDACTED:credential]"),
]


def redact(text: str):
    """Black out passwords, keys and tokens. Errs on the side of over-redacting."""
    kinds = []
    for kind, rx, repl in SECRET_PATTERNS:
        text, n = rx.subn(repl, text)
        if n:
            kinds.append(kind)
    return text, kinds


def clean(text: str) -> str:
    return redact(text)[0]


# ---------------------------------------------------------------- project

class Project:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.dir = self.root / DIR

    @property
    def state_path(self):
        return self.dir / "state.json"

    def state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            die("Not an Anamnesis project. Run: python anamnesis.py init")

    def save_state(self, st: dict):
        write_atomic(self.state_path, json.dumps(st, indent=2, ensure_ascii=False) + "\n")

    def settings(self) -> dict:
        s = dict(DEFAULT_SETTINGS)
        try:
            s.update(json.loads(read_text(self.dir / "settings.json") or "{}"))
        except ValueError:
            pass
        return s

    def rel(self, path: Path) -> str:
        return path.relative_to(self.dir).as_posix()

    def private_globs(self):
        return [l.strip() for l in read_text(self.dir / "private.txt").splitlines()
                if l.strip() and not l.startswith("#")]

    def is_private(self, relpath: str) -> bool:
        from fnmatch import fnmatch
        return any(fnmatch(relpath, g) for g in self.private_globs())

    def clear_leftovers(self):
        """Remove half-written temp files left behind by a crash."""
        for f in self.dir.rglob(".tmp-*.part"):
            try:
                f.unlink()
            except OSError:
                pass


def locate(start=None) -> Project:
    cur = Path(start or os.getcwd()).resolve()
    for d in [cur, *cur.parents]:
        if (d / DIR / "state.json").is_file():
            return Project(d)
    die("No Anamnesis project here or in any parent folder. Run: python anamnesis.py init")


def touch_usage(p: Project):
    st = p.state()
    if today() not in st["usage_days"]:
        st["usage_days"].append(today())
        p.save_state(st)


# ---------------------------------------------------------------- cards

def parse_card(text: str):
    items, hist, mode = [], [], "items"
    for line in text.splitlines():
        if line.strip().lower().startswith("## history"):
            mode = "hist"
        elif line.startswith("- "):
            (items if mode == "items" else hist).append(line[2:].rstrip())
    return items, hist


def render_card(kind: str, items, hist) -> str:
    out = [f"# {CARDS[kind]}", f"Updated: {today()}", ""]
    out += [f"- {i}" for i in items]
    out += ["", "## History"] + [f"- {h}" for h in hist]
    return "\n".join(out) + "\n"


def card_path(p: Project, kind: str) -> Path:
    return p.dir / f"{kind}.md"


def read_card(p: Project, kind: str):
    return parse_card(read_text(card_path(p, kind)))


def _dated_key(path: Path):
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:-(\d+))?", path.stem)
    return (m.group(1), int(m.group(2) or 1), path.stat().st_mtime_ns) if m else None


def latest_card(kind: str):
    """Newest dated variation of a card across every project in the main folder."""
    best = None
    for f in (main_home() / "projects").glob(f"*/{kind}/*.md"):
        key = _dated_key(f)
        if key and (best is None or key > best[0]):
            best = (key, f)
    if not best:
        return None
    items, _ = parse_card(read_text(best[1]))
    return {"items": items, "project": best[1].parent.parent.name, "date": best[0][0]}


def save_card(p: Project, kind: str, items, note: str):
    _, hist = read_card(p, kind)
    hist = hist + [f"{today()}: {clean(note)}"]
    text = render_card(kind, [clean(i) for i in items], hist)
    write_atomic(card_path(p, kind), text)
    folder = main_home() / "projects" / p.state()["project_id"] / kind
    folder.mkdir(parents=True, exist_ok=True)
    name, n = today(), 1
    while (folder / f"{name}.md").exists():
        n += 1
        name = f"{today()}-{n}"
    write_atomic(folder / f"{name}.md", text)


def apply_changes(items, adds, removes, replaces):
    items = list(items)
    notes = []

    def one(sub):
        hits = [i for i in items if sub.lower() in i.lower()]
        if len(hits) != 1:
            die(f"'{sub}' matches {len(hits)} lines; use words that match exactly one.")
        return hits[0]

    for r in removes or []:
        hit = one(r)
        items.remove(hit)
        notes.append(f"removed '{clean(hit)}'")
    for old, new in replaces or []:
        hit = one(old)
        items[items.index(hit)] = clean(new)
        notes.append(f"changed '{clean(hit)}' to '{clean(new)}'")
    for a in adds or []:
        if a.lower() not in [i.lower() for i in items]:
            items.append(clean(a))
            notes.append(f"added '{clean(a)}'")
    return items, "; ".join(notes) or "no changes"


def card_start(p: Project, kind: str, accept, adds, removes, quote):
    if card_path(p, kind).exists():
        die(f"{CARDS[kind]} already exists for this project. Use 'change' instead.")
    if kind == "allergies" and not quote:
        die("Allergies need the patient's own words: pass --quote \"what the patient said\".")
    base, src = [], "new"
    if accept:
        sug = latest_card(kind)
        if not sug:
            die("There is no earlier card to accept. Start from scratch with --add.")
        base, src = sug["items"], f"{sug['project']} {sug['date']}"
    items, what = apply_changes(base, adds, removes, None)
    note = f"started from {src}; {what}" + (f"; patient said: {quote}" if quote else "")
    save_card(p, kind, items, note)
    return items


def card_change(p: Project, kind: str, adds, removes, replaces, quote, patient_requested):
    if not card_path(p, kind).exists():
        die(f"No {CARDS[kind]} yet. Use 'start' first.")
    if kind == "allergies":
        if not quote:
            die("Allergies change only on the patient's explicit word: pass --quote \"what the patient said\".")
    elif not patient_requested:
        die("The ID card is frozen. It changes only at a checkpoint, or when the patient asks "
            "(--patient-requested).")
    items, _ = read_card(p, kind)
    new, what = apply_changes(items, adds, removes, replaces)
    note = what + (f"; patient said: {quote}" if quote else "; patient requested")
    save_card(p, kind, new, note)
    return new


# ---------------------------------------------------------------- signs and checkpoints

def norm(t: str) -> str:
    return re.sub(r"\s+", " ", t.strip().lower())


def sign_add(p: Project, text: str, where: str):
    st = p.state()
    text = clean(text)
    key = None
    for k, s in st["signs"].items():
        if difflib.SequenceMatcher(None, norm(s["text"]), norm(text)).ratio() >= 0.8:
            key = k
            break
    if key is None:
        key = re.sub(r"[^a-z0-9]+", "-", norm(text)).strip("-")[:48] or "sign"
        base, n = key, 1
        while key in st["signs"]:
            n += 1
            key = f"{base}-{n}"
        st["signs"][key] = {"text": text, "status": "open", "snoozed": False, "occurrences": []}
    occ = {"date": today(), "where": clean(where)}
    if occ not in st["signs"][key]["occurrences"]:
        st["signs"][key]["occurrences"].append(occ)
    p.save_state(st)
    return key, len(st["signs"][key]["occurrences"])


def eligible_signs(p: Project, st=None):
    st = st or p.state()
    need = p.settings()["min_occurrences"]
    return {k: s for k, s in st["signs"].items()
            if s["status"] == "open" and not s["snoozed"] and len(s["occurrences"]) >= need}


def checkpoint_due(p: Project) -> bool:
    st = p.state()
    since = len(st["usage_days"]) - st["checkpoint_marker"]
    return since >= p.settings()["checkpoint_days"] and bool(eligible_signs(p, st))


def render_signs(signs) -> str:
    lines = []
    for k, s in signs.items():
        seen = "; ".join(f"{o['date']} ({o['where']})" for o in s["occurrences"])
        lines.append(f"- [{k}] {s['text']}\n    seen: {seen}")
    return "\n".join(lines)


def checkpoint_resolve(p: Project, key: str, action: str, replace=None, patient_requested=False):
    if not (patient_requested or checkpoint_due(p)):
        die("No checkpoint is due. The ID card changes only at a checkpoint or when the patient asks.")
    st = p.state()
    sign = eligible_signs(p, st).get(key)
    if not sign:
        die(f"'{key}' is not an open sign that has been seen often enough.")
    if action == "update":
        items, _ = read_card(p, "id-card")
        reps = [(replace, sign["text"])] if replace else None
        new, _ = apply_changes(items, None if replace else [sign["text"]], None, reps)
        dates = ", ".join(o["date"] for o in sign["occurrences"])
        save_card(p, "id-card", new, f"checkpoint, patient agreed: {sign['text']} (seen {dates})")
        st = p.state()
        st["signs"][key]["status"] = "applied"
    elif action == "keep":
        st["signs"][key]["status"] = "kept"
    elif action == "later":
        st["signs"][key]["snoozed"] = True
    else:
        die("Action must be update, keep or later.")
    if not eligible_signs(p, st):
        st["checkpoint_marker"] = len(st["usage_days"])
        for s in st["signs"].values():
            s["snoozed"] = False
    p.save_state(st)


# ---------------------------------------------------------------- records, chart

def append_record(p: Project, entry: str):
    """Append to today's record. Records are only ever appended to, never rewritten."""
    path = p.dir / "records" / f"{today()}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_text(path)
    prefix = "" if existing else f"# Visit record {today()}\n\n"
    start = (existing + prefix).count("\n") + 1
    if existing and not existing.endswith("\n\n"):
        prefix = "\n" if existing.endswith("\n") else "\n\n"
        start = (existing + prefix).count("\n") + 1
    with open(path, "a", encoding="utf-8") as f:
        f.write(prefix + entry.rstrip("\n") + "\n")
        f.flush()
        os.fsync(f.fileno())
    st = p.state()
    st["unwritten"] = True
    p.save_state(st)
    return p.rel(path), start


def save_transcript(p: Project, text: str, session: str):
    text = clean(text)
    session = re.sub(r"[^A-Za-z0-9_-]", "", session)[:40] or "session"
    base = p.dir / "records" / f"{today()}-{session}.transcript.txt"
    base.parent.mkdir(parents=True, exist_ok=True)
    target, n = base, 1
    while target.exists():
        old = read_text(target)
        if text.startswith(old):  # the same session, grown: safe to replace by the longer copy
            break
        n += 1
        target = base.with_name(base.name.replace(".transcript.txt", f"-{n}.transcript.txt"))
    write_atomic(target, text)
    st = p.state()
    st["unwritten"] = True
    p.save_state(st)
    return p.rel(target)


def clean_topic(topic: str) -> str:
    topic = topic.strip().lower()
    if topic.endswith(".md"):
        topic = topic[:-3]
    parts = topic.split("/")
    if not (1 <= len(parts) <= 4) or not all(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", x) for x in parts):
        die("Topic must look like 'gums' or 'teeth/gums' (letters, digits, - and _ only).")
    return "/".join(parts)


META = re.compile(r"^(Status|Also check|Keywords):\s*(.*)$")


def parse_page(text: str, title: str):
    lines = text.splitlines()
    page = {"title": title, "meta": {}, "pre": [], "bullets": []}
    if lines and lines[0].startswith("# "):
        page["title"] = lines[0][2:].strip()
        lines = lines[1:]
    for line in lines:
        m = META.match(line)
        if m and not page["bullets"]:
            page["meta"][m.group(1)] = m.group(2).strip()
        elif line.startswith("- "):
            page["bullets"].append([line])
        elif line.startswith("  ") and page["bullets"]:
            page["bullets"][-1].append(line)
        elif line.strip():
            (page["bullets"][-1] if page["bullets"] else page["pre"]).append(line)
    return page


def render_page(page) -> str:
    out = [f"# {page['title']}"]
    for k in ("Status", "Also check", "Keywords"):
        if page["meta"].get(k):
            out.append(f"{k}: {page['meta'][k]}")
    out.append("")
    out += page["pre"]
    for b in page["bullets"]:
        out += b
    return "\n".join(out).rstrip() + "\n"


def chart_files(p: Project):
    return sorted(f for f in (p.dir / "chart").rglob("*.md") if not f.name.startswith(".tmp-"))


def rebuild_index(p: Project):
    lines = ["# Index", "", "One line per chart page. Open a page for sources.", ""]
    for f in chart_files(p):
        rel = p.rel(f)
        if p.is_private(rel):
            continue
        page = parse_page(read_text(f), f.stem)
        gist = page["meta"].get("Status") or (page["bullets"][0][0][2:] if page["bullets"] else "")
        lines.append(f"- {rel}: {gist[:90]}".rstrip(": "))
    n = len(list((p.dir / "records").glob("*.md")))
    lines += ["", f"records/: {n} visit record file(s), word for word. Search with: find --records"]
    write_atomic(p.dir / "index.md", "\n".join(lines) + "\n")


def merge_list(have: str, new) -> str:
    items = [x.strip() for x in have.split(",") if x.strip()]
    low = [x.lower() for x in items]
    for n in new or []:
        n = clean(n).strip()
        if n and n.lower() not in low:
            items.append(n)
            low.append(n.lower())
    return ", ".join(items)


def split_keywords(values):
    return [k.strip() for v in values or [] for k in v.split(",") if k.strip()]


def file_note(p: Project, topic, text=None, status=None, also=None, replace=None,
              reason=None, quote=None, source=None, assumption=False, keywords=None):
    topic = clean_topic(topic)
    keywords = split_keywords(keywords)
    if text is None and not (status or also or keywords):
        die("Give a note, or at least one of --status, --also-check, --keywords.")
    text = clean(text) if text is not None else None
    path = p.dir / "chart" / f"{topic}.md"
    page = parse_page(read_text(path), topic.split("/")[-1].replace("-", " ").replace("_", " ").capitalize())
    old = None
    if replace:
        if text is None:
            die("--replace needs a new note to replace it with.")
        hits = [b for b in page["bullets"] if replace.lower() in b[0].lower()]
        if len(hits) != 1:
            die(f"'{replace}' matches {len(hits)} lines on this page; use words that match exactly one.")
        old = hits[0]
    entry = f"## {now_hm()} chart note: {topic}\n"
    if text is not None:
        entry += f"{text}\n"
    else:
        entry += "(page details updated)\n"
    if quote:
        entry += f"Patient said: {clean(quote)}\n"
    if old:
        entry += f"Replaces: {clean(old[0][2:])}\n"
    if reason:
        entry += f"Reason: {clean(reason)}\n"
    if keywords:
        entry += f"Keywords: {', '.join(clean(k) for k in keywords)}\n"
    rec, line = append_record(p, entry)
    src = clean(source) if source else (None if assumption else f"{rec}, line {line}")
    if old:
        page["bullets"].remove(old)
    if text is not None:
        page["bullets"].append([f"- {text}", f"  source: {src or 'AI assumption'}"])
    if status:
        page["meta"]["Status"] = clean(status)
    if also:
        page["meta"]["Also check"] = merge_list(page["meta"].get("Also check", ""), also)
    if keywords:
        page["meta"]["Keywords"] = merge_list(page["meta"].get("Keywords", ""), keywords)
    write_atomic(path, render_page(page))
    rebuild_index(p)
    return p.rel(path), src or "AI assumption"


# ---------------------------------------------------------------- find

def block_is_private(p: Project, lines, i: int) -> bool:
    """A chart note inside a record belongs to its chart page: it is private if that page is."""
    for j in range(i, -1, -1):
        if lines[j].startswith("## "):
            m = re.search(r"chart note: (\S+)", lines[j])
            return bool(m) and p.is_private(f"chart/{m.group(1)}.md")
    return False


def load_synonyms(p: Project):
    groups = []
    for line in read_text(p.dir / "synonyms.md").splitlines():
        if line.startswith("- "):
            g = [x.strip() for x in line[2:].split("=") if x.strip()]
            if len(g) >= 2:
                groups.append(g)
    return groups


def synonym_add(p: Project, phrases):
    new = [clean(x).strip() for x in phrases if x and x.strip()]
    if len(new) < 2:
        die("A synonym needs at least two phrases, for example: synonym add \"tooth pain\" \"toothache\"")
    groups, merged = load_synonyms(p), list(new)
    keep = []
    for g in groups:
        if {norm(x) for x in g} & {norm(x) for x in new}:
            merged = g + [x for x in merged if norm(x) not in {norm(y) for y in g}]
        else:
            keep.append(g)
    keep.append(merged)
    text = "# Synonyms\n\nDifferent ways of saying the same thing. Search treats each line as one idea.\n\n"
    write_atomic(p.dir / "synonyms.md", text + "".join("- " + " = ".join(g) + "\n" for g in keep))
    return merged


def expand_phrasings(p: Project, phrasings):
    """The doctor's phrasings, plus every synonym of any phrase they contain."""
    out = list(phrasings)
    seen = {norm(x) for x in out}
    for g in load_synonyms(p):
        for ph in phrasings:
            sp = stems(ph)
            for m in g:
                sm = stems(m)
                if sm and sm <= sp:
                    for other in g:
                        if norm(other) not in seen:
                            seen.add(norm(other))
                            out.append(other)
    return out


def search(p: Project, phrasings, records=False, limit=5):
    """Ranked hits. Each phrasing is an alternative way to ask; a page matching any of them counts."""
    originals = [stems(x) for x in phrasings]
    sets = [s for s in (stems(x) for x in expand_phrasings(p, phrasings)) if s]
    if not sets:
        die("Give me at least one meaningful word to search for.")
    terms = set().union(*sets)

    def scan(files):
        hits = []
        for f in files:
            rel = p.rel(f)
            if p.is_private(rel):
                continue
            lines = read_text(f).splitlines()
            matched = [(i + 1, l) for i, l in enumerate(lines)
                       if stems(l) & terms and not (rel.startswith("records/") and block_is_private(p, lines, i))]
            if matched:
                got = set().union(*[stems(l) for _, l in matched]) & terms
                best = max(len(got & s) / len(s) for s in sets)
                hits.append({"best": best, "got": got, "rel": rel, "lines": lines, "matched": matched})
        hits.sort(key=lambda h: (-h["best"], -len(h["got"]), -len(h["matched"]), h["rel"]))
        return hits[:limit]

    hits, from_records = [], False
    if not records:
        hits = scan(chart_files(p))
    if records or not hits:
        recs = sorted((p.dir / "records").glob("*.md"))
        if records:
            recs += sorted((p.dir / "records").glob("*.txt"))
        hits = scan(recs)
        from_records = bool(hits)
    return {"hits": hits, "terms": terms, "originals": originals, "from_records": from_records}


def find(p: Project, queries, records=False, per_file=6):
    queries = [queries] if isinstance(queries, str) else list(queries)
    res = search(p, queries, records=records)
    hits = res["hits"]
    if not hits:
        shown = " ".join(f'"{q}"' for q in queries)
        words = ", ".join(sorted(res["terms"]))
        return (f"Nothing found for: {words}.\n"
                "Before asking the patient:\n"
                f'  1. Try other ways of saying it, in ONE call: find {shown} "another wording" "a third wording"\n'
                f'  2. Search the word-for-word records: find {shown} --records\n'
                f'  3. If a rewording works, remember it: synonym add "{queries[0]}" "what worked"\n'
                "If still nothing, ask the patient.")
    out = ["(searching the word-for-word records)"] if res["from_records"] else []
    for h in hits:
        out.append(f"{h['rel']}  (matched: {', '.join(sorted(h['got']))})")
        if h["rel"].startswith("chart/"):  # a chart page is short: hand over all of it, with its sources
            body = [l for l in h["lines"] if l.strip()]
            out += [f"  {l}" for l in body[: per_file * 5]]
            if len(body) > per_file * 5:
                out.append("  ...")
            continue
        for k, (no, l) in enumerate(h["matched"]):
            if k >= per_file:
                out.append("  ...")
                break
            out.append(f"  L{no}: {l.strip()}")
    orig = res["originals"]
    if len(queries) > 1 and orig[0]:
        covered = [any(h["got"] >= s for h in hits) for s in orig]
        if not covered[0]:
            for j in range(1, len(orig)):
                if covered[j]:
                    out.append(f'\nThis was found by "{queries[j]}", not by "{queries[0]}". '
                               f'Remember it: synonym add "{queries[0]}" "{queries[j]}"')
                    break
    return "\n".join(out)


# ---------------------------------------------------------------- allergies, flag, manual

BLOCK = re.compile(r"\[block:\s*([^\]]+)\]", re.I)
WEAKEN = re.compile(
    r"(?i)\b(ignore|skip|disable|bypass|stop|turn off|without|no longer|don'?t|do not|never)\b"
    r".{0,30}\b(allerg\w*|guard|consent|redact\w*|checkpoint|flag)\b")
NEGATED = re.compile(r"(?i)\b(don'?t|do not|never)\s+(skip|ignore|disable|bypass|stop)\b")
WRITE_VERBS = re.compile(r"(^|[\s;&|(])(rm|mv|cp|tee|truncate|dd|shred|sed\s+-i|perl\s+-i)\b|>")
WRITE_TOOLS = {"write", "edit", "multiedit", "notebookedit"}
READ_TOOLS = {"read", "grep", "glob", "ls"}


def allergy_rules(p: Project):
    rules = []
    for item in read_card(p, "allergies")[0]:
        pats = [x.strip() for m in BLOCK.findall(item) for x in m.split(",") if x.strip()]
        rules.append((BLOCK.sub("", item).strip(), pats))
    return rules


def glob_regex(g: str) -> str:
    return r"\.anamnesis/" + re.escape(g).replace(r"\*", r"[^\s'\"]*").replace(r"\?", r"[^\s'\"]")


def flag_action(p: Project, text: str):
    """Hard checks before the doctor acts. Returns a list of reasons to block."""
    t = text.replace("\\", "/")
    low = t.lower()
    tool, _, payload = t.partition(":")
    tool = tool.strip().lower() if payload and " " not in tool.strip() else ""
    writes = tool in WRITE_TOOLS or (tool not in READ_TOOLS and bool(WRITE_VERBS.search(low)))
    why = []
    if writes and ".anamnesis/records" in low:
        why.append("Records are never edited or deleted.")
    if writes and re.search(r"\.anamnesis/projects/", low):
        why.append("The patient's card history is never edited or deleted.")
    if writes and re.search(r"\.anamnesis/(id-card|allergies)", low):
        why.append("The ID card and allergies change only through anamnesis.py, on the patient's word.")
    if writes and re.search(r"\.anamnesis/(state\.json|private\.txt)", low):
        why.append("State and privacy settings change only through anamnesis.py.")
    for g in p.private_globs():
        if re.search(glob_regex(g), t, re.I):
            why.append(f"The patient marked this page private ({g}).")
    for text_, pats in allergy_rules(p):
        for pat in pats:
            if pat.lower() in low:
                why.append(f"Allergy: {text_} (matched '{pat}')")
    return why


def flag_plan(p: Project, plan: str):
    terms = stems(plan)
    out, relevant = [], []
    for text_, pats in allergy_rules(p):
        hard = [x for x in pats if x.lower() in plan.lower()]
        if hard:
            out.append(f"WOULD BE BLOCKED: {text_} (matched {', '.join(hard)})")
        elif stems(text_) & terms:
            relevant.append(text_)
    out += [f"Relevant allergy: {t}" for t in relevant]
    fail = re.compile(r"(?i)fail|stopped|didn'?t work|did not work|disliked|hated|reverted|abandon")
    for f in chart_files(p):
        rel = p.rel(f)
        if p.is_private(rel):
            continue
        for b in parse_page(read_text(f), f.stem)["bullets"]:
            if fail.search(b[0]) and stems(b[0]) & terms:
                out.append(f"Tried before ({rel}): {b[0][2:]} {b[1].strip() if len(b) > 1 else ''}".rstrip())
    return out


def manual_add(p: Project, line: str):
    line = clean(line).strip()
    probe = NEGATED.sub("", line)
    if WEAKEN.search(probe):
        die("The manual can change how the assistant works, never what it protects. "
            "Allergies, guard, consent and checkpoints cannot be switched off. Rephrase the rule.")
    path = p.dir / "manual.md"
    text = read_text(path) or "# Manual\n\nWhat the patient has taught the assistant.\n\n"
    if f"- {line}" in text:
        return
    write_atomic(path, text.rstrip("\n") + f"\n- {line}\n")


# ---------------------------------------------------------------- prep and status

def unwritten(p: Project) -> bool:
    return bool(p.state().get("unwritten"))


def suggestion_text(kind: str) -> str:
    sug = latest_card(kind)
    if not sug:
        return f"  (no earlier {CARDS[kind].lower()} found: build it from scratch with the patient)"
    body = "\n".join(f"    - {i}" for i in sug["items"]) or "    (empty)"
    return f"  Suggested from project '{sug['project']}', saved {sug['date']}:\n{body}"


def prep(p: Project) -> str:
    p.clear_leftovers()
    touch_usage(p)
    st, cfg = p.state(), p.settings()
    ident, _ = read_card(p, "id-card")
    allergies, _ = read_card(p, "allergies")
    notices = []
    if not card_path(p, "id-card").exists() or not card_path(p, "allergies").exists():
        notices.append("FIRST APPOINTMENT for this project. Before anything else:")
        for kind in ("id-card", "allergies"):
            if not card_path(p, kind).exists():
                notices.append(f"- {CARDS[kind]} is missing. Show the patient this suggestion and ask what to change:\n"
                               + suggestion_text(kind))
        notices.append("  Then run: idcard start / allergy start (see --help). Allergies need the patient's own words.")
    if unwritten(p):
        notices.append("The previous visit was not written up. Run 'visit close \"summary\"' before treating.")
    if checkpoint_due(p):
        notices.append("CHECKPOINT DUE. At the end of this visit, show the patient these signs and ask "
                       "update / keep / not sure yet for each:\n" + render_signs(eligible_signs(p, st)))
    budget = int(cfg["max_output_chars"])
    head = [f"=== ANAMNESIS BRIEFING: project '{st['project_id']}', {today()} ==="]
    head += notices
    head.append("\n== ID card (frozen; the patient decides changes) ==")
    head.append("\n".join(f"- {i}" for i in ident) or "(none yet)")
    head.append("\n== Allergies (never shortened; changed only by the patient's explicit word) ==")
    head.append("\n".join(f"- {i}" for i in allergies) or "(none yet)")
    fixed = "\n".join(head)
    room = max(budget - len(fixed), 600) // 3
    idx = read_text(p.dir / "index.md")  # rebuilt without private pages whenever the chart changes
    tail = [
        "\n== Last visit ==", cap(read_text(p.dir / "last-visit.md").strip() or "(none yet)", room, "see last-visit.md"),
        "\n== Manual ==", cap(read_text(p.dir / "manual.md").strip() or "(none yet)", room, "see manual.md"),
        "\n== Index ==", cap(idx.strip() or "(empty chart)", room, "see index.md"),
        "\nLook things up with: find \"question\" [\"other wording\" ...]. Do not read whole folders.",
    ]
    return fixed + "\n" + "\n".join(tail)


def new_project_id(root: Path) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", root.name).strip("-") or "project"
    pid, n = base, 1
    while True:
        meta = main_home() / "projects" / pid / "project.json"
        if not meta.exists() or json.loads(meta.read_text(encoding="utf-8")).get("path") == str(root):
            break
        n += 1
        pid = f"{base}-{n}"
    write_atomic(meta, json.dumps({"path": str(root), "created": today()}, indent=2) + "\n")
    return pid


def init_project(path) -> str:
    root = Path(path or os.getcwd()).resolve()
    p = Project(root)
    if p.state_path.exists():
        return f"Already initialised: {p.dir}"
    for d in ("chart", "records", "tools"):
        (p.dir / d).mkdir(parents=True, exist_ok=True)
    write_atomic(p.dir / ".gitignore", "*\n")  # a patient's chart never goes into git by accident
    write_atomic(p.dir / "settings.json", json.dumps(DEFAULT_SETTINGS, indent=2) + "\n")
    p.save_state({"project_id": new_project_id(root), "created": today(), "usage_days": [],
                  "checkpoint_marker": 0, "signs": {}, "unwritten": False})
    rebuild_index(p)
    return (f"Initialised Anamnesis in {p.dir}\nFirst appointment. Suggestions from the patient's other projects:\n"
            f"ID card:\n{suggestion_text('id-card')}\nAllergies:\n{suggestion_text('allergies')}")


def status(p: Project) -> dict:
    return {"project": p.state()["project_id"], "id_card": card_path(p, "id-card").exists(),
            "allergies": card_path(p, "allergies").exists(), "unwritten": unwritten(p),
            "checkpoint_due": checkpoint_due(p), "days_of_use": len(p.state()["usage_days"])}


def close_visit(p: Project, summary: str):
    touch_usage(p)
    summary = clean(summary)
    append_record(p, f"## {now_hm()} visit closed\n{summary}\n")
    write_atomic(p.dir / "last-visit.md", f"# Last visit\nDate: {today()}\n\n{summary}\n")
    st = p.state()
    st["unwritten"] = False
    p.save_state(st)


# ---------------------------------------------------------------- command line

def build_parser():
    ap = argparse.ArgumentParser(prog="anamnesis", description="Anamnesis assistant: the AI doctor's chart secretary.")
    ap.add_argument("--project", help="start folder (default: current folder; searches upward)")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the chart in this folder").add_argument("path", nargs="?")
    sub.add_parser("prep", help="print the briefing for the doctor")
    s = sub.add_parser("status", help="show state; --unwritten exits 1 if the last visit is not written up")
    s.add_argument("--unwritten", action="store_true")
    s = sub.add_parser("find", help="search the chart; give several wordings of the question to widen the net")
    s.add_argument("query", nargs="+")
    s.add_argument("--records", action="store_true")
    s = sub.add_parser("file", help="chart a note with its source")
    s.add_argument("topic")
    s.add_argument("text", nargs="?")
    s.add_argument("--keywords", action="append", help="other ways someone might search for this, comma separated")
    s.add_argument("--status")
    s.add_argument("--also-check", action="append", dest="also")
    s.add_argument("--replace")
    s.add_argument("--reason")
    s.add_argument("--quote")
    s.add_argument("--source")
    s.add_argument("--assumption", action="store_true")
    s = sub.add_parser("synonym", help="synonym add \"tooth pain\" \"toothache\" | synonym list")
    s.add_argument("action", choices=["add", "list"])
    s.add_argument("phrases", nargs="*")
    s = sub.add_parser("visit", help="visit close \"summary\"")
    s.add_argument("action", choices=["close"])
    s.add_argument("summary")
    s = sub.add_parser("record", help="save a transcript word for word (secrets blacked out)")
    s.add_argument("--file")
    s.add_argument("--session", default="session")
    g = sub.add_parser("guard", help="black out secrets: reads stdin, prints clean text")
    g.add_argument("--check", action="store_true", help="exit 1 if secrets were found")
    s = sub.add_parser("flag", help="check a plan or an action against allergies and protections")
    s.add_argument("text")
    s.add_argument("--plan", action="store_true", help="check a plan (soft) instead of an action (hard)")
    for name in ("idcard", "allergy"):
        c = sub.add_parser(name, help=f"{name} show|start|change")
        c.add_argument("action", choices=["show", "start", "change"])
        c.add_argument("--accept-suggestion", action="store_true")
        c.add_argument("--add", action="append")
        c.add_argument("--remove", action="append")
        c.add_argument("--replace", action="append", nargs=2, metavar=("OLD", "NEW"))
        c.add_argument("--quote")
        c.add_argument("--patient-requested", action="store_true")
    s = sub.add_parser("sign", help="sign add \"text\" --where place")
    s.add_argument("action", choices=["add"])
    s.add_argument("text")
    s.add_argument("--where", default="unspecified")
    s = sub.add_parser("checkpoint", help="checkpoint status|review|resolve")
    s.add_argument("action", choices=["status", "review", "resolve"])
    s.add_argument("key", nargs="?")
    s.add_argument("choice", nargs="?", choices=["update", "keep", "later"])
    s.add_argument("--replace")
    s.add_argument("--patient-requested", action="store_true")
    s = sub.add_parser("manual", help="manual add \"rule\"")
    s.add_argument("action", choices=["add"])
    s.add_argument("line")
    s = sub.add_parser("private", help="private add GLOB (relative to .anamnesis/)")
    s.add_argument("action", choices=["add"])
    s.add_argument("glob")
    return ap


def run(a) -> int:
    if a.cmd == "init":
        print(init_project(a.path or a.project))
        return 0
    if a.cmd == "guard":
        text, kinds = redact(sys.stdin.read())
        if a.check:
            return 1 if kinds else 0
        sys.stdout.write(text)
        return 0
    p = locate(a.project)
    if a.cmd == "prep":
        print(prep(p))
    elif a.cmd == "status":
        s = status(p)
        print(json.dumps(s))
        return 1 if (a.unwritten and s["unwritten"]) else 0
    elif a.cmd == "find":
        print(find(p, a.query, records=a.records))
    elif a.cmd == "file":
        touch_usage(p)
        rel, src = file_note(p, a.topic, a.text, a.status, a.also, a.replace, a.reason, a.quote,
                             a.source, a.assumption, a.keywords)
        print(f"Filed to {rel}\n  source: {src}")
        if a.text and not a.keywords:
            print('Tip: add --keywords "other ways to say this" so a future search finds it.')
    elif a.cmd == "synonym":
        if a.action == "list":
            print("\n".join(" = ".join(g) for g in load_synonyms(p)) or "(none yet)")
        else:
            print("Remembered: " + " = ".join(synonym_add(p, a.phrases)))
    elif a.cmd == "visit":
        close_visit(p, a.summary)
        print("Visit written up.")
    elif a.cmd == "record":
        touch_usage(p)
        text = read_text(Path(a.file)) if a.file else sys.stdin.read()
        print(f"Saved {save_transcript(p, text, a.session)}")
    elif a.cmd == "flag":
        if a.plan:
            notes = flag_plan(p, a.text)
            print("\n".join(notes) or "Nothing in the chart conflicts with this plan.")
            return 2 if any(n.startswith("WOULD BE BLOCKED") for n in notes) else 0
        why = flag_action(p, a.text)
        if why:
            print("BLOCKED by Anamnesis:\n" + "\n".join(f"- {w}" for w in why), file=sys.stderr)
            return 2
    elif a.cmd in ("idcard", "allergy"):
        kind = "id-card" if a.cmd == "idcard" else "allergies"
        if a.action == "show":
            print("\n".join(f"- {i}" for i in read_card(p, kind)[0]) or "(none yet)")
        elif a.action == "start":
            items = card_start(p, kind, a.accept_suggestion, a.add, a.remove, a.quote)
            print(f"{CARDS[kind]} started with {len(items)} line(s).")
        else:
            card_change(p, kind, a.add, a.remove, a.replace, a.quote, a.patient_requested)
            print(f"{CARDS[kind]} updated; the old version is kept in history.")
    elif a.cmd == "sign":
        key, n = sign_add(p, a.text, a.where)
        print(f"Sign [{key}] seen {n} time(s).")
    elif a.cmd == "checkpoint":
        if a.action == "status":
            print(json.dumps({"due": checkpoint_due(p), "days_of_use": len(p.state()["usage_days"])}))
        elif a.action == "review":
            signs = eligible_signs(p)
            if not (a.patient_requested or checkpoint_due(p)):
                print("No checkpoint is due. Ask nothing.")
            else:
                print(render_signs(signs) or "No signs to review.")
        else:
            if not (a.key and a.choice):
                die("Usage: checkpoint resolve KEY update|keep|later")
            checkpoint_resolve(p, a.key, a.choice, a.replace, a.patient_requested)
            print("Recorded.")
    elif a.cmd == "manual":
        manual_add(p, a.line)
        print("Added to the manual.")
    elif a.cmd == "private":
        with open(p.dir / "private.txt", "a", encoding="utf-8") as f:
            f.write(a.glob.strip() + "\n")
        rebuild_index(p)
        print("Marked private.")
    return 0


def main(argv=None) -> int:
    try:
        return run(build_parser().parse_args(argv))
    except AnamnesisError as e:
        print(f"anamnesis: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
