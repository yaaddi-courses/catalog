"""Regression tests for the 2026-12-02 review of the catalog tooling. Each test fails on the code
as it was before the fix. No network, no LLM (call_llm is always replaced)."""
import csv
import http.client
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import add_article_support  # noqa: E402
import apply_clean_ledger  # noqa: E402
import build_catalog  # noqa: E402
import build_site  # noqa: E402
import bump_course_version  # noqa: E402
import check_code_markup_coverage as markup  # noqa: E402
import check_cross_course_consistency as cross  # noqa: E402
import check_english_grammar as grammar  # noqa: E402
import check_self_standing as selfstanding  # noqa: E402
import filter_self_standing_report as ssfilter  # noqa: E402
import format_code_blocks  # noqa: E402
import generate_language_course as generate  # noqa: E402
import llm_common  # noqa: E402
import llm_fix_exercise_only_terms as exercise_terms  # noqa: E402
import llm_fix_forward_refs as forward_refs  # noqa: E402
import llm_fix_phrasing as phrasing  # noqa: E402
import llm_fix_repetitive_practice as repetitive  # noqa: E402
import llm_fix_self_standing_confirmed as confirmed  # noqa: E402
import llm_review_pass  # noqa: E402

CARD_FIELDS = ["id", "unit_id", "role", "type", "related_main_id", "prompt", "options", "correct_index", "explanation"]


def card(id, role="exercise", type="multiple_choice", main="", prompt="", options="", correct="", explanation=""):
    return {"id": id, "unit_id": "u1", "role": role, "type": type, "related_main_id": main,
            "prompt": prompt, "options": options, "correct_index": correct, "explanation": explanation}


