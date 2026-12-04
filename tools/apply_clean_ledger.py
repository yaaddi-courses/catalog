#!/usr/bin/env python3
"""Deterministically applies propose_term_ledger.py's "clean" proposals
(terms with an unambiguous first main/preview card) directly into
glossary.csv's introduced_by_card_id, and removes dead glossary entries
(terms that appear nowhere in cards.csv — almost always a stale/typo'd
row from a since-edited course). Pure text matching, no LLM, no risk.

Terms used only in exercise cards are deliberately left with a BLANK
introduced_by_card_id — those need real judgment (does an existing card
already explain it well enough, or does something need a sentence
added?) and are handled by llm_fix_exercise_only_terms.py instead.

Usage:
    python tools/apply_clean_ledger.py <course-folder> [--dry-run]
    python tools/apply_clean_ledger.py --all [--dry-run]
"""
import argparse
import csv
import os

from csv_io import write_dict_csv
from llm_common import find_all_course_dirs
from term_match import build_word_pattern


def read_csv(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def apply_course(course_dir, dry_run=False):
    glossary_path = os.path.join(course_dir, "source", "glossary.csv")
    units = read_csv(os.path.join(course_dir, "source", "units.csv"))
    cards = read_csv(os.path.join(course_dir, "source", "cards.csv"))
    glossary = read_csv(glossary_path)

    if not glossary:
        print(f"  {os.path.basename(course_dir)}: no glossary.csv, skipping")
        return False
    if not cards:
        # Without cards every unmapped term would look "dead" and be deleted.
        print(f"  {os.path.basename(course_dir)}: no cards.csv rows, glossary left unchanged")
        return False

    unit_order = {u["id"]: i for i, u in enumerate(units)}

    def sort_key(c):
        try:
            return (unit_order.get(c["unit_id"], 10**9), int(c["id"]))
        except ValueError:
            raise SystemExit(f"{course_dir}: cards.csv has a card with a non-numeric id {c['id']!r}") from None

    ordered_cards = sorted(cards, key=sort_key)

    fieldnames = list(glossary[0].keys())
    if "introduced_by_card_id" not in fieldnames:
        fieldnames.append("introduced_by_card_id")

    missing = [g for g in glossary if not (g.get("introduced_by_card_id") or "").strip()]

    clean = 0
    dead = 0
    exercise_only = 0
    dead_rows = set()  # by identity: another row with the same term may be mapped

    haystacks = [
        (c, " ".join([c.get("prompt", ""), c.get("options", ""), c.get("explanation", "")]))
        for c in ordered_cards
    ]
    for g in missing:
        term = g["term"]
        pattern = build_word_pattern(term)
        first_teach = None
        first_any = None
        for c, haystack in haystacks:
            if pattern.search(haystack):
                if first_any is None:
                    first_any = c
                if c.get("role") in ("main", "preview") and first_teach is None:
                    first_teach = c
                    break
        if first_teach is not None:
            g["introduced_by_card_id"] = first_teach["id"]
            clean += 1
        elif first_any is not None:
            exercise_only += 1  # left blank on purpose
        else:
            dead_rows.add(id(g))
            dead += 1

    remaining = [g for g in glossary if id(g) not in dead_rows]

    if not dry_run:
        write_dict_csv(glossary_path, fieldnames, remaining)  # atomic, keeps line endings and BOM

    note = " (dry run, nothing written)" if dry_run else ""
    print(f"  {os.path.basename(course_dir)}: {clean} mapped, {dead} dead removed, {exercise_only} exercise-only left for LLM pass{note}")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("course", nargs="?")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    args = ap.parse_args()

    if args.all:
        course_dirs = find_all_course_dirs()
    elif args.course:
        course_dirs = [args.course]
    else:
        ap.error("pass a course folder or --all")
        return

    for course_dir in course_dirs:
        apply_course(course_dir, args.dry_run)


if __name__ == "__main__":
    main()
