# Anamnesis specification, v0.1

Un-forgetting for AI. Anamnesis gives any AI agent a health record of you and your project, so a new chat or a different model does not start from zero.

Status: design only. Nothing in this document has been implemented or tested yet.

## 1. The problem

A long chat is used as the project's memory. That causes two symptoms with one cause:

- **Memory loss.** Details from early in the chat are forgotten or confused as the chat grows.
- **Token cost.** To recover a detail, the AI re-reads the whole history, which is slow and expensive.

The fix is to move memory out of the chat and into files the person owns, and to hand the AI only the pages it needs.

## 2. The model: an appointment

| Role | Played by | Responsibility |
|---|---|---|
| Patient | The person | Describes symptoms and what healthy feels like. Declares allergies (limits). Gives consent. |
| Doctor | The AI agent | Asks diagnostic questions, diagnoses, proposes a treatment plan within the allergies, carries out the treatment. |
| Assistant | Python program (this repo) | Fetches, searches, saves and guards the chart. Does everything that must happen the same way every time. |

Rule of division: **code enforces what would be dangerous to miss; the AI handles what would only be annoying to miss.**

## 3. The appointment flow

1. The patient walks in. Two paths:
   - **A. Known patient in a known project:** the assistant hands the doctor the ID card, allergies, last visit and manual.
   - **B. New project:** the assistant proposes the patient's most recent ID card as a starting point, and asks whether anything should change for this project (section 6).
2. **Chief complaint.** The patient states symptoms and what healthy feels like.
3. **Diagnostic questions.** The doctor turns the complaint into the questions it needs answered.
4. **Search the history.** The assistant answers what it can from the chart, with sources.
5. **Ask the patient.** Only the questions the chart could not answer.
6. **Diagnosis and treatment plan.** Before presenting it, the doctor sends the plan's main steps to the assistant, which replies with relevant allergies and past failures. The doctor adjusts.
7. **Consent.** The patient accepts or refuses. A refusal returns to step 6.
8. **Treatment.** The chart is updated after each action, not after each reply, so later actions see earlier ones.
9. **Follow-up.** Both judge whether it worked. If not, return to step 6, not to another treatment on the same diagnosis.
10. **Write up the chart.**

## 4. The chart

Plain Markdown files, one topic per file, readable by any AI and by the person.

```
.anamnesis/
  index.md          one line per topic: what exists and where
  id-card.md        who the patient is in this project
  allergies.md      what must never be done
  last-visit.md     where the previous visit ended
  manual.md         what the patient has taught the assistant
  synonyms.md       different ways of saying the same thing, learned from search misses
  chart/            current truth, one file per topic, may nest
  records/          every visit, word for word, never edited
  tools/            tools the assistant built for itself (with consent)
```

Three depths of information:

1. **Index:** what exists.
2. **Chart:** what is true now about a topic.
3. **Records:** what actually happened, verbatim.

Rules:

- **Every line in the chart has a source** (record file and line). A line without a source is marked as an AI assumption.
- **Records are never edited. The chart is.** If a chart line is wrong, it can be rebuilt from the records.
- **Chart files link to related files** with an `Also check:` line. Following those links is how a change is traced to everything it touches.
- **A decision that changes** replaces the old one in the chart. The old one stays in records, with the reason.

Example chart file:

```
# Gums
Status: periodontitis, stable
Also check: medications.md

- Scaling and root planing, worked
  source: records/2026-03-12.md, line 40
- Chlorhexidine stopped, patient disliked the staining
  source: records/2026-04-02.md, line 15
```

## 5. The assistant

One assistant with five duties. It is split into more than one only if testing shows a duty it performs badly.

| Duty | Command | When |
|---|---|---|
| Prep | `prep` | Automatically when a session opens |
| Find | `find "query"` | When the doctor has a question |
| File | `file` | During the visit when something worth recording happens, and as a safety net before the session closes |
| Guard | `guard` | Automatically before anything is saved |
| Flag | `flag` | Before a plan is presented, and before an action is carried out |

Search matches words, not meaning, so the design reduces misses in four ways:

- **Keywords at write time.** When filing a note, the doctor adds other ways someone might search for it (`--keywords`). They are stored on the chart page and searched like any other text.
- **Several wordings per search.** `find "tooth pain" "toothache"` counts a hit on any wording.
- **A useful miss.** When nothing is found, the assistant lists the words that matched nothing and tells the doctor to try other wordings and the records before asking the patient.
- **A synonym list that grows.** When a rewording finds what the first wording missed, the assistant offers to remember the pair in `synonyms.md`.

Guard rules:

- Passwords, keys and tokens are never recorded.
- A mistake that reveals something about the patient is recorded, with what was tried, why it failed and what it says about the patient.
- Pages marked private are never handed to the doctor.
- History is never deleted.

