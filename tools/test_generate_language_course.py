#!/usr/bin/env python3
"""Tests for generate_language_course.py — stdlib unittest, matching this
repo's dependency-free convention. Run with:
    python tools/test_generate_language_course.py
"""
import json
import random
import re
import sys
import tempfile
import types
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from generate_language_course import (
    VocabRow,
    build_cards_csv,
    build_units_csv,
    deck_cover_prompt,
    generate_deck_cover,
    cover_filename,
    generate_deck_covers,
    meaning_question,
)

RTL_PATTERN = re.compile(f"[{chr(0x0590)}-{chr(0x08FF)}]")
CHOICE_TYPES = {"multiple_choice", "multi_select", "image_choice", "select_blank"}


def sample_rows():
    return [
        VocabRow("Greetings", "Hello", "word", "سلام"),
        VocabRow("Greetings", "Please", "word", "لطفاً"),
        VocabRow("Greetings", "Thank you", "phrase", "متشکرم"),
        VocabRow("Numbers", "One", "word", "یک"),
        VocabRow("Numbers", "Two", "word", "دو"),
    ]


class GenerateLanguageCourseTest(unittest.TestCase):
    def setUp(self):
        self.rows = sample_rows()
        self.cards, self.tts_manifest = build_cards_csv(self.rows, random.Random(0))

    def test_units_grouped_by_deck_in_first_seen_order(self):
        units = build_units_csv(self.rows)
        self.assertEqual([u["title"] for u in units], ["Greetings", "Numbers"])
        self.assertEqual([u["id"] for u in units], ["1", "2"])
        # No --generate-images flag involved in this call — every unit's
        # image column stays blank, same as before this feature existed.
        self.assertEqual([u["image"] for u in units], ["", ""])

    def test_every_pack_has_a_preview_a_main_and_at_least_two_practice_cards(self):
        # validate_course.py's hard rule is 2 (the first row, with no earlier item to
        # build choices from, has exactly 2 since speech cards were removed).
        mains = [c for c in self.cards if c["role"] == "main"]
        self.assertEqual(len(mains), len(self.rows))
        for main in mains:
            previews = [
                c for c in self.cards if c["role"] == "preview" and c["related_main_id"] == main["id"]
            ]
            exercises = [
                c for c in self.cards if c["role"] == "exercise" and c["related_main_id"] == main["id"]
            ]
            self.assertEqual(len(previews), 1, f"main {main['id']} should have exactly one preview")
            self.assertGreaterEqual(
                len(exercises), 2, f"main {main['id']} should have at least 2 practice cards"
            )

    def test_true_false_only_ever_used_for_preview_or_the_first_pack(self):
        # The very first row has no earlier item to draw a distractor from, so a true
        # reverse-direction statement is its one content-safe extra practice card.
        first_main = next(c for c in self.cards if c["role"] == "main")
        offenders = [
            c for c in self.cards
            if c["type"] == "true_false" and c["role"] != "preview" and c["related_main_id"] != first_main["id"]
        ]
        self.assertEqual(offenders, [], f"true_false used outside preview: {offenders}")

    def test_bilingual_prompts_and_explanations_split_target_and_gloss_onto_separate_lines(self):
        # See AUTHORING.md's "Bilingual text goes on separate lines" section:
        # the app can only align a whole line one way, so a line mixing
        # English and Farsi can't be aligned correctly either way — every
        # generator template that combines the target word/phrase with a
        # Farsi gloss must put them on separate lines (a literal "\n"), never
        # side by side on one.
        for card in self.cards:
            for field in ("prompt", "explanation"):
                text = card[field]
                if not (RTL_PATTERN.search(text) and re.search("[A-Za-z]", text)):
                    continue  # not actually bilingual — nothing to check
                for line in text.split("\n"):
                    has_rtl = bool(RTL_PATTERN.search(line))
                    has_ltr = bool(re.search("[A-Za-z]", line))
                    self.assertFalse(
                        has_rtl and has_ltr,
                        f"card {card['id']} {field!r} mixes scripts on one line: {line!r}",
                    )

    def test_no_options_list_mixes_scripts(self):
        for card in self.cards:
            if card["type"] not in CHOICE_TYPES:
                continue
            options = [o for o in card["options"].split("|") if o]
            scripts = {"rtl" if RTL_PATTERN.search(o) else "ltr" for o in options}
            self.assertLessEqual(
                len(scripts), 1, f"card {card['id']} mixes scripts in its options: {options}"
            )

    def test_every_distractor_traces_back_to_an_earlier_row(self):
        # The ledger invariant: a "meaning" multiple_choice card's wrong
        # options must always be glosses from rows that appear *before*
        # the current one in the input — never the current row's own gloss
        # repeated, and never a gloss that doesn't exist in the vocabulary
        # at all.
        gloss_by_word = {r.target_word: r.base_gloss for r in self.rows}
        row_index_by_gloss = {r.base_gloss: i for i, r in enumerate(self.rows)}
        for card in self.cards:
            if card["type"] != "multiple_choice":
                continue
            target_word = card["prompt"].split("\n")[0]
            if target_word not in gloss_by_word:
                continue
            current_index = next(i for i, r in enumerate(self.rows) if r.target_word == target_word)
            options = [o for o in card["options"].split("|") if o]
            correct = options[int(card["correct_index"])]
            for opt in (o for o in options if o != correct):  # every option but the correct gloss
                self.assertIn(opt, row_index_by_gloss, f"distractor {opt!r} isn't a real gloss")
                self.assertLess(
                    row_index_by_gloss[opt],
                    current_index,
                    f"card for {target_word!r} uses a distractor from a later row: {opt!r}",
                )

    def test_no_pack_repeats_the_identical_question(self):
        # Regression: the generator used to ask "X یعنی چی؟" twice per pack
        # (main + a "second attempt" practice) with only the distractor set
        # different — validate_course.py now hard-errors on exactly this
        # pattern for any non-production card type.
        mains = [c for c in self.cards if c["role"] == "main"]
        for main in mains:
            pack = [main] + [
                c for c in self.cards if c["role"] == "exercise" and c["related_main_id"] == main["id"]
            ]
            seen = {}
            for card in pack:
                if card["type"] in ("speech_recognition", "listening_card"):
                    continue
                prompt = card["prompt"].strip()
                if not prompt:
                    continue
                seen[prompt] = seen.get(prompt, 0) + 1
            duplicates = {p: n for p, n in seen.items() if n > 1}
            self.assertEqual(duplicates, {}, f"pack for main {main['id']} repeats a question: {duplicates}")

    def test_reproducible_with_the_same_seed(self):
        first = build_cards_csv(self.rows, random.Random(0))
        second = build_cards_csv(self.rows, random.Random(0))
        self.assertEqual(first, second)

    def test_every_listening_card_has_audio_and_a_matching_tts_manifest_entry(self):
        listening_cards = [c for c in self.cards if c["type"] == "listening_card"]
        # Every row gets a listening_card rep (row 0, "Hello", has no prior item
        # for a choice, so it is the "type what you heard" variant).
        self.assertEqual(len(listening_cards), 5)
        manifest_by_audio = {m["audio"]: m["text"] for m in self.tts_manifest}
        for card in listening_cards:
            self.assertTrue(card["audio"], f"listening_card {card['id']} has no audio filename")
            self.assertIn(card["audio"], manifest_by_audio, "every listening_card's audio must be in the manifest")
            response_type = card["options"].split("|")[0]
            self.assertIn(response_type, ("select", "type"))
            if response_type == "select":
                self.assertTrue(card["correct_index"])

    def test_type_answer_card_asks_for_the_target_word_from_its_gloss(self):
        # Every 3rd row (i % 3 == 0), not every row — see the generator's own
        # comment on why: one type_answer per pack alone would already push
        # a course over validate_course.py's 10% typing-card budget.
        type_cards = [c for c in self.cards if c["type"] == "type_answer"]
        row_by_word = {r.target_word: r for r in self.rows}
        self.assertEqual(len(type_cards), 2)  # rows 0 ("Hello") and 3 ("One")
        for card in type_cards:
            accepted_word = card["options"]
            self.assertIn(accepted_word, row_by_word, "accepted answer must be a real target word")
            self.assertIn(row_by_word[accepted_word].base_gloss, card["prompt"])

    def test_type_answer_typing_budget_stays_under_ten_percent(self):
        # A course-level ratio: measured on a 15-word vocabulary, since in a 5-word fixture the
        # first row (whose main and listening card both have to be typed) dominates it.
        words = ["Hello", "Please", "Thank you", "One", "Two", "Three", "Four", "Five", "Six", "Seven",
                 "Eight", "Nine", "Ten", "Yes", "No"]
        cards, _ = build_cards_csv([VocabRow("Deck", w, "word", f"g{i}") for i, w in enumerate(words)], random.Random(0))
        TYPING_TYPES = {"type_answer", "numeric_answer", "code_fill", "command_output", "short_answer"}

        def requires_typing(c):
            if c["type"] in TYPING_TYPES:
                return True
            if c["type"] == "listening_card":
                return c["options"].split("|", 1)[0] == "type"
            return False

        typing_count = sum(requires_typing(c) for c in cards)
        self.assertLessEqual(typing_count / len(cards), 0.10)

    def test_example_sentence_produces_an_order_practice_card(self):
        rows = sample_rows()
        rows[2] = VocabRow(
            "Greetings", "Thank you", "phrase", "متشکرم",
            example_sentence="Hello,|Thank you",
            example_gloss="سلام، متشکرم",
        )
        cards, _ = build_cards_csv(rows, random.Random(0))
        main = next(c for c in cards if c["role"] == "main" and c["prompt"] == meaning_question("Thank you"))
        sentence_cards = [
            c for c in cards
            if c["type"] == "order" and c["related_main_id"] == main["id"]
        ]
        self.assertEqual(len(sentence_cards), 1)
        self.assertEqual(sentence_cards[0]["options"], "Hello,|Thank you")

    def test_three_or_more_substitutions_still_get_distinct_order_prompts(self):
        # Regression: a pack listing 3+ ";;" substitutions used to cycle
        # only two prompt phrasings, so the 2nd and 3rd order cards shared
        # the identical prompt text — validate_course.py's "identical
        # question in a pack" check correctly flags exactly this.
        rows = sample_rows()
        rows[2] = VocabRow(
            "Greetings", "Thank you", "phrase", "متشکرم",
            example_sentence="Hello,|Thank you;;Please,|Thank you;;Yes,|Thank you",
            example_gloss="سلام، متشکرم؛؛لطفاً، متشکرم؛؛بله، متشکرم",
        )
        cards, _ = build_cards_csv(rows, random.Random(0))
        main = next(c for c in cards if c["role"] == "main" and c["prompt"] == meaning_question("Thank you"))
        order_cards = [c for c in cards if c["type"] == "order" and c["related_main_id"] == main["id"]]
        self.assertEqual(len(order_cards), 3)
        prompts = [c["prompt"] for c in order_cards]
        self.assertEqual(len(prompts), len(set(prompts)), f"order prompts must all differ: {prompts}")

    def test_no_example_sentence_means_no_order_card_for_that_pack(self):
        # sample_rows() supplies no example_sentence at all — none of its
        # packs should contain an order card.
        self.assertEqual([c for c in self.cards if c["type"] == "order"], [])

    def test_example_gloss_produces_a_translate_the_sentence_typing_card(self):
        rows = sample_rows()
        rows[2] = VocabRow(
            "Greetings", "Thank you", "phrase", "متشکرم",
            example_sentence="Hello,|Thank you",
            example_gloss="سلام، متشکرم",
        )
        cards, _ = build_cards_csv(rows, random.Random(0))
        main = next(c for c in cards if c["role"] == "main" and c["prompt"] == meaning_question("Thank you"))
        pack = [c for c in cards if c["related_main_id"] == main["id"]]

        translate_cards = [
            c for c in pack if c["type"] == "type_answer" and c["options"] == "Hello, Thank you"
        ]
        self.assertEqual(len(translate_cards), 1)
        self.assertIn("سلام، متشکرم", translate_cards[0]["prompt"])

    def test_translate_the_sentence_card_needs_example_gloss_not_just_example_sentence(self):
        rows = sample_rows()
        rows[2] = VocabRow(
            "Greetings", "Thank you", "phrase", "متشکرم",
            example_sentence="Hello,|Thank you",
            example_gloss="",
        )
        cards, _ = build_cards_csv(rows, random.Random(0))
        main = next(c for c in cards if c["role"] == "main" and c["prompt"] == meaning_question("Thank you"))
        pack = [c for c in cards if c["related_main_id"] == main["id"]]
        translate_cards = [c for c in pack if c["type"] == "type_answer"]
        self.assertEqual(translate_cards, [])

    def test_example_sentence_also_gets_a_fill_in_blank_and_no_speech_card(self):
        rows = sample_rows()
        rows[2] = VocabRow(
            "Greetings", "Thank you", "phrase", "متشکرم",
            example_sentence="Hello,|Thank you",
            example_gloss="سلام، متشکرم",
        )
        cards, _ = build_cards_csv(rows, random.Random(0))
        main = next(c for c in cards if c["role"] == "main" and c["prompt"] == meaning_question("Thank you"))
        pack = [c for c in cards if c["related_main_id"] == main["id"]]

        # speech_recognition cards were removed from the app (2026-10-08).
        self.assertEqual([c for c in pack if c["type"] == "speech_recognition"], [])

        # "Thank you" fits as an option (2 words) and prior rows (Hello,
        # Please) supply real distractors, so a fill-in-the-blank rep should
        # also appear.
        blank_cards = [c for c in pack if c["type"] == "select_blank"]
        self.assertEqual(len(blank_cards), 1)
        self.assertEqual(blank_cards[0]["prompt"], "Hello, ___")
        options = blank_cards[0]["options"].split("|")
        self.assertEqual(options[int(blank_cards[0]["correct_index"])], "Thank you")

    def test_sentence_practice_cards_come_before_the_other_practice_cards(self):
        rows = sample_rows()
        rows[2] = VocabRow(
            "Greetings", "Thank you", "phrase", "متشکرم",
            example_sentence="Hello,|Thank you",
            example_gloss="سلام، متشکرم",
        )
        cards, _ = build_cards_csv(rows, random.Random(0))
        main = next(c for c in cards if c["role"] == "main" and c["prompt"] == meaning_question("Thank you"))
        exercises = [c for c in cards if c["role"] == "exercise" and c["related_main_id"] == main["id"]]
        # The reverse-direction multiple_choice quiz (step 4) is the first
        # card that is unambiguously NOT part of the sentence-practice
        # block — everything before it must be order/select_blank/translate.
        first_old_style = next(i for i, c in enumerate(exercises) if c["type"] == "multiple_choice")
        leading = exercises[:first_old_style]
        self.assertEqual({c["type"] for c in leading}, {"order", "select_blank", "type_answer"})
        self.assertIn("order", [c["type"] for c in leading])


