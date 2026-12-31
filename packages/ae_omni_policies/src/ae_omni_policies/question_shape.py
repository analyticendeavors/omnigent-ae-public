"""What a plain AskUserQuestion pop-up looks like, shared by the server and the connector.

``mcp.py`` (the connector process) and ``relay.py`` (the server) both need to tell a plain
question from every other kind of pending prompt, key its answers the way the web card does,
and build the ``content`` of a verdict. They share this one copy (2026-11-27). It imports
nothing server side, so the connector can load it.
"""

from __future__ import annotations

import functools
import hashlib
import html
import itertools
import json
import re
import unicodedata
from typing import Any

SKIP = "Skip this one (ask me again later)"
STOP = "Stop for now (keep the other {n} for later)"
ELLIPSIS = "\u2026"
#: Every double quote a session could use to end its own quote, as a single quote.
QUOTES = {ord(c): "'" for c in '"\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033\uff02'}
THERE = "I will answer it there"
#: The connector's own wording; a label holding one could pass for a choice the owner never saw.
RESERVED = (
    SKIP.lower(),
    "stop for now (keep the other",
    THERE.lower(),
    "(the session recommends)",
    "the session recommends",
)
#: The card's own chrome (2026-11-29): a label whose whole text is one of these, or a count
#: the footer prints, or a ``ref`` chip, could pass for the card's own buttons.
CHROME = frozenset({"skip", "stop", "open the session", "show more", "show less", "more waits"})
CHROME_PATTERNS = (re.compile(r"stop, \d+ more waits?"), re.compile(r"ref [^\W_]{4}"))


def plain(text: str) -> str:
    """*text* on one line (whitespace collapsed) with control and format characters removed."""
    one = "".join(c for c in " ".join(text.split()) if unicodedata.category(c) not in ("Cc", "Cf"))
    return " ".join(one.split())


def clean_title(title: str) -> str:
    """A session title as one short line with no double quote, safe inside a pop-up."""
    one = "".join(
        c for c in " ".join(title.split()) if unicodedata.category(c) not in ("Cc", "Cf")
    )
    return one[:80].replace('"', "'")


def link_safe_title(title: str) -> str:
    """:func:`clean_title`, then no character that can shape a markdown link or code span.

    For titles handed to an agent as tool results: ``[`` and ``]`` become ``(`` and ``)``, a
    backtick becomes ``'``.
    """
    return clean_title(title).replace("[", "(").replace("]", ")").replace("`", "'")


#: The only characters either splitter counts as whitespace. ``str.split()`` and ``strip()``
#: disagree with the web's ``\s`` and ``trim()`` on a few others.
SPLIT_SPACE = " \t\n\r\f\v"
MARKER = re.compile(r"^[ \t\n\r\f\v]*Question:")
SPLIT_RUNS = re.compile(r"[ \t\n\r\f\v]+")


def _trim_blank_lines(lines: list[str]) -> list[str]:
    """*lines* without the blank ones at both ends, found in one pass and cut with one slice."""
    first = next((i for i, line in enumerate(lines) if line.strip(SPLIT_SPACE)), None)
    if first is None:
        return []
    last = next(i for i in range(len(lines) - 1, -1, -1) if lines[i].strip(SPLIT_SPACE))
    return lines[first : last + 1]


