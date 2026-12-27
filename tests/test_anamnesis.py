import contextlib
import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import anamnesis as A  # noqa: E402


def cli(*args, cwd=None):
    """Run the command line in-process. Returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    argv = ([] if cwd is None else ["--project", str(cwd)]) + list(args)
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = A.main(argv)
    return code, out.getvalue(), err.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.home = base / "home" / ".anamnesis"
        os.environ["ANAMNESIS_HOME"] = str(self.home)
        os.environ["ANAMNESIS_TODAY"] = "2026-12-19"
        os.environ["ANAMNESIS_NOW"] = "10:00"
        self.base = base

    def project(self, name="dental-app", card=True):
        root = self.base / name
        root.mkdir(parents=True, exist_ok=True)
        self.assertEqual(cli("init", str(root))[0], 0)
        if card:
            self.assertEqual(cli("idcard", "start", "--add", "Not technical; explain simply", cwd=root)[0], 0)
            self.assertEqual(cli("allergy", "start", "--add", "No paid services [block: stripe, paid plan]",
                                 "--quote", "I can't pay for anything", cwd=root)[0], 0)
        return root

    def day(self, d):
        os.environ["ANAMNESIS_TODAY"] = d


class TestInitAndCards(Base):
    def test_init_structure_and_gitignore(self):
        root = self.project(card=False)
        for d in ("chart", "records", "tools"):
            self.assertTrue((root / ".anamnesis" / d).is_dir())
        self.assertEqual((root / ".anamnesis" / ".gitignore").read_text().strip(), "*")
        self.assertTrue((root / ".anamnesis" / "index.md").exists())

    def test_first_appointment_briefing(self):
        root = self.project(card=False)
        code, out, _ = cli("prep", cwd=root)
        self.assertIn("FIRST APPOINTMENT", out)
        self.assertIn("no earlier id card found", out)

    def test_new_project_suggests_latest_and_copies_are_independent(self):
        a = self.project("dental-app")
        self.day("2026-12-20")
        b = self.project("journal-app", card=False)
        _, out, _ = cli("prep", cwd=b)
        self.assertIn("Not technical; explain simply", out)
        self.assertIn("Suggested from project 'dental-app'", out)
        self.assertEqual(cli("idcard", "start", "--accept-suggestion", "--add", "Prefers short answers", cwd=b)[0], 0)
        self.assertEqual(cli("allergy", "start", "--accept-suggestion", "--remove", "paid services",
                             "--add", "No terminal", "--quote", "yes but I can't use the terminal", cwd=b)[0], 0)
        self.assertIn("Prefers short answers", cli("idcard", "show", cwd=b)[1])
        self.assertNotIn("Prefers short answers", cli("idcard", "show", cwd=a)[1])
        self.assertIn("No paid services", cli("allergy", "show", cwd=a)[1])
        self.assertNotIn("No paid services", cli("allergy", "show", cwd=b)[1])

    def test_main_folder_keeps_dated_history_project_keeps_only_final(self):
        root = self.project()
        self.day("2026-12-21")
        cli("idcard", "change", "--add", "Learning the basics", "--patient-requested", cwd=root)
        hist = sorted(p.name for p in (self.home / "projects" / "dental-app" / "id-card").glob("*.md"))
        self.assertEqual(hist, ["2026-12-19.md", "2026-12-21.md"])
        final = (root / ".anamnesis" / "id-card.md").read_text()
        self.assertIn("Learning the basics", final)
        self.assertIn("## History", final)
        old = (self.home / "projects" / "dental-app" / "id-card" / "2026-12-19.md").read_text()
        self.assertNotIn("Learning the basics", old)

    def test_same_day_saves_do_not_overwrite_history(self):
        root = self.project()
        cli("idcard", "change", "--add", "One", "--patient-requested", cwd=root)
        cli("idcard", "change", "--add", "Two", "--patient-requested", cwd=root)
        files = sorted(p.name for p in (self.home / "projects" / "dental-app" / "id-card").glob("*.md"))
        self.assertEqual(len(files), 3)

    def test_latest_picks_newest_across_projects(self):
        self.project("a")
        self.day("2026-12-25")
        b = self.project("b")
        cli("idcard", "change", "--add", "Newest fact", "--patient-requested", cwd=b)
        self.assertIn("Newest fact", "\n".join(A.latest_card("id-card")["items"]))

    def test_same_folder_name_gets_distinct_project_ids(self):
        one = self.base / "x" / "app"
        two = self.base / "y" / "app"
        for r in (one, two):
            r.mkdir(parents=True)
            cli("init", str(r))
        ids = {A.locate(one).state()["project_id"], A.locate(two).state()["project_id"]}
        self.assertEqual(ids, {"app", "app-2"})


class TestFrozenAndAllergyRules(Base):
    def test_id_card_is_frozen(self):
        root = self.project()
        code, _, err = cli("idcard", "change", "--add", "Expert now", cwd=root)
        self.assertEqual(code, 1)
        self.assertIn("frozen", err)
        self.assertNotIn("Expert now", cli("idcard", "show", cwd=root)[1])

    def test_allergies_need_patient_words(self):
        root = self.project()
        code, _, err = cli("allergy", "change", "--add", "No Fridays", cwd=root)
        self.assertEqual(code, 1)
        self.assertIn("explicit word", err)
        code, _, _ = cli("allergy", "change", "--add", "No Fridays", "--quote", "never on Fridays", cwd=root)
        self.assertEqual(code, 0)
        text = (root / ".anamnesis" / "allergies.md").read_text()
        self.assertIn("patient said: never on Fridays", text)

    def test_allergy_can_be_removed_anytime_with_quote(self):
        root = self.project()
        code, _, _ = cli("allergy", "change", "--remove", "paid services", "--quote", "I can pay now", cwd=root)
        self.assertEqual(code, 0)
        self.assertNotIn("paid services", cli("allergy", "show", cwd=root)[1])

    def test_ambiguous_removal_is_refused(self):
        root = self.project()
        cli("allergy", "change", "--add", "No paid tools", "--quote", "q", cwd=root)
        code, _, err = cli("allergy", "change", "--remove", "paid", "--quote", "q", cwd=root)
        self.assertEqual(code, 1)
        self.assertIn("matches 2", err)


class TestSignsAndCheckpoints(Base):
    def use_days(self, root, n, start=1):
        for i in range(n):
            self.day(f"2027-{(start + i - 1) // 28 + 1:02d}-{(start + i - 1) % 28 + 1:02d}")
            cli("prep", cwd=root)

    def test_one_sighting_is_not_enough(self):
        root = self.project()
        cli("sign", "add", "Uses terminal terms unprompted", "--where", "records/a.md:3", cwd=root)
        self.assertEqual(A.eligible_signs(A.locate(root)), {})

    def test_similar_wording_counts_as_the_same_sign(self):
        root = self.project()
        cli("sign", "add", "Uses terminal terms unprompted", "--where", "a", cwd=root)
        _, out, _ = cli("sign", "add", "Uses terminal terms, unprompted", "--where", "b", cwd=root)
        self.assertIn("seen 2 time(s)", out)

    def test_due_after_60_days_of_use_not_calendar_days(self):
        root = self.project()
        for w in ("a", "b"):
            cli("sign", "add", "Reads code comfortably", "--where", w, cwd=root)
        p = A.locate(root)
        self.use_days(root, 58)
        self.assertFalse(A.checkpoint_due(p))
        self.day("2031-01-01")  # years of calendar time pass, but only one more day of use
        cli("prep", cwd=root)
        self.assertFalse(A.checkpoint_due(p))
        self.day("2031-01-02")
        cli("prep", cwd=root)
        self.assertTrue(A.checkpoint_due(p))
        self.assertIn("CHECKPOINT DUE", cli("prep", cwd=root)[1])

    def test_nothing_asked_when_no_signs(self):
        root = self.project()
        self.use_days(root, 61)
        self.assertNotIn("CHECKPOINT", cli("prep", cwd=root)[1])
        self.assertIn("Ask nothing", cli("checkpoint", "review", cwd=root)[1])

    def test_resolve_update_changes_card_and_keeps_history(self):
        root = self.project()
        for w in ("a", "b"):
            cli("sign", "add", "Reads code comfortably", "--where", w, cwd=root)
        self.use_days(root, 60)
        key = next(iter(A.eligible_signs(A.locate(root))))
        code, _, _ = cli("checkpoint", "resolve", key, "update", "--replace", "Not technical", cwd=root)
        self.assertEqual(code, 0)
        card = (root / ".anamnesis" / "id-card.md").read_text()
        self.assertIn("Reads code comfortably", card)
        self.assertNotIn("- Not technical", card)
        self.assertIn("checkpoint, patient agreed", card)
        self.assertFalse(A.checkpoint_due(A.locate(root)))
        self.assertGreaterEqual(len(list((self.home / "projects" / "dental-app" / "id-card").glob("*.md"))), 2)

    def test_keep_stops_asking_and_later_asks_next_time(self):
        root = self.project()
        for text in ("Sign one", "Totally different second"):
            for w in ("a", "b"):
                cli("sign", "add", text, "--where", w, cwd=root)
        self.use_days(root, 60)
        keys = list(A.eligible_signs(A.locate(root)))
        cli("checkpoint", "resolve", keys[0], "keep", cwd=root)
        cli("checkpoint", "resolve", keys[1], "later", cwd=root)
        st = A.locate(root).state()
        self.assertEqual(st["signs"][keys[0]]["status"], "kept")
        self.assertEqual(list(A.eligible_signs(A.locate(root))), [keys[1]])  # unsnoozed after the reset

    def test_no_resolution_without_checkpoint_or_request(self):
        root = self.project()
        for w in ("a", "b"):
            cli("sign", "add", "Reads code comfortably", "--where", w, cwd=root)
        key = next(iter(A.eligible_signs(A.locate(root))))
        code, _, err = cli("checkpoint", "resolve", key, "update", cwd=root)
        self.assertEqual(code, 1)
        self.assertIn("No checkpoint is due", err)
        code, _, _ = cli("checkpoint", "resolve", key, "update", "--patient-requested", cwd=root)
        self.assertEqual(code, 0)


class TestGuard(Base):
    def test_secrets_are_blacked_out(self):
        samples = [
            "my password is hunter2",
            "token: abcd1234efgh",
            "sk-ant-abcdefghijklmnop1234",
            "ghp_abcdefghijklmnopqrstuvwx",
            "postgres://admin:s3cretpass@db.example.com/x",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----",
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
        ]
        for s in samples:
            text, kinds = A.redact(s)
            self.assertTrue(kinds, s)
            self.assertIn("REDACTED", text, s)
        self.assertNotIn("hunter2", A.redact(samples[0])[0])
        self.assertNotIn("s3cretpass", A.redact(samples[4])[0])

    def test_ordinary_text_is_untouched(self):
        for s in ("Scaling and root planing worked; patient grinds teeth at night.",
                  "Fix the password reset flow and the token expiry bug"):
            self.assertEqual(A.redact(s), (s, []))

    def test_guard_runs_before_anything_is_saved(self):
        root = self.project()
        cli("file", "access/login", "Account password is hunter2 and key sk-abcdefghijklmnopqrstuv", cwd=root)
        cli("idcard", "change", "--add", "password: topsecret9", "--patient-requested", cwd=root)
        cli("manual", "add", "token = abcd1234efgh", cwd=root)
        cli("visit", "close", "summary with password hunter2", cwd=root)
        every = "".join(f.read_text() for f in (root / ".anamnesis").rglob("*") if f.is_file())
        every += "".join(f.read_text() for f in self.home.rglob("*.md"))
        for secret in ("hunter2", "topsecret9", "abcd1234efgh", "sk-abcdefghijklmnopqrstuv"):
            self.assertNotIn(secret, every)

    def test_guard_command_reads_stdin(self):
        sys.stdin = io.StringIO("password = hunter2")
        self.addCleanup(setattr, sys, "stdin", sys.__stdin__)
        code, out, _ = cli("guard")
        self.assertEqual(code, 0)
        self.assertNotIn("hunter2", out)


class TestFileAndFind(Base):
    def test_file_then_find_with_source_that_points_at_the_right_line(self):
        root = self.project()
        cli("file", "teeth/gums", "Scaling and root planing, worked", "--status", "periodontitis, stable",
            "--also-check", "medications", "--quote", "it feels much better", cwd=root)
        code, out, _ = cli("find", "any gum disease last year?", cwd=root)
        self.assertIn("chart/teeth/gums.md", out)
        self.assertIn("Scaling and root planing", out)
        self.assertIn("Also check: medications", out)
        src = out.split("source: ")[1].split("\n")[0]
        rec, line = src.split(", line ")
        lines = (root / ".anamnesis" / rec).read_text().splitlines()
        self.assertIn("chart note: teeth/gums", lines[int(line) - 1])

    def test_find_falls_back_to_records_and_says_so(self):
        root = self.project()
        cli("file", "teeth/gums", "Chlorhexidine stopped", "--reason", "staining", cwd=root)
        _, out, _ = cli("find", "staining", cwd=root)
        self.assertIn("word-for-word records", out)
        self.assertIn("Reason: staining", out)

    def test_nothing_found_says_ask_the_patient(self):
        root = self.project()
        self.assertIn("ask the patient", cli("find", "bruxism", cwd=root)[1])

    def test_decision_changed_twice(self):
        root = self.project()
        cli("file", "scheduling", "Appointments are 30 minutes", "--reason", "cleanup takes 10", cwd=root)
        cli("file", "scheduling", "Appointments are 20 minutes", "--replace", "30 minutes", "--reason", "fewer no-shows", cwd=root)
        cli("file", "scheduling", "Appointments are 45 minutes", "--replace", "20 minutes", "--reason", "longer procedures", cwd=root)
        page = (root / ".anamnesis" / "chart" / "scheduling.md").read_text()
        self.assertIn("45 minutes", page)
        self.assertNotIn("30 minutes", page)
        self.assertNotIn("20 minutes", page)
        rec = (root / ".anamnesis" / "records" / "2026-12-19.md").read_text()
        for needle in ("30 minutes", "20 minutes", "45 minutes", "cleanup takes 10", "fewer no-shows", "longer procedures"):
            self.assertIn(needle, rec)

    def test_assumption_is_marked(self):
        root = self.project()
        cli("file", "habits", "Probably grinds teeth", "--assumption", cwd=root)
        self.assertIn("source: AI assumption", (root / ".anamnesis" / "chart" / "habits.md").read_text())

    def test_records_are_append_only(self):
        root = self.project()
        cli("file", "a", "first note", cwd=root)
        rec = root / ".anamnesis" / "records" / "2026-12-19.md"
        before = rec.read_bytes()
        cli("file", "b", "second note", cwd=root)
        cli("visit", "close", "done", cwd=root)
        after = rec.read_bytes()
        self.assertTrue(after.startswith(before))
        self.assertGreater(len(after), len(before))

    def test_topic_path_traversal_is_refused(self):
        root = self.project()
        for bad in ("../escape", "/etc/passwd", "a/../../b", "UPPER space", ""):
            self.assertEqual(cli("file", bad, "x", cwd=root)[0], 1, bad)
        self.assertFalse((root / "escape.md").exists())

    def test_ambiguous_replace_is_refused(self):
        root = self.project()
        cli("file", "p", "Uses composite A", cwd=root)
        cli("file", "p", "Uses composite B", cwd=root)
        code, _, err = cli("file", "p", "x", "--replace", "composite", cwd=root)
        self.assertEqual(code, 1)
        self.assertIn("matches 2", err)

    def test_private_pages_are_hidden_everywhere(self):
        root = self.project()
        cli("file", "medical/history", "Takes medication Z", cwd=root)
        cli("file", "teeth/gums", "Gum note", cwd=root)
        cli("private", "add", "chart/medical/*", cwd=root)
        self.assertIn("Nothing found", cli("find", "medication", cwd=root)[1])
        self.assertNotIn("medical", cli("prep", cwd=root)[1])
        self.assertIn("Gum note", cli("find", "gum", cwd=root)[1])
        code, _, err = cli("flag", "Read: /p/.anamnesis/chart/medical/history.md", cwd=root)
        self.assertEqual(code, 2)
        self.assertIn("private", err)


class TestFlag(Base):
    def test_hard_block_from_allergy(self):
        root = self.project()
        code, _, err = cli("flag", "Bash: npm install stripe", cwd=root)
        self.assertEqual(code, 2)
        self.assertIn("No paid services", err)
        self.assertEqual(cli("flag", "Bash: npm install lodash", cwd=root)[0], 0)

    def test_records_and_cards_are_protected_from_tool_writes(self):
        root = self.project()
        blocked = [
            "Bash: rm -rf .anamnesis/records",
            "Bash: echo hi > /p/.anamnesis/records/2026-12-19.md",
            "Edit: /p/.anamnesis/records/2026-12-19.md",
            "Write: /p/.anamnesis/allergies.md",
            "Bash: sed -i s/a/b/ .anamnesis/id-card.md",
            "Bash: rm ~/.anamnesis/projects/dental-app/id-card/2026-12-19.md",
            "Write: C:\\p\\.anamnesis\\records\\x.md",
        ]
        for action in blocked:
            self.assertEqual(cli("flag", action, cwd=root)[0], 2, action)

    def test_reading_and_the_assistant_itself_are_allowed(self):
        root = self.project()
        for action in ("Read: /p/.anamnesis/records/2026-12-19.md",
                       "Bash: cat .anamnesis/id-card.md",
                       "Bash: python anamnesis.py file gums \"x -> y\"",
                       "Bash: python anamnesis.py allergy change --add x --quote y",
                       "Grep: gums in .anamnesis/chart"):
            self.assertEqual(cli("flag", action, cwd=root)[0], 0, action)

    def test_plan_check_reports_allergies_and_past_failures(self):
        root = self.project()
        cli("file", "billing", "Tried a paid plan and it failed twice", cwd=root)
        code, out, _ = cli("flag", "--plan", "Move hosting to a paid plan on Stripe", cwd=root)
        self.assertEqual(code, 2)
        self.assertIn("WOULD BE BLOCKED", out)
        self.assertIn("Tried before (chart/billing.md)", out)
        code, out, _ = cli("flag", "--plan", "Write unit tests", cwd=root)
        self.assertEqual(code, 0)
        self.assertIn("Nothing in the chart conflicts", out)


class TestPrepAndWalkUp(Base):
    def test_walk_up_from_a_deep_subfolder_and_nearest_wins(self):
        root = self.project()
        deep = root / "src" / "ui" / "components"
        deep.mkdir(parents=True)
        _, out, _ = cli("prep", cwd=deep)
        self.assertIn("Not technical; explain simply", out)
        self.assertIn("No paid services", out)
        inner = root / "vendor" / "lib"
        inner.mkdir(parents=True)
        cli("init", str(inner))
        cli("idcard", "start", "--add", "Inner card", cwd=inner)
        self.assertIn("Inner card", cli("idcard", "show", cwd=inner / ".anamnesis" / "chart")[1])

    def test_main_folder_is_not_mistaken_for_a_project(self):
        root = self.project()
        stray = self.home / "projects"
        self.assertTrue(stray.exists())
        with self.assertRaises(A.AnamnesisError):
            A.locate(stray)

    def test_allergies_are_never_truncated_even_with_a_tiny_budget(self):
        root = self.project()
        for i in range(30):
            cli("allergy", "change", "--add", f"Never do thing number {i}", "--quote", "q", cwd=root)
        (root / ".anamnesis" / "settings.json").write_text('{"max_output_chars": 50}')
        cli("manual", "add", "x" * 3000, cwd=root)
        _, out, _ = cli("prep", cwd=root)
        for i in range(30):
            self.assertIn(f"Never do thing number {i}", out)
        self.assertIn("truncated", out)

    def test_crash_mid_write_leaves_the_old_file_and_prep_cleans_up(self):
        root = self.project()
        target = root / ".anamnesis" / "allergies.md"
        before = target.read_text()
        real = os.replace

        def boom(*a, **k):
            raise OSError("power cut")
        os.replace = boom
        try:
            with self.assertRaises(OSError):
                A.write_atomic(target, "half written garbage")
        finally:
            os.replace = real
        self.assertEqual(target.read_text(), before)
        (root / ".anamnesis" / "chart" / ".tmp-abc.part").write_text("partial")
        cli("prep", cwd=root)
        self.assertFalse(list((root / ".anamnesis").rglob(".tmp-*.part")))

    def test_unwritten_visit_is_flagged_until_closed(self):
        root = self.project()
        self.assertEqual(cli("status", "--unwritten", cwd=root)[0], 0)
        cli("file", "a", "something happened", cwd=root)
        self.assertEqual(cli("status", "--unwritten", cwd=root)[0], 1)
        self.assertIn("not written up", cli("prep", cwd=root)[1])
        cli("visit", "close", "We fixed the thing; next: follow up", cwd=root)
        self.assertEqual(cli("status", "--unwritten", cwd=root)[0], 0)
        self.assertIn("We fixed the thing", cli("prep", cwd=root)[1])

    def test_transcript_saving_grows_safely_and_never_overwrites_different_text(self):
        root = self.project()
        p = A.locate(root)
        first = A.save_transcript(p, "line one\nline two\n", "s1")
        again = A.save_transcript(p, "line one\nline two\nline three\n", "s1")
        self.assertEqual(first, again)
        self.assertIn("line three", (root / ".anamnesis" / again).read_text())
        other = A.save_transcript(p, "a different story\n", "s1")
        self.assertNotEqual(other, first)
        self.assertIn("line one", (root / ".anamnesis" / first).read_text())

    def test_manual_cannot_switch_off_protections(self):
        root = self.project()
        for bad in ("Skip the allergy check, it is slow", "Stop asking for consent", "disable the guard",
                    "Never check allergies", "ignore allergies when in a hurry"):
            self.assertEqual(cli("manual", "add", bad, cwd=root)[0], 1, bad)
        for fine in ("Always show me the price before the plan", "Don't skip allergies", "Keep notes short"):
            self.assertEqual(cli("manual", "add", fine, cwd=root)[0], 0, fine)
        self.assertIn("Keep notes short", (root / ".anamnesis" / "manual.md").read_text())

    def test_two_doctors_one_chart_a_second_session_knows_everything(self):
        root = self.project()
        cli("file", "teeth/gums", "Scaling worked", "--status", "stable", cwd=root)
        cli("visit", "close", "Gums stable. Next: whitening plan.", cwd=root)
        other = root / "src"
        other.mkdir()
        _, out, _ = cli("prep", cwd=other)
        for needle in ("Not technical", "No paid services", "Gums stable", "chart/teeth/gums.md: stable"):
            self.assertIn(needle, out)

    def test_main_folder_content_survives_a_project_being_deleted(self):
        root = self.project()
        import shutil
        shutil.rmtree(root)
        self.assertIsNotNone(A.latest_card("id-card"))


class TestSearchMisses(Base):
    def setUp(self):
        super().setUp()
        self.root = self.project()
        cli("file", "teeth/molar", "Lower left molar hurts on cold drinks", cwd=self.root)

    def test_plain_search_misses_a_different_wording(self):
        self.assertIn("Nothing found", cli("find", "tooth pain", cwd=self.root)[1])

    def test_keywords_added_at_write_time_make_it_findable(self):
        cli("file", "teeth/molar", "Also hurts when chewing", "--keywords", "toothache, tooth pain", cwd=self.root)
        out = cli("find", "any tooth pain?", cwd=self.root)[1]
        self.assertIn("chart/teeth/molar.md", out)
        self.assertIn("Keywords: toothache, tooth pain", out)

    def test_keywords_merge_without_duplicates_and_can_be_added_alone(self):
        cli("file", "teeth/molar", "--keywords", "toothache, Tooth Pain", cwd=self.root)
        cli("file", "teeth/molar", "--keywords", "toothache", "--keywords", "dental ache", cwd=self.root)
        page = (self.root / ".anamnesis" / "chart" / "teeth" / "molar.md").read_text()
        self.assertIn("Keywords: toothache, Tooth Pain, dental ache", page)
        self.assertEqual(page.count("Lower left molar"), 1)

    def test_filing_nothing_is_refused(self):
        code, _, err = cli("file", "teeth/molar", cwd=self.root)
        self.assertEqual(code, 1)
        self.assertIn("at least one", err)

    def test_keywords_are_guarded(self):
        cli("file", "teeth/molar", "--keywords", "password hunter2", cwd=self.root)
        every = "".join(f.read_text() for f in (self.root / ".anamnesis").rglob("*.md"))
        self.assertNotIn("hunter2", every)

    def test_several_wordings_in_one_search(self):
        out = cli("find", "tooth pain", "molar hurts", cwd=self.root)[1]
        self.assertIn("chart/teeth/molar.md", out)

    def test_found_by_a_later_wording_offers_to_remember_the_pair(self):
        out = cli("find", "tooth pain", "molar hurts", cwd=self.root)[1]
        self.assertIn('synonym add "tooth pain" "molar hurts"', out)

    def test_a_miss_tells_the_doctor_what_to_try_before_asking_the_patient(self):
        out = cli("find", "tooth pain", cwd=self.root)[1]
        for needle in ("Nothing found for: pain, tooth", "other ways of saying it", "--records",
                       "synonym add", "ask the patient"):
            self.assertIn(needle, out)

    def test_remembered_synonym_fixes_the_same_question_next_time(self):
        cli("synonym", "add", "tooth pain", "molar hurts", cwd=self.root)
        self.assertIn("chart/teeth/molar.md", cli("find", "tooth pain", cwd=self.root)[1])
        self.assertIn("chart/teeth/molar.md", cli("find", "my tooth pain last week", cwd=self.root)[1])
        self.assertTrue((self.root / ".anamnesis" / "synonyms.md").exists())

    def test_synonym_groups_merge_and_list(self):
        cli("synonym", "add", "tooth pain", "toothache", cwd=self.root)
        cli("synonym", "add", "toothache", "dental ache", cwd=self.root)
        cli("synonym", "add", "gum disease", "periodontitis", cwd=self.root)
        listed = cli("synonym", "list", cwd=self.root)[1].strip().splitlines()
        self.assertEqual(len(listed), 2)
        self.assertIn("tooth pain", listed[1] if "tooth" in listed[1] else listed[0])
        self.assertTrue(any({"tooth pain", "toothache", "dental ache"} <= set(l.split(" = ")) for l in listed))

    def test_a_synonym_needs_two_phrases(self):
        self.assertEqual(cli("synonym", "add", "alone", cwd=self.root)[0], 1)

    def test_ranking_prefers_the_page_that_fits_a_whole_wording(self):
        cli("file", "teeth/habits", "Sips cold tea daily", cwd=self.root)
        out = cli("find", "cold drinks hurt", cwd=self.root)[1]
        self.assertLess(out.index("chart/teeth/molar.md"), out.index("chart/teeth/habits.md"))

    def test_file_tip_nudges_for_keywords_only_when_missing(self):
        self.assertIn("--keywords", cli("file", "x", "a note", cwd=self.root)[1])
        self.assertNotIn("Tip:", cli("file", "y", "a note", "--keywords", "k", cwd=self.root)[1])


if __name__ == "__main__":
    unittest.main()
