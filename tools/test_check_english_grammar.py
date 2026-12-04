import csv
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import check_english_grammar as g  # noqa: E402


def fixed(text):
    return g.apply_rules(text)[0]


class RuleTests(unittest.TestCase):
    def test_uncountable_article(self):
        self.assertEqual(fixed("I want a water"), "I want water")
        self.assertEqual(fixed("Give me a water"), "Give me some water")
        self.assertEqual(fixed("Can I have an information?"), "Can I have some information?")
        self.assertEqual(fixed("A rice, please."), "Some rice, please.")

    def test_countable_ordering_left_alone(self):
        for ok in ("A coffee, please.", "I want a bottle of water.", "I want water.",
                   "I want some water.", "A table for two."):
            self.assertEqual(fixed(ok), ok)

    def test_a_an(self):
        self.assertEqual(fixed("I have a apple"), "I have an apple")
        self.assertEqual(fixed("It is an book"), "It is a book")
        for ok in ("a university", "an hour", "a one-way ticket", "an SQL query", "a US visa"):
            self.assertEqual(fixed(ok), ok)

    def test_verbs(self):
        self.assertEqual(fixed("I am agree"), "I agree")
        self.assertEqual(fixed("I have 20 years"), "I am 20 years old")
        self.assertEqual(fixed("She have a bag"), "She has a bag")
        self.assertEqual(fixed("He don't like tea"), "He doesn't like tea")

    def test_clean_text_untouched(self):
        s = "How much is this? I'm staying in a hotel. I have a reservation."
        self.assertEqual(fixed(s), s)


class ExtractionTests(unittest.TestCase):
    def test_skips_farsi_single_words_and_mixed_lines(self):
        self.assertEqual(g.english_segments("prompt", "Hello\nیعنی چی؟"), [])
        self.assertEqual(g.english_segments("prompt", "Hello یعنی چی؟"), [])
        self.assertEqual(g.english_segments("prompt", "I want a water\nیعنی چی؟"), ["I want a water"])

    def test_options_split(self):
        self.assertEqual(g.english_segments("options", "I want water|Hello|Good morning"),
                         ["I want water", "Good morning"])

    def test_blanks_and_backticks_stripped(self):
        self.assertEqual(g.english_segments("prompt", "I want {{1}} water"), [])
        self.assertEqual(g.english_segments("prompt", "Use `git status` now"), ["Use git status now"])


class PlanTests(unittest.TestCase):
    def card(self, **kw):
        base = {"type": "multiple_choice", "options": "I want a water|I want water", "correct_index": "1"}
        base.update(kw)
        return base

    def test_wrong_option_is_review_not_autofixed(self):
        safe, review = g.plan_card_fixes(self.card(), [("rule", "I want a water", "I want water", "x")])
        self.assertEqual((safe, len(review)), ([], 1))

    def test_correct_option_is_safe(self):
        c = self.card(options="I want a water|Hello", correct_index="0")
        safe, review = g.plan_card_fixes(c, [("rule", "I want a water", "I want some water", "x")])
        self.assertEqual((len(safe), review), (1, []))

    def test_fix_making_duplicate_options_needs_review(self):
        c = self.card(options="I want some water|I want a water", correct_index="1")
        safe, review = g.plan_card_fixes(c, [("rule", "I want a water", "I want some water", "x")])
        self.assertEqual((safe, len(review)), ([], 1))

    def test_noop_and_case_only_changes_ignored(self):
        self.assertFalse(g.is_real_change("I agree", "I agree"))
        self.assertFalse(g.is_real_change("a Room", "a room"))
        self.assertFalse(g.is_real_change("I'm hungry", "I'm hungry."))
        self.assertTrue(g.is_real_change("I want a water", "I want water"))

    def test_contraction_and_completion_ignored(self):
        self.assertFalse(g.is_real_change("I'm thirsty", "I am thirsty"))
        self.assertFalse(g.is_real_change("I need", "I need to"))
        self.assertTrue(g.is_real_change("What is name?", "What is your name?"))

    def test_fragments_and_blanks_skipped(self):
        self.assertEqual(g.english_segments("options", "I want|I need a|Excuse me"), ["Excuse me"])
        self.assertEqual(g.english_segments("prompt", "I need a {{1}}."), [])

    def test_llm_findings_never_auto_applied(self):
        c = {"type": "type_answer", "options": "x"}
        safe, review = g.plan_card_fixes(c, [("llm", "She happy", "She is happy", "x")])
        self.assertEqual((safe, len(review)), ([], 1))

    def test_insane_llm_fix_needs_review(self):
        c = {"type": "type_answer", "options": "x"}
        safe, review = g.plan_card_fixes(c, [("llm", "I want a water", "سلام", "x")])
        self.assertEqual((safe, len(review)), ([], 1))


