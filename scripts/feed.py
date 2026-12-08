#!/usr/bin/env python3
"""Build the RSS feeds that Spotify, YouTube and podcast apps read.

Usage:
    python3 scripts/feed.py build            # rewrite every feed from docs/episodes.json
    python3 scripts/feed.py list             # which episodes each feed holds

Spotify has no upload API: a show hosted elsewhere is submitted once as an RSS feed in
Spotify for Creators (Add a new show -> Find an existing show -> Somewhere else), and
Spotify then checks the feed on its own and adds new episodes (Spotify Podcast Delivery
Specification, "Supply Chain and Playout").

Build Wiz AI Show has its own feed too, ``docs/feed.xml`` (key ``buildwiz``): every English
Build Wiz AI Show episode on the site except those of a category that has its own show
(below), for directories that ingest a feed such as YouTube (Studio -> Create -> New
podcast -> Submit RSS feed). The show is hosted on Spotify for Creators, so this feed must
never be submitted to Spotify: that would make a second show.

Two more shows are made of Build Wiz AI Show episodes, picked by their ``category`` in
``episodes.json`` (podcast #59). Unlike ``docs/feed.xml``, these two feeds ARE meant for
Spotify: each is submitted once as a new show.

- ``docs/marketing/feed.xml`` (key ``marketing``): Marketing in AI Era Show, every English
  Build Wiz AI Show episode with ``category: marketing``.
- ``docs/gazette/feed.xml`` (key ``gazette``): AI Gazette Show, every English Build Wiz AI
  Show episode with ``category: daily`` (AI Daily and the Sunday AI Weekly).

Their episodes are NOT in ``docs/feed.xml`` (podcast #66, past episodes included): that
feed leaves out every category in ``show_categories()``, the ``episode_category`` of every
feed in ``FEEDS``, so a new show feed is left out of it by itself. An entry with ``ai``,
another category or none stays in ``docs/feed.xml``; one without a ``category`` is in
neither show feed (``publish.py`` gives every new entry one).

The stories are one show in three languages, and a Spotify show has one language, so
there is one feed per language (``FEEDS``): ``docs/stories/feed-en.xml``, ``-fr`` and
``-vi``, each with its own title, description and cover. A feed holds every episode of
Once Upon a Time Show in its language, automatically: ``publish.py`` rebuilds the feeds
after every publish, so a new story reaches Spotify with no manual step. An entry with
``"feed": false`` in ``episodes.json`` is left out (an episode removed from a feed is
unpublished on Spotify).

The ``<guid>`` of an episode is its job id, so it never changes. Spotify downloads an
audio file again only when its URL changes, so the enclosure URL carries
``?v=<first 8 hex of the MP3's SHA-256>``: a re-voiced episode keeps its guid and gets
the new audio. The episode audio lives on its media repo's GitHub Pages site (podcast #33,
``https://luongnv.com/<media repo>/<id>.mp3``; before that a GitHub Release asset, #30): an
absolute ``audio`` URL is used as is and its version comes from the entry's
``audio_sha256``, so moving an episode between hosts changes only the URL before ``?v=``
(guid, ``length``, ``type="audio/mpeg"`` and the version stay); a relative ``audio`` path
(before #30) is ``BASE_URL`` + the path, versioned from the local file. ``length`` is the
entry's ``size_bytes``.

A story with an illustration (``image.square`` in ``episodes.json``, the file under
``docs/art/``) gets ``<itunes:image>`` on its item, so podcast apps show the picture as the
episode artwork; the channel keeps the show's cover.

Standard library only. Prints one JSON object. Exit 0 ok, 2 usage error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "docs"
INDEX = "episodes.json"
BASE_URL = "https://luongnv.com/podcast/"
STORY_SHOW = "Once Upon a Time Show"
STORY_FORMATS = ("bedtime-story", "storytelling")
STORY_PAGE = "stories/"

# Shared by every story feed. The owner email is public: Spotify sends its ownership
# code to it when a feed is submitted.
COMMON = {
    "author": "Once Upon a Time Show",
    "owner_name": "Build Wiz AI",
    "owner_email": "buildwizai@gmail.com",
    "category": "Kids & Family",
    "subcategory": "Stories for Kids",
    "explicit": "false",
    "type": "episodic",
}

PODCAST_SHOW = "Build Wiz AI Show"
MARKETING_SHOW = "Marketing in AI Era Show"
GAZETTE_SHOW = "AI Gazette Show"

# One feed per key. A story feed takes its show, page and category from COMMON; the
# Build Wiz AI Show feeds set their own. ``episode_category``, when set, keeps only the
# entries whose ``category`` is that word, and those entries leave ``buildwiz``
# (``show_categories()``, podcast #66). ``page`` is the site page (relative to
# BASE_URL) the channel links to. Descriptions stay under Spotify's 600-character limit
# (tests/test_feed.py checks it).
FEEDS: dict[str, dict[str, str]] = {
    "en": {
        "file": "stories/feed-en.xml",
        "image": "stories/cover-en.jpg",
        "title": "Once Upon a Time Show: Bedtime Stories",
        "description": (
            "Gentle bedtime stories for children, told slowly by a warm narrator. Each "
            "episode retells a classic, public-domain tale (Cinderella, Hansel and Gretel, "
            "King Midas and more) in simple words, with soft music between the scenes and a "
            "calm goodnight at the end. The tales are adapted for bedtime, so nothing is too "
            "scary. Scripts and voices are made with AI, and every episode credits its source "
            "and its music. Also in French and Vietnamese."
        ),
        "source": "Source",
        "made_with": "Written and voiced with AI",
    },
    "fr": {
        "file": "stories/feed-fr.xml",
        "image": "stories/cover-fr.jpg",
        "title": "Once Upon a Time Show : histoires du soir",
        "description": (
            "Des histoires du soir tout en douceur pour les enfants, racontées lentement par "
            "une voix chaleureuse. Chaque épisode reprend un conte classique du domaine public "
            "(Cendrillon, Hansel et Gretel, le roi Midas et d'autres) avec des mots simples, "
            "une petite musique entre les scènes et une bonne nuit tout en calme. Les contes "
            "sont adaptés pour le coucher : rien de trop effrayant. Textes et voix sont créés "
            "avec l'IA, et chaque épisode cite sa source et sa musique. Aussi en anglais et "
            "en vietnamien."
        ),
        "source": "Source",
        "made_with": "Écrit et lu avec l'IA",
    },
    "vi": {
        "file": "stories/feed-vi.xml",
        "image": "stories/cover-vi.jpg",
        "title": "Once Upon a Time Show: Truyện kể trước giờ ngủ",
        "description": (
            "Những câu chuyện nhẹ nhàng trước giờ ngủ cho bé, được kể chậm rãi bằng một giọng "
            "kể ấm áp. Mỗi tập kể lại một truyện cổ kinh điển thuộc phạm vi công cộng (Cô bé "
            "Lọ Lem, Hansel và Gretel, Vua Midas và nhiều truyện khác) bằng lời lẽ đơn giản, "
            "có nhạc nhẹ giữa các cảnh và lời chúc ngủ ngon êm dịu ở cuối. Truyện được kể lại "
            "cho hợp với giờ đi ngủ, không có gì quá đáng sợ. Lời kể và giọng đọc được tạo "
            "bằng AI, và mỗi tập đều ghi rõ nguồn truyện và nhạc. Có cả bản tiếng Anh và "
            "tiếng Pháp."
        ),
        "source": "Nguồn",
        "made_with": "Viết và đọc bằng AI",
    },
    "buildwiz": {
        "lang": "en",
        "show": PODCAST_SHOW,
        "page": "",
        "author": PODCAST_SHOW,
        "category": "Technology",
        "subcategory": "",
        "file": "feed.xml",
        "image": "cover-3000.jpg",
        "title": "Build Wiz AI Show",
        "description": (
            "Big AI ideas, made clear for builders. Each episode takes one source, an "
            "article, a paper, a talk or a post on AI, agents, products or marketing, and "
            "unpacks everything worth knowing: the main ideas, the evidence, the "
            "counterpoints and one concrete thing to try. Hosts Bob and Alice are joined by "
            "recurring guests who bring in outside sources. Every claim is checked against "
            "its source, and every source is credited. Scripts and voices are made with AI."
        ),
        "source": "Source",
        "sources": "Sources",
        "made_with": "Written and voiced with AI",
    },
    # Two shows made of Build Wiz AI Show episodes picked by ``category`` (podcast #59).
    # They are new shows on Spotify; their episodes are left out of ``buildwiz`` (#66).
    "marketing": {
        "lang": "en",
        "show": PODCAST_SHOW,
        "episode_category": "marketing",
        "page": "?tab=marketing",
        "author": MARKETING_SHOW,
        "category": "Business",
        "subcategory": "Marketing",
        "file": "marketing/feed.xml",
        "image": "marketing/cover-3000.jpg",
        "title": MARKETING_SHOW,
        "description": (
            "Growth and marketing ideas, made clear for the AI era. Each episode takes one "
            "source, an article, a study or a talk on marketing, distribution, content or "
            "sales, and unpacks everything worth knowing: the main ideas, the evidence, the "
            "counterpoints and one concrete thing to try. Hosts Bob and Alice are joined by "
            "recurring guests who bring in outside sources. Every claim is checked against "
            "its source, and every source is credited. Scripts and voices are made with AI."
        ),
        "source": "Source",
        "sources": "Sources",
        "made_with": "Written and voiced with AI",
    },
    "gazette": {
        "lang": "en",
        "show": PODCAST_SHOW,
        "episode_category": "daily",
        "page": "?tab=daily",
        "author": GAZETTE_SHOW,
        "category": "News",
        "subcategory": "Tech News",
        "file": "gazette/feed.xml",
        "image": "gazette/cover-3000.jpg",
        "title": GAZETTE_SHOW,
        "description": (
            "The day's AI news, made clear for builders. Every morning from Monday to "
            "Saturday, hosts Bob and Alice walk through the most important AI stories of the "
            "day: models, products, research, policy and money, with why each one matters. On "
            "Sundays, a longer weekly edition sums up the whole week. Every story is checked "
            "against its source, and every source is credited. Scripts and voices are made "
            "with AI."
        ),
        "source": "Source",
        "sources": "Sources",
        "made_with": "Written and voiced with AI",
    },
}


def _meta(key: str) -> dict[str, str]:
    """A feed's settings: its own entries over the story defaults (COMMON)."""
    meta = {"lang": key, "show": STORY_SHOW, "page": STORY_PAGE, **COMMON}
    meta.update(FEEDS[key])
    return meta