def split_reading(text: str) -> tuple[str, str]:
    """``(reading, question)`` of a question string (2026-11-30).

    The last line starting with ``Question:`` is where the question begins; what stands above
    it is text to read first. No such line, or nothing after it, leaves *text* whole as the
    question. The web's ``aeSplitReading`` follows the same rule. Answer keys keep *text*.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    for at in range(len(lines) - 1, -1, -1):
        found = MARKER.match(lines[at])
        if not found:
            continue
        rest = " ".join([lines[at][found.end() :], *lines[at + 1 :]])
        question = SPLIT_RUNS.sub(" ", rest).strip(SPLIT_SPACE)
        if not question:
            break
        return "\n".join(_trim_blank_lines(lines[:at])), question
    return "", text


#: The longest reading a card draws, in characters (``len()``), and its most lines (2026-12-01).
#: ``aeMasterCard.ts`` mirrors the cap as ``AE_CARD_READING_CAP``.
READING_CAP = 4000
READING_LINES = 200
#: More than this many ``Mn`` or ``Me`` characters in a row is a stacked-mark run.
MARK_RUN = 4
#: Format and control characters are refused by category; these letters and selectors draw
#: as nothing too. ``aeReadingShowable`` in ``aeMasterCard.ts`` lists the same set.
INVISIBLE_EXTRA = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0}
    | set(range(0x180B, 0x1810))
    | set(range(0xFE00, 0xFE10))
    | set(range(0xE0100, 0xE01F0))
)
#: A space other than U+0020 directly between two letters draws about one pixel wide, so it
#: splits a word the checks compare. ``aeReadingShowable`` mirrors this pattern.
_SPACE_IN_WORD = re.compile(
    "(?<=[^\\W\\d_])[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000](?=[^\\W\\d_])"
)
READING_CHROME = (re.compile(r"master chat\W+question \d+ of \d+"),)
_REFUSED_CATEGORIES = frozenset({"Cf", "Zl", "Zp", "Cn", "Co", "Cs"})


def normalize_reading(text: str) -> str:
    """*text* with each line's trailing space cut, blank-line runs made one, edges trimmed.

    A run of blank lines must not push the choices off screen. The server builds the card from
    this text, so the ticket compares it.
    """
    lines: list[str] = []
    for line in text.split("\n"):
        line = line.rstrip(SPLIT_SPACE)
        if all(c in SPLIT_SPACE or _blank_char(c) for c in line):
            line = ""
        if line or (lines and lines[-1]):
            lines.append(line)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def reading_problem(text: str, words: tuple[str, ...]) -> str | None:
    """Why the normalized *text* may not be drawn as a reading, or ``None`` (2026-12-01)."""
    if len(text) > READING_CAP:
        return f"it is {len(text):,} characters; the most is {READING_CAP:,}"
    if text.count("\n") + 1 > READING_LINES:
        return f"it has more than {READING_LINES} lines"
    before = ""
    for char in text:
        kind = unicodedata.category(char)
        # An emoji selector after a symbol is honest; anywhere else it hides a letter.
        emoji = ord(char) == 0xFE0F and unicodedata.category(before or "a") == "So"
        before = char
        if emoji:
            continue
        if (
            (kind == "Cc" and char not in "\n\t")
            or kind in _REFUSED_CATEGORIES
            or ord(char) in INVISIBLE_EXTRA
        ):
            return "it holds a control or invisible character"
    if _SPACE_IN_WORD.search(text):
        return "it holds a space character other than the plain space inside a word"
    if _mark_run(text):
        return "it stacks combining marks"
    if why := _wording_problem(text, words):
        return why
    if _mixed_script(text):
        return "a word mixes Latin letters with Cyrillic or Greek ones"
    # A space other than U+0020 may sit inside a run or beside a digit and draw as nothing, so
    # the wording rules run again with those spaces removed, spaces compared away as well.
    bare = "".join(c for c in text if c == " " or not _blank_char(c))
    if bare != text:
        return _wording_problem(bare, words, tight=True)
    return None


def _wording_problem(text: str, words: tuple[str, ...], tight: bool = False) -> str | None:
    """The phrase and tag rules on *text*; *tight* also compares with every space dropped."""
    folded = _fold(text)
    phrases = (*RESERVED, *words)
    if tight:
        folded = folded.replace(" ", "")
    if any((_fold(w).replace(" ", "") if tight else _fold(w)) in folded for w in phrases):
        return "it holds wording the card or the tool owns"
    for line in text.split("\n"):
        if _chrome(line) or any(p.search(_fold(line)) for p in READING_CHROME):
            return "a line reads as the card's own button, tag or header"
    return None


_MARKUP = str.maketrans("", "", "*_~`\\")


_LEADER = re.compile(r"^[\s>\-+#]*(?:\d+[.)]\s+)?", re.MULTILINE)
# What an HTML parser takes as markup: a tag, a closing tag, a comment, a declaration or an
# instruction. A lone "<" before a space or a digit ("a < b", "<5") is not.
_HTML_MARKUP = re.compile(r"<[A-Za-z/!?]")
_LINK_MARKS = ("](", "]:")


def _markdown_form(text: str, pipe: str) -> str:
    """What markdown draws for *text*: references decoded, block marks and emphasis gone,
    table pipes turned into *pipe*. Square brackets stay: with no link or definition (both
    refused first) they are drawn as the characters they are."""
    drawn = html.unescape(text)
    drawn = _LEADER.sub("", drawn).replace("|", pipe)
    return drawn.translate(_MARKUP)


def markdown_reading_problem(text: str, words: tuple[str, ...]) -> str | None:
    """:func:`reading_problem`, run on *text* and on what markdown makes of it (2026-12-01).

    Markdown decodes character references, hides letters in emphasis, drops block
    marks and splits a phrase across table cells, so a refused word can pass on the raw text
    and draw whole. The extra forms are :func:`_markdown_form` with a pipe as a space and
    with it removed.
    """
    if _HTML_MARKUP.search(text):
        # Streamdown's default plugins include rehype-raw, so a tag can split or hide letters.
        # No tag is judged safe: any markup takes the reading's refusal path.
        return "it holds HTML markup, which the card does not draw"
    if any(mark in form for form in (text, html.unescape(text)) for mark in _LINK_MARKS):
        # Every inline link and image holds "](" and every reference definition "]:"; with both
        # refused, "[k]" and "[k][1]" have no target and draw as plain characters. Matching
        # link syntax by pattern never converged (four bypasses in round 3), so none is parsed.
        return "it holds a link or an image, which the card does not draw"
    return (
        reading_problem(text, words)
        or reading_problem(_markdown_form(text, " "), words)
        or reading_problem(_markdown_form(text, ""), words)
        or _views_problem(_views(html.unescape(text), cells=False), words)
    )


#: Nesting deeper than this, and a line with more pipes than this, are not drawn formatted.
MAX_NESTING = 4
MAX_PIPES = 10
_CHAR_REF = re.compile(r"&(?:#[0-9]+|#[xX][0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]*);")
_PIPE = re.compile(r"(?<!\\)\|")
# One leading block mark: a quote, a bullet, a heading hash, an ordered number or a task box.
_QUESTION = re.compile(r"question *[:\u2236\ua789\u02d0\uff1a]")
_DELIMITER = re.compile(r"[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*")
_LEAD = re.compile(r"[ \t]*([>*+\-#]|\d{1,9}[.)]|\[[ xX]\])")


def _indent(line: str) -> int:
    """Columns of leading space or tab in *line*, a tab counting 4."""
    cols = 0
    for char in line:
        if char == " ":
            cols += 1
        elif char == "\t":
            cols += 4
        else:
            break
    return cols


def _strip_leaders(line: str) -> tuple[str, int]:
    """*line* without its leading block marks, and how deep it nests: its quote, bullet and
    number marks, plus its leading indentation in columns divided by 2 (a tab counts 4).

    Every step consumes a character, so the loop is linear in the line's length.
    """
    pos, depth, size = 0, _indent(line) // 2, len(line)
    while found := _LEAD.match(line, pos):
        mark, pos = found.group(1), found.end()
        if mark[0] in ">*+-" or mark[0].isdigit():
            depth += mark[0] == ">" or pos >= size or line[pos] in " \t"
    return line[pos:], depth


_UNDERLINE = re.compile(r"[ \t]*=+[ \t]*")
_ITEM = re.compile(r"([ \t]*)(?:[-*+]|\d{1,9}[.)])(?=[ \t]|$)")


def _views(text: str, *, cells: bool) -> set[str]:
    """What the card could draw as one run of text, block marks and emphasis gone: each line,
    each blank-line block joined with single spaces, each list item and each quote joined the
    same way (its blocks may draw side by side) and, with *cells*, each table cell and the
    whole text joined. A setext underline (a line of ``=``) draws nothing and is left out."""
    views: set[str] = set()
    block: list[str] = []
    whole: list[str] = []
    shown_lines: list[str] = []
    item: list[str] = []
    item_indent: int | None = None
    quote: list[str] = []
    after_blank = False
    for line in [*text.split("\n"), ""]:
        if line.strip(SPLIT_SPACE):
            rest, _ = _strip_leaders(line)
            if _UNDERLINE.fullmatch(rest):
                continue
            shown = rest.translate(_MARKUP).strip(SPLIT_SPACE)
            views.add(shown)
            block.append(shown)
            whole.append(shown)
            if shown:
                shown_lines.append(shown)
            if cells and "|" in rest:
                views.update(c.translate(_MARKUP).strip(SPLIT_SPACE) for c in _PIPE.split(rest))
            found = _ITEM.match(line)
            indent = _indent(line)
            ends_item = bool(found) or after_blank
            if item_indent is not None and ends_item and indent <= item_indent:
                views.add(" ".join(filter(None, item)))
                item, item_indent = [], None
            if found and item_indent is None:
                item_indent = indent
            if item_indent is not None:
                item.append(shown)
            if line.lstrip(SPLIT_SPACE).startswith(">"):
                quote.append(shown)
            elif quote:
                views.add(" ".join(filter(None, quote)))
                quote = []
            after_blank = False
        else:
            after_blank = True
            if quote:
                views.add(" ".join(filter(None, quote)))
                quote = []
            if block:
                views.add(" ".join(block))
                block = []
    if item:
        views.add(" ".join(filter(None, item)))
    # The renderer ends a paragraph with no blank line after a heading, a setext underline or a
    # code fence, so a phrase may be split over lines the blocks above keep apart. Every chrome
    # phrase is at most four words: each shown line joined with the next 1 to 3 is a view too.
    for size in (2, 3, 4):
        for start in range(len(shown_lines) - size + 1):
            views.add(" ".join(shown_lines[start : start + size]))
    # Streamdown unwraps a heading it does not allow into bare text, and a block-level quote,
    # list or heading may draw next to another, so the whole text is one more view.
    if cells:
        views.add(" ".join(whole))
    return views


@functools.lru_cache(maxsize=8)
def _phrase_forms(words: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    return tuple((f, f.replace(" ", "")) for f in (_fold(w) for w in (*RESERVED, *words)))


def _views_problem(views: set[str], words: tuple[str, ...]) -> str | None:
    """The chrome, header and wording rules on each of *views* (none is shorter than a word)."""
    forms = _phrase_forms(tuple(words))
    for view in views:
        folded = _fold(view)
        if len(folded) < 4:
            continue
        tight = folded.replace(" ", "")
        if any(f in folded or t in tight for f, t in forms):
            return "it holds wording the card or the tool owns"
        if _chrome(view) or any(p.search(folded) for p in READING_CHROME):
            return "a line reads as the card's own button, tag or header"
    return None


def formatted_reading_problem(text: str, words: tuple[str, ...]) -> str | None:
    """Why the normalized *text* may not be drawn with formatting, or ``None`` (2026-12-02).

    :func:`markdown_reading_problem` first. Then what the renderer would draw differently from
    the line-by-line checks: character references, a line, block or table cell that reads as a
    ``Question:`` line or the card's own wording, nesting past :data:`MAX_NESTING` and a line
    with more than :data:`MAX_PIPES` pipes. A problem here means "draw it plain", not "drop it".
    """
    if why := markdown_reading_problem(text, words):
        return why
    if _CHAR_REF.search(text):
        return "it holds a character reference, which the card draws only as plain text"
    for line in text.split("\n"):
        if len(_PIPE.findall(line)) > MAX_PIPES:
            return "a line has too many table columns to draw formatted"
        if _strip_leaders(line)[1] > MAX_NESTING:
            return "it nests lists or quotes too deeply to draw formatted"
    views = _views(text, cells=True)
    if any(_QUESTION.match(_fold(view)) for view in views):
        return "a line, block or table cell reads as a question line"
    lines = text.split("\n")
    for before, line in itertools.pairwise(lines):
        if (
            _DELIMITER.fullmatch(line)
            or _DELIMITER.fullmatch(line.lstrip(" \t>"))
            or _DELIMITER.fullmatch(_strip_leaders(line)[0])
        ) and any(
            _fold(c.translate(_MARKUP)) == "question"
            for c in _PIPE.split(_strip_leaders(before)[0])
        ):
            # The narrow-card table style draws a header cell's text before each cell.
            return "a table header cell reads as a question line"
    return _views_problem(views, words)


def _mark_run(text: str) -> bool:
    """Whether *text* has more than :data:`MARK_RUN` ``Mn`` or ``Me`` characters in a row."""
    run = 0
    for char in text:
        run = run + 1 if unicodedata.category(char) in ("Mn", "Me") else 0
        if run > MARK_RUN:
            return True
    return False


def split_description(text: str) -> tuple[str, str]:
    """``(summary, details)`` of a choice's description (2026-12-02).

    The summary is the text before the first line break and the details are everything after
    it, with blank lines trimmed. A description with no line break, or nothing after it, is a
    summary alone. The web's ``aeSplitDescription`` follows the same rule.
    """
    lines = text.replace("\r\n", "\n").split("\n")
    if len(lines) == 1:
        return text, ""
    body = _trim_blank_lines(lines)
    if not body:
        return "", ""
    return body[0].strip(SPLIT_SPACE), "\n".join(_trim_blank_lines(body[1:]))


def question_key(question: dict[str, Any]) -> str:
    """The key the web card files an answer under: the question's id, else its text."""
    qid = question.get("id")
    return qid if isinstance(qid, str) and qid else str(question.get("question", ""))


