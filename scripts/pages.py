#!/usr/bin/env python3
"""Write one static page per episode and the sitemap (DropCast #163), for search engines.

Usage:
    python3 scripts/pages.py build            # rewrite every page and docs/sitemap.xml

The show pages are single pages with ``#<id>`` links, which give crawlers no episode of
their own. So each episode in ``docs/episodes.json`` also gets
``docs/episodes/<id>/index.html``: title ``<Title> | <Show>``, ``<meta name="description">``
= the description's hook (its first paragraph), a canonical URL, Open Graph and Twitter
tags with the show's cover, ``PodcastEpisode`` JSON-LD, the audio player (the entry's
``audio``: its media site URL or release asset URL, or the page's own ``episode.mp3`` for a relative path), the full
description, the download link, a Share button (podcast #43: the share sheet, else the
page's URL copied) and a link back to ``#<id>`` on the page that lists it (a story's
language page, ``stories/<lang>/``, podcast #35; a Build Wiz AI Show episode's show page by
its category, ``ai/``, ``marketing/`` or ``gazette/``, podcast #62, whose name, cover and
accent the page then uses). A story in several languages links its other versions
(``hreflang``). ``docs/sitemap.xml`` lists the show hub (``""``), the three show pages, the
stories' language chooser (``stories/``), the three story language pages and every episode
page.

A story with an illustration (``image`` in ``episodes.json``, its files under ``docs/art/``)
shows the wide picture at the top of its page, uses it for ``og:image``/``twitter:image``
(``summary_large_image``) and the square one for the JSON-LD ``image``. Without one the page
is exactly as before.

The episode's ``transcript.vtt`` next to its page (copied there by ``publish.py``) is also
written into the page as plain text (podcast #51, for search engines and AI answer engines):
under a collapsed ``<details>`` "Transcript" heading in the page's language, one paragraph per
run of lines by the same speaker, the speaker's name in bold (a generic role such as
``Narrator`` in the page's language, ``ROLE_NAMES``), no timestamps
(``transcript_paragraphs()``). A page without that file has no transcript block. Every page
also has Copy title and Copy description buttons (podcast #50) after Share, and its ``tags``
(podcast #69) under the title as links to its show page filtered by each one
(``<show page>?tag=<slug>``, the slug of ``tag_slug()``).

A story's page is in the story's language (podcast #38): every word around the episode's
own text comes from ``UI``, French or Vietnamese for a story listed on those pages. Every
Build Wiz AI Show page, and every English story page, is in English, word for word as
before. ``<html lang>`` is the episode's own language, as before (so a Vietnamese Build Wiz
AI Show episode keeps ``lang="vi"`` around the English words).

``publish.py`` rebuilds them after every publish (and with ``--backfill``), so they always
follow ``episodes.json``. A file is rewritten only when its bytes change, and nothing
depends on the clock, so a rebuild with no new episode changes nothing.

Standard library only. Prints one JSON object. Exit 0 ok, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from html import escape, unescape
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "docs"
INDEX = "episodes.json"
BASE_URL = "https://luongnv.com/podcast/"
BUILD_SHOW = "Build Wiz AI Show"
STORY_SHOW = "Once Upon a Time Show"
STORY_FORMATS = ("bedtime-story", "storytelling")
GA_ID = "G-FZV5YX8YPT"
MARKETING_SHOW = "Marketing in AI Era Show"
GAZETTE_SHOW = "AI Gazette Show"
# A show's page lists its episodes; the stories have one page per language (podcast #35),
# under the chooser ``stories/`` (``STORY_CHOOSER``). Build Wiz AI Show's episodes are listed
# on three show pages by their ``category`` (podcast #62, ``PAGE_SHOWS``), under the hub
# (``HUB``): the same split as site.js's showKeyOf() and SHOWS.
SHOWS = {
    BUILD_SHOW: {"page": "ai/", "cover": "cover.jpg", "accent": "#22C55E"},
    STORY_SHOW: {"page": "stories/{lang}/", "cover": "stories/cover-{lang}.jpg", "accent": "#F2C46D"},
}
PAGE_SHOWS = {
    "ai": {"name": BUILD_SHOW, **SHOWS[BUILD_SHOW]},
    "marketing": {"name": MARKETING_SHOW, "page": "marketing/", "cover": "marketing/cover-3000.jpg", "accent": "#F59E0B"},
    "gazette": {"name": GAZETTE_SHOW, "page": "gazette/", "cover": "gazette/cover-3000.jpg", "accent": "#38BDF8"},
}
# The category that puts a Build Wiz AI Show episode on another show's page; any other
# (ai, others, none) is on its own page (``ai``).
CATEGORY_SHOWS = {"marketing": "marketing", "daily": "gazette"}
HUB = ""
STORY_CHOOSER = "stories/"
LANG_NAMES = {"en": "English", "fr": "Français", "vi": "Tiếng Việt"}
# The story languages with a page of their own; a story in any other language is listed on
# the English page (as its audio goes to the English stories repo). site.js: STORY_LANGS.
STORY_LANGS = tuple(LANG_NAMES)
LOCALES = {"en": "en_US", "fr": "fr_FR", "vi": "vi_VN"}
# The words of an episode page (podcast #38). A story's page is in its language (the one of
# the page that lists it, ``story_lang()``); every Build Wiz AI Show page is in English,
# whatever its language, word for word as before. The English is the text the pages always
# had. The French and Vietnamese speak of stories ("histoire", "truyện") like the story
# pages; "download", "transcript", "based on ... by", "min", "illustration" and the Share
# button's words (podcast #43) are the words of site.js's TEXT (docs/site.js:20), and the
# footer follows the story pages' own footer. French puts a no-break space (\u00a0) before
# ":" and in "7 min", as in site.js. The show's name is a name and stays as it is, as on
# the story pages.
UI = {
    "en": {
        "listen": "Listen on {show}",
        "download": "Download MP3",
        "transcript": "Transcript",
        "speaker": "{name}:",
        "also_in": "Also in: ",
        "based_on": "Based on ",
        "by": " by ",
        "min": "{n} min",
        "illustration": "Illustration: {title}",
        "share": "Share",
        "link_copied": "Link copied",
        "copy_failed": "Copy failed",
        "copy_title": "Copy title",
        "title_copied": "Copied",
        "copy_desc": "Copy description",
        "desc_copied": "Copied",
        "tags": "Tags",
        "footer": "AI-voiced episode made with DropCast. Voices are synthetic; each episode credits its source.",
    },
    "fr": {
        "listen": "Écouter sur {show}",
        "download": "Télécharger le MP3",
        "transcript": "Transcription",
        "speaker": "{name}\u00a0:",
        "also_in": "Également disponible en\u00a0: ",
        "based_on": "D’après ",
        "by": ", de ",
        "min": "{n}\u00a0min",
        "illustration": "Illustration\u00a0: {title}",
        "share": "Partager",
        "link_copied": "Lien copié",
        "copy_failed": "Échec de la copie",
        "copy_title": "Copier le titre",
        "title_copied": "Copié",
        "copy_desc": "Copier la description",
        "desc_copied": "Copiée",
        "tags": "Thèmes",
        "footer": "Histoire réalisée avec DropCast et lue par une voix de synthèse. "
        "Chaque histoire cite le texte dont elle s’inspire.",
    },
    "vi": {
        "listen": "Nghe trên {show}",
        "download": "Tải MP3",
        "transcript": "Lời kể",
        "speaker": "{name}:",
        "also_in": "Truyện này còn có bản: ",
        "based_on": "Dựa theo ",
        "by": " của ",
        "min": "{n} phút",
        "illustration": "Hình minh họa: {title}",
        "share": "Chia sẻ",
        "link_copied": "Đã sao chép liên kết",
        "copy_failed": "Không sao chép được",
        "copy_title": "Sao chép tiêu đề",
        "title_copied": "Đã sao chép",
        "copy_desc": "Sao chép mô tả",
        "desc_copied": "Đã sao chép",
        "tags": "Chủ đề",
        "footer": "Truyện này được làm bằng DropCast và kể bằng giọng đọc nhân tạo. Mỗi truyện đều ghi nguồn văn bản gốc.",
    },
}
# A transcript's generic role names (a voice tag such as ``<v Narrator>``), in the words of the
# page's language; a real name (Bob, Le roi Midas) is shown as it is (podcast #51 review).
ROLE_NAMES = {
    "fr": {"narrator": "Narratrice", "character": "Personnage"},
    "vi": {"narrator": "Người kể chuyện", "character": "Nhân vật"},
}
# The Share button (podcast #43, #45). A click opens the panel of X and LinkedIn drafts that
# docs/share.js builds from the episode's own entry (``window.PodcastShare``, the same file
# the list pages load), under the page's buttons. Its "More…" button does what Share did in
# #43, the same as site.js's shareEpisode(): the device's share sheet where navigator.share
# exists (title and the page's URL, nothing else; a cancelled sheet does nothing), else the URL
# copied (Clipboard API, else a hidden text area and execCommand) with a short confirmation.
# Without share.js the button does that itself. GA4's episode_share goes through the page's
# own gtag, guarded, only on an action, with its method (x, linkedin, copy, share_sheet). The
# button stays hidden until this script runs, so a page without JavaScript shows no dead
# button. ``SHARE`` is the JSON from ``share_data()``.
SHARE_SCRIPT = """\
(() => {
  const S = SHARE;
  const btn = document.getElementById("share");
  const label = btn.querySelector("span");
  const track = (method) => {
    try { if (typeof window.gtag === "function") window.gtag("event", "episode_share", Object.assign({}, S.params, { method })); } catch (e) { /* never breaks the page */ }
  };
  const copy = async (text) => {
    try {
      if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true; }
    } catch (e) { /* fall back */ }
    const back = document.activeElement || btn;
    const ta = document.createElement("textarea");
    ta.value = text; ta.readOnly = true; ta.tabIndex = -1; ta.setAttribute("aria-hidden", "true");
    ta.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;";
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    if (back && typeof back.focus === "function") back.focus({ preventScroll: true });
    return ok;
  };
  const more = async (b, l, rest) => {
    if (b._busy) return;
    b._busy = true;
    try {
      const data = { title: S.title, url: S.url };
      if (typeof navigator.share === "function" && (typeof navigator.canShare !== "function" || navigator.canShare(data))) {
        try { await navigator.share(data); track("share_sheet"); return; }
        catch (err) { if (err && err.name === "AbortError") return; }
      }
      const ok = await copy(S.url);
      l.textContent = ok ? S.copied : S.failed;
      b.classList.toggle("is-done", ok);
      if (ok) track("copy");
      clearTimeout(b._t);
      b._t = setTimeout(() => { l.textContent = rest; b.classList.remove("is-done"); }, 1800);
    } finally {
      b._busy = false;
    }
  };
  // Copy title / Copy description (podcast #50): the exact text from the button's data-text,
  // the button's own words while it shows the result, as on the list pages.
  document.querySelectorAll("button[data-copy]").forEach((b) => {
    const l = b.querySelector("span");
    const rest = l.textContent;
    b.addEventListener("click", async () => {
      const ok = await copy(b.getAttribute("data-text") || "");
      l.textContent = ok ? b.getAttribute("data-done") : S.failed;
      b.classList.toggle("is-done", ok);
      if (ok) { try { if (typeof window.gtag === "function") window.gtag("event", b.getAttribute("data-copy") + "_copy", S.params); } catch (e) { /* never breaks the page */ } }
      clearTimeout(b._t);
      b._t = setTimeout(() => { l.textContent = rest; b.classList.remove("is-done"); }, 1800);
    });
    b.hidden = false;
  });
  btn.addEventListener("click", () => {
    const P = window.PodcastShare;
    if (P && typeof P.toggle === "function") P.toggle({ ep: S.ep, url: S.url, lang: S.lang, button: btn, after: btn.parentNode, track, copy, more });
    else return more(btn, label, S.label);
  });
  btn.hidden = false;
})();"""
# The version of docs/share.js the episode pages load (``share.js?v=``): the list pages'
# site.js/site.css/share.js version, bumped with them (a test keeps them in step).
ASSET_VERSION = "202611130200"
# The entry's fields the drafts are written from (docs/share.js drafts()).
DRAFT_FIELDS = ("id", "title", "summary", "description", "format", "show", "language", "category")
DRAFT_SOURCE_FIELDS = ("title", "author", "url", "kind")
SITEMAP = "sitemap.xml"
MAX_TAGS = 6
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def tag_slug(label: Any) -> str:
    """A tag's URL form (podcast #69), the same as scripts/tags.py slug() and site.js tagSlug():
    lower case, accents dropped, every run of other characters one hyphen."""
    text = unicodedata.normalize("NFKD", str(label or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def tags_of(ep: dict[str, Any]) -> list[tuple[str, str]]:
    """The entry's tags as (label, slug), at most ``MAX_TAGS``, each once."""
    out: list[tuple[str, str]] = []
    for label in ep.get("tags") if isinstance(ep.get("tags"), list) else []:
        slug = tag_slug(label) if isinstance(label, str) else ""
        if slug and slug not in {s for _, s in out}:
            out.append((label.strip(), slug))
    return out[:MAX_TAGS]