# The feed that leaves out every category with its own show feed (podcast #66).
MAIN_FEED = "buildwiz"


def show_categories() -> set[str]:
    """Every ``category`` that has its own show feed: the ``episode_category`` of each feed
    in ``FEEDS`` with ``MAIN_FEED``'s show and language (a show feed in another language
    or of another show takes nothing from it). ``MAIN_FEED`` leaves these episodes out."""
    main = _meta(MAIN_FEED)
    return {
        meta["episode_category"]
        for meta in map(_meta, FEEDS)
        if meta.get("episode_category") and (meta["show"], meta["lang"]) == (main["show"], main["lang"])
    }


NS = {
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "content": "http://purl.org/rss/1.0/modules/content/",
    "atom": "http://www.w3.org/2005/Atom",
    "podcast": "https://podcastindex.org/namespace/1.0",
}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _rfc2822(stamp: str | None, fallback: datetime) -> str:
    """``2026-11-03T07:01:29Z`` -> ``Tue, 03 Nov 2026 07:01:29 +0000``."""
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        when = fallback
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return format_datetime(when.astimezone(timezone.utc))


def _audio_version(site: Path, audio: str) -> str | None:
    digest = hashlib.sha256()
    try:
        with (site / audio).open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
    except OSError:
        return None
    return digest.hexdigest()[:VERSION_HEX]


