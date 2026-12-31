"""Sources and facts of a Social post (2026-12-22): what a draft or a check says it rests on.

The box's drafter names the documentation pages it read and the facts it took from them, and a
check of the owner's own text does the same. A source link is shown, copied and pasted under a
public post, so the server takes only pages of two documentation sites and of the owner's own
places that ``AE_SOCIAL_OWN_SOURCES`` lists (:func:`own_places`), read with a real URL parser
(:func:`clean_source_url`). His own pages are never named in the public first comment.

Two shapes on purpose. :class:`SourceIn` and :class:`FactIn` check what the box sends.
:class:`Source` and :class:`Fact` are what the state file keeps, with no such rules: a server
that knows fewer sites than the one that wrote the file must still load it after a rollback.
"""

from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from typing import Annotated, Any, Self
from urllib.parse import unquote, urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

SOURCE_HOSTS = ("learn.microsoft.com", "docs.databricks.com")
OWN_SOURCES_ENV = "AE_SOCIAL_OWN_SOURCES"
"""The owner's own places, comma-separated: ``github.com/<owner>/<repo>`` or a plain host."""
_OWN_REPO = re.compile(r"github\.com/[A-Za-z0-9-]+/(?!\.\.?$)[A-Za-z0-9_.-]+")
_OWN_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,63}")
_SEGMENT = r"/(?!\.\.?(?:/|$))[A-Za-z0-9_.-]+"
"""One part of an own page's path: plain characters, never ``.`` or ``..``."""
_REPO_FILE = re.compile(rf"(?:/blob/main(?:{_SEGMENT})+)?")
"""What may follow ``/<owner>/<repo>``: the public writes in issues, pulls and the like."""
_HOST_PATH = re.compile(rf"(?:{_SEGMENT})*/?")
PUBLIC_AREAS = ("users", "collections", "plans", "archive")
"""The first part of a learn.microsoft.com path, after the language, where the public writes:
profiles, collections, plans, and the archive with the old forums and wiki. Further down a path
the same words are documentation. Its Q&A (``answers``) is refused anywhere in a path."""
_LANGUAGE = re.compile(r"[a-z]{2,3}(?:-[a-z0-9]{2,8}){1,2}")
MAX_SOURCES = 4
MAX_FACTS = 12
MAX_SOURCE_TITLE = 200
MAX_SOURCE_URL = 500
MAX_FACT = 300
MAX_HASHTAGS = 3
MAX_FIRST_COMMENT = 1250
"""LinkedIn's limit on one comment."""
COMMENT_SOURCES = 2
"""Sources named in the first comment at most."""
_HASHTAG = re.compile(r"#[A-Za-z][A-Za-z0-9_]{1,49}")
_HASHTAG_LINE = re.compile(r"\s*#[^\W\d_]\w*(?:\s+#[^\W\d_]\w*)*\s*")
"""A line of only hashtags, in any alphabet; "#1" is a number, not one."""
_ADDRESS = re.compile(
    r"://|www\.|\w\.(?:xn--[\w-]+|[^\W\d_]{2,})(?::\d+)?(?:[/\\]|[?#]\w)|\w\.(?:com|org)\b",
    re.IGNORECASE,
)
"""What makes a word of a title a web address. "Node.js" and "ASP.NET" are none."""


def _public_page(path: str) -> bool:
    """*path* on learn.microsoft.com is a page the public writes, or hides where it leads.

    Percent signs are read until none is left to read, and a dot part, which a browser resolves,
    counts as hiding: no documentation link has one.
    """
    while (plain := unquote(path)) != path:
        path = plain
    parts = [part for part in re.split(r"[/\\]", path.lower()) if part]
    if "answers" in parts or "." in parts or ".." in parts:
        return True
    if parts and _LANGUAGE.fullmatch(parts[0]):
        parts = parts[1:]
    return bool(parts) and parts[0] in PUBLIC_AREAS


def own_places() -> list[str]:
    """The entries of :data:`OWN_SOURCES_ENV` that are well formed; the rest are ignored.

    Read at each call. ``github.com`` is taken only with an owner and a repo, and the two
    documentation sites keep their own rules.
    """
    entries = (entry.strip() for entry in os.environ.get(OWN_SOURCES_ENV, "").split(","))
    return [
        entry
        for entry in entries
        if _OWN_REPO.fullmatch(entry)
        or (_OWN_HOST.fullmatch(entry) and entry not in (*SOURCE_HOSTS, "github.com"))
    ]


