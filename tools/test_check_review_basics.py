import io
import sys

import check_review_basics as crb


def card(id, type="multiple_choice", role="exercise", prompt="", options="", correct="0", why=""):
    return {"id": id, "type": type, "role": role, "prompt": prompt, "options": options,
            "correct_index": correct, "explanation": why}


def test_previews_must_be_true_and_stay_out_of_the_balance():
    cards = [card("1", "true_false", "preview", correct="true"),
             card("2", "true_false", "preview", correct="false"),
             card("3", "true_false", correct="false")]
    assert crb.false_previews(cards) == ["2"]
    assert crb.true_false_balance(cards) == (0, 1)


def test_absolute_words_are_counted_per_answer_outside_previews():
    cards = [card("1", "true_false", prompt="AI is always right.", correct="false"),
             card("2", "true_false", prompt="AI can be wrong.", correct="true"),
             card("3", "true_false", "preview", prompt="Check every claim.", correct="true")]
    assert crb.absolute_words(cards) == {"false": (["1"], 1), "true": ([], 1)}


def test_answer_in_question_needs_only_the_right_option_to_repeat_it():
    cards = [card("1", prompt="Where should you check a law?", options="The law|A blog"),
             card("2", prompt="Is a token text or code?", options="Text|Code"),
             card("3", role="preview", prompt="Check a law?", options="The law|A blog")]
    assert crb.answer_in_question(cards) == ["1"]


def test_longest_answer_is_compared_with_chance():
    cards = [card("1", options="A much longer answer|No|Yes", correct="0"),
             card("2", options="A much longer answer|No|Yes", correct="1"),
             card("3", options="Same|Size|Here"),
             card("4", role="preview", options="A much longer answer|No")]
    found, expected, total = crb.longest_answer(cards)
    assert (found, round(expected, 2), total) == (["1"], 0.67, 3)


def test_near_duplicates_ignore_previews():
    same = dict(prompt="A token is a chunk of", options="Text|Code")
    cards = [card("1", **same), card("2", role="exam", **same), card("3", role="preview", **same)]
    assert crb.near_duplicates(cards) == [("1", "2")]


def test_explanation_that_repeats_the_prompt():
    cards = [card("1", prompt="Water boils.", why="Water boils"),
             card("2", prompt="Water boils.", why="At 100 degrees.")]
    assert crb.echo_explanations(cards) == ["1"]


def test_popup_clue_only_for_lesson_cards():
    glossary = [{"term": "token", "definition": "A small chunk of text."}]
    args = dict(prompt="What is a token?", options="Text chunk|Login code")
    cards = [card("1", role="main", **args), card("2", role="exam", **args)]
    assert crb.popup_clues(cards, glossary) == [("1", "token", "Text chunk")]


def test_farsi_output_survives_a_windows_console(tmp_path, monkeypatch):
    (tmp_path / "source").mkdir()
    (tmp_path / "source" / "cards.csv").write_text(
        "id,type,role,prompt,options,correct_index\n1,multiple_choice,main,توکن چیست,متنی|کد,0\n",
        encoding="utf-8")
    (tmp_path / "source" / "glossary.csv").write_text("term,definition\nتوکن,تکه متنی\n",
                                                      encoding="utf-8")
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    assert crb.main([str(tmp_path)]) == 0


def test_run_on_a_course_folder(tmp_path, capsys):
    (tmp_path / "source" / "images").mkdir(parents=True)
    (tmp_path / "source" / "cards.csv").write_text(
        "id,type,role,prompt,options,correct_index,explanation\n1,true_false,preview,Hi,,true,x\n",
        encoding="utf-8")
    assert crb.main([str(tmp_path)]) == 0
    assert "preview cards that are not true: 0" in capsys.readouterr().out