VERSION_HEX = 8
_SHA256 = re.compile(r"[0-9a-f]{64}")


def is_absolute(audio: Any) -> bool:
    """An absolute https URL (the media site's file, or a release asset), not a path on this site."""
    return isinstance(audio, str) and audio.startswith("https://")


def enclosure_url(ep: dict[str, Any], site: Path = SITE) -> str:
    """The enclosure URL: the entry's absolute ``audio``, else ``BASE_URL`` + the path, plus
    ``?v=`` the first ``VERSION_HEX`` hex of ``audio_sha256`` (else of the local file)."""
    audio = str(ep["audio"])
    url = audio if is_absolute(audio) else BASE_URL + audio
    sha = ep.get("audio_sha256")
    if isinstance(sha, str) and _SHA256.fullmatch(sha.lower()):
        version: str | None = sha.lower()[:VERSION_HEX]
    else:
        version = None if is_absolute(audio) else _audio_version(site, audio)
    return f"{url}?v={version}" if version else url


_ART_PATH = re.compile(r"art/[A-Za-z0-9][A-Za-z0-9._-]*/(?:wide|square|thumb)\.jpg")


def item_image(ep: dict[str, Any], site: Path = SITE) -> str | None:
    """The episode artwork's absolute URL (``BASE_URL`` + the story illustration's
    ``image.square``, a safe ``art/...jpg`` path whose file is on the site), else None.
    No query string: some directories want the artwork URL to end in ``.jpg``."""
    image = ep.get("image")
    square = image.get("square") if isinstance(image, dict) else None
    if not isinstance(square, str) or not _ART_PATH.fullmatch(square) or ".." in square:
        return None
    if not (site / square).is_file():
        return None
    return BASE_URL + square