def _own_page(netloc: str, path: str, places: list[str]) -> bool:
    """*path* on *netloc* is a source by *places*, the case matching exactly."""
    if netloc != "github.com":
        return netloc in places and _HOST_PATH.fullmatch(path) is not None
    for place in places:
        base = place.removeprefix("github.com")
        if base != place and path.startswith(base) and _REPO_FILE.fullmatch(path[len(base) :]):
            return True
    return False


def clean_source_url(value: str) -> str:
    """*value* when it is a documentation page or one of :func:`own_places`, exactly as given.

    The characters are checked before the parser runs: it drops tabs and line breaks silently,
    and a browser reads a backslash as a slash. The whole authority must equal a known host, so
    user info, a port, a trailing dot and a look-alike all fail the same way.

    :raises ValueError: With what is wrong, for a 422.
    """
    if len(value) > MAX_SOURCE_URL:
        raise ValueError(f"keep a source link to {MAX_SOURCE_URL} characters")
    if "\\" in value or any(unicodedata.category(ch)[0] in "CZ" for ch in value):
        raise ValueError("a source link holds no spaces, control characters or backslashes")
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise ValueError("that source link cannot be read") from exc
    places = own_places()
    hosts = {*SOURCE_HOSTS, *(place.partition("/")[0] for place in places)}
    if not value.startswith("https://") or parts.netloc not in hosts:
        raise ValueError(
            f"a source link is an https page of {' or '.join(SOURCE_HOSTS)},"
            f" or of a place in {OWN_SOURCES_ENV}"
        )
    if parts.netloc not in SOURCE_HOSTS:
        # A query (also a bare "?") and percent signs are refused: no own page needs them.
        plain = "%" not in value and "?" not in value.partition("#")[0]
        if not plain or not _own_page(parts.netloc, parts.path, places):
            raise ValueError("that is not one of the pages taken from your own places")
    if parts.netloc == "learn.microsoft.com" and _public_page(parts.path):
        raise ValueError("that page is written by the public, not documentation")
    return value


def _one_line(value: str) -> str:
    """*value* on one line without control or format characters; it is shown and copied."""
    spaced = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in value)
    line = " ".join("".join(ch for ch in spaced if unicodedata.category(ch) != "Cf").split())
    if not line:
        raise ValueError("the text is empty")
    return line


def _no_address(value: str) -> str:
    """*value* without the words that are or read like a web address.

    A title goes into a public comment, where such a word would become a link of its own.
    """

    def plain(word: str) -> str:  # full-width letters and the dots a browser reads as one
        return unicodedata.normalize("NFKC", word).replace("\u3002", ".")

    kept = " ".join(word for word in value.split() if _ADDRESS.search(plain(word)) is None)
    if kept != value:
        kept = kept.strip(" |:;,\u00b7\u2022\u2013\u2014-")
    if not any(ch.isalnum() for ch in kept):
        raise ValueError("the title holds nothing but a web address")
    return kept


def _hashtag(value: str) -> str:
    if _HASHTAG.fullmatch(value) is None:
        raise ValueError("a hashtag is # and 2 to 50 letters, digits or _, a letter first")
    return value


class SourceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, AfterValidator(_one_line), AfterValidator(_no_address)] = Field(
        min_length=1, max_length=MAX_SOURCE_TITLE
    )
    url: Annotated[str, AfterValidator(clean_source_url)]


class FactIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, AfterValidator(_one_line)] = Field(min_length=1, max_length=MAX_FACT)
    source: Annotated[int, Field(ge=0, strict=True)] | None = None
    """Its place in ``sources``; None when no source was found."""
    against: (
        Annotated[str, Field(min_length=1, max_length=MAX_FACT), AfterValidator(_one_line)] | None
    ) = None
    """The sentence of that source that says the opposite of the fact; None when it backs it."""

    @model_validator(mode="after")
    def _against_names_a_source(self) -> Self:
        if self.against is not None and self.source is None:
            raise ValueError("a fact with against names the source that says so")
        return self