def show_of(ep: dict[str, Any]) -> str:
    """The same routing as publish.py and site.js: a story format is always a story."""
    if ep.get("format") in STORY_FORMATS or ep.get("show") == STORY_SHOW:
        return STORY_SHOW
    return BUILD_SHOW


def _lang(ep: dict[str, Any]) -> str:
    lang = str(ep.get("language") or "en").strip().lower().split("-")[0].split("_")[0]
    return lang if re.fullmatch(r"[a-z]{2,3}", lang) else "en"


def story_lang(ep: dict[str, Any]) -> str:
    """The language page that lists a story: its own language when it has one, else English."""
    lang = _lang(ep)
    return lang if lang in STORY_LANGS else "en"


def show_key(ep: dict[str, Any]) -> str:
    """The show page that lists the episode (podcast #62): ``stories`` for a story, else the
    ``PAGE_SHOWS`` key of its ``category`` (``marketing``, ``gazette``, or ``ai``)."""
    if show_of(ep) == STORY_SHOW:
        return "stories"
    category = ep.get("category")
    return CATEGORY_SHOWS.get(category, "ai") if isinstance(category, str) else "ai"


def show_page(ep: dict[str, Any]) -> str:
    """The page (relative to the site root) that lists the episode: ``stories/<lang>/`` for a
    story, else its show page (``ai/``, ``marketing/`` or ``gazette/``)."""
    if show_of(ep) == STORY_SHOW:
        return SHOWS[STORY_SHOW]["page"].format(lang=story_lang(ep))
    return PAGE_SHOWS[show_key(ep)]["page"]