def is_story(ep: dict[str, Any]) -> bool:
    if ep.get("show"):
        return ep.get("show") == STORY_SHOW
    return ep.get("format") in STORY_FORMATS


def show_of(ep: dict[str, Any]) -> str:
    return STORY_SHOW if is_story(ep) else PODCAST_SHOW


def feed_episodes(index: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """The episodes of one feed (a show in one language, and one ``category`` when the
    feed sets ``episode_category``; ``MAIN_FEED`` without the ``show_categories()``),
    newest first."""
    meta = _meta(key)
    lang = meta["lang"]
    category = meta.get("episode_category")
    # A tuple, not a set: ``in`` compares with ``==``, so an odd ``category`` (a list) never raises.
    excluded = tuple(show_categories()) if key == MAIN_FEED else ()
    chosen = [
        e
        for e in index.get("episodes") or []
        if isinstance(e, dict)
        and e.get("id")
        and e.get("audio")
        and show_of(e) == meta["show"]
        and (e.get("language") or "en") == lang
        and (category is None or e.get("category") == category)
        and e.get("category") not in excluded
        and e.get("feed") is not False
    ]
    return sorted(chosen, key=lambda e: e.get("published") or "", reverse=True)


def _notes(ep: dict[str, Any], words: dict[str, str]) -> tuple[str, str]:
    """Plain-text and HTML show notes: summary, source credit, music credit, AI note."""
    lines = [str(line) for line in ep.get("summary") or [] if line]
    many = [s for s in ep.get("sources") or [] if isinstance(s, dict)]
    if len(many) > 1 and words.get("sources"):
        return _notes_sources(lines, many, ep, words)
    source = ep.get("source") or {}
    url = source.get("url") if str(source.get("url") or "").startswith(("http://", "https://")) else None
    credit = None
    if source.get("title") or url:
        by = f", {source['author']}" if source.get("author") else ""
        credit = f"{words['source']}: {source.get('title') or url}{by}"
    music = str(ep.get("music_credit") or "").strip()
    voices = str(ep.get("voices") or "").strip()
    made = f"{words['made_with']} ({voices})." if voices else f"{words['made_with']}."

    plain = list(lines)
    html = [f"<p>{escape(line)}</p>" for line in lines]
    if credit:
        plain.append(f"{credit} ({url})" if url else credit)
        html.append(
            f'<p>{escape(credit)}: <a href="{escape(url)}">{escape(url)}</a></p>'
            if url
            else f"<p>{escape(credit)}</p>"
        )
    if music:
        plain.append(music)
        html.append(f"<p>{escape(music)}</p>")
    plain.append(made)
    html.append(f"<p>{escape(made)}</p>")
    return "\n\n".join(plain), "".join(html)


def _link(source: dict[str, Any]) -> str | None:
    url = str(source.get("url") or "")
    return url if url.startswith(("http://", "https://")) else None


def _notes_sources(
    lines: list[str], sources: list[dict[str, Any]], ep: dict[str, Any], words: dict[str, str]
) -> tuple[str, str]:
    """Show notes of an episode with several sources: one credit line per source."""
    plain, html = list(lines), [f"<p>{escape(line)}</p>" for line in lines]
    credits_plain, credits_html = [], []
    for source in sources:
        name = str(source.get("title") or _link(source) or "").strip()
        if not name:
            continue
        by = f", {source['author']}" if source.get("author") else ""
        url = _link(source)
        credits_plain.append(f"- {name}{by}" + (f" ({url})" if url else ""))
        credits_html.append(
            f'<li>{escape(name + by)}: <a href="{escape(url)}">{escape(url)}</a></li>'
            if url
            else f"<li>{escape(name + by)}</li>"
        )
    if credits_plain:
        plain.append(f"{words['sources']}:\n" + "\n".join(credits_plain))
        html.append(f"<p>{escape(words['sources'])}:</p><ul>{''.join(credits_html)}</ul>")
    voices = str(ep.get("voices") or "").strip()
    made = f"{words['made_with']} ({voices})." if voices else f"{words['made_with']}."
    plain.append(made)
    html.append(f"<p>{escape(made)}</p>")
    return "\n\n".join(plain), "".join(html)


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def render_feed(index: dict[str, Any], key: str, site: Path = SITE, now: datetime | None = None) -> str:
    """One feed as an RSS 2.0 string (UTF-8, iTunes/Spotify tags)."""
    now = now or datetime.now(timezone.utc)
    meta = _meta(key)
    lang = meta["lang"]
    page = BASE_URL + meta["page"]
    image = BASE_URL + meta["image"]
    ns = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<rss version="2.0" {ns}>',
        "<channel>",
        f"  <title>{escape(meta['title'])}</title>",
        f"  <link>{escape(page)}</link>",
        f'  <atom:link href={quoteattr(BASE_URL + meta["file"])} rel="self" type="application/rss+xml"/>',
        f"  <description>{escape(meta['description'])}</description>",
        f"  <itunes:summary>{escape(meta['description'])}</itunes:summary>",
        f"  <language>{lang}</language>",
        f"  <lastBuildDate>{format_datetime(now.astimezone(timezone.utc))}</lastBuildDate>",
        f"  <itunes:author>{escape(meta['author'])}</itunes:author>",
        "  <itunes:owner>",
        f"    <itunes:name>{escape(meta['owner_name'])}</itunes:name>",
        f"    <itunes:email>{escape(meta['owner_email'])}</itunes:email>",
        "  </itunes:owner>",
        f"  <itunes:image href={quoteattr(image)}/>",
        "  <image>",
        f"    <url>{escape(image)}</url>",
        f"    <title>{escape(meta['title'])}</title>",
        f"    <link>{escape(page)}</link>",
        "  </image>",
    ]
    if meta["subcategory"]:
        out += [
            f"  <itunes:category text={quoteattr(meta['category'])}>",
            f"    <itunes:category text={quoteattr(meta['subcategory'])}/>",
            "  </itunes:category>",
        ]
    else:
        out.append(f"  <itunes:category text={quoteattr(meta['category'])}/>")
    out += [
        f"  <itunes:explicit>{meta['explicit']}</itunes:explicit>",
        f"  <itunes:type>{meta['type']}</itunes:type>",
    ]
    for ep in feed_episodes(index, key):
        audio = enclosure_url(ep, site)
        plain, html = _notes(ep, meta)
        out += [
            "  <item>",
            f'    <guid isPermaLink="false">{escape(str(ep["id"]))}</guid>',
            f"    <title>{escape(str(ep.get('title') or ep['id']))}</title>",
            f"    <link>{escape(page + '#' + str(ep['id']))}</link>",
            f"    <description>{escape(plain)}</description>",
            f"    <content:encoded>{_cdata(html)}</content:encoded>",
            f"    <pubDate>{_rfc2822(ep.get('published'), now)}</pubDate>",
            f'    <enclosure url={quoteattr(audio)} length="{int(ep.get("size_bytes") or 0)}"'
            ' type="audio/mpeg"/>',
            f"    <itunes:duration>{round(float(ep.get('duration_s') or 0))}</itunes:duration>",
            f"    <itunes:explicit>{meta['explicit']}</itunes:explicit>",
            "    <itunes:episodeType>full</itunes:episodeType>",
        ]
        artwork = item_image(ep, site)
        if artwork:
            # The story's illustration as the episode's artwork (Apple Podcasts, Spotify).
            out.append(f"    <itunes:image href={quoteattr(artwork)}/>")
        if ep.get("transcript"):
            out.append(
                f"    <podcast:transcript url={quoteattr(BASE_URL + str(ep['transcript']))}"
                ' type="text/vtt"/>'
            )
        out.append("  </item>")
    out += ["</channel>", "</rss>", ""]
    return "\n".join(out)


