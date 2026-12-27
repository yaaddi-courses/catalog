#!/usr/bin/env python3
"""Report-only checks for a course audit that validate_course.py does not make.

    python tools/check_review_basics.py <course-folder> [--sheet out.png]

Prints: preview cards that are not "true" (they must all be), true/false balance of the rest, absolute words that give an
answer away, right answers that repeat the question
or are clearly longest, near-duplicate graded cards,
explanations that only repeat the prompt, and lesson cards whose glossary popup
may give the answer away. Every line is a lead to read, not a proven defect.
--sheet writes all unit pictures into one image to look at.
"""
import argparse
import csv
import re
import sys
from pathlib import Path

SMALL_WORDS = set("a an the is are ai of to what which does in your on for and or".split())
DUPLICATE_AT = 0.7  # share of words two cards have in common
CLEARLY_LONGER = 1.3  # times the length of every other option
ABSOLUTE_WORDS = set("always never every only all any none".split())


def read(path):
    if not path.is_file():
        return []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def words(text):
    return re.findall(r"\w+", text.lower())


def answer(card):
    """The correct option's text for a single-choice card, else ''."""
    if card["type"] not in ("multiple_choice", "select_blank"):
        return ""
    options = card["options"].split("|")
    index = card["correct_index"].strip()
    return options[int(index)] if index.isdigit() and int(index) < len(options) else ""


def false_previews(cards):
    """Preview cards only confirm what was just taught, so each one must be true."""
    return [c["id"] for c in cards if c["type"] == "true_false" and c["role"] == "preview"
            and c["correct_index"].strip().lower() != "true"]


def true_false_balance(cards):
    """(true, false) counts for true/false cards other than previews."""
    values = [c["correct_index"].strip().lower() for c in cards
              if c["type"] == "true_false" and c["role"] != "preview"]
    return values.count("true"), values.count("false")


def absolute_words(cards):
    """For false and true statements outside previews: (ids with an absolute word, how many cards)."""
    result = {}
    for value in ("false", "true"):
        group = [c for c in cards if c["type"] == "true_false" and c["role"] != "preview"
                 and c["correct_index"].strip().lower() == value]
        result[value] = ([c["id"] for c in group if ABSOLUTE_WORDS & set(words(c["prompt"]))], len(group))
    return result


def answer_in_question(cards):
    """Cards where the right option only repeats words of the question and no other option shares one."""
    found = []
    for card in cards:
        right = answer(card)
        if not right or card["role"] == "preview":
            continue
        asked = set(words(card["prompt"])) - SMALL_WORDS
        right_words = set(words(right)) - SMALL_WORDS
        others = [o for o in card["options"].split("|") if o != right]
        if right_words and right_words <= asked and not any(asked & set(words(o)) for o in others):
            found.append(card["id"])
    return found


def longest_answer(cards):
    """(ids whose right option is clearly the longest, how many chance would give, cards checked)."""
    found, expected, total = [], 0.0, 0
    for card in cards:
        right = answer(card)
        if not right or card["role"] == "preview":
            continue
        options = card["options"].split("|")
        total += 1
        longest, second = sorted(map(len, options), reverse=True)[:2]
        if longest > second * CLEARLY_LONGER:
            expected += 1 / len(options)
            if len(right) == longest:
                found.append(card["id"])
    return found, expected, total


def near_duplicates(cards):
    bags = [(c["id"], set(words(c["prompt"] + " " + answer(c))) - SMALL_WORDS)
            for c in cards if c["role"] != "preview" and c["type"] != "match_pairs"]
    return [(a, b) for i, (a, x) in enumerate(bags) for b, y in bags[i + 1:]
            if x and len(x & y) / len(x | y) >= DUPLICATE_AT]


def echo_explanations(cards):
    return [c["id"] for c in cards
            if c.get("explanation") and words(c["explanation"]) == words(c["prompt"])]


def popup_clues(cards, glossary):
    """Lesson cards with a term in the question whose definition points at the answer."""
    def stems(text):
        return {w[:5] for w in words(text) if len(w) >= 4}

    found = []
    for card in cards:
        right = answer(card)
        if not right or card["role"] == "exam":  # the exam screen has no popups
            continue
        options = card["options"].split("|")
        for row in glossary:
            if not re.search(rf"\b{re.escape(row['term'])}\b", card["prompt"], re.IGNORECASE):
                continue
            definition = stems(row["definition"])
            score = len(stems(right) & definition)
            if score and all(len(stems(o) & definition) < score for o in options if o != right):
                found.append((card["id"], row["term"], right))
                break
    return found


def contact_sheet(images, out):
    from PIL import Image, ImageDraw

    files = sorted(images.glob("unit*.png"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    size, across = 200, 7
    sheet = Image.new("RGB", (size * across, size * max(1, -(-len(files) // across))), "gray")
    for index, path in enumerate(files):
        picture = Image.open(path).convert("RGBA")
        picture.thumbnail((size, size))
        cell = Image.new("RGBA", (size, size), "white")
        cell.alpha_composite(picture, ((size - picture.width) // 2, (size - picture.height) // 2))
        ImageDraw.Draw(cell).text((3, 3), path.stem, fill="black")
        sheet.paste(cell.convert("RGB"), (index % across * size, index // across * size))
    sheet.save(out)
    return len(files)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("course", type=Path)
    parser.add_argument("--sheet", type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")  # a Windows console cannot print Farsi otherwise
    source = args.course / "source"
    cards = read(source / "cards.csv")
    if not cards:
        parser.error(f"no cards in {source / 'cards.csv'}")

    wrong = false_previews(cards)
    print(f"preview cards that are not true: {len(wrong)} " + " ".join(wrong))
    true, false = true_false_balance(cards)
    print(f"true/false outside previews: {true} true, {false} false")
    for value, (ids, total) in absolute_words(cards).items():
        print(f"{value} statements with an absolute word: {len(ids)} of {total} " + " ".join(ids))
    repeats = answer_in_question(cards)
    print(f"answer is in the question: {len(repeats)} " + " ".join(repeats))
    longest, expected, total = longest_answer(cards)
    print(f"right answer clearly longest: {len(longest)} of {total} (chance: {expected:.0f}) "
          + " ".join(longest))
    pairs = near_duplicates(cards)
    print(f"near-duplicate pairs: {len(pairs)} " + " ".join(f"{a}/{b}" for a, b in pairs))
    echoes = echo_explanations(cards)
    print(f"explanation repeats prompt: {len(echoes)} " + " ".join(echoes))
    clues = popup_clues(cards, read(source / "glossary.csv"))
    print(f"possible popup clues: {len(clues)}")
    for card_id, term, right in clues:
        print(f"  card {card_id}: '{term}' popup may point to '{right}'")
    if args.sheet:
        print(f"wrote {args.sheet} ({contact_sheet(source / 'images', args.sheet)} pictures)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
