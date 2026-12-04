"""Second review of the 2026-12-02 tool fixes."""
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import check_english_grammar as grammar  # noqa: E402
import llm_common  # noqa: E402
import llm_fix_exercise_only_terms as exercise_terms  # noqa: E402


def two_courses(tmp_path):
    """"a" has a row with an unescaped comma, "b" is fine."""
    for name, row in (("a", "1,multiple_choice,Pick one, please,x,y\n"), ("b", "1,multiple_choice,I want a water,x,y\n")):
        (tmp_path / name / "source").mkdir(parents=True)
        (tmp_path / name / "source" / "cards.csv").write_text("id,type,prompt,options,explanation\n" + row, encoding="utf-8")
        (tmp_path / name / "source" / "units.csv").write_text("id\n", encoding="utf-8")
        (tmp_path / name / "source" / "glossary.csv").write_text("term,introduced_by_card_id\nx,\n", encoding="utf-8")
    return [str(tmp_path / "a"), str(tmp_path / "b")]


def test_a_malformed_course_does_not_stop_the_grammar_run(tmp_path, monkeypatch, capsys):
    dirs = two_courses(tmp_path)
    monkeypatch.setattr(llm_common, "find_all_course_dirs", lambda root=None: dirs)
    monkeypatch.setattr(sys, "argv", ["x", "--all", "--no-llm", "--report", str(tmp_path / "r.txt")])
    with pytest.raises(SystemExit) as exit_:
        grammar.main()
    out = capsys.readouterr().out
    assert exit_.value.code == 1 and "malformed row" in out and "b/cards.csv" in out


def test_a_malformed_course_does_not_stop_the_exercise_term_pass(tmp_path, monkeypatch, capsys):
    dirs = two_courses(tmp_path)
    seen = []

    def fix(course_dir, *args):
        seen.append(course_dir)
        exercise_terms.read_csv(str(Path(course_dir) / "source" / "cards.csv"))

    monkeypatch.setattr(exercise_terms, "find_all_course_dirs", lambda: dirs)
    monkeypatch.setattr(exercise_terms, "fix_course", fix)
    monkeypatch.setattr(sys, "argv", ["x", "--all"])
    with pytest.raises(SystemExit) as exit_:
        exercise_terms.main()
    assert exit_.value.code == 1 and seen == dirs and "malformed row" in capsys.readouterr().out