def write_rows(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def course(root, cards, glossary=None, report=None):
    folder = root / "c"
    write_rows(folder / "source" / "cards.csv", CARD_FIELDS, cards)
    write_rows(folder / "source" / "units.csv", ["id", "title"], [{"id": "u1", "title": "One"}])
    if glossary is not None:
        write_rows(folder / "source" / "glossary.csv", ["term", "definition", "introduced_by_card_id"], glossary)
    if report is not None:
        (folder / ".internal").mkdir()
        (folder / ".internal" / "llm_review_report.json").write_text(json.dumps(report), encoding="utf-8")
    (folder / "meta.json").write_text("{}", encoding="utf-8")
    return folder


# ---------------------------------------------------------------- workflows

def test_pages_gate_compares_with_what_is_deployed_not_with_the_triggering_run():
    text = (TOOLS.parent / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    assert "workflow_run.head_sha" not in text  # a failed deploy was then never retried
    assert text.count("deployed-stamp.txt") >= 2  # written into the site and read by the gate


# ---------------------------------------------------------------- build_catalog

def run_catalog(monkeypatch, out, entries, *extra):
    monkeypatch.setattr(build_catalog, "build_catalog", lambda *a: entries)
    monkeypatch.setattr(sys, "argv", ["build_catalog.py", "--out", str(out), *extra])
    build_catalog.main()


@pytest.mark.parametrize("new_count", [0, 1])
def test_a_catalog_that_lost_most_courses_is_not_written(tmp_path, monkeypatch, new_count):
    out = tmp_path / "catalog.json"
    old = json.dumps([{"repo": f"o/{i}"} for i in range(4)])
    out.write_text(old, encoding="utf-8")
    with pytest.raises(SystemExit, match="allow-shrink"):
        run_catalog(monkeypatch, out, [{"repo": "o/0"}][:new_count])
    assert out.read_text(encoding="utf-8") == old
    run_catalog(monkeypatch, out, [{"repo": "o/0"}][:new_count], "--allow-shrink")
    assert len(json.loads(out.read_text(encoding="utf-8"))) == new_count


@pytest.mark.parametrize("error", [ConnectionResetError("reset"), http.client.IncompleteRead(b"x")])
def test_fetch_meta_retries_a_connection_dropped_mid_body(monkeypatch, error):
    calls = []

    def urlopen(url, timeout):
        calls.append(url)
        if len(calls) == 1:
            raise error
        return io.BytesIO(b'{"title": "T"}')

    monkeypatch.setattr(build_catalog.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(build_catalog.time, "sleep", lambda s: None)
    assert build_catalog.fetch_meta("o/r", "main") == {"title": "T"}


# ---------------------------------------------------------------- check_code_markup_coverage

@pytest.mark.parametrize("text", [
    "Select the correct option(s).", "Pick the answer(s)", "Add -s for plural", "What does the suffix -d mean?",
])
def test_plural_and_suffix_spellings_are_not_code(text):
    assert markup.fix_text(text) == (text, [])


@pytest.mark.parametrize("text, expected", [
    ("Call len(s) first", "Call `len(s)` first"),
    ("Use docker run -d here", "Use `docker run` `-d` here"),
])
def test_real_code_is_still_marked(text, expected):
    assert markup.fix_text(text)[0] == expected


def test_one_broken_cards_csv_does_not_stop_the_other_courses(tmp_path, monkeypatch, capsys):
    for name, text in (("a", ""), ("b", "id,prompt\n1,x\n"), ("c", "id,type,prompt\n1,true_false,Call len(s)\n")):
        (tmp_path / name / "source").mkdir(parents=True)
        (tmp_path / name / "source" / "cards.csv").write_text(text, encoding="utf-8")
    monkeypatch.setattr(markup, "REPO_ROOT", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["x", "--all"])
    with pytest.raises(SystemExit) as exit_:
        markup.main()
    out = capsys.readouterr().out
    assert exit_.value.code == 1 and "len(s)" in out and "cannot be checked" in out


# ---------------------------------------------------------------- apply_clean_ledger

def ledger_course(tmp_path):
    cards = [card("1", role="main", prompt="A Pod runs containers")]
    glossary = [{"term": "Pod", "definition": "mapped", "introduced_by_card_id": "1"},
                {"term": "Ghost", "definition": "dead", "introduced_by_card_id": ""}]
    return course(tmp_path, cards, glossary), glossary


def test_a_dead_row_does_not_take_a_mapped_row_of_the_same_term_with_it(tmp_path):
    folder = course(tmp_path, [card("1", role="main", prompt="Nothing here")], [
        {"term": "Pod", "definition": "mapped", "introduced_by_card_id": "1"},
        {"term": "Pod", "definition": "unmapped", "introduced_by_card_id": ""},
    ])
    apply_clean_ledger.apply_course(str(folder))
    assert [g["definition"] for g in read_rows(folder / "source" / "glossary.csv")] == ["mapped"]


def test_ledger_dry_run_writes_nothing(tmp_path):
    folder, _ = ledger_course(tmp_path)
    before = (folder / "source" / "glossary.csv").read_bytes()
    apply_clean_ledger.apply_course(str(folder), dry_run=True)
    assert (folder / "source" / "glossary.csv").read_bytes() == before


def test_ledger_names_the_card_with_a_non_numeric_id(tmp_path):
    folder = course(tmp_path, [card("x1", role="main", prompt="Pod")],
                    [{"term": "Pod", "definition": "d", "introduced_by_card_id": ""}])
    with pytest.raises(SystemExit, match="x1"):
        apply_clean_ledger.apply_course(str(folder))


def test_ledger_all_uses_the_repo_root_not_the_current_directory():
    assert apply_clean_ledger.find_all_course_dirs is llm_common.find_all_course_dirs


# ---------------------------------------------------------------- build_site

@pytest.mark.parametrize("image", ["cover.svg", "missing.png", "../x.png"])
def test_a_cover_that_is_not_published_is_not_linked(tmp_path, image):
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "cover.svg").write_text("<svg/>", encoding="utf-8")
    data = {"slug": "c", "image": image}
    build_site.copy_images(tmp_path / "c", data, tmp_path / "out")
    assert data["image"] == ""


@pytest.mark.parametrize("out", [".", "..", "tools", "tools/site_assets", "course"])
def test_out_dir_that_would_delete_sources_is_refused(tmp_path, monkeypatch, out):
    repo = tmp_path / "repo"
    (repo / "tools" / "site_assets").mkdir(parents=True)
    (repo / "course").mkdir()
    (repo / "course" / "meta.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(build_site, "REPO_ROOT", repo)
    monkeypatch.setattr(build_site.shutil, "rmtree", lambda p: pytest.fail(f"would delete {p}"))
    with pytest.raises(SystemExit, match="--out"):
        build_site.check_out_dir(repo / out, repo)


def test_a_normal_out_dir_is_allowed(tmp_path):
    build_site.check_out_dir(build_site.REPO_ROOT / "_site", build_site.REPO_ROOT)
    build_site.check_out_dir(tmp_path / "out", TOOLS / "testdata" / "site_courses")


def test_whats_new_is_linked_from_the_navigation():
    assert "whats-new/index.html" in build_site.NAV


# ---------------------------------------------------------------- bump_course_version

def test_only_files_that_reach_learners_count_as_content(monkeypatch):
    listed = "README.md\nLICENSE\n.github/workflows/v.yml\nvalidate_course.py\ntools/x.py\nsource/build/a.py\n" \
             "source/cards.csv\nsource/articles/a.md\ncover.png\n"
    monkeypatch.setattr(bump_course_version, "git", lambda c, *a: listed if a[0] == "diff" else "")
    assert bump_course_version.changed_paths(Path("."), "x") == ["cover.png", "source/articles/a.md", "source/cards.csv"]


@pytest.mark.parametrize("version", ["2.0", "1.2.0-beta"])
def test_an_unusual_version_gives_a_message_not_a_traceback(version):
    with pytest.raises(SystemExit, match="x.y.z"):
        bump_course_version.bump(version, "patch")


def test_article_patch_keeps_crlf(tmp_path):
    path = tmp_path / "f.py"
    path.write_bytes(b"a\r\nb\r\n")
    add_article_support.write_text(str(path), add_article_support.read_text(str(path)) + "c\n")
    assert path.read_bytes() == b"a\r\nb\r\nc\r\n"


def test_cross_course_tags_survive_bad_meta(tmp_path):
    (tmp_path / "meta.json").write_bytes(b"\xff\xfe\x00")
    assert cross.load_tags(tmp_path) == set()
    (tmp_path / "meta.json").write_text('{"tags": ["A", 3, null]}', encoding="utf-8")
    assert cross.load_tags(tmp_path) == {"a"}


# ---------------------------------------------------------------- guide

APP_LOCALES = TOOLS.parents[1] / "app" / "src" / "i18n" / "locales" / "en"


@pytest.mark.skipif(not APP_LOCALES.is_dir(), reason="the app repo is not checked out next to this one")
def test_every_expected_guide_text_exists_in_the_app():
    strings = "\n".join(p.read_text(encoding="utf-8") for p in APP_LOCALES.glob("*.json"))
    manifest = json.loads((TOOLS / "guide" / "guide_shots.json").read_text(encoding="utf-8"))
    assert [s["expect_text"] for s in manifest["shots"] if s["expect_text"] not in strings] == []


def test_guide_does_not_describe_the_removed_session_limit():
    for name in ("guide_pages.py", "guide/guide_shots.json"):
        text = (TOOLS / name).read_text(encoding="utf-8").lower()
        assert "new topics per session" not in text and "every level" not in text, name


# ---------------------------------------------------------------- check_english_grammar

def grammar_run(folder, report, use_llm=True, fix=False, state=None):
    state = {} if state is None else state
    grammar.check_source(str(folder), "cards.csv", grammar.CARD_FIELDS, "card", "m", 8, use_llm, fix, str(report), state)
    return state


def test_cards_the_llm_never_saw_are_not_marked_llm_checked(tmp_path, monkeypatch):
    folder = course(tmp_path, [card("1", prompt="The cat sleeps well")])
    monkeypatch.setattr(grammar, "call_llm", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    state = grammar_run(folder, tmp_path / "r.txt")
    assert not any(v.endswith(":llm") for v in state.values())
    monkeypatch.setattr(grammar, "call_llm", lambda *a: "no json at all")
    state = grammar_run(folder, tmp_path / "r.txt", state=state)
    assert not any(v.endswith(":llm") for v in state.values())
    monkeypatch.setattr(grammar, "call_llm", lambda *a: "[]")
    state = grammar_run(folder, tmp_path / "r.txt", state=state)
    assert state["cards.csv:1"].endswith(":llm")


@pytest.mark.parametrize("errors", [["x"], "none", [{"original": ["a"], "fixed": 3}], 5])
def test_a_malformed_model_answer_does_not_crash_the_grammar_run(tmp_path, monkeypatch, errors):
    folder = course(tmp_path, [card("1", prompt="The cat sleeps well")])
    monkeypatch.setattr(grammar, "call_llm", lambda *a: json.dumps([{"id": "1", "errors": errors}]))
    grammar_run(folder, tmp_path / "r.txt")


def test_grammar_run_stops_asking_a_dead_server(tmp_path, monkeypatch):
    folder = course(tmp_path, [card(str(i), prompt=f"The cat {'very ' * i}sleeps") for i in range(1, 9)])
    calls = []

    def down(*a):
        calls.append(1)
        raise RuntimeError("down")

    monkeypatch.setattr(grammar, "call_llm", down)
    grammar.check_source(str(folder), "cards.csv", grammar.CARD_FIELDS, "card", "m", 1, True, False,
                         str(tmp_path / "r.txt"), {}, llm_common.LlmFailures())
    assert len(calls) == llm_common.MAX_CONSECUTIVE_FAILURES


@pytest.mark.parametrize("ctype", ["true_false", "spot_error", "categorize", "cloze_passage"])
def test_deliberately_wrong_english_is_not_auto_fixed(ctype):
    c = {"type": ctype, "prompt": "She have a pen", "options": "", "correct_index": "false"}
    safe, review = grammar.plan_card_fixes(c, [("rule", "She have", "She has", "x")])
    assert (safe, len(review)) == ([], 1)


@pytest.mark.parametrize("write", ["grammar", "format"])
def test_cards_are_rewritten_atomically_keeping_the_header_line_ending(tmp_path, monkeypatch, write):
    (tmp_path / "source").mkdir()
    path = tmp_path / "source" / "cards.csv"
    path.write_bytes(b'id,type,prompt,options,explanation\n1,multiple_choice,"`a = 1`\r\n`b = 2`",x,I want a water\n')
    replaced = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (replaced.append(b), real(a, b)))
    if write == "grammar":
        grammar.check_source(str(tmp_path), "cards.csv", grammar.CARD_FIELDS, "card", "m", 8, False, True,
                             str(tmp_path / "r.txt"), {})
    else:
        format_code_blocks.process_course(tmp_path, "python", True)
    assert replaced and path.read_bytes().startswith(b"id,type,prompt,options,explanation\n1,")


# ---------------------------------------------------------------- check_self_standing

def standing(folder, report):
    return selfstanding.check_course(str(folder), "m", 6, str(report))


def test_a_fixed_card_is_judged_again_and_the_old_flag_does_not_stick(tmp_path, monkeypatch):
    folder = course(tmp_path, [card("1", prompt="Why is it?"), card("2", prompt="Another?")])
    monkeypatch.setattr(selfstanding, "call_llm",
                        lambda m, block: json.dumps([{"id": "1", "self_standing": "why is it" not in block.lower()},
                                                     {"id": "2", "self_standing": False}]))
    assert standing(folder, tmp_path / "r.txt") == 2
    write_rows(folder / "source" / "cards.csv", CARD_FIELDS, [card("1", prompt="Why is the sky blue?")])  # 2 deleted
    assert standing(folder, tmp_path / "r.txt") == 0


@pytest.mark.parametrize("prompt", ["What does the method return when x is empty?", "Which text matches the pattern ^a+$?"])
def test_a_clear_question_is_not_auto_flagged(prompt):
    assert not selfstanding.BLATANT_SELF_REFERENCE.search(prompt)


def test_a_bare_this_idea_is_still_auto_flagged():
    assert selfstanding.BLATANT_SELF_REFERENCE.search("What is the term for this idea?")


def test_self_standing_stops_after_consecutive_failures(tmp_path, monkeypatch):
    folder = course(tmp_path, [card(str(i), prompt=f"Question {i}?") for i in range(1, 9)])
    calls = []

    def down(*a):
        calls.append(1)
        raise RuntimeError("down")

    monkeypatch.setattr(selfstanding, "call_llm", down)
    selfstanding.check_course(str(folder), "m", 1, str(tmp_path / "r.txt"), llm_common.LlmFailures())
    assert len(calls) == llm_common.MAX_CONSECUTIVE_FAILURES


# ---------------------------------------------------------------- filter_self_standing_report

def test_filter_never_overwrites_the_report_and_reads_courses_from_the_repo_root(tmp_path, monkeypatch):
    write_rows(tmp_path / "c" / "source" / "cards.csv", ["id", "image"], [{"id": "1", "image": "a.png"}])
    report = tmp_path / "report.log"
    report.write_text('c | card 1 | "What does this photo show?"\n', encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(ssfilter, "REPO_ROOT", str(tmp_path), raising=False)
    monkeypatch.setattr(sys, "argv", ["x", str(report)])
    ssfilter.main()
    assert "card 1" in report.read_text(encoding="utf-8")
    assert (tmp_path / "report_cleaned.log").read_text(encoding="utf-8") == ""


# ---------------------------------------------------------------- generate_language_course

def test_a_second_forced_run_keeps_the_first_backup(tmp_path):
    vocab = TOOLS / "testdata" / "no-such.csv"
    vocab = tmp_path / "vocab.csv"
    write_rows(vocab, ["deck", "target_word", "base_gloss"],
               [{"deck": "D", "target_word": "Cat", "base_gloss": "گربه"},
                {"deck": "D", "target_word": "Dog", "base_gloss": "سگ"}])
    folder = tmp_path / "course"
    generate.generate(vocab, folder)
    cards = folder / "source" / "cards.csv"
    cards.write_text("hand edited", encoding="utf-8")
    generate.generate(vocab, folder, force=True)
    generate.generate(vocab, folder, force=True)
    assert (folder / "source" / "cards.csv.bak").read_text(encoding="utf-8") == "hand edited"
    assert (folder / "source" / "cards.csv.bak2").is_file()


# ---------------------------------------------------------------- llm tools

def test_exercise_term_pass_keeps_finished_batches_and_rejects_a_bad_sentence(tmp_path, monkeypatch):
    cards = [card("1", role="main", prompt="Locks"), card("2", main="1", prompt="A mutex and a semaphore")]
    glossary = [{"term": "semaphore", "definition": "d", "introduced_by_card_id": ""},
                {"term": "mutex", "definition": "d", "introduced_by_card_id": ""}]
    folder = course(tmp_path, cards, glossary)
    answers = [json.dumps([{"term": "semaphore", "decision": "NEEDS_EXPLANATION",
                            "add_sentence": "Something unrelated."}]), KeyboardInterrupt()]

    def llm(*a):
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(exercise_terms, "call_llm", llm)
    with pytest.raises(KeyboardInterrupt):
        exercise_terms.fix_course(str(folder), "m", 1)
    assert read_rows(folder / "source" / "cards.csv")[0]["explanation"] == ""  # sentence does not name the term
    assert read_rows(folder / "source" / "glossary.csv")[0]["introduced_by_card_id"] == ""
    answers[:] = [json.dumps([{"term": "semaphore", "decision": "MAPPED"}]), KeyboardInterrupt()]
    with pytest.raises(KeyboardInterrupt):
        exercise_terms.fix_course(str(folder), "m", 1)
    assert read_rows(folder / "source" / "glossary.csv")[0]["introduced_by_card_id"] == "1"


def test_an_interrupted_forward_ref_pass_still_validates_what_it_wrote(tmp_path, monkeypatch):
    cards = [card("1", prompt="Use a mutex", options="Yes|No", correct="0"),
             card("2", prompt="Hold a mutex", options="Yes|No", correct="0"),
             {**card("3", role="main", prompt="A mutex locks"), "unit_id": "u2"}]
    folder = course(tmp_path, cards, [{"term": "mutex", "definition": "d", "introduced_by_card_id": "3"}])
    write_rows(folder / "source" / "units.csv", ["id", "title"], [{"id": "u1", "title": "a"}, {"id": "u2", "title": "b"}])
    answers = [json.dumps([{"card_id": "1", "decision": "REWORD", "prompt": "Use a lock"}])]

    def llm(*a):
        if answers:
            return answers.pop()
        raise KeyboardInterrupt

    monkeypatch.setattr(forward_refs, "call_llm", llm)
    monkeypatch.setattr(forward_refs, "run_validate", lambda d: None)  # cannot validate: keep nothing
    with pytest.raises(KeyboardInterrupt):
        forward_refs.fix_course(str(folder), "m", 1)
    assert read_rows(folder / "source" / "cards.csv")[0]["prompt"] == "Use a mutex"


@pytest.mark.parametrize("prompt, options, ok", [
    ("one two three four five six seven eight nine ten", None, False),  # 10 words + options
    (None, "Paris|one two three", False),
    ("Which one is the capital of France?", "Paris|big old town", False),
    (None, "Paris|new town", True),
])
def test_rewrite_limits_match_the_validator(prompt, options, ok):
    c = card("1", prompt="What is the capital city of France?", options="Paris|Rome", correct="0")
    assert (llm_common.rewrite_problem(c, prompt, options) is None) is ok


def repetitive_course(tmp_path):
    cards = [card("1", role="main", prompt="Rule"), card("2", main="1", prompt="Restates rule", options="a|b", correct="0")]
    return course(tmp_path, cards, report={"2": {"prompt": "Restates rule", "repetitive_practice": True}})


def test_a_reverted_card_is_not_remembered_as_done(tmp_path, monkeypatch):
    folder = repetitive_course(tmp_path)
    monkeypatch.setattr(repetitive, "call_llm",
                        lambda *a: json.dumps([{"card_id": "2", "action": "REWRITE", "prompt": "Fresh"}]))
    monkeypatch.setattr(repetitive, "run_validate", lambda d: None)
    monkeypatch.setattr(repetitive, "run_forward_ref_check", lambda d: set())
    repetitive.fix_course(str(folder), "m", 3)
    assert json.loads((folder / ".internal" / "llm_fix_repetitive_state.json").read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("returncode", [1, 2])
def test_a_crashed_forward_ref_check_is_not_a_clean_result(tmp_path, monkeypatch, returncode):
    class Result:
        stdout, stderr = "", "Traceback"

    Result.returncode = returncode
    monkeypatch.setattr(repetitive.subprocess, "run", lambda *a, **k: Result)
    assert repetitive.run_forward_ref_check(str(tmp_path)) is None


def test_unchecked_forward_refs_revert_every_rewrite(tmp_path, monkeypatch):
    folder = repetitive_course(tmp_path)
    monkeypatch.setattr(repetitive, "call_llm",
                        lambda *a: json.dumps([{"card_id": "2", "action": "REWRITE", "prompt": "Fresh"}]))
    monkeypatch.setattr(repetitive, "run_validate", lambda d: set())
    monkeypatch.setattr(repetitive, "run_forward_ref_check", lambda d: None)
    repetitive.fix_course(str(folder), "m", 3)
    assert read_rows(folder / "source" / "cards.csv")[1]["prompt"] == "Restates rule"


def test_respaced_options_do_not_reject_a_prompt_rewrite(tmp_path, monkeypatch):
    cards = [card("1", type="true_false", prompt="Is the sky blue then?", options="True|False", correct="true")]
    folder = course(tmp_path, cards, report={"1": {"prompt": "Is the sky blue then?", "robotic_phrasing": True}})
    monkeypatch.setattr(phrasing, "call_llm", lambda *a: json.dumps(
        [{"card_id": "1", "prompt": "The sky is blue.", "options": "True | False"}]))
    phrasing.fix_course(str(folder), "m", 4)
    after = read_rows(folder / "source" / "cards.csv")[0]
    assert (after["prompt"], after["options"]) == ("The sky is blue.", "True|False")


def test_confirmed_list_is_deduplicated_and_unparsed_batches_count_as_skipped(tmp_path, monkeypatch, capsys):
    listing = tmp_path / "l.txt"
    listing.write_text("c|1\nc|1\n", encoding="utf-8")
    assert confirmed.read_card_list(str(listing)) == {"c": ["1"]}
    folder = course(tmp_path, [card("1", prompt="This one?")])
    monkeypatch.setattr(confirmed, "call_llm", lambda *a: "not json")
    confirmed.fix_course(str(folder), ["1"], "m", 3)
    assert "1 skipped" in capsys.readouterr().out


def test_no_resume_keeps_a_copy_of_the_old_report(tmp_path, monkeypatch):
    folder = course(tmp_path, [card("1", prompt="Q")], report={"1": {"prompt": "Q", "robotic_phrasing": True}})
    monkeypatch.setattr(llm_review_pass, "call_llm", lambda *a: json.dumps([{"card_id": "1", "robotic_phrasing": False}]))
    llm_review_pass.review_course(str(folder), "m", 6, False)
    old = json.loads((folder / ".internal" / "llm_review_report.json.bak").read_text(encoding="utf-8"))
    assert old["1"]["robotic_phrasing"] is True


# ---------------------------------------------------------------- dead code and shared helpers

def test_no_copy_of_the_shared_helpers_and_no_dead_names():
    sources = {p.name: p.read_text(encoding="utf-8") for p in TOOLS.glob("*.py") if not p.name.startswith("test_")}
    assert [n for n, s in sources.items() if "def build_taught_list" in s] == ["llm_common.py"]
    for name in ("check_english_grammar.py", "check_text_direction.py", "apply_clean_ledger.py"):
        assert "def find_all_course_dirs" not in sources[name], name
    assert "TRY_SLASH_RE" not in sources["mark_code_terms.py"]
    assert "find_undefined_references" not in sources["check_word_coverage.py"]
    assert "missing_sorted" not in sources["propose_term_ledger.py"] + sources["apply_clean_ledger.py"]
    js = (TOOLS / "site_assets" / "site.js").read_text(encoding="utf-8")
    assert not re.search(r"\bfiltering\s*=", js)


# ---------------------------------------------------------------- changes since 2026-11-11

def test_every_button_class_on_a_course_page_is_styled():
    source = (TOOLS / "build_site.py").read_text(encoding="utf-8")
    css = (TOOLS / "site_assets" / "style.css").read_text(encoding="utf-8")
    classes = set(re.findall(r'class="(play-[a-z-]+)"', source))
    assert "play-btn" in classes
    assert [c for c in classes if not re.search(rf"\.{c}\b", css)] == []


@pytest.mark.parametrize("script", ["check_key_term_usage", "check_cross_course_consistency",
                                    "check_text_direction", "propose_term_ledger"])
def test_printing_course_text_survives_a_cp1252_pipe(tmp_path, script):
    """Piped output on Windows is cp1252: a Farsi term or an arrow crashed the report half-way."""
    term = "سلام→"
    units = [{"id": "u1", "title": "a"}, {"id": "u2", "title": "b"}]
    for name in ("one", "two"):
        folder = course(tmp_path / name, [
            {**card("1", prompt=term), "unit_id": "u1"},
            {**card("2", role="main", prompt=term), "unit_id": "u2"},
        ], [{"term": term, "definition": term + name, "introduced_by_card_id": "" if script.startswith("propose") else "2"}])
        write_rows(folder / "source" / "units.csv", ["id", "title"], units)
        write_rows(folder / "source" / "meta.csv", ["language"], [{"language": term}])
        folder.rename(tmp_path / f"course-{name}")
    args = {"check_cross_course_consistency": ["--courses-dir", str(tmp_path)]}.get(script, [str(tmp_path / "course-one")])
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    run = subprocess.run([sys.executable, str(TOOLS / f"{script}.py"), *args], capture_output=True, env=env)
    assert b"UnicodeEncodeError" not in run.stderr, run.stderr[-400:]
    assert run.stdout