def answer_content(
    questions: list[dict[str, Any]], answers: Any
) -> tuple[dict[str, Any] | None, str]:
    """The ``content`` the web card posts for AskUserQuestion answers, or why *answers* is wrong.

    The shape is ``askUserQuestion.ts``'s: a flat ``{question id or text: label | [labels]}``
    map with every question answered; a multi-select question takes a list.
    """
    keys = [question_key(q) for q in questions]
    if not isinstance(answers, dict) or not answers:
        return None, "answers is missing; pass one entry per question, keys " + json.dumps(keys)
    unknown = [key for key in answers if key not in keys]
    missing = [key for key in keys if key not in answers]
    if unknown or missing:
        return None, f"answers must have exactly the keys {json.dumps(keys)}"
    content: dict[str, Any] = {}
    for question, key in zip(questions, keys, strict=True):
        value = answers[key]
        if question.get("multiSelect") is True:
            picked = [value] if isinstance(value, str) else value
            if (
                not isinstance(picked, list)
                or not picked
                or not all(isinstance(v, str) and v.strip() for v in picked)
            ):
                return None, f"the answer to {key!r} must be a non-empty list of strings"
            content[key] = list(dict.fromkeys(picked))
        else:
            if not isinstance(value, str) or not value.strip():
                return None, f"the answer to {key!r} must be one non-empty string"
            content[key] = value
    return content, ""