def show_name(ep: dict[str, Any]) -> str:
    """The name of the show whose page lists the episode: the page's link, title and series."""
    return STORY_SHOW if show_of(ep) == STORY_SHOW else PAGE_SHOWS[show_key(ep)]["name"]


def show_accent(ep: dict[str, Any]) -> str:
    return SHOWS[STORY_SHOW]["accent"] if show_of(ep) == STORY_SHOW else PAGE_SHOWS[show_key(ep)]["accent"]


def ui_of(ep: dict[str, Any]) -> dict[str, str]:
    """The words of the episode's page (``UI``): its story language's for a story, English
    for Build Wiz AI Show."""
    return UI[story_lang(ep) if show_of(ep) == STORY_SHOW else "en"]


def _hook(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().split("\n\n", 1)[0]).strip()


def _web_url(value: Any) -> str | None:
    url = value.strip() if isinstance(value, str) else ""
    return url if re.match(r"https?://[^/\s]", url, re.IGNORECASE) else None


def page_path(ep_id: str) -> str:
    return f"episodes/{ep_id}/"


def page_url(ep_id: str) -> str:
    return BASE_URL + page_path(ep_id)


def cover_url(ep: dict[str, Any], site: Path = SITE) -> str:
    """The cover of the show whose page lists the episode (a story's in its language when there
    is one, else the English one)."""
    if show_of(ep) != STORY_SHOW:
        return BASE_URL + PAGE_SHOWS[show_key(ep)]["cover"]
    cover = SHOWS[STORY_SHOW]["cover"].format(lang=_lang(ep))
    if not (site / cover).is_file():
        cover = SHOWS[STORY_SHOW]["cover"].format(lang="en")
    return BASE_URL + cover