class GeneratorSafetyTest(unittest.TestCase):
    """H13 (no removed card types), H15 (shuffled, duplicate-free options), N203 (no silent
    overwrite) and N212 (delimiter characters in the vocabulary)."""

    ALLOWED_TYPES = {"multiple_choice", "true_false", "order", "select_blank", "match_pairs", "type_answer", "listening_card"}

    def rows(self, n=12):
        glosses = ["سلام", "لطفاً", "متشکرم", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه"]
        words = ["Hello", "Please", "Thank you", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine"]
        return [VocabRow("Deck", w, "word", g, example_sentence=f"{w}|now" if i % 2 else "") for i, (w, g) in enumerate(zip(words[:n], glosses[:n]))]

    def test_only_card_types_the_app_still_has_and_every_pack_is_complete(self):
        cards, _ = build_cards_csv(self.rows(), random.Random(0))
        self.assertLessEqual({c["type"] for c in cards}, self.ALLOWED_TYPES)
        for main in (c for c in cards if c["role"] == "main"):
            self.assertNotEqual(main["type"], "true_false")
            practice = [c for c in cards if c["role"] == "exercise" and c["related_main_id"] == main["id"]]
            self.assertGreaterEqual(len(practice), 2, f"main {main['id']} needs at least 2 practice cards")

    def test_main_options_are_shuffled_and_no_choice_card_repeats_an_option(self):
        rows = self.rows()
        rows.append(VocabRow("Deck", "Hi", "word", "سلام"))  # same gloss as an earlier row
        cards, _ = build_cards_csv(rows, random.Random(0))
        mains = [c for c in cards if c["role"] == "main" and c["type"] == "multiple_choice"]
        self.assertGreater(len({c["correct_index"] for c in mains}), 1, "the correct answer is always in one slot")
        gloss_by_prompt = {meaning_question(r.target_word): r.base_gloss for r in rows}
        for c in mains:
            self.assertEqual(c["options"].split("|")[int(c["correct_index"])], gloss_by_prompt[c["prompt"]])
        for c in cards:
            if c["type"] in ("multiple_choice", "select_blank", "match_pairs") or c["options"].startswith("select|"):
                opts = c["options"].split("|")
                lefts = [o.split("↔")[0] for o in opts]
                rights = [o.split("↔")[-1] for o in opts]
                self.assertEqual(len(set(lefts)), len(lefts), f"card {c['id']} repeats an option: {opts}")
                self.assertEqual(len(set(rights)), len(rights), f"card {c['id']} repeats an option: {opts}")

    def write_vocab(self, folder, rows):
        path = Path(folder) / "vocab.csv"
        lines = ["deck,target_word,target_type,base_gloss"] + [",".join(r) for r in rows]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_existing_output_is_never_overwritten_without_force(self):
        from generate_language_course import generate
        with tempfile.TemporaryDirectory() as tmp:
            vocab = self.write_vocab(tmp, [("Deck", "Hello", "word", "سلام"), ("Deck", "Bye", "word", "خداحافظ")])
            course = Path(tmp) / "course"
            generate(vocab, course)
            units = course / "source" / "units.csv"
            units.write_text(units.read_text(encoding="utf-8").replace("Deck,,", "Deck,,deck.png"), encoding="utf-8")
            before = units.read_bytes()
            with self.assertRaises(ValueError):
                generate(vocab, course)
            self.assertEqual(units.read_bytes(), before)
            generate(vocab, course, force=True)
            self.assertEqual((course / "source" / "units.csv.bak").read_bytes(), before)
            self.assertIn("deck.png", units.read_text(encoding="utf-8"))  # the unit's cover is kept

    def test_delimiter_characters_in_the_vocabulary_are_rejected(self):
        from generate_language_course import read_vocab
        for bad in ("Hello|Hi", "a↔b", "x~y"):
            with tempfile.TemporaryDirectory() as tmp:
                vocab = self.write_vocab(tmp, [("Deck", bad, "word", "سلام")])
                with self.assertRaises(ValueError):
                    read_vocab(vocab)

    def test_server_down_message_has_no_machine_specific_path(self):
        with patch("generate_language_course._image_server_ready", return_value=False):
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(RuntimeError) as ctx:
                    generate_deck_cover("Greetings", Path(tmp) / "deck1.png")
        self.assertNotIn("D:\\", str(ctx.exception))


class DeckCoverImageGenerationTest(unittest.TestCase):
    """--generate-images support. Never hits the real image server (slow,
    needs a local GPU service running) — the server check and the batch run are mocked
    throughout, matching a real server's request/response shape."""

    def test_deck_cover_prompt_names_the_deck_and_asks_for_no_text(self):
        prompt = deck_cover_prompt("At the Airport")
        self.assertIn("at the airport", prompt.lower())
        self.assertIn("no text", prompt.lower())
        # Regression: quoting the deck title verbatim as if it were a
        # caption/poster headline led FLUX to actually render it (often
        # garbled) despite the "no text" instruction — see this function's
        # own doc comment. Steer clear of scene types that invite signage.
        self.assertIn("signage", prompt.lower())
        self.assertNotIn('"At the Airport"', prompt)

    def test_generate_deck_cover_raises_an_actionable_error_when_server_is_down(self):
        with patch("generate_language_course._image_server_ready", return_value=False):
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(RuntimeError) as ctx:
                    generate_deck_cover("Greetings", Path(tmp) / "deck1.png")
                self.assertIn("ComfyUI", str(ctx.exception))

    @staticmethod
    def fake_batch(generated_for):
        """Stand-in for subprocess.run of the generate-image batch script: reads the jobs file
        it was given and writes the output file, like the real script does."""
        def run(cmd, **kwargs):
            job = json.loads(Path(cmd[2]).read_text(encoding="utf-8"))[0]
            generated_for.append(job)
            Path(job["output_path"]).write_bytes(b"fake-png-bytes")
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        return run

    def test_generate_deck_cover_writes_the_file_when_server_is_healthy(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "deck1.png"
            jobs: list[dict] = []
            with patch("generate_language_course._image_server_ready", return_value=True), \
                 patch("generate_language_course.subprocess.run", side_effect=self.fake_batch(jobs)):
                generate_deck_cover("Greetings", output_path)
            self.assertTrue(output_path.exists())
            self.assertEqual((jobs[0]["style"], jobs[0]["width"], jobs[0]["height"]), ("clipart", 256, 256))

    def test_generate_deck_cover_reports_a_failed_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            failed = types.SimpleNamespace(returncode=1, stdout="", stderr="job failed: out of memory")
            with patch("generate_language_course._image_server_ready", return_value=True), \
                 patch("generate_language_course.subprocess.run", return_value=failed):
                with self.assertRaises(RuntimeError) as ctx:
                    generate_deck_cover("Greetings", Path(tmp) / "deck1.png")
            self.assertIn("out of memory", str(ctx.exception))

    def test_generate_deck_covers_skips_decks_whose_image_already_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            images_dir = Path(tmp)
            (images_dir / "greetings.png").write_bytes(b"already-there")
            jobs: list[dict] = []
            with patch("generate_language_course._image_server_ready", return_value=True), \
                 patch("generate_language_course.subprocess.run", side_effect=self.fake_batch(jobs)):
                result = generate_deck_covers(["Greetings", "Numbers"], images_dir)

            self.assertEqual(result, {"Greetings": "greetings.png", "Numbers": "numbers.png"})
            # Only "Numbers" actually triggered a generate call — "Greetings"
            # already had a file on disk.
            self.assertEqual(len(jobs), 1)
            self.assertIn("numbers", jobs[0]["prompt"].lower())
            self.assertTrue((images_dir / "numbers.png").exists())

    def test_a_cover_stays_with_its_deck_when_decks_are_inserted_or_reordered(self):
        taken: set[str] = set()
        before = {d: cover_filename(d, taken) for d in ["Food", "Travel"]}
        taken = set()
        after = {d: cover_filename(d, taken) for d in ["Greetings", "Food", "Travel"]}
        self.assertEqual(before["Food"], after["Food"])
        self.assertEqual(before["Travel"], after["Travel"])

    def test_cover_names_are_unique_and_never_empty(self):
        taken: set[str] = set()
        names = [cover_filename(d, taken) for d in ["Food!", "food", "???"]]
        self.assertEqual(names, ["food.png", "food-2.png", "deck.png"])


if __name__ == "__main__":
    unittest.main()