def plain_question(params: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The questions of a plain AskUserQuestion prompt, else ``None`` for every other kind.

    A tool permission, plan approval (ExitPlanMode), Codex command and MCP form or write
    approval carry no ``ask_user_question`` payload, or carry one of their own markers beside it.
    """
    payload = params.get("ask_user_question")
    questions = payload.get("questions") if isinstance(payload, dict) else None
    if not isinstance(questions, list) or not questions:
        return None
    if params.get("exit_plan_mode") or params.get("command"):
        return None
    meta = params.get("_meta")
    if isinstance(meta, dict) and meta.get("codex_approval_kind"):
        return None
    if not all(isinstance(q, dict) for q in questions):
        return None
    return questions


def option_labels(question: dict[str, Any]) -> list[str]:
    """The non-empty option labels of one question, in the session's order (strings or dicts)."""
    options = question.get("options")
    labels: list[str] = []
    for option in options if isinstance(options, list) else []:
        label = option.get("label") if isinstance(option, dict) else option
        if isinstance(label, str) and label.strip():
            labels.append(label)
    return labels


def prompt_kind(params: dict[str, Any]) -> str:
    """Why a pending prompt is not a plain single-choice question, or ``"question"`` if it is.

    One of ``plan_approval``, ``command_approval``, ``mcp_form``, ``tool_permission``,
    ``several_questions``, ``multi_select``, ``no_options``, ``unreadable``, ``question``.
    The relay opens a ticket only for ``question``.
    """
    if params.get("exit_plan_mode"):
        return "plan_approval"
    meta = params.get("_meta")
    if params.get("command") or (isinstance(meta, dict) and meta.get("codex_approval_kind")):
        return "command_approval"
    payload = params.get("ask_user_question")
    if not isinstance(payload, dict):
        if params.get("requestedSchema") or params.get("mode") == "form":
            return "mcp_form"
        return "tool_permission"
    questions = plain_question(params)
    if questions is None:
        return "unreadable"
    if len(questions) != 1:
        return "several_questions"
    if questions[0].get("multiSelect") is True:
        return "multi_select"
    if not option_labels(questions[0]):
        return "no_options"
    return "question"


def fingerprint(questions: list[dict[str, Any]]) -> str:
    """sha256 of the questions' canonical JSON: a reused id with a new question differs."""
    canonical = json.dumps(questions, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _line(text: str, cap: int) -> str:
    """One clean line of at most *cap* characters, ending in an ellipsis when cut."""
    one = plain(text).translate(QUOTES)
    return one if len(one) <= cap else one[: cap - 1].rstrip() + ELLIPSIS


def _split_recommended(text: str) -> tuple[str, bool]:
    """*text* minus a trailing ``(recommended)`` (whitespace collapsed), and whether it had one."""
    one = " ".join(text.split())
    found = re.search(r"\s*\(recommended\)$", one, flags=re.IGNORECASE)
    return (one[: found.start()], True) if found else (one, False)


def _chrome(text: str) -> bool:
    """Whether *text*, folded and trimmed of edge punctuation, is a piece of the card's wording."""
    folded = _fold(text)
    start, end = 0, len(folded)
    # Linear trimming of the edge punctuation: a regex alternation here was quadratic.
    while start < end and not folded[start].isalnum():
        start += 1
    while end > start and not folded[end - 1].isalnum():
        end -= 1
    folded = folded[start:end]
    return folded in CHROME or any(p.fullmatch(folded) for p in CHROME_PATTERNS)


def _fold(text: str) -> str:
    """*text* the way look-alikes are compared: NFKD, invisible marks dropped, casefolded."""
    kept = "".join(
        " " if _blank_char(c) else c
        for c in unicodedata.normalize("NFKD", text)
        if c in SPLIT_SPACE or unicodedata.category(c) not in ("Mn", "Me", "Cf", "Cc")
    )
    return " ".join(kept.casefold().split())


def _blank_char(char: str) -> bool:
    """Whether *char* draws as empty space: a ``Zs`` space or the Braille blank U+2800."""
    return char == "\u2800" or unicodedata.category(char) == "Zs"


def _reserved(text: str) -> bool:
    """Whether *text* holds a fixed value or the recommends marker (compared folded)."""
    folded = _fold(text)
    return any(_fold(word) in folded for word in RESERVED)


def _displayable(text: str) -> bool:
    """Whether a header or description may be printed: no fixed value, no mixed script."""
    shown = plain(text)  # judged as it will be printed, invisible characters gone
    return not _reserved(shown) and not _mixed_script(shown)


def _mixed_script(text: str) -> bool:
    """Whether one word of *text* mixes Latin letters with Cyrillic or Greek ones."""
    for word in re.findall(r"[^\W\d_]+", text):
        scripts = {unicodedata.name(c, "?").split(" ", 1)[0] for c in word}
        if "LATIN" in scripts and scripts & {"CYRILLIC", "GREEK"}:
            return True
    return False


def format_elapsed(seconds: float) -> str:
    """``2h 10m`` style: days and hours, hours and minutes, or minutes."""
    total = max(0, int(seconds))
    days, rest = divmod(total, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes = rest // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return "under a minute"


def stop_label(left: int) -> str:
    """The walk's Stop button text; *left* is how many waiting sessions would stay for later."""
    if left <= 0:
        return "Stop"
    return "Stop, 1 more waits" if left == 1 else f"Stop, {left} more wait"


__all__ = [
    "READING_CAP",
    "answer_content",
    "clean_title",
    "fingerprint",
    "format_elapsed",
    "link_safe_title",
    "markdown_reading_problem",
    "normalize_reading",
    "option_labels",
    "plain_question",
    "prompt_kind",
    "question_key",
    "reading_problem",
    "stop_label",
]