class SourcedIn(BaseModel):
    """The two lists as the box sends them, on a draft or a check.

    A source that breaks a rule is left out, so one bad link never costs the whole draft: a fact
    that named it then has no source and no ``against``, and the others keep theirs.
    """

    sources: list[SourceIn] = Field(default_factory=list, max_length=MAX_SOURCES)
    facts: list[FactIn] = Field(default_factory=list, max_length=MAX_FACTS)

    @model_validator(mode="before")
    @classmethod
    def _leave_out_bad_sources(cls, data: Any) -> Any:
        sources = data.get("sources") if isinstance(data, dict) else None
        if not isinstance(sources, list) or len(sources) > MAX_SOURCES:
            return data
        kept: list[SourceIn] = []
        place: dict[int, int] = {}
        for n, source in enumerate(sources):
            try:
                kept.append(SourceIn.model_validate(source))
            except ValidationError:
                continue
            place[n] = len(kept) - 1

        def moved(fact: Any) -> Any:
            at = fact.get("source") if isinstance(fact, dict) else None
            # A place outside the list as sent stays wrong, and is refused below.
            if type(at) is not int or not 0 <= at < len(sources):
                return fact
            if at not in place:
                return fact | {"source": None, "against": None}
            return fact | {"source": place[at]}

        fixed = data | {"sources": kept}
        if isinstance(facts := data.get("facts"), list):
            fixed["facts"] = [moved(fact) for fact in facts]
        return fixed

    @model_validator(mode="after")
    def _facts_name_a_source(self) -> Self:
        for n, fact in enumerate(self.facts, 1):
            if fact.source is not None and fact.source >= len(self.sources):
                raise ValueError(f"fact {n} names source {fact.source}, which is not in the list")
        return self

    def stored(self) -> Sourced:
        return Sourced.model_validate(self.model_dump(include={"sources", "facts"}))


Hashtag = Annotated[str, AfterValidator(_hashtag)]


class Source(BaseModel):
    title: str
    url: str


class Fact(BaseModel):
    text: str
    source: int | None = None
    against: str | None = None


class Sourced(BaseModel):
    """The two lists as the state file keeps them."""

    sources: list[Source] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)


def text_hash(text: str) -> str:
    """The identity of a post's words, so a check knows when they moved on.

    Lines of nothing but hashtags and the blank space at the end do not count: adding the
    hashtags a check suggests leaves every fact it read as it was.
    """
    words = "\n".join(line for line in text.splitlines() if not _HASHTAG_LINE.fullmatch(line))
    return hashlib.sha256(words.rstrip().encode("utf-8")).hexdigest()


def new_hashtags(hashtags: list[str], text: str) -> list[str]:
    """*hashtags* without repeats and without those *text* already has, in any case."""
    seen = {tag.lower() for tag in re.findall(r"#\w+", text)}
    fresh: list[str] = []
    for tag in hashtags:
        if tag.lower() not in seen:
            seen.add(tag.lower())
            fresh.append(tag)
    return fresh


def comment_sources(found: Sourced) -> list[Source]:
    """The sources of *found* a public comment may name.

    A page that only facts it disagrees with name backs nothing in the post, so it is left out.
    Only documentation is named. The owner's own pages never are, also one stored before its
    entry left :data:`OWN_SOURCES_ENV`: he adds those links himself.
    Pages are told apart by address without the ``#part``: the same one may be listed twice.
    """

    def page(source: Source) -> str:
        return source.url.partition("#")[0]

    def named(*, disputed: bool) -> set[str]:
        return {
            page(found.sources[fact.source])
            for fact in found.facts
            if fact.source is not None
            and 0 <= fact.source < len(found.sources)
            and (fact.against is not None) is disputed
        }

    left_out = named(disputed=True) - named(disputed=False)
    return [
        source
        for source in found.sources
        if page(source) not in left_out and urlsplit(source.url).netloc in SOURCE_HOSTS
    ]


def first_comment(links: list[str], sources: list[Source]) -> str | None:
    """What to paste under the post: *links* as they are, then up to two sources.

    Over :data:`MAX_FIRST_COMMENT` characters the sources go, last first, never a link.
    """
    base = "\n\n".join(links)
    for count in range(min(len(sources), COMMENT_SOURCES), 0, -1):
        lines = "\n".join(f"{s.title}: {s.url}" for s in sources[:count])
        text = f"{base}\n\nSources:\n{lines}" if base else f"Sources:\n{lines}"
        if len(text) <= MAX_FIRST_COMMENT:
            return text
    return base or None