Flag has two layers: the doctor consults the assistant while planning, and the assistant can block a forbidden action when the doctor tries to carry it out. Code reliably catches explicit rules ("never touch this folder"). Catching a soft preference still depends on the doctor reading the allergies, and the documentation must say so.

Implementation: Python, standard library only, under about 1,000 lines for v0.1.

## 6. The ID card and allergies

**Each project keeps its own ID card and allergy list.** When a new project starts, the assistant proposes the patient's most recent card and allergies as the starting point and asks whether the patient wants changes. Accepted changes apply only to the new project; the card in the older project is untouched. A copy, once made, is independent.

**The patient has a main folder** (`~/.anamnesis/`) with one subfolder per project. The ID card and allergies exist in two places:

```
~/.anamnesis/                      the patient's main folder
  projects/
    dental-app/
      id-card/
        2026-12-19.md              every saved variation, by date
        2026-03-02.md
      allergies/
        2026-12-19.md
    journal-app/
      id-card/
        2026-11-05.md
      allergies/
        2026-11-05.md

<project>/.anamnesis/
  id-card.md                       only the final, current version for this project
  allergies.md
```

- **Main folder:** the full history of every variation, by date and project.
- **Project folder:** only the current ID card and allergies for that project.
- **Starting a new project:** the assistant picks the newest dated card across all projects in the main folder and proposes it.
- **Saving a change:** writes the new current version in the project folder and a dated copy in the main folder.

**The ID card is frozen between checkpoints.** The doctor treats it as true and never edits it silently.

- **Signs.** When the doctor notices something that may have changed (for example, the patient uses terms they once needed explained, or a new habit appears), the assistant records a sign with its date and location. A sign counts only after it has appeared more than once.
- **Checkpoint every 60 days of use.** The clock counts days on which the project was actually used, not calendar days. At the end of a visit the assistant shows the accumulated signs and the patient chooses for each: *update*, *keep as is*, or *not sure yet*. If there are no signs, nothing is asked.
- **On request.** The patient can say "update my ID card" at any time and the same review runs immediately.
- **History.** A changed card keeps a history line with the date and the previous value.
- **Thresholds** (60 days, minimum occurrences) are settings in a file.

**Allergies** follow a stricter rule. They change anytime, but only when the patient states it explicitly. The doctor never infers, adds or removes an allergy.

**The ID card and allergies apply at every depth.** The doctor may be working in any subfolder of the project (`src/ui/`, `docs/`) or reading any subfolder of the chart (`chart/teeth/`). The assistant finds the project's `.anamnesis/` by walking up from the current folder until it finds one, the way git finds its repository, so the card and allergies are handed over and enforced no matter how deep the doctor is working. If a project folder contains another folder with its own `.anamnesis/`, the nearest one wins.

## 7. Training

Three layers:

- **Core:** the Python code. The AI cannot modify it.
- **Manual:** plain text the AI writes as the patient teaches it. When the patient states a preference, the doctor asks whether it should apply every time, and records it if so.
- **Tools:** things the assistant builds for itself when a job is repeated by hand. They require the patient's consent.

Training may change how the assistant works. It may never change what the assistant protects: allergies, guard rules and consent cannot be turned off by the manual.

## 8. Privacy

- Charts and records live on the patient's computer. They are never committed to a public repository; the repo ships a `.gitignore` for `.anamnesis/`.
- Whatever the doctor reads is sent to the company running that AI. The assistant keeps that to the minimum needed and honors private pages. A patient who wants nothing to leave the machine must use a local model.

## 9. Claude Code adapter

Claude Code can run a program at fixed moments (hooks). The adapter wires the assistant into them:

| Moment | Hook | Duty |
|---|---|---|
| Session opens | `SessionStart` | Prep: inject ID card, allergies, last visit, manual |
| Doctor about to act | `PreToolUse` | Flag: check the action against allergies, may block |
| Doctor says it is done | `Stop` | File: if something worth recording happened and was not written up, continue the session to finish the notes |
| Session closes | `SessionEnd` | Guard and save the raw transcript to `records/` |

`SessionEnd` cannot ask the AI to think, so meaningful write-ups happen during the visit and at `Stop`. `Stop` fires after every reply, so it triggers only when there is unrecorded work.

Files: `.claude/settings.json` (wiring), `.claude/skills/anamnesis/SKILL.md` (the doctor's training), `anamnesis.py` (the assistant). Other agents (Codex, Cursor) need only a new wiring file.

## 10. What is and is not tested

v0.1 is built and tested in a sandbox without a Claude Code session. Testable: saving, searching, source links, guard, ID card and checkpoint logic, crash recovery. Not tested: how real doctors use the skill over months, and the hook wiring inside a live Claude Code session. The README states this plainly and invites developers to test it.

## 11. Build order

1. This specification.
2. The assistant (Python).
3. The doctor's training (`SKILL.md`) and the Claude Code adapter.
4. Tests, including a crash mid-visit, a pasted password, and a decision that changes twice.
5. README and release of v0.1.
