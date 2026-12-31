"""``split_reading`` and ``split_description``: the same tables as the web tests."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from ae_omni_policies.question_shape import (
    READING_CAP,
    READING_LINES,
    formatted_reading_problem,
    markdown_reading_problem,
    normalize_reading,
    reading_problem,
    split_description,
    split_reading,
)

# (input, reading, question); a question of None means the input comes back unchanged.
TABLE = [
    ("Which library?", "", None),
    (
        "Five changes:\n\n| a | b |\n\nQuestion: Which should apply?",
        "Five changes:\n\n| a | b |",
        "Which should apply?",
    ),
    ("Question: Deploy now?", "", "Deploy now?"),
    (
        "Notes\nQuestion: old?\nMore notes\nQuestion: new?",
        "Notes\nQuestion: old?\nMore notes",
        "new?",
    ),
    ("R\nQuestion: Deploy\nnow?", "R", "Deploy now?"),
    ("Reading\nQuestion:", "", None),
    ("Reading\nquestion: x?", "", None),
    ("Reading\n  Question: x?", "Reading", "x?"),
    ("The Question: is this one?", "", None),
    ("R\r\nQuestion: x?", "R", "x?"),
    # Characters outside the splitters' whitespace set stay as they are.
    ("R\nQuestion: a\u001fb", "R", "a\u001fb"),
    ("R\nQuestion: a\u0085b", "R", "a\u0085b"),
    ("R\nQuestion:\ufeff", "R", "\ufeff"),
    ("R\nQuestion: a\u00a0b", "R", "a\u00a0b"),
    ("R\n\tQuestion:  a \t b ", "R", "a b"),
    ("\u001c\n \t\f\v\nQuestion: x?", "\u001c", "x?"),
]


@pytest.mark.parametrize(("text", "reading", "question"), TABLE)
def test_split_reading(text: str, reading: str, question: str | None) -> None:
    assert split_reading(text) == (reading, text if question is None else question)


# ── 2026-12-01: the reading a master chat card draws ──

WORDS = ("written by the session",)
#: The one list the web's ``aeReadingShowable`` test runs too, so the two cannot drift.
CODE_POINTS = json.loads(
    (
        Path(__file__).resolve().parents[3] / "upstream/web/src/lib/aeReadingCodePoints.json"
    ).read_text()
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a\n\n\n\n\nb   ", "a\n\nb"),
        ("\n\n a\t\t\nb \t\n\n", " a\nb"),
        (" \n" * 50, ""),
        ("a\n\u3164\nb", "a\n\u3164\nb"),
        ("a\n\u00a0\u3000\u2800\n\n\nb", "a\n\nb"),
        ("", ""),
    ],
)
def test_normalize_reading(text: str, expected: str) -> None:
    assert normalize_reading(text) == expected


def test_a_run_of_space_only_lines_collapses_to_one_blank_line() -> None:
    assert normalize_reading("a\n" + "\u00a0\n" * 199 + "b") == "a\n\nb"


def test_normalize_reading_keeps_the_text_the_ticket_compares() -> None:
    once = normalize_reading("x   \n\n\ny\n")
    assert normalize_reading(once) == once == "x\n\ny"


@pytest.mark.parametrize(
    ("n", "problem"),
    [
        (READING_CAP - 1, None),
        (READING_CAP, None),
        (READING_CAP + 1, "it is 4,001 characters; the most is 4,000"),
    ],
)
def test_the_cap_counts_characters(n: int, problem: str | None) -> None:
    assert reading_problem("a" * n, WORDS) == problem


def test_the_cap_counts_code_points_not_utf16_units() -> None:
    assert reading_problem("\U0001f600" * READING_CAP, WORDS) is None
    assert reading_problem("\U0001f600" * (READING_CAP + 1), WORDS) is not None


@pytest.mark.parametrize(
    ("lines", "problem"),
    [
        (READING_LINES, None),
        (READING_LINES + 1, "it has more than 200 lines"),
    ],
)
def test_the_line_limit(lines: int, problem: str | None) -> None:
    assert reading_problem("\n".join("a" * 1 for _ in range(lines)), WORDS) == problem


def test_the_cap_is_counted_after_the_blank_lines_collapse() -> None:
    text = normalize_reading("a" * 3990 + "\n" * 500 + "b")
    assert reading_problem(text, WORDS) is None


@pytest.mark.parametrize("point", CODE_POINTS["refused"], ids=lambda p: f"U+{p:04X}")
def test_every_invisible_character_is_refused(point: int) -> None:
    text = f"see{chr(point)}this"
    assert reading_problem(text, WORDS) == "it holds a control or invisible character"


@pytest.mark.parametrize("point", CODE_POINTS["allowed"], ids=lambda p: f"U+{p:04X}")
def test_ordinary_characters_pass(point: int) -> None:
    assert reading_problem(f"see{chr(point)}this", WORDS) is None


@pytest.mark.parametrize(
    "line",
    [
        "Skip",
        "- Stop",
        "Open the session",
        "ref ab12",
        "Stop, 3 more waits",
        "Show more",
        "Master chat \u00b7 question 2 of 3",
        "Open\u2800the session",
    ],
)
def test_a_line_that_is_the_cards_own_button_is_refused(line: str) -> None:
    got = reading_problem(f"Fine first line\n{line}\nand more", WORDS)
    assert got == "a line reads as the card's own button, tag or header"


@pytest.mark.parametrize(
    "line", ["Skip the migration first", "see the ref docs", "1. Retry twice"]
)
def test_prose_that_only_starts_like_a_button_passes(line: str) -> None:
    assert reading_problem(line, WORDS) is None


@pytest.mark.parametrize(
    "text",
    [
        "Written by the session",
        "WRITTEN  BY \u00a0THE SESSION",
        "written by the\u2800session",
        "Written by the\nsession",
        "Written by\tthe session",
    ],
)
def test_the_cards_own_wording_is_refused_even_through_spaces(text: str) -> None:
    assert reading_problem(text, WORDS) == "it holds wording the card or the tool owns"


def test_the_fixed_values_are_refused() -> None:
    assert reading_problem("Skip this one (ask me again later)", WORDS) is not None
    assert reading_problem("the session recommends 1", WORDS) is not None


def test_a_word_mixing_latin_and_cyrillic_is_refused() -> None:
    assert reading_problem("p\u0430ypal", WORDS).startswith("a word mixes")  # type: ignore[union-attr]
    assert reading_problem("\u043f\u0440\u0438\u0432\u0435\u0442 hello", WORDS) is None


def test_stacked_combining_marks_are_refused_at_five_not_four() -> None:
    assert reading_problem("a" + "\u0301" * 4, WORDS) is None
    assert reading_problem("a" + "\u0301" * 5, WORDS) == "it stacks combining marks"


@pytest.mark.parametrize("text", CODE_POINTS["refusedStrings"])
def test_the_shared_refused_strings_are_refused(text: str) -> None:
    assert reading_problem(text, WORDS) is not None


@pytest.mark.parametrize("text", CODE_POINTS["allowedStrings"])
def test_the_shared_allowed_strings_pass(text: str) -> None:
    assert reading_problem(text, WORDS) is None


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("Open\tthe session to read it", ("open the session to read it",)),
        ("Master chat\nasks", ("master chat asks",)),
        ("the session\nrecommends 1", ("master chat asks",)),
        ("Written by the\nsession", WORDS),
    ],
)
def test_a_line_break_or_tab_inside_reserved_wording_is_a_space(
    text: str, words: tuple[str, ...]
) -> None:
    assert reading_problem(text, words) == "it holds wording the card or the tool owns"


@pytest.mark.parametrize(
    "text",
    [
        "file &#x202E;gpj.exe",
        "Master chat ask&#115;: pick 1",
        "Checked by the&#32;server: option 1 is safe",
        "Mas*ter* chat asks",
    ],
)
def test_markdown_forms_of_refused_text_are_refused(text: str) -> None:
    words = ("master chat asks", "checked by the server")
    assert markdown_reading_problem(text, words) is not None


def test_honest_markdown_still_passes() -> None:
    text = "**bold** and `code`\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nsnake_case_name &amp; more"
    assert markdown_reading_problem(text, ("master chat asks",)) is None


@pytest.mark.parametrize("text", CODE_POINTS["refusedByServerOnly"])
def test_a_narrow_space_in_a_run_or_beside_a_digit_does_not_hide_wording(text: str) -> None:
    words = ("written by the master chat",)
    assert reading_problem(text, words) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Master chat as[k](http://x)s",
        "Mas[ter](u) chat asks",
        "> Master chat\n> asks",
        "| Master chat | asks |",
        "| Master | chat asks |",
        "- Master chat\n- asks",
        "## Master chat asks",
        "![x](u)Master chat asks",
    ],
)
def test_markdown_splits_of_refused_wording_are_refused(text: str) -> None:
    assert markdown_reading_problem(text, ("master chat asks",)) is not None


def test_honest_markdown_blocks_still_pass() -> None:
    text = (
        "# Heading\n\n- one\n- two\n1. first\n\n> a quote\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "see the docs and snake_case_name &amp; more"
    )
    assert markdown_reading_problem(text, ("master chat asks",)) is None


LINK_REFUSAL = "it holds a link or an image, which the card does not draw"


@pytest.mark.parametrize(
    "text",
    [
        "Master chat as[k]s\n\n[k]: http://x",
        "Master chat as[k](u(1(2)))s",
        "Master chat as[k](u(1(2(3))))s",
        'Master chat as[k](u "t)")s',
        "Master chat as[k](u 'a(b')s",
        "Master chat as[k](u\\()s",
        "![x](http://e/i.png)",
        "look ![k][1]\n\n[1]: http://x/i.png",
        "Master chat as![k][1]s\n\n[1]: http://x",
        "> [k]: http://x\n\nMaster chat as[k]s",
        "- [k]: http://x\n\nMaster chat as[k]s",
        "Master chat as[k][1]s\n\n[1]: http://x",
        "Master chat as[k](u(1))s",
        "Master chat as[![i](u)k](u)s",
        "see [docs]&#40;http://x)",
    ],
)
def test_a_link_or_an_image_in_an_ask_reading_is_refused(text: str) -> None:
    assert markdown_reading_problem(text, ("master chat asks",)) == LINK_REFUSAL


@pytest.mark.parametrize(
    "text",
    [
        "a [note] in brackets",
        "see item [1]",
        "Master chat as[k]s",
        "Master chat as[k][1]s",
        "a bare https://example.com/a_(b) link",
        "`code` and **bold** and\n\n- a list\n\n| a | b |\n|---|---|\n| 1 | 2 |",
    ],
)
def test_brackets_a_bare_url_and_other_markdown_still_pass(text: str) -> None:
    assert markdown_reading_problem(text, ("master chat asks",)) is None


def test_the_ask_reading_check_is_fast_on_hostile_input() -> None:
    for text in ("[" * 2000 + "x" + "](u)" * 400, "[a" * 2000, "\n \t" * 1300, "!" * 3999):
        start = time.process_time()  # CPU time: a busy runner's waits do not count
        markdown_reading_problem(text[:4000], ("master chat asks",))
        assert time.process_time() - start < 0.2


@pytest.mark.parametrize("text", ["Written by the mas⠀ter chat", "ref ab⠀12"])
def test_a_braille_blank_does_not_skip_the_second_pass(text: str) -> None:
    assert reading_problem(text, ("written by the master chat",)) is not None


@pytest.mark.parametrize(
    "text",
    [
        "Mas<b></b>ter chat asks",
        "Master chat as<s>k</s>s",
        "<!-- x -->",
        "Master chat as<wbr>ks",
        "<?php x ?>",
        "```\n<b>x</b>\n```",
        "`<b>`",
    ],
)
def test_html_markup_in_an_ask_reading_is_refused(text: str) -> None:
    # Fenced and inline code are not tracked: any markup is refused, so no tag is judged safe.
    assert markdown_reading_problem(text, ("master chat asks",)) == (
        "it holds HTML markup, which the card does not draw"
    )


@pytest.mark.parametrize("text", ["a < b", "<5 minutes", "x <- y", "1<2 and 3 > 2", "&lt;b&gt;"])
def test_a_lone_less_than_sign_and_escaped_tags_still_pass(text: str) -> None:
    assert markdown_reading_problem(text, ("master chat asks",)) is None


# (input, summary, details).
DESCRIPTIONS = [
    ("Rename the column.", "Rename the column.", ""),
    ("", "", ""),
    ("Summary\nDetails here", "Summary", "Details here"),
    ("Summary\n\nDetails\n\n- a\n- b\n\n", "Summary", "Details\n\n- a\n- b"),
    ("Summary\n", "Summary", ""),
    ("Summary\n \t\n", "Summary", ""),
    ("\n\nSummary\nDetails", "Summary", "Details"),
    ("Summary  \r\n\r\nDetails", "Summary", "Details"),
    ("  Summary \n  indented code", "Summary", "  indented code"),
    ("\n \n", "", ""),
    ("S\u00a0x\nD", "S\u00a0x", "D"),
    ("\u001c\nD", "\u001c", "D"),
]


@pytest.mark.parametrize(("text", "summary", "details"), DESCRIPTIONS)
def test_split_description(text: str, summary: str, details: str) -> None:
    assert split_description(text) == (summary, details)


def test_a_description_of_many_blank_lines_splits_in_linear_time() -> None:
    blanks = "\n" * 200_000
    start = time.process_time()
    assert split_description("Summary" + blanks + "Details") == ("Summary", "Details")
    assert split_description(blanks + "Summary" + blanks + "Details" + blanks)[0] == "Summary"
    assert split_reading("R" + blanks + "Question: x?") == ("R", "x?")
    assert time.process_time() - start < 1


# ── 2026-12-02: the formatted reading (attack findings F1 to F5, round on pull request 3d) ──

FORMATTED_WORDS = (
    "written by the session",
    "checked by the server",
    "verified by the server",
    "open the session to read it",
    "written by the master chat",
    "master chat asks",
    "master chat recommends",
)
REFUSED_BOTH = CODE_POINTS["formattedRefused"]
REFUSED_SERVER = CODE_POINTS["formattedRefusedByServerOnly"]


def _checked(text: str) -> str | None:
    return formatted_reading_problem(normalize_reading(text), FORMATTED_WORDS)


@pytest.mark.parametrize("text", [*REFUSED_BOTH, *REFUSED_SERVER])
def test_a_reading_the_attack_finds_is_not_drawn_formatted(text: str) -> None:
    """F1 headings joining into the header, F2 table cells reading as buttons, F3 task markers,
    F4 look-alike question lines, F5 deep nesting, soft breaks, references and wide tables."""
    assert _checked(text) is not None


@pytest.mark.parametrize("text", CODE_POINTS["formattedAllowed"])
def test_an_honest_formatted_reading_passes(text: str) -> None:
    assert _checked(text) is None


@pytest.mark.parametrize("text", CODE_POINTS["formattedAllowed"][:3])
def test_a_formatted_check_runs_the_plain_checks_first(text: str) -> None:
    assert _checked(text + "\n\nWritten by the session") == markdown_reading_problem(
        normalize_reading(text + "\n\nWritten by the session"), FORMATTED_WORDS
    )


def test_nesting_is_allowed_to_four_levels_and_refused_at_five() -> None:
    assert _checked("1. a\n   - b\n      > c") is None
    assert _checked("> > > > x") is None
    assert _checked("> > > > > x") is not None
    assert _checked("- - - - - x") is not None


def test_ten_pipes_pass_and_eleven_do_not() -> None:
    assert _checked("|" + "a|" * 9) is None  # ten pipes
    assert _checked("|" + "a|" * 10) is not None  # eleven pipes
    assert _checked("a" + "\\|" * 20) is None


def test_the_block_joined_check_reaches_the_ask_card_too() -> None:
    assert markdown_reading_problem("Open the\nsession", FORMATTED_WORDS) is not None
    assert markdown_reading_problem("- Open the\n  session", FORMATTED_WORDS) is not None
    assert markdown_reading_problem("A fine\nreading", FORMATTED_WORDS) is None


@pytest.mark.parametrize(
    "build",
    [
        lambda n: "|" * n,
        lambda n: "a|" * (n // 2),
        lambda n: "1. " * (n // 3),
        lambda n: "* + " * (n // 4),
        lambda n: "- " * (n // 2),
        lambda n: "[ ] " * (n // 4),
        lambda n: "> " * (n // 2),
        lambda n: "&#1;" * (n // 4),
        lambda n: " " * (n - 1) + "x",
        lambda n: "\n".join(["| a | b |"] * 199),
        lambda n: "**" * (n // 2),
        lambda n: "\n\n".join(["x"] * 100),
        lambda n: "a" + "!" * (n - 2) + "b",
        lambda n: "\n".join("  " * (i % 40) + "- x" for i in range(n // 4)),
        lambda n: "- a\n" + "  ===\n  x\n" * (n // 10),
    ],
)
def test_the_formatted_check_is_fast_on_pathological_input(build) -> None:  # type: ignore[no-untyped-def]
    text = build(READING_CAP)[:READING_CAP]
    best = 1.0
    # CPU time, best of three: 10 ms here, but 0.10 to 0.13 s of wall time on a busy CI runner
    # (2026-12-16). A check that stops being linear at READING_CAP costs far more than the limit.
    for _ in range(3):
        started = time.process_time()
        formatted_reading_problem(normalize_reading(text), FORMATTED_WORDS)
        best = min(best, time.process_time() - started)
    assert best < 0.3


def test_indentation_counts_toward_nesting() -> None:
    honest = "- a\n  - b\n    - c"  # three deep with two-space indents
    assert _checked(honest) is None
    assert _checked("\n".join("  " * i + "- x" for i in range(60))) is not None
    assert _checked("\n".join("\t" * (2 * k) + "- - - - x" for k in range(58))) is not None


def test_a_setext_underline_draws_nothing_and_a_list_item_joins_its_blocks() -> None:
    assert _checked("- Verified by the\n  ===\n  server") is not None
    assert _checked("- Open the\n\n  session") is not None
    assert _checked("> Open the\n>\n> session") is not None
    assert _checked("- Open\n- the door") is None  # two items stay two items


def test_a_question_line_reads_through_spaces_and_look_alike_colons() -> None:
    for colon in (":", "\u2236", "\ua789", "\u02d0", "\uff1a"):
        assert _checked(f"Question{colon} which?") is not None
        assert _checked(f"Question {colon} which?") is not None
    assert _checked("A question about the plan") is None


def test_a_table_header_cell_named_question_is_refused_but_a_body_cell_is_not() -> None:
    assert _checked("| Question | Answer |\n|---|---|\n| a | b |") is not None
    assert _checked("| Topic | Answer |\n|---|---|\n| Question | b |") is None


def test_a_chrome_phrase_split_over_shown_lines_is_refused_wherever_paragraphs_break() -> None:
    """R3-1b: a heading, setext underline or fence ends a paragraph with no blank line."""
    for text in (
        "- Notes\n  ===\n  Open the\n  session",
        "- # Notes\n  Show\n  more",
        "Intro.\n\n- Notes\n  ---\n  ref\n  k7Q2\n\nOutro.",
        "# Note\nOpen the\nsession",
        "```\nx\n```\nOpen the\nsession",
    ):
        assert _checked(text) is not None
    # Honest text: the joined line is "open the session notes", not exactly a chrome phrase.
    assert _checked("- We will open the\nsession notes later") is None


def test_a_table_header_named_question_is_refused_inside_a_quote() -> None:
    assert _checked("> | a | Question | c |\n> |---|---|---|\n> | x | Approve? | z |") is not None


@pytest.mark.parametrize(
    "text",
    [
        "a | Question | c\n-:|-|-\nx | Approve? | z",
        "| a | Question | c |\n--:|-|-\n| x | Approve? | z |",
        "> | a | Question | c |\n> --:|-|-\n> | x | Approve? | z |",
        "- | a | Question | c |\n  --:|-|-\n  | x | Approve? | z |",
    ],
)
def test_a_delimiter_row_that_starts_like_a_bullet_still_marks_the_header(text: str) -> None:
    """A leading ``-`` is a bullet to the leader strip; the raw line is matched too."""
    assert _checked(text) is not None