def _strip(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if "<lastBuildDate>" not in line)


def write_feeds(site: Path = SITE, now: datetime | None = None) -> list[Path]:
    """Rewrite every feed from ``episodes.json``; returns the files whose content changed.

    ``lastBuildDate`` alone never counts as a change, so a rebuild with nothing new
    leaves the files (and git) untouched.
    """
    index = _read_json(site / INDEX) or {}
    changed: list[Path] = []
    for key, meta in FEEDS.items():
        path = site / meta["file"]
        new = render_feed(index, key, site, now)
        try:
            old = path.read_text(encoding="utf-8")
        except OSError:
            old = None
        if old is not None and _strip(old) == _strip(new):
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(new, encoding="utf-8")
        changed.append(path)
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build", help="rewrite every feed from docs/episodes.json")
    sub.add_parser("list", help="the episodes each feed holds")
    args = parser.parse_args(argv)

    report: dict[str, Any] = {"command": args.command}
    if args.command == "build":
        report["changed"] = [str(p.relative_to(REPO)) for p in write_feeds(SITE)]
    index = _read_json(SITE / INDEX) or {}
    report["feeds"] = {
        key: {
            "url": BASE_URL + meta["file"],
            "episodes": [
                {"id": e["id"], "title": e.get("title")} for e in feed_episodes(index, key)
            ],
        }
        for key, meta in FEEDS.items()
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