_ART_PATH = re.compile(r"art/[A-Za-z0-9][A-Za-z0-9._-]*/(?:wide|square|thumb)\.jpg")


def art_of(ep: dict[str, Any], site: Path = SITE) -> dict[str, str] | None:
    """The story illustration of an episode (``image`` in episodes.json) when its wide and
    square files are on the site: ``wide``/``square`` absolute URLs, ``wide_rel`` (from the
    episode page) and ``alt``; else None."""
    image = ep.get("image")
    if not isinstance(image, dict):
        return None
    paths = {k: image.get(k) for k in ("wide", "square")}
    for path in paths.values():
        if not isinstance(path, str) or not _ART_PATH.fullmatch(path) or ".." in path:
            return None
        if not (site / path).is_file():
            return None
    alt = image.get("alt") if isinstance(image.get("alt"), str) and image["alt"].strip() else None
    title = str(ep.get("title") or ep.get("id") or "")
    return {
        "wide": BASE_URL + str(paths["wide"]),
        "square": BASE_URL + str(paths["square"]),
        "wide_rel": "../../" + str(paths["wide"]),
        "alt": re.sub(r"\s+", " ", alt).strip() if alt else ui_of(ep)["illustration"].format(title=title),
    }


def _iso_duration(seconds: Any) -> str | None:
    try:
        s = int(round(float(seconds)))
    except (TypeError, ValueError):
        return None
    h, rest = divmod(max(0, s), 3600)
    m, s = divmod(rest, 60)
    return "PT" + (f"{h}H" if h else "") + (f"{m}M" if m or h else "") + f"{s}S"


def _minutes(seconds: Any, unit: str = UI["en"]["min"]) -> str:
    try:
        return unit.format(n=max(1, round(float(seconds) / 60)))
    except (TypeError, ValueError):
        return ""


def _json_ld(data: dict[str, Any], indent: int | None = 1) -> str:
    # "<" escaped so a title can never close the script element.
    text = json.dumps(data, ensure_ascii=False, indent=indent)
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def share_data(ep: dict[str, Any]) -> dict[str, Any]:
    """What the episode page's Share button needs (podcast #43, #45): the page's own URL, the
    title, the button's words and the page's language (the panel's words), the GA4 parameters
    every site.js event carries (``epParams()``) and the entry's fields the drafts are written
    from (``ep``)."""
    ui = ui_of(ep)
    title = str(ep.get("title") or ep.get("id"))
    params: dict[str, Any] = {
        "episode_id": str(ep["id"]),
        "episode_title": title[:100],
        "show": show_of(ep),
        "episode_language": _lang(ep),
    }
    group = ep.get("story_group").strip() if isinstance(ep.get("story_group"), str) else ""
    if group:
        params["story_group"] = group
    if isinstance(ep.get("category"), str) and ep["category"]:
        params["category"] = ep["category"]
    draft: dict[str, Any] = {k: ep[k] for k in DRAFT_FIELDS if ep.get(k) is not None}
    if isinstance(ep.get("source"), dict):
        src = {k: ep["source"][k] for k in DRAFT_SOURCE_FIELDS if ep["source"].get(k) is not None}
        if "url" in src and not _web_url(src["url"]):
            del src["url"]  # only a web address (it tells an X post apart)
        draft["source"] = src
    return {
        "url": page_url(str(ep["id"])),
        "title": title,
        "label": ui["share"],
        "copied": ui["link_copied"],
        "failed": ui["copy_failed"],
        "lang": story_lang(ep) if show_of(ep) == STORY_SHOW else "en",
        "params": params,
        "ep": draft,
    }


