#!/usr/bin/env python3
"""Episode tags (podcast #69): a few topics, companies and people per episode, found offline.

Usage:
    python3 scripts/tags.py backfill [--jobs DIR] [--dry-run]   # recompute every entry's tags
    python3 scripts/tags.py show ID [ID ...]                    # an entry's tags, and why

Every ``docs/episodes.json`` entry gets ``tags``: 1 to 6 labels in display case (``"AI Agents"``,
``"OpenAI"``, ``"Aesop"``), most relevant first. They come from the vocabulary in
``scripts/tags.json`` (one file to extend: a label and the phrases that give it), matched as
whole words, case-insensitively (a phrase written ``=Meta`` matches that exact case only), in
the title, the summary, the description (without its show tagline and music credit) and the
sources (titles and authors; a story's source address too). No model and no network: the
same entry always gets the same tags.

A tag scores by where it is found: title 8, summary 4, description 2, sources 1, summed, and
the best scores win, ties going to the tag found first in the text, then to the vocabulary's
order. A tag needs ``MIN_SCORE``: 4 on a podcast episode (a title or summary hit, the
description alone is not enough), 2 on a story (a tag found only in the sources is never
enough); a tag can ask for more (``"min_score"``). A podcast episode's description is read
without its ``Sources:`` line (``Nguồn:``, ``Sources :``; ``description_labels.json``), which only
repeats the sources; a story keeps it (its author tags come from there).

People (a ``"kind": "person"`` group) are tagged on a podcast episode only when they are in
the title or among the main source's authors (``source.author``), and the lead author (the
first one listed) scores ``AUTHOR_BONUS`` more unless already in the title, so the person a
guest quotes in passing is not a tag but the episode's author is. AI Gazette Show (``daily``) is exempt: the people in the
news are the story. A lead author who is a person but not in the vocabulary is tagged too, by
name (``author_tag()``: ``"Nicolò Tognoni (@Nicolo_Tognoni)"`` gives ``Nicolò Tognoni``), unless
the name is one word (``Ryan``; but ``"Ahmad (@TheAhmadOsman)"`` on an episode titled "... (Ahmad
Osman)" is ``Ahmad Osman``, its handle and title spelling it out) or reads as an organisation (``LangChain``, ``Uber
Engineering``, ``The AI Gazette``). A hyphenated word is one
word (``Meta`` does not match ``Meta-Harness``). A tag can imply others (``Aesop`` implies
``Fable``), ranked just after it, or leave its own label out of its phrases
(``"match_label": false``: the word "research" alone does not tag Research), or name phrases
that never count as it (``"unless": ["white paper"]``: a white paper is not Research). Build Wiz
AI Show episodes (ai, marketing, daily) are tagged from the ``podcast`` groups, stories from
the ``story`` groups, in English whatever their language, so the story pages can filter too.
A category's ``redundant`` tags (``Marketing`` on Marketing in AI Era Show) are left out, and
an entry with no tag at all gets its category's ``fallback`` (``AI``, ``AI News``,
``Marketing``, ``Bedtime Story``).

A job folder can hold ``tags.txt``, read by ``publish.py`` when it publishes the job (and by
``backfill`` when the job is in ``--jobs``): one tag per line, ``+Tag`` or ``Tag`` adds it (first,
in the file's order, a vocabulary label in its own case, any other text as written), ``-Tag``
removes it, ``#`` at the start of a line or after a space starts a comment. The entry keeps it
as ``tags_override`` (``add`` and ``remove`` lists), so a backfill on a machine without the job
folder still applies it; where the job folder is, it decides (no ``tags.txt``, no override).

On the site a tag's URL form is its slug (``slug()``: lower case, accents dropped, every run of
other characters one hyphen): ``?tag=ai-agents`` on a show page (``docs/site.js`` tagSlug()).

``backfill`` rewrites ``tags`` (and only them) in every entry whose tags changed, keeping the
file's format; run it again and nothing changes. It takes the publisher's lock. Run
``python3 scripts/pages.py build`` after it so the episode pages show the new tags
(``publish.py --backfill`` does both). The feeds do not carry tags.

Standard library only. Prints one JSON object. Exit 0 ok, 1 failed, 2 usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import functools
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "docs"
INDEX = "episodes.json"
VOCABULARY = Path(__file__).with_name("tags.json")
OVERRIDE_FILE = "tags.txt"
MAX_TAGS = 6
MAX_LABEL = 40
WEIGHTS = {"title": 8, "summary": 4, "description": 2, "sources": 1}
# A tag found only in the sources (a guest's article title, say) is not enough on its own, and
# on a podcast episode the description alone is not enough either.
MIN_SCORE = {"podcast": 4, "story": 2}
# The main source's lead author, matched by a person tag (or the author's own tag).
AUTHOR_BONUS = 4
DAILY = "daily"
STORY_SHOW = "Once Upon a Time Show"
STORY_FORMATS = ("bedtime-story", "storytelling")
# The description's lines that are not about the episode: the show's tagline (with the site's
# address) and the music credit, in each language (publish.py last_line(), _music_line()).
_BOILERPLATE = re.compile(r"luongnv\.com/podcast|^\s*(?:music|musique|nhạc)\s*:", re.I)


def _sources_line() -> re.Pattern[str]:
    """The description's ``Sources:`` line in each language (``description_labels.json``),
    singular or plural, with or without a space before the colon."""
    words = {"sources", "nguồn"}
    with contextlib.suppress(OSError, ValueError, AttributeError):
        labels = json.loads(Path(__file__).with_name("description_labels.json").read_text(encoding="utf-8"))
        words |= {str(v.get("sources", "")).strip(" :").lower() for v in labels["labels"].values()} - {""}
    alts = sorted({re.escape(w[:-1]) + "s?" if w.endswith("s") else re.escape(w) for w in words}, reverse=True)
    return re.compile(rf"^\s*(?:{'|'.join(alts)})\s*:", re.I)


_SOURCES_LINE = _sources_line()
# A podcast summary's clause that introduces the guests and what they bring ("Guests bring
# METR's trial ...", "...; guests weigh ...", "with guests on ..."): it is about the supporting
# sources, not the episode, so it is read up to the end of its sentence and left out.
_GUEST = re.compile(r"(?<![\w-])(?:guests?|invité(?:e)?s?|khách mời)(?![\w-])", re.I)
# A sentence ends at . ! ? before a space and a capital, unless the dot ends an abbreviation or
# an initial ("He et al. on", "Amazon v. Perplexity", "Paul J. Zak").
_SENTENCE_END = re.compile(r"(?<!\bal)(?<!\bv)(?<!\bvs)(?<!\betc)(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bSt)(?<!\b[A-Z])[.!?](?=\s+[\"'(]?[A-ZÀ-ÝĐ])")
# Words that make an author name an organisation, or a name at all (``Victor In Public``).
_ORG_WORDS = {
    "ai", "show", "podcast", "gazette", "letter", "newsletter", "news", "engineering", "team", "blog",
    "labs", "lab", "inc", "llc", "ltd", "corp", "company", "group", "institute", "university", "research",
    "capital", "ventures", "foundation", "press", "media", "studio", "studios", "magazine", "journal",
    "times", "weekly", "daily", "academy", "school", "agency", "partners", "network", "official", "hq",
}
_NOT_NAME_WORDS = {"the", "of", "in", "for", "on", "at", "and", "to", "by", "with", "from", "a", "an"}
_PARTICLES = {"de", "da", "di", "du", "del", "della", "van", "von", "der", "den", "le", "la", "bin", "al"}


def slug(label: Any) -> str:
    """A tag's URL form: lower case, accents dropped, each run of other characters one hyphen."""
    text = unicodedata.normalize("NFKD", str(label or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _norm(text: Any) -> str:
    """Text as matched: NFC, typographic quotes made plain, spaces collapsed."""
    text = unicodedata.normalize("NFC", str(text or ""))
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip()


def _phrase(alias: str) -> re.Pattern[str]:
    exact = alias.startswith("=")
    words = _norm(alias[1:] if exact else alias)
    body = r"\s+".join(re.escape(w) for w in words.split(" "))
    # Whole words: no letter or digit around the phrase, nor a hyphen joining one (a
    # hyphenated word is one word: "Meta" is not in "Meta-Harness").
    return re.compile(rf"(?<![\w])(?<!\w-){body}(?![\w])(?!-\w)", 0 if exact else re.IGNORECASE)


class Vocabulary:
    """``tags.json``: per scope, the tags in order with their phrases and implied tags."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.tags: dict[str, list[tuple[str, list[re.Pattern[str]], list[str]]]] = {"podcast": [], "story": []}
        self.labels: dict[str, str] = {}  # slug -> label, every scope
        self.kind: dict[str, str] = {}  # label -> its group's kind ("person", "organisation"), if any
        self.min_score: dict[str, float] = {}  # label -> its own minimum score, if it has one
        self.unless: dict[str, list[re.Pattern[str]]] = {}  # label -> phrases that never count as it
        for group in data.get("groups") or []:
            scope = group.get("scope")
            if scope not in self.tags:
                raise ValueError(f"tags.json: group {group.get('name')!r} has scope {scope!r}; use podcast or story")
            for label, spec in (group.get("tags") or {}).items():
                aliases = spec.get("aliases", []) if isinstance(spec, dict) else spec
                implies = spec.get("implies", []) if isinstance(spec, dict) else []
                minimum = spec.get("min_score", 0) if isinstance(spec, dict) else 0
                unless = spec.get("unless", []) if isinstance(spec, dict) else []
                if (not slug(label) or not isinstance(aliases, list) or not isinstance(implies, list)
                        or not isinstance(unless, list)
                        or isinstance(minimum, bool) or not isinstance(minimum, (int, float))):
                    raise ValueError(f"tags.json: tag {label!r} is malformed")
                if unless:
                    self.unless[label] = [_phrase(u) for u in unless if isinstance(u, str) and u.strip("= ")]
                if isinstance(group.get("kind"), str):
                    self.kind[label] = group["kind"]
                if minimum:
                    self.min_score[label] = minimum
                # The label is a phrase too, unless the tag says not, or names its exact case ("=Meta").
                own = [] if (isinstance(spec, dict) and spec.get("match_label") is False) or f"={label}" in aliases else [label]
                phrases = [_phrase(a) for a in dict.fromkeys([*own, *aliases]) if isinstance(a, str) and a.strip("= ")]
                self.tags[scope].append((label, phrases, implies))
                self.labels.setdefault(slug(label), label)
        self.fallback: dict[str, str] = dict(data.get("fallback") or {})
        self.redundant: dict[str, list[str]] = {k: list(v) for k, v in (data.get("redundant") or {}).items()}
        for label in [*self.fallback.values(), *(t for v in self.redundant.values() for t in v)]:
            self.labels.setdefault(slug(label), label)
        for scope in self.tags.values():
            for label, _, implies in scope:
                unknown = [t for t in implies if slug(t) not in self.labels]
                if unknown:
                    raise ValueError(f"tags.json: {label!r} implies {unknown}, which is not a tag")

    def label(self, text: str) -> str:
        """A vocabulary label in its own case, else the text as written (trimmed)."""
        text = _norm(text)[:MAX_LABEL].strip()
        return self.labels.get(slug(text), text)


@functools.lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> Vocabulary:
    return Vocabulary(json.loads(Path(path).read_text(encoding="utf-8")))


def vocabulary(path: Path = VOCABULARY) -> Vocabulary:
    return _load(str(path), path.stat().st_mtime)


def is_story(entry: dict[str, Any]) -> bool:
    return entry.get("format") in STORY_FORMATS or entry.get("show") == STORY_SHOW


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str)]
    return []


def _url_words(url: Any) -> str:
    """A story source's address as words (``English_Fairy_Tales`` -> ``English Fairy Tales``)."""
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        return ""
    parts = urlsplit(url)
    return re.sub(r"[_/.\-~%]+", " ", f"{parts.hostname or ''} {unquote(parts.path)}")


def without_guests(text: str) -> str:
    """A summary line without its guest clauses: from "Guests"/"guests" (``invités``,
    ``khách mời``) to the end of that sentence. ``"Bob unpacks X. Guests bring METR's trial."``
    -> ``"Bob unpacks X."``; ``"A, B and C; guests bring D. E."`` -> ``"A, B and C; E."``."""
    out, at = [], 0
    for m in _GUEST.finditer(text):
        if m.start() < at:
            continue
        out.append(text[at:m.start()])
        end = _SENTENCE_END.search(text, m.end())
        at = end.end() if end else len(text)
    out.append(text[at:])
    return _norm("".join(out))


def fields(entry: dict[str, Any]) -> dict[str, str]:
    """The entry's text per field, as matched. A podcast episode's description without its
    ``Sources:`` line (a story keeps it), neither with the tagline nor the music credit, and its
    summary without the guests' clauses (``without_guests()``)."""
    story = is_story(entry)
    description = "\n".join(
        line for line in str(entry.get("description") or "").splitlines()
        if not _BOILERPLATE.search(line) and (story or not _SOURCES_LINE.match(line))
    )
    sources: list[str] = []
    main = entry.get("source") if isinstance(entry.get("source"), dict) else {}
    for src in [main, *(s for s in entry.get("sources") or [] if isinstance(s, dict))]:
        sources += _strings(src.get("title")) + _strings(src.get("author"))
        if story:
            sources.append(_url_words(src.get("url")))
    return {
        "title": _norm(entry.get("title")),
        "summary": _norm(" \n ".join(s if story else without_guests(s) for s in _strings(entry.get("summary")))),
        "description": _norm(description),
        "sources": _norm(" \n ".join(sources)),
    }


def _main_authors(entry: dict[str, Any]) -> str:
    """The main source's author field (``source``, else the first of ``sources``), as matched."""
    main = entry.get("source") if isinstance(entry.get("source"), dict) else None
    if main is None:
        main = next((s for s in entry.get("sources") or [] if isinstance(s, dict)), {})
    return _norm(" ".join(_strings(main.get("author"))[:1]))


def lead_author(entry: dict[str, Any]) -> str:
    """The first author listed on the main source, with their handle if any:
    ``"A (@a), B and C"`` -> ``"A (@a)"``, ``"A et al."`` -> ``"A"``."""
    first = re.split(r"\s*(?:[,;&]|\band\b|\bet al\b\.?)\s*", _main_authors(entry), maxsplit=1)[0]
    return first.strip()


def _name_from_handle(first: str, lead: str, title: str) -> str | None:
    """A one-word lead author's full name, spelled out by their handle and named in the title:
    ``"Ahmad (@TheAhmadOsman)"`` with ``"... (Ahmad Osman)"`` gives ``Ahmad Osman``, ``"sam
    (@SamuelBeek)"`` with ``"... (Samuel Beek)"`` gives ``Samuel Beek``. The handle's capitalised
    words (2 or 3 in a row) must start with the name and be in the title as written; a handle
    in one case (``@ryangrowthh``) spells no name."""
    handle = re.search(r"@(\w+)", lead)
    if not handle or len(first) < 2:
        return None
    parts = re.findall(r"[A-Z][a-z]+", handle.group(1))
    for size in (3, 2):
        for i in range(len(parts) - size + 1):
            words = parts[i:i + size]
            if not words[0].lower().startswith(first.lower()):
                continue
            name = " ".join(words)
            if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", title):
                return name
    return None


def author_tag(entry: dict[str, Any], vocab: Vocabulary | None = None) -> str | None:
    """The lead author's name as a tag, for a podcast episode whose lead author is a person
    who is not in the vocabulary: 2 to 4 capitalised words, no handle (``"Nicolò Tognoni
    (@Nicolo_Tognoni)"`` -> ``"Nicolò Tognoni"``). None for a one-word name (``Ahmad``), an
    organisation (``LangChain``, ``Uber Engineering``, ``The AI Gazette``, an organisation tag's
    name) or a vocabulary tag (a person tag then matches the lead author itself). A one-word
    name whose handle and the title spell it out in full is that full name
    (``_name_from_handle()``: ``"Ahmad (@TheAhmadOsman)"`` -> ``Ahmad Osman``)."""
    vocab = vocab or vocabulary()
    if is_story(entry):
        return None
    lead = lead_author(entry)
    name = _norm(re.sub(r"\([^)]*\)|@\w+", " ", lead)).strip(" .,-")
    words = name.split(" ")
    if len(words) == 1:
        name = _name_from_handle(name, lead, _norm(entry.get("title"))) or name
        words = name.split(" ")
    if not 2 <= len(words) <= 4 or len(name) > MAX_LABEL:
        return None
    if name.isupper() or name.islower():
        name = " ".join(w if w.lower() in _PARTICLES else w[:1].upper() + w[1:].lower() for w in words)
        words = name.split(" ")
    for word in words:
        low = word.lower()
        if low in _ORG_WORDS or low in _NOT_NAME_WORDS or not re.fullmatch(r"[^\W\d_][^\W\d_.'’-]*(?:[.'’-][^\W\d_]*)*\.?", word):
            return None
        if not word[0].isupper() and low not in _PARTICLES:
            return None
    if slug(name) in vocab.labels:
        return None
    for label, phrases, _ in vocab.tags["podcast"]:
        if vocab.kind.get(label) in ("person", "organisation") and any(p.search(lead) for p in phrases):
            return None
    return name


def scores(entry: dict[str, Any], vocab: Vocabulary | None = None) -> list[tuple[str, float, list[str]]]:
    """Every matching tag, best first: (label, score, fields it was found in)."""
    vocab = vocab or vocabulary()
    text = fields(entry)
    scope = "story" if is_story(entry) else "podcast"
    found: dict[str, tuple[float, int, int, list[str]]] = {}  # label -> score, first position, order, fields
    offsets, at = {}, 0
    for name, value in text.items():
        offsets[name] = at
        at += len(value) + 1
    candidates = list(vocab.tags[scope])
    people = {label for label, _, _ in candidates if vocab.kind.get(label) == "person"} if scope == "podcast" else set()
    own = author_tag(entry, vocab)
    if own:
        candidates.append((own, [_phrase(own)], []))
        people.add(own)
    authors, lead = _main_authors(entry), lead_author(entry)
    for order, (label, phrases, implies) in enumerate(candidates):
        score, first, where = 0.0, at, []
        for name, value in text.items():
            for u in vocab.unless.get(label, []):   # "white paper" is not a paper (same offsets)
                value = u.sub(lambda m: " " * len(m.group()), value)
            hits = [m.start() for p in phrases for m in [p.search(value)] if m]
            if hits:
                score += WEIGHTS[name]
                first = min(first, offsets[name] + min(hits))
                where.append(name)
        if label in people and score:
            if any(p.search(lead) for p in phrases) or label == own:
                # The lead author ranks above the people they quote and is never under the
                # minimum; one named in the title already is, and keeps the title's rank.
                score += 0 if "title" in where else AUTHOR_BONUS
                where.append("lead author")
            elif ("title" not in where and _category(entry) != DAILY
                  and not any(p.search(authors) for p in phrases)):
                continue   # a person quoted in passing, not the episode's subject
        if score < max(MIN_SCORE[scope], vocab.min_score.get(label, 0)):
            continue
        if label not in found or (-score, first) < (-found[label][0], found[label][1]):
            found[label] = (score, first, order, where)
        for implied in implies:
            label2 = vocab.label(implied)
            mine = (score - 0.5, first, order, [f"implied by {label}"])
            if label2 not in found or (-mine[0], mine[1]) < (-found[label2][0], found[label2][1]):
                found[label2] = mine
    ranked = sorted(found.items(), key=lambda kv: (-kv[1][0], kv[1][1], kv[1][2]))
    return [(label, score, where) for label, (score, _, _, where) in ranked]


def _category(entry: dict[str, Any]) -> str:
    return entry["category"] if isinstance(entry.get("category"), str) else ""


def fallback(entry: dict[str, Any], vocab: Vocabulary | None = None) -> str:
    """The tag of an entry that has none: its category's (a story's: ``story``), else ``ai``'s."""
    vocab = vocab or vocabulary()
    return (vocab.fallback.get("story" if is_story(entry) else _category(entry))
            or vocab.fallback.get(_category(entry)) or vocab.fallback.get("ai") or "AI")


def _ranked(entry: dict[str, Any], vocab: Vocabulary) -> list[str]:
    """Every matching tag, best first, without the category's redundant ones (unless only
    those match)."""
    ranked = [label for label, _, _ in scores(entry, vocab)]
    skip = {slug(t) for t in vocab.redundant.get(_category(entry), [])}
    return [t for t in ranked if slug(t) not in skip] or ranked


def extract(entry: dict[str, Any], vocab: Vocabulary | None = None) -> list[str]:
    """The entry's tags from its text alone (no override): 1 to ``MAX_TAGS`` labels."""
    vocab = vocab or vocabulary()
    return (_ranked(entry, vocab) or [fallback(entry, vocab)])[:MAX_TAGS]


def parse_override(text: str, vocab: Vocabulary | None = None) -> dict[str, list[str]] | None:
    """A ``tags.txt``: ``{"add": [...], "remove": [...]}``, or None when it names no tag."""
    vocab = vocab or vocabulary()
    add: list[str] = []
    remove: list[str] = []
    for raw in text.splitlines():
        line = re.split(r"(?:^|\s)#", raw, maxsplit=1)[0].strip()   # "C#" is a tag, " # x" a comment
        if not line:
            continue
        sign, rest = (line[0], line[1:]) if line[0] in "+-" else ("+", line)
        label = vocab.label(rest)
        if not slug(label):
            continue
        bucket = add if sign == "+" else remove
        if slug(label) not in {slug(t) for t in bucket}:
            bucket.append(label)
    return {"add": add, "remove": remove} if add or remove else None


def read_override(job: Path, vocab: Vocabulary | None = None) -> dict[str, list[str]] | None:
    """The job's ``tags.txt`` (``parse_override()``), or None when there is none."""
    try:
        text = (job / OVERRIDE_FILE).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return parse_override(text, vocab)


def _valid_override(value: Any) -> dict[str, list[str]] | None:
    if not isinstance(value, dict):
        return None
    lists = [value.get(k) if isinstance(value.get(k), list) else [] for k in ("add", "remove")]
    add, remove = ([t for t in v if isinstance(t, str) and slug(t)] for v in lists)
    return {"add": add, "remove": remove} if add or remove else None


def episode_tags(
    entry: dict[str, Any], override: dict[str, list[str]] | None = None, vocab: Vocabulary | None = None
) -> list[str]:
    """The entry's tags with ``override`` applied: added tags first, then the found ones but
    the removed ones, at most ``MAX_TAGS``. Never empty: when everything is removed, the
    category's fallback (even if that was removed too)."""
    vocab = vocab or vocabulary()
    override = _valid_override(override)
    if not override:
        return extract(entry, vocab)
    removed = {slug(t) for t in override["remove"]}
    out: list[str] = []
    seen: set[str] = set()
    for label in [*(vocab.label(t) for t in override["add"]), *_ranked(entry, vocab)]:
        key = slug(label)
        if key and key not in removed and key not in seen:
            seen.add(key)
            out.append(label)
    return out[:MAX_TAGS] or [fallback(entry, vocab)]


def entry_tags(entry: dict[str, Any], job: Path | None = None, vocab: Vocabulary | None = None) -> dict[str, Any]:
    """``tags`` (and ``tags_override`` when there is one) for an entry. When the job folder is
    here it decides: its ``tags.txt``, or no override without one (deleting the file clears it).
    Elsewhere the entry's own ``tags_override`` is kept."""
    vocab = vocab or vocabulary()
    if job is not None and job.is_dir():
        override = read_override(job, vocab)
    else:
        override = _valid_override(entry.get("tags_override"))
    out: dict[str, Any] = {"tags": episode_tags(entry, override, vocab)}
    if override:
        out["tags_override"] = override
    return out


# ---------- backfill ----------
def _git_common_dir() -> Path:
    try:
        out = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--git-common-dir"],
                             capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    return (REPO / (out or ".git")).resolve()


@contextlib.contextmanager
def _lock():
    """The publisher's lock (publish.py _lock()): never rewrite episodes.json mid-publish."""
    path = _git_common_dir() / "podcast-publish.lock"
    if not path.parent.is_dir():
        yield
        return
    with path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _write_json(path: Path, data: Any) -> None:
    """The same format and atomic write as publish.py's ``_write_json()``."""
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


def backfill(site: Path = SITE, jobs_root: Path | None = None, dry_run: bool = False) -> tuple[bool, list[dict[str, Any]]]:
    """Recompute every entry's ``tags`` (and ``tags_override``); write ``episodes.json`` only
    when one changed, touching nothing else. Returns (changed, the entries that changed)."""
    path = site / INDEX
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("episodes"), list):
        raise ValueError(f"{INDEX} has no episode list")
    vocab = vocabulary()
    changed = []
    for entry in data["episodes"]:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        job = jobs_root / str(entry["id"]) if jobs_root else None
        new = entry_tags(entry, job, vocab)
        before = {k: entry.get(k) for k in ("tags", "tags_override") if k in entry}
        if new != before:
            changed.append({"id": entry["id"], "before": entry.get("tags"), "tags": new["tags"]})
            if "tags_override" not in new:
                entry.pop("tags_override", None)
            entry.update(new)
    if changed and not dry_run:
        _write_json(path, data)
    return bool(changed), changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    fill = sub.add_parser("backfill", help="recompute every entry's tags in docs/episodes.json")
    fill.add_argument("--jobs", type=Path, help="the DropCast jobs folder, for their tags.txt")
    fill.add_argument("--dry-run", action="store_true", help="report the changes, write nothing")
    show = sub.add_parser("show", help="print entries' tags and why")
    show.add_argument("ids", nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command == "backfill":
            with _lock():
                changed, entries = backfill(SITE, args.jobs, args.dry_run)
            print(json.dumps({"changed": changed, "written": changed and not args.dry_run,
                              "entries": entries}, indent=2, ensure_ascii=False))
            return 0
        data = json.loads((SITE / INDEX).read_text(encoding="utf-8"))
        known = {e.get("id"): e for e in data.get("episodes") or [] if isinstance(e, dict)}
        out = []
        for ep_id in args.ids:
            entry = known.get(ep_id)
            if entry is None:
                out.append({"id": ep_id, "error": "not in episodes.json"})
                continue
            out.append({"id": ep_id, "title": entry.get("title"), "tags": entry_tags(entry)["tags"],
                        "scores": [[label, score, where] for label, score, where in scores(entry)]})
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0 if all("error" not in o for o in out) else 1
    except (OSError, ValueError) as exc:
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}), file=sys.stdout)
        return 1


if __name__ == "__main__":
    sys.exit(main())