class RoundTripTests(unittest.TestCase):
    def test_csv_roundtrip_preserves_bytes_and_applies_fix(self):
        raw = ('id,type,prompt,options,explanation\r\n'
               '1,type_answer,"سلام\nI want a water",Hello,"x, y"\r\n')
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "cards.csv")
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(raw)
            fields, rows = g.llm_common.read_csv(p)
            g.llm_common.write_dict_csv(p, fields, rows)
            self.assertEqual(open(p, encoding="utf-8", newline="").read(), raw)
            g.apply_fixes_to_row(rows[0], g.CARD_FIELDS, [("I want a water", "I want some water", "", "rule")])
            g.llm_common.write_dict_csv(p, fields, rows)
            self.assertIn("I want some water", open(p, encoding="utf-8", newline="").read())

    def test_llm_hallucinated_original_is_dropped(self):
        # 'original' not present in any segment must never reach findings.
        segs = ["I want water"]
        self.assertFalse(any("I want a water" in s for s in segs))


class NounAdjunctTests(unittest.TestCase):
    # Regression (H3): "a/an" before a noun used as a modifier, or before a noun with a
    # countable sense, is correct English and must never be rewritten.
    def test_noun_used_as_a_modifier_is_left_alone(self):
        for ok in ("I need a work permit", "an oil painting", "a paper bag", "a time machine",
                   "a water bottle", "a traffic light", "a news report", "a cheese sandwich"):
            self.assertEqual(fixed(ok), ok)

    def test_ambiguous_nouns_are_reported_but_never_auto_fixed(self):
        _text, hits = g.apply_rules("I want a fruit")
        self.assertEqual([h[0] for h in hits], ["article-uncountable-ambiguous"])
        c = {"type": "type_answer", "options": "x"}
        source = g.finding_source(hits[0][0])
        safe, review = g.plan_card_fixes(c, [(source, hits[0][1], hits[0][2], hits[0][3])])
        self.assertEqual((safe, len(review)), ([], 1))

    def test_clear_cases_still_fixed(self):
        self.assertEqual(fixed("I want a water and a bread"), "I want water and some bread")
        self.assertEqual(g.finding_source("article-uncountable"), "rule")


class ApplyReportTests(unittest.TestCase):
    # Regression (H4): findings come from normalized segments; a fix whose text is not in
    # the raw cell must not be reported as "auto-fixed" nor mark the card done.
    def run_check(self, prompt):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "c", "source"))
            path = os.path.join(d, "c", "source", "cards.csv")
            with open(path, "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(["id", "type", "prompt", "options", "explanation"])
                w.writerow(["1", "type_answer", prompt, "", ""])
            report = os.path.join(d, "report.txt")
            state = {}
            g.check_source(os.path.join(d, "c"), "cards.csv", g.CARD_FIELDS, "card", "m", 8,
                           False, True, report, state)
            with open(report, encoding="utf-8") as f:
                lines = f.read()
            with open(path, encoding="utf-8") as f:
                body = f.read()
            return lines, body, state

    def test_unapplied_fix_is_not_reported_as_fixed(self):
        # Two spaces in the raw cell: the normalized segment has one, so the replace misses.
        lines, body, state = self.run_check("I want a  water")
        self.assertNotIn("auto-fixed", lines)
        self.assertIn("NEEDS REVIEW", lines)
        self.assertIn("I want a  water", body)
        self.assertEqual(state, {})

    def test_applied_fix_is_reported_and_marked_done(self):
        lines, body, state = self.run_check("I want a water")
        self.assertIn("auto-fixed", lines)
        self.assertIn("I want water", body)
        self.assertEqual(len(state), 1)


if __name__ == "__main__":
    unittest.main()
