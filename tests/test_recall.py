"""How often does a differently worded question still find the right chart page?

Thirty notes, each asked about in words that do not appear in the note. The data is
written by hand to be realistic but it IS hand-written: the numbers show whether each
fix helps, not how often a real doctor will miss. `keywords` simulates a doctor that
remembers to add other wordings when filing; `alts` simulates a doctor that tries two
more wordings, only some of which share words with the note.

Run `python tests/test_recall.py` to print the table.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import anamnesis as A  # noqa: E402

# topic, note, keywords a good doctor would add, the question asked, two other wordings
CASES = [
    ("teeth/molar", "Lower left molar hurts on cold drinks", "toothache, tooth pain, cold sensitivity", "any tooth pain before?", ["toothache", "molar hurts"]),
    ("gums/treatment", "Scaling and root planing done, bleeding stopped", "gum disease, periodontitis, gingivitis", "history of gum disease", ["periodontitis", "scaling"]),
    ("habits/jaw", "Wakes with sore jaw, worn incisal edges", "bruxism, teeth grinding, clenching", "does the patient grind teeth", ["bruxism", "sore jaw"]),
    ("meds/reactions", "Rash after amoxicillin in 2019", "penicillin allergy, antibiotic reaction, drug allergy", "any antibiotic reaction", ["penicillin allergy", "rash"]),
    ("whitening/home", "Tray with 10% carbamide peroxide worn overnight", "bleaching, teeth whitening, home whitening", "has the patient bleached before", ["whitening", "carbamide peroxide"]),
    ("restorations/36", "Filling on 36 failed twice, replaced with crown", "composite filling, restoration failure, crown", "why did the restoration fail", ["filling failed", "crown"]),
    ("anesthesia/anxiety", "Needle phobia, used topical gel first", "injection anxiety, fear of needles, anesthesia", "was the patient afraid of injections", ["needle phobia", "anxiety"]),
    ("imaging/opg", "OPG shows impacted lower right wisdom tooth", "panoramic x-ray, wisdom tooth, third molar", "radiograph of wisdom teeth", ["impacted", "OPG"]),
    ("ortho/wire", "Lost bonded wire behind lower front teeth", "retainer, orthodontic relapse", "has the retainer broken", ["bonded wire", "lost wire"]),
    ("diet/tea", "Drinks three sweet teas daily", "sugar intake, caries risk, diet", "how much sugar does the patient consume", ["sweet tea", "sweet teas daily"]),
    ("habits/cigarettes", "Quit cigarettes in March, one pack a day before", "smoking, tobacco, nicotine", "tobacco use", ["cigarettes", "quit"]),
    ("perio/pulled-back", "Gums pulled back on lower canines from hard brushing", "gingival recession, brushing trauma", "gingival recession", ["gums pulled back", "hard brushing"]),
    ("history/water", "Lives in area with low-fluoride water", "fluoride exposure, water fluoridation", "fluoride history", ["low-fluoride water", "fluorosis"]),
    ("surgery/removed", "Upper left premolar removed for crowding", "tooth extraction, orthodontic extraction", "which teeth were extracted", ["removed", "premolar removed"]),
    ("endo/46", "Root canal on 46 completed in two visits", "endodontic treatment, RCT, pulpectomy", "endodontic history", ["root canal", "RCT"]),
    ("app/scheduling", "Appointments are 30 minutes because cleanup takes 10", "appointment length, booking duration, slot size", "how long is a booking", ["appointment length", "30 minutes"]),
    ("app/payments", "Patients pay at the clinic, no online checkout", "billing, payment method, cash", "can users pay online", ["online checkout", "pay at the clinic"]),
    ("app/login", "Login by phone number with SMS code", "authentication, sign in, one-time password", "how do users sign in", ["login", "SMS code"]),
    ("app/colors", "Teal primary, white background, no gradients", "color scheme, theme, palette", "what is the color palette", ["teal", "theme"]),
    ("app/platform", "iPhone only at first, Android later", "iOS, mobile platform, Android", "which mobile platforms", ["iPhone only", "iOS"]),
    ("app/reminders", "Reminder text 24 hours before the visit", "push notification, SMS reminder, alerts", "do patients get alerts", ["reminder", "reminder text"]),
    ("app/storage", "Records stay on the device, no cloud", "privacy, local storage, offline", "where is the data stored", ["on the device", "no cloud"]),
    ("app/language", "Persian first, English second, right-to-left layout", "localization, farsi, RTL", "is there farsi support", ["Persian", "right-to-left"]),
    ("app/revenue", "Free for patients; clinics pay monthly subscription", "monetization, business model, subscription", "what is the business model", ["clinics pay", "subscription"]),
    ("app/crash", "Calendar crashed when two bookings overlapped", "bug, overlapping appointments, double booking", "any double booking problems", ["overlapped", "calendar crashed"]),
    ("app/team", "Solo developer, no designer, evenings only", "staffing, resources, availability", "who is building this", ["solo developer", "evenings only"]),
    ("app/stack", "Written in Swift with SwiftUI", "programming language, iOS development, stack", "what language is the app written in", ["Swift", "SwiftUI"]),
    ("app/consent", "Needs patient consent screen before storing photos", "privacy policy, consent form, GDPR", "legal requirements", ["consent screen", "photos"]),
    ("app/beta", "Beta with five friends before launch", "pilot, user testing, early access", "has anyone tried the app", ["beta", "five friends"]),
    ("app/deadline", "Launch before the end of March", "release date, timeline, schedule", "when does it ship", ["launch", "end of March"]),
]


def build(root: Path, with_keywords: bool) -> A.Project:
    A.init_project(root)
    p = A.locate(root)
    for topic, note, kw, _, _ in CASES:
        A.file_note(p, topic, note, keywords=[kw] if with_keywords else None)
    return p


def rank(p, phrasings, expected):
    hits = A.search(p, phrasings)["hits"]
    rels = [h["rel"] for h in hits]
    return expected in rels, bool(rels) and rels[0] == expected


def measure():
    results = {}
    base = Path(tempfile.mkdtemp())
    os.environ.update(ANAMNESIS_HOME=str(base / "home"), ANAMNESIS_TODAY="2026-12-19", ANAMNESIS_NOW="10:00")

    def tally(name, fn, with_keywords, learn=False):
        p = build(base / name, with_keywords)
        top5 = top1 = 0
        for topic, _, kw, q, alts in CASES:
            exp = f"chart/{topic}.md"
            if learn:  # the doctor missed once, found it with another wording, and remembered the pair
                for alt in alts:
                    if rank(p, [q, alt], exp)[0]:
                        A.synonym_add(p, [q, alt])
                        break
            hit, first = rank(p, fn(q, alts, kw.split(', ')[:2]), exp)
            top5 += hit
            top1 += first
        results[name] = (top5, top1)

    tally("A  today: one wording, no keywords", lambda q, a, k: [q], False)
    tally("B  + keywords added when filing", lambda q, a, k: [q], True)
    tally("C  + several wordings per search", lambda q, a, k: [q] + a, False)
    tally("D  + synonym remembered after a miss", lambda q, a, k: [q], False, learn=True)
    tally("E  keywords + several wordings", lambda q, a, k: [q] + a, True)
    # worst case for fix 2: the extra wordings are true synonyms that share no word with the note
    tally("C' several wordings, none sharing words with the note", lambda q, a, k: [q] + k, False)
    return results


class TestRecall(unittest.TestCase):
    def test_each_fix_helps_and_together_they_help_most(self):
        r = measure()
        n = len(CASES)
        print(f"\nRight page found, out of {n} differently worded questions (top 5 / first place):")
        for name, (t5, t1) in r.items():
            print(f"  {name:45s} {t5:2d} / {t1:2d}")
        a, b, c, d, e = (r[k][0] for k in sorted(r) if not k.startswith("C'"))
        self.assertGreater(b, a)
        self.assertGreater(c, a)
        self.assertGreater(d, a)
        self.assertGreaterEqual(e, max(b, c, d))
        self.assertLess(r["C' several wordings, none sharing words with the note"][0], b)


if __name__ == "__main__":
    unittest.main()