def versions_of(ep: dict[str, Any], episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The other language versions of a story (same ``story_group``), one per language."""
    group = ep.get("story_group")
    if not isinstance(group, str) or not group.strip():
        return []
    seen = {_lang(ep)}
    out = []
    for other in episodes:
        if other is ep or other.get("story_group") != group or _lang(other) in seen:
            continue
        if not _SAFE_ID.fullmatch(str(other.get("id") or "")):
            continue
        seen.add(_lang(other))
        out.append(other)
    return sorted(out, key=lambda o: list(LANG_NAMES).index(_lang(o)) if _lang(o) in LANG_NAMES else 9)


TRANSCRIPT = "transcript.vtt"
PARAGRAPH_CHARS = 600  # a speaker's run starts a new paragraph after this many characters
_VOICE = re.compile(r"<v(?:\.[^\s>]*)?\s+([^>]*)>")
_PREFIX = re.compile(r"^([^:<>\n]{1,40}):\s+(.+)$", re.DOTALL)
_TAG = re.compile(r"</?[^>]*>")


def _cue_text(text: str) -> str:
    """A cue's payload as plain text: tags dropped, WebVTT's entities read, spaces collapsed."""
    return re.sub(r"\s+", " ", unescape(_TAG.sub("", text))).strip()


def _voice_spans(payload: str) -> list[tuple[str, str]]:
    """A cue's ``(speaker, raw text)`` per voice span: each ``<v Name>`` starts its own, so a
    cue with two voices gives two speakers and ``<i><v Carol>...`` keeps Carol. Text before the
    first voice tag (other than formatting tags) has no speaker."""
    found = list(_VOICE.finditer(payload))
    spans = []
    if _cue_text(payload[: found[0].start()]):
        spans.append(("", payload[: found[0].start()]))
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(payload)
        spans.append((_cue_text(m.group(1)), payload[m.end() : end]))
    return spans


def _speaker_prefix(text: str, speakers: tuple[str, ...]) -> tuple[str, str] | None:
    """``(name, rest)`` for a ``Name: ...`` line whose name is one or two capitalised words and a
    known speaker of the episode (its hosts or guests); else None, so ``Note: ...`` stays text."""
    m = _PREFIX.match(text)
    if not m:
        return None
    name = m.group(1).strip()
    words = name.split()
    if not 1 <= len(words) <= 2 or not all(w[0].isupper() for w in words):
        return None
    return (name, m.group(2)) if name in speakers else None


def transcript_cues(vtt: str, speakers: tuple[str, ...] | list[str] = ()) -> list[tuple[str, str]]:
    """``(speaker, text)`` per voice span of a WebVTT file, in order, without timestamps.

    The speaker is the voice tag (``<v Bob>``, as DropCast writes them; every ``<v>`` span of a
    cue is its own) or, in a file with no voice tag at all, a ``Name:`` prefix naming one of the
    episode's ``speakers``; else ``""``. Header, NOTE, STYLE and REGION blocks and empty cues are
    skipped."""
    blocks = re.split(r"\n[ \t]*\n", vtt.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff"))
    payloads = []
    for block in blocks:
        lines = block.strip("\n").split("\n")
        at = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if at is None:
            continue  # WEBVTT header, NOTE, STYLE, REGION
        payload = "\n".join(lines[at + 1 :]).strip()
        if payload:
            payloads.append(payload)
    voiced = any(_VOICE.search(p) for p in payloads)
    known = tuple(str(n).strip() for n in speakers if isinstance(n, str) and n.strip())
    cues = []
    for payload in payloads:
        if _VOICE.search(payload):
            spans = [(who, _cue_text(raw)) for who, raw in _voice_spans(payload)]
        else:
            text = _cue_text(payload)
            prefix = None if voiced else _speaker_prefix(text, known)
            spans = [prefix] if prefix else [("", text)]
        cues += [(who, text) for who, text in spans if text]
    return cues


def transcript_paragraphs(vtt: str, speakers: tuple[str, ...] | list[str] = ()) -> list[tuple[str, str]]:
    """The cues joined into paragraphs: consecutive cues of the same speaker (or of no
    speaker) become one ``(speaker, text)``. A long run (a story's narrator) is cut at a cue
    boundary once a paragraph reaches ``PARAGRAPH_CHARS``; the next paragraph keeps the
    speaker, and the page names the speaker only when it changes."""
    out: list[tuple[str, str]] = []
    for who, text in transcript_cues(vtt, speakers):
        if out and out[-1][0] == who and len(out[-1][1]) < PARAGRAPH_CHARS:
            out[-1] = (who, out[-1][1] + " " + text)
        else:
            out.append((who, text))
    return out


def transcript_html(paragraphs: list[tuple[str, str]], ui: dict[str, str]) -> list[str]:
    """The page's transcript block (podcast #51): a collapsed ``<details>`` whose text is in
    the HTML (crawlers read it), every name and line escaped."""
    if not paragraphs:
        return []
    e = lambda v: escape(str(v), quote=False)  # noqa: E731  (text only, never an attribute)
    lines = ['  <details class="transcript" id="transcript">', f"    <summary>{e(ui['transcript'])}</summary>"]
    last = None
    for who, text in paragraphs:
        name = f"<strong>{e(ui['speaker'].format(name=who))}</strong> " if who and who != last else ""
        lines.append(f"    <p>{name}{e(text)}</p>")
        last = who
    lines.append("  </details>")
    return lines


def speakers_of(ep: dict[str, Any]) -> tuple[str, ...]:
    """The episode's named speakers (``hosts`` and ``guests`` in episodes.json)."""
    names = [h for h in ep.get("hosts") or [] if isinstance(h, str)]
    names += [g.get("name") for g in ep.get("guests") or [] if isinstance(g, dict) and isinstance(g.get("name"), str)]
    return tuple(n.strip() for n in names if n.strip())


def role_name(who: str, lang: str) -> str:
    """A generic role name (``Narrator``) in the page's language (``ROLE_NAMES``); a real name as
    it is."""
    return ROLE_NAMES.get(lang, {}).get(who.strip().casefold(), who)


def read_transcript(ep_id: str, site: Path = SITE, speakers: tuple[str, ...] | list[str] = ()) -> list[tuple[str, str]]:
    """The paragraphs of ``docs/episodes/<id>/transcript.vtt``; ``[]`` when there is none."""
    path = site / page_path(ep_id) / TRANSCRIPT
    try:
        return transcript_paragraphs(path.read_text(encoding="utf-8"), speakers)
    except (OSError, UnicodeDecodeError):
        return []


def render_page(ep: dict[str, Any], episodes: list[dict[str, Any]], site: Path = SITE) -> str:
    """The static page of one episode (``docs/episodes/<id>/index.html``)."""
    ep_id = str(ep["id"])
    show = show_name(ep)
    lang = _lang(ep)
    ui = ui_of(ep)
    title = str(ep.get("title") or ep_id)
    description = str(ep.get("description") or "").strip()
    hook = _hook(description) or " ".join(s for s in ep.get("summary") or [] if isinstance(s, str))
    url = page_url(ep_id)
    show_url = BASE_URL + show_page(ep)
    back = f"../../{show_page(ep)}#{ep_id}"
    # The audio is an absolute https URL (the media repo's Pages site, podcast #33, or a
    # release asset, #30) or, before #30, the episode.mp3 next to this page; the relative
    # case renders as before.
    given = str(ep.get("audio") or f"episodes/{ep_id}/episode.mp3")
    remote = given.startswith("https://")
    audio = given if remote else BASE_URL + given
    player_src = audio if remote else "episode.mp3"
    cover = cover_url(ep, site)
    art = art_of(ep, site)
    share = art["wide"] if art else cover  # og:image / twitter:image
    file_name = str(ep.get("file_name") or f"{ep_id}.mp3")
    published = str(ep.get("published") or "")
    day = published[:10]
    src: dict[str, Any] = ep["source"] if isinstance(ep.get("source"), dict) else {}
    src_url = _web_url(src.get("url"))
    others = versions_of(ep, episodes)
    duration = _iso_duration(ep.get("duration_s"))
    minutes = _minutes(ep.get("duration_s"), ui["min"])
    page_lang = story_lang(ep) if show_of(ep) == STORY_SHOW else "en"
    spoken = [(role_name(who, page_lang), text) for who, text in read_transcript(ep_id, site, speakers_of(ep))]
    tags = tags_of(ep)

    ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "PodcastEpisode",
        "name": title,
        "description": description or hook,
        "url": url,
        "inLanguage": lang,
        "image": art["square"] if art else cover,
        "associatedMedia": {"@type": "MediaObject", "contentUrl": audio, "encodingFormat": "audio/mpeg"},
        "partOfSeries": {"@type": "PodcastSeries", "name": show, "url": show_url},
    }
    if published:
        ld["datePublished"] = published
    if duration:
        ld["timeRequired"] = duration
        ld["associatedMedia"]["duration"] = duration
    if src_url:
        ld["isBasedOn"] = src_url

    e = lambda v: escape(str(v), quote=True)  # noqa: E731
    head = [
        "<!doctype html>",
        f'<html lang="{e(lang)}">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{e(title)} | {e(show)}</title>",
        f'<meta name="description" content="{e(hook)}">',
        f'<link rel="canonical" href="{e(url)}">',
        f'<link rel="alternate" hreflang="{e(lang)}" href="{e(url)}">',
        *(f'<link rel="alternate" hreflang="{e(_lang(o))}" href="{e(page_url(str(o["id"])))}">' for o in others),
        '<meta name="theme-color" content="#000000">',
        '<meta property="og:type" content="website">',
        f'<meta property="og:site_name" content="{e(show)}">',
        f'<meta property="og:title" content="{e(title)}">',
        f'<meta property="og:description" content="{e(hook)}">',
        f'<meta property="og:url" content="{e(url)}">',
        f'<meta property="og:image" content="{e(share)}">',
        *(
            [
                '<meta property="og:image:width" content="1920">',
                '<meta property="og:image:height" content="1080">',
                f'<meta property="og:image:alt" content="{e(art["alt"])}">',
            ]
            if art
            else []
        ),
        f'<meta property="og:locale" content="{e(LOCALES.get(lang, lang))}">',
        f'<meta property="og:audio" content="{e(audio)}">',
        '<meta property="og:audio:type" content="audio/mpeg">',
        f'<meta name="twitter:card" content="{"summary_large_image" if art else "summary"}">',
        f'<meta name="twitter:title" content="{e(title)}">',
        f'<meta name="twitter:description" content="{e(hook)}">',
        f'<meta name="twitter:image" content="{e(share)}">',
        *([f'<meta name="twitter:image:alt" content="{e(art["alt"])}">'] if art else []),
        f'<script type="application/ld+json">\n{_json_ld(ld)}\n</script>',
        f'<script async src="https://www.googletagmanager.com/gtag/js?id={GA_ID}"></script>',
        "<script>",
        "  window.dataLayer = window.dataLayer || [];",
        "  function gtag(){dataLayer.push(arguments);}",
        "  gtag('js', new Date());",
        f"  gtag('config', '{GA_ID}');",
        "</script>",
        "<style>",
        f"  :root {{ --accent: {show_accent(ep)}; color-scheme: dark; }}",
        "  body { margin: 0; background: #000; color: #fff; font: 400 16px/1.6 \"Helvetica Neue\", Arial, sans-serif; }",
        "  main { max-width: 760px; margin: 0 auto; padding: 24px clamp(16px, 4vw, 40px) 48px; }",
        "  a { color: #fff; text-decoration-color: var(--accent); text-underline-offset: 3px; }",
        "  a:hover { color: var(--accent); }",
        "  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }",
        "  .show { font-weight: 700; text-decoration: none; }",
        "  h1 { font-size: clamp(26px, 5vw, 36px); line-height: 1.15; letter-spacing: -0.02em; margin: 18px 0 6px; overflow-wrap: anywhere; }",
        "  .meta { color: rgba(255,255,255,.72); font-size: 14px; margin: 0 0 16px; }",
        "  .meta .dur { color: var(--accent); font-weight: 600; }",
        "  audio { width: 100%; margin: 4px 0 16px; }",
        "  .desc { white-space: pre-line; color: rgba(255,255,255,.86); margin: 0 0 18px; overflow-wrap: anywhere; }",
        "  .actions { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 18px; }",
        "  .btn { display: inline-flex; align-items: center; min-height: 36px; padding: 6px 12px; border: 1px solid rgba(255,255,255,.24); border-radius: 8px; font-size: 14px; font-weight: 600; text-decoration: none; }",
        "  .btn:hover { border-color: #fff; color: #fff; }",
        "  button.btn { background: transparent; color: #fff; font-family: inherit; line-height: inherit; cursor: pointer; }",
        "  .btn.is-done { border-color: var(--accent); color: var(--accent); }",
        "  .btn[hidden] { display: none; }",
        "  .langs, .credit { font-size: 14px; color: rgba(255,255,255,.72); margin: 0 0 8px; overflow-wrap: anywhere; }",
        *(
            [
                "  .tags { list-style: none; display: flex; flex-wrap: wrap; gap: 6px; padding: 0; margin: 0 0 16px; }",
                "  .tags a { display: inline-flex; align-items: center; min-height: 28px; padding: 2px 10px; border: 1px solid rgba(255,255,255,.24); border-radius: 999px; font-size: 13px; font-weight: 600; color: rgba(255,255,255,.86); text-decoration: none; }",
                "  .tags a:hover { border-color: var(--accent); color: var(--accent); }",
                "  .tags a:focus-visible { border-radius: 999px; }",
            ]
            if tags
            else []
        ),
        "  footer { font-size: 13px; color: rgba(255,255,255,.62); border-top: 1px solid rgba(255,255,255,.12); margin-top: 28px; padding-top: 14px; }",
        *(
            ["  .hero { display: block; width: 100%; max-width: 100%; height: auto; aspect-ratio: 16 / 9; object-fit: cover; border-radius: 12px; margin: 16px 0 0; background: #111; }"]
            if art
            else []
        ),
        *(
            [
                "  .transcript { border-top: 1px solid rgba(255,255,255,.12); margin: 18px 0 0; padding-top: 10px; }",
                "  .transcript summary { cursor: pointer; font-weight: 700; padding: 4px 0; }",
                "  .transcript p { color: rgba(255,255,255,.86); margin: 10px 0 0; overflow-wrap: anywhere; }",
            ]
            if spoken
            else []
        ),
        "</style>",
        "</head>",
    ]
    body = [
        "<body>",
        "<main>",
        f'  <a class="show" href="../../{show_page(ep)}">{e(show)}</a>',
        *(
            [f'  <img class="hero" src="{e(art["wide_rel"])}" alt="{e(art["alt"])}" width="1920" height="1080" decoding="async" fetchpriority="high">']
            if art
            else []
        ),
        f'  <h1 id="title">{e(title)}</h1>',
        '  <p class="meta">'
        + " · ".join(
            x
            for x in (
                f'<span class="dur">{e(minutes)}</span>' if minutes else "",
                f'<time datetime="{e(published)}">{e(day)}</time>' if day else "",
                e(LANG_NAMES.get(lang, lang.upper())),
            )
            if x
        )
        + "</p>",
        # Its tags (podcast #69): each links to its show page filtered by that tag.
        *(
            [
                f'  <ul class="tags" aria-label="{e(ui["tags"])}">'
                + "".join(f'<li><a href="../../{e(show_page(ep))}?tag={e(slug)}">{e(label)}</a></li>' for label, slug in tags)
                + "</ul>"
            ]
            if tags
            else []
        ),
        f'  <audio controls preload="none" src="{e(player_src)}" aria-labelledby="title"></audio>',
        f'  <p class="desc" id="description">{e(description or hook)}</p>',
        '  <p class="actions">',
        f'    <a class="btn" href="{e(back)}">{e(ui["listen"].format(show=show))}</a>',
        f'    <a class="btn" href="{e(player_src)}" download="{e(file_name)}">{e(ui["download"])}</a>',
    ]
    if ep.get("transcript"):
        body.append(f'    <a class="btn" href="transcript.vtt">{e(ui["transcript"])}</a>')
    body.append(f'    <button class="btn" type="button" id="share" hidden><span aria-live="polite">{e(ui["share"])}</span></button>')
    copies = [("title", str(ep.get("title") or ""), "copy_title", "title_copied")]
    copies.append(("description", ep.get("description") if isinstance(ep.get("description"), str) else "", "copy_desc", "desc_copied"))
    for kind, text, label, done in copies:
        if text.strip():
            body.append(
                f'    <button class="btn" type="button" data-copy="{kind}" data-text="{e(text)}" data-done="{e(ui[done])}" hidden>'
                f'<span aria-live="polite">{e(ui[label])}</span></button>'
            )
    body.append("  </p>")
    if others:
        links = ", ".join(
            f'<a href="../{e(o["id"])}/" hreflang="{e(_lang(o))}" lang="{e(_lang(o))}">{e(LANG_NAMES.get(_lang(o), _lang(o).upper()))}</a>'
            for o in others
        )
        body.append(f'  <p class="langs">{e(ui["also_in"])}{links}</p>')
    if src_url:
        author = f"{e(ui['by'])}{e(src.get('author'))}" if src.get("author") else ""
        body.append(
            f'  <p class="credit">{e(ui["based_on"])}<a href="{e(src_url)}" rel="noopener">{e(src.get("title") or src_url)}</a>{author}</p>'
        )
    body += transcript_html(spoken, ui)
    body += [
        f"  <footer>{e(ui['footer'])}</footer>",
        "</main>",
        f'<script src="../../share.js?v={ASSET_VERSION}"></script>',
        "<script>",
        SHARE_SCRIPT.replace("SHARE;", _json_ld(share_data(ep), indent=None) + ";", 1),
        "</script>",
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(head + body)


def render_sitemap(episodes: list[dict[str, Any]]) -> str:
    """The show hub, the three show pages (``ai/``, ``marketing/``, ``gazette/``), the stories'
    chooser, the three story language pages, then every episode page. A list page's
    ``lastmod`` is its newest episode's day (the hub's: the newest episode's; the chooser's:
    the newest story's); a page with no episode has none."""
    latest: dict[str, str] = {}
    rows = []
    for ep in episodes:
        day = str(ep.get("published") or "")[:10]
        for page in {HUB, show_page(ep), STORY_CHOOSER if show_of(ep) == STORY_SHOW else show_page(ep)}:
            if day > latest.get(page, ""):
                latest[page] = day
        rows.append((page_url(str(ep["id"])), day))
    lists = [HUB, *(s["page"] for s in PAGE_SHOWS.values()), STORY_CHOOSER]
    lists += [SHOWS[STORY_SHOW]["page"].format(lang=lang) for lang in STORY_LANGS]
    urls = [(BASE_URL + page, latest.get(page, "")) for page in lists] + rows
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, day in urls:
        lastmod = f"<lastmod>{escape(day)}</lastmod>" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""
        lines.append(f"  <url><loc>{escape(loc)}</loc>{lastmod}</url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def _write(path: Path, text: str) -> bool:
    data = text.encode("utf-8")
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(0o644)
    return True


def site_episodes(site: Path = SITE) -> list[dict[str, Any]]:
    try:
        data = json.loads((site / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    eps = data.get("episodes") if isinstance(data, dict) else None
    return [e for e in eps or [] if isinstance(e, dict) and _SAFE_ID.fullmatch(str(e.get("id") or ""))]


def write_pages(site: Path = SITE) -> list[Path]:
    """Every episode page and the sitemap; returns the files that changed."""
    episodes = site_episodes(site)
    changed = []
    for ep in episodes:
        path = site / page_path(str(ep["id"])) / "index.html"
        if _write(path, render_page(ep, episodes, site)):
            changed.append(path)
    if _write(site / SITEMAP, render_sitemap(episodes)):
        changed.append(site / SITEMAP)
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("command", choices=["build"])
    parser.parse_args(argv)
    changed = write_pages(SITE)
    print(json.dumps({"changed": [str(p.relative_to(REPO)) for p in changed]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
