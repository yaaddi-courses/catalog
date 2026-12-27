"""Tests for media_card coverage, _check_importer_rules and _check_option_tells in validate_course.py."""
import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "validate_course", Path(__file__).parent.parent / "python-basics" / "validate_course.py"
)
vc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vc)


def _card(cid="1", ctype="multiple_choice", role="main", prompt="Pick one?", options="a|b|c", correct_index="0"):
    return {
        "id": cid,
        "unit_id": "1",
        "type": ctype,
        "role": role,
        "related_main_id": "" if role == "main" else "1",
        "prompt": prompt,
        "options": options,
        "correct_index": correct_index,
        "image": "",
        "audio": "",
        "explanation": "Because.",
    }


def test_media_card_enforces_word_limit_and_no_all_correct():
    units = [{"id": "1", "title": "Basics", "image": "unit1.png"}]
    cards = [
        _card("1", "true_false", "preview", "True statement.", "", "true"),
        {
            **_card(
                "2",
                "media_card",
                "main",
                "What is a variable?",
                "A name that refers to a stored value over time|A fixed value|A loop",
                "0",
            ),
            "related_main_id": "",
        },
        {**_card("3", "media_card", "exercise", "Pick all", "a|b", "0|1"), "related_main_id": "2"},
        {**_card("4", "multiple_choice", "exercise", "Other angle?", "a|b", "0"), "related_main_id": "2"},
    ]
    report = vc.Report("demo")
    vc.validate_cards(units, cards, report)
    assert any("card 2: option(s) over 2 words" in e for e in report.errors)
    assert any("card 3: every option is marked correct" in e for e in report.errors)


def test_importer_rules_catch_structural_and_option_errors():
    bad_cases = [
        (_card("1", "multiple_choice", options="only one", correct_index="0"), "at least 2 options"),
        (_card("2", "multiple_choice", options="a||b", correct_index="0"), "empty option"),
        (_card("3", "multiple_choice", options="a|a|b", correct_index="0"), "duplicate option"),
        (_card("4", "multiple_choice", options="a|b|All of the above", correct_index="0"), "shuffled"),
        (_card("5", "multiple_choice", options="a|b", correct_index="5"), "out of range"),
        (_card("6", "multiple_choice", options="a|b", correct_index="0|1"), "exactly one numeric"),
        (_card("7", "multi_select", options="a|b|c", correct_index="0|0"), "duplicate index"),
        (_card("8", "true_false", options="", correct_index="maybe"), 'needs correct_index "true" or "false"'),
        (_card("9", "match_pairs", options="A↔Same|B↔Same", correct_index=""), "duplicate right side"),
        (_card("10", "match_pairs", options="Same↔1|Same↔2", correct_index=""), "duplicate left side"),
        (_card("11", "order", options="First|First|Second", correct_index=""), "duplicate item"),
        (_card("12", "reading_passage", options="Q?|Yes|No", correct_index="5"), "correct_index in 0..1"),
    ]
    for card, expected in bad_cases:
        report = vc.Report("demo")
        vc._check_importer_rules(card, card["type"], card["id"], report)
        assert any(expected in e for e in report.errors), (card, report.errors)

    # Valid cards and intentional casing-only variants pass
    good_cases = [
        _card("20", "multiple_choice", options="Dvds|DVDs|CDs", correct_index="1"),
        _card("21", "true_false", options="", correct_index="true"),
        _card("22", "match_pairs", options="A↔1|B↔2", correct_index=""),
        _card("23", "order", options="First|Second|Third", correct_index=""),
        _card("24", "reading_passage", options="Q?|Yes|No", correct_index="0"),
    ]
    for card in good_cases:
        report = vc.Report("demo")
        vc._check_importer_rules(card, card["type"], card["id"], report)
        assert report.errors == [], (card, report.errors)

    # multi_select with a single correct index warns instead of erroring
    ms_one = _card("25", "multi_select", options="a|b|c", correct_index="0")
    r_ms = vc.Report("demo")
    vc._check_importer_rules(ms_one, ms_one["type"], ms_one["id"], r_ms)
    assert r_ms.errors == []
    assert any("only 1 correct option" in w for w in r_ms.warnings)


def test_option_tells_warn_with_high_precision():
    # Prompt hint warns; code span `Semaphore(___)` is ignored
    hint_bad = _card("1", prompt="Which module creates threads? (one word)", options="threading|asyncio", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(hint_bad, hint_bad["type"], hint_bad["id"], r, "demo")
    assert any("leftover format hint" in w for w in r.warnings)

    hint_fifo = _card("2", prompt="What is FIFO? (First-___-First-Out)", options="In|Out", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(hint_fifo, hint_fifo["type"], hint_fifo["id"], r, "demo")
    assert any("leftover format hint" in w for w in r.warnings)

    hint_code = _card("3", "select_blank", prompt="pool=`Semaphore(___)` allows 5.", options="5|1|0", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(hint_code, hint_code["type"], hint_code["id"], r, "demo")
    assert r.warnings == []

    hint_sb_blank = _card("3b", "select_blank", prompt="A blocking call starves coroutines (___ parallelism).", options="no|unlimited", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(hint_sb_blank, hint_sb_blank["type"], hint_sb_blank["id"], r, "demo")
    assert r.warnings == []

    # select_blank a/an elimination warns; ambiguous u/h/acronyms are skipped
    art_bad = _card("4", "select_blank", prompt="An ___ setting lets you refuse.", options="opt-out|log-in", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(art_bad, art_bad["type"], art_bad["id"], r, "demo")
    assert any("grammatically eliminates" in w for w in r.warnings)

    for opts in ("user|dog", "hour|day", "API|SDK"):
        ok = _card("5", "select_blank", prompt="Pick a ___.", options=opts, correct_index="0")
        r = vc.Report("demo")
        vc._check_option_tells(ok, ok["type"], ok["id"], r, "demo")
        assert r.warnings == [], (opts, r.warnings)

    # Backtick formatting tell
    bt_corr = _card("6", options="`git add`|save changes|check status", correct_index="0")
    bt_wrong = _card("7", options="git restore|`git diff`|`git log`", correct_index="0")
    bt_all = _card("8", options="`git add`|`git diff`|`git log`", correct_index="0")
    for c, should_warn in ((bt_corr, True), (bt_wrong, True), (bt_all, False)):
        r = vc.Report("demo")
        vc._check_option_tells(c, c["type"], c["id"], r, "demo")
        assert bool(any("backticks" in w for w in r.warnings)) is should_warn

    # Absurd distractors: wrong-only, never correct, weather context exempt
    abs_bad = _card("9", prompt="How is drift detected?", options="Distance score|Random guess|Manual check", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(abs_bad, abs_bad["type"], abs_bad["id"], r, "demo")
    assert any("absurd throwaway" in w for w in r.warnings)

    abs_weather = _card("10", prompt="A webhook reacts to:", options="Git event|Weather|Timer", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(abs_weather, abs_weather["type"], abs_weather["id"], r, "demo")
    assert any("absurd throwaway" in w for w in r.warnings)

    abs_correct = _card("11", prompt="In fantasy, wizards cast:", options="Magic|Emails|Taxes", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(abs_correct, abs_correct["type"], abs_correct["id"], r, "demo")
    assert r.warnings == []

    abs_weather_ctx = _card("12", prompt="What drives the forecast?", options="Humidity|Weather|Pressure", correct_index="0")
    r = vc.Report("demo")
    vc._check_option_tells(abs_weather_ctx, abs_weather_ctx["type"], abs_weather_ctx["id"], r, "demo")
    assert r.warnings == []
