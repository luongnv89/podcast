"""The show hub and the show pages (podcast #62, #63, #64).

``/podcast/`` is a hub of four show cards; Build Wiz AI Show's episodes are listed on one show
page each by their category (``ai/``, ``marketing/``, ``gazette/``), the stories on their own
pages as before. Old ``?tab=`` and ``#<id>`` links to the home page go on to the right page,
episode pages link back to theirs, the sitemap lists them and the feeds do not change.

Standard library only, no network. The checks that run site.js's own code need ``node`` and
are skipped without it; the rest read the pages. The behaviour in a browser (cards, Play,
redirects, 1280 and 360 px) is checked with headless Chromium, see the PR.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
BASE = "https://luongnv.com/podcast/"
SM = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
JS = (DOCS / "site.js").read_text(encoding="utf-8")
CSS = (DOCS / "site.css").read_text(encoding="utf-8")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pages = _load("pages")
feed = _load("feed")

# Luong's decisions (#62): the four shows, their pages and accents, in the hub's order.
SHOWS = [
    ("ai", "Build Wiz AI Show", "ai/", "#22C55E"),
    ("marketing", "Marketing in AI Era Show", "marketing/", "#F59E0B"),
    ("gazette", "AI Gazette Show", "gazette/", "#38BDF8"),
    ("stories", "Once Upon a Time Show", "stories/", "#F2C46D"),
]
SHOW_PAGES = {key: DOCS / key / "index.html" for key in ("ai", "marketing", "gazette")}
HUB = DOCS / "index.html"


def block(start: str, end: str) -> str:
    return JS[JS.index(start):JS.index(end)]


def show_page_config(path: Path) -> str:
    """The page's ``window.SHOW_PAGE = {...};`` as JavaScript."""
    html = path.read_text(encoding="utf-8")
    return re.search(r"window\.SHOW_PAGE = \{.*?\n  \};", html, re.S).group(0)


def ep(ep_id: str, category: str | None = None, **extra) -> dict:
    e = {"id": ep_id, "title": ep_id, "show": "Build Wiz AI Show", "format": "podcast-2host", "language": "en",
         "published": "2026-12-01T06:00:00Z"}
    if category is not None:
        e["category"] = category
    e.update(extra)
    return e


def story(ep_id: str, lang: str, category: str = "bedtime", **extra) -> dict:
    return ep(ep_id, category, show="Once Upon a Time Show", format="bedtime-story", language=lang, **extra)


# One episode of each kind: every category, none, an unknown one, a story whose category
# names another show (it stays a story), a Vietnamese AI episode.
EPS = [
    ep("ai-1", "ai"),
    ep("others-1", "others"),
    ep("none-1"),
    ep("odd-1", "weird"),
    ep("proto-1", "__proto__"),
    ep("mkt-1", "marketing"),
    ep("daily-1", "daily"),
    ep("vi-1", "ai", language="vi"),
    story("tale-fr", "fr"),
    story("tale-en", "en", category="marketing"),
]
KEYS = {"ai-1": "ai", "others-1": "ai", "none-1": "ai", "odd-1": "ai", "proto-1": "ai", "mkt-1": "marketing",
        "daily-1": "gazette", "vi-1": "ai", "tale-fr": "stories", "tale-en": "stories"}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SiteJsInNode(unittest.TestCase):
    """site.js's shows, filtering and redirects, run in node with a page's own SHOW_PAGE."""

    def run_js(self, page: Path | dict, body: str, eps: list | None = None, location: str = "https://luongnv.com/podcast/"):
        config = show_page_config(page) if isinstance(page, Path) else f"window.SHOW_PAGE = {json.dumps(page)};"
        script = ("const window = {};\n" + config + "\n"
                  + f"const location = {{ href: {json.dumps(location)} }};\n"
                  + block("  const BUILD_SHOW = ", "  // ---------- Words on the page")
                  + block("  // ---------- Which page lists an episode", "  // ---------- end of page routing")
                  + f"const EPS = {json.dumps(EPS if eps is None else eps)};\n"
                  + "console.log(JSON.stringify((() => {" + body + "})()));")
        out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    # ---------- the shows ----------
    def test_the_four_shows_in_order(self) -> None:
        got = self.run_js(HUB, "return SHOWS.map((s) => [s.key, s.name, s.page, s.cls]);")
        self.assertEqual([tuple(g[:3]) for g in got], [s[:3] for s in SHOWS])
        self.assertEqual([g[3] for g in got], ["ai-show", "marketing-show", "gazette-show", "story-show"])

    def test_each_episode_has_one_show(self) -> None:
        got = self.run_js(HUB, "return Object.fromEntries(EPS.map((e) => [e.id, showKeyOf(e)]));")
        self.assertEqual(got, KEYS)
        # The same split as the episode pages' (scripts/pages.py).
        self.assertEqual({e["id"]: pages.show_key(e) for e in EPS}, KEYS)

    def test_each_show_page_lists_only_its_episodes(self) -> None:
        listed = {key: self.run_js(path, "return EPS.filter(onPage).map((e) => e.id);") for key, path in SHOW_PAGES.items()}
        self.assertEqual(listed, {
            "ai": ["ai-1", "others-1", "none-1", "odd-1", "proto-1", "vi-1"],
            "marketing": ["mkt-1"],
            "gazette": ["daily-1"],
        })
        # Every Build Wiz AI Show episode on exactly one of them; a story on none.
        flat = [i for ids in listed.values() for i in ids]
        self.assertEqual(sorted(flat), sorted(i for i, k in KEYS.items() if k != "stories"))

    def test_live_counts(self) -> None:
        # The hub's counts: ai (with others and unknown), marketing, daily, and every story.
        data = json.loads((DOCS / "episodes.json").read_text(encoding="utf-8"))["episodes"]
        got = self.run_js(HUB, "return SHOWS.map((s) => EPS.filter((e) => showKeyOf(e) === s.key).length);", eps=data)
        story_show = [e for e in data if pages.show_of(e) == pages.STORY_SHOW]
        build = [e for e in data if pages.show_of(e) != pages.STORY_SHOW]
        want = [
            sum(1 for e in build if e.get("category") not in ("marketing", "daily")),
            sum(1 for e in build if e.get("category") == "marketing"),
            sum(1 for e in build if e.get("category") == "daily"),
            len(story_show),
        ]
        self.assertEqual(got, want)
        self.assertEqual(sum(got), len(data))
        self.assertTrue(all(got))

    def test_platform_links_only_when_configured(self) -> None:
        got = self.run_js(HUB, """
return {
  live: SHOWS.map((s) => [s.key, platformLinks(s)]),
  none: platformLinks({ links: { spotify: null } }),
  bad: platformLinks({ links: { spotify: "javascript:alert(1)", apple: "http://x.example/a", youtube: "https://ok.example/y" } }),
  missing: platformLinks(null),
  order: platformLinks({ links: { youtube: "https://y.example/", spotify: "https://s.example/" } }),
};""")
        live = dict(got["live"])
        self.assertEqual(live["ai"], [
            ["Spotify", "https://open.spotify.com/show/5CVKgOaJSWfKlwe6KaqO7v"],
            ["Apple Podcasts", "https://podcasts.apple.com/us/podcast/build-wiz-ai-show/id1799918505"],
            ["YouTube", "https://www.youtube.com/@BuildWizAIShow"],
        ])
        # The two newer shows: Spotify, Apple Podcasts and YouTube (listed 2026-12-09).
        self.assertEqual(live["marketing"], [
            ["Spotify", "https://open.spotify.com/show/3xRtynbvAZP7pV1rC3O0I2"],
            ["Apple Podcasts", "https://podcasts.apple.com/us/podcast/marketing-in-ai-era-show/id6844449746"],
            ["YouTube", "https://www.youtube.com/playlist?list=PLORMRoM967vo"],
        ])
        self.assertEqual(live["gazette"], [
            ["Spotify", "https://open.spotify.com/show/2AggM3rMkHGmMf5epB0RrF"],
            ["Apple Podcasts", "https://podcasts.apple.com/us/podcast/ai-gazette-show/id6844449876"],
            ["YouTube", "https://www.youtube.com/playlist?list=PLWY24YBvjtEg"],
        ])
        # The stories card: the English show's links, the same as the English page's.
        en = (DOCS / "stories" / "en" / "index.html").read_text(encoding="utf-8")
        self.assertEqual([url for _, url in live["stories"]],
                         re.findall(r'<a href="(https://[^"]+)" target="_blank" rel="noopener">', en))
        self.assertEqual(got["none"], [])
        self.assertEqual(got["bad"], [["YouTube", "https://ok.example/y"]])   # https only
        self.assertEqual(got["missing"], [])
        self.assertEqual([label for label, _ in got["order"]], ["Spotify", "YouTube"])

    # ---------- old links to the home page ----------
    def test_old_home_links_go_to_their_show_page(self) -> None:
        cases = {
            "marketing tab": ("", "?tab=marketing", "marketing/"),
            "daily tab": ("", "?tab=daily", "gazette/"),
            "ai tab": ("", "?tab=ai", "ai/"),
            "others tab": ("", "?tab=others", "ai/"),
            "bedtime tab": ("", "?tab=bedtime", "stories/"),
            "unknown tab": ("", "?tab=nope", "ai/"),
            "empty tab": ("", "?tab=", "ai/"),
            "prototype tab": ("", "?tab=constructor", "ai/"),
            "daily id": ("#daily-1", "", "gazette/#daily-1"),
            "marketing id": ("#mkt-1", "", "marketing/#mkt-1"),
            "ai id": ("#ai-1", "", "ai/#ai-1"),
            "others id": ("#others-1", "", "ai/#others-1"),
            "no category": ("#none-1", "", "ai/#none-1"),
            "story id": ("#tale-fr", "", "stories/fr/#tale-fr"),
            "story with a show's category": ("#tale-en", "", "stories/en/#tale-en"),
            "encoded id": ("#daily%2D1", "", "gazette/#daily%2D1"),
            # The feeds' item links: ?tab=<their tab>#<id>.
            "feed item": ("#mkt-1", "?tab=marketing", "marketing/#mkt-1"),
            "id wins over tab": ("#daily-1", "?tab=marketing", "gazette/#daily-1"),
            "unknown id and a tab": ("#nope", "?tab=daily", "gazette/#nope"),
            # The query goes along, tracking tags included; the tab does not.
            "tracking kept": ("", "?tab=daily&utm_source=x&fbclid=y", "gazette/?utm_source=x&fbclid=y"),
            "search kept": ("#mkt-1", "?q=growth&tab=ai&sort=title", "marketing/?q=growth&sort=title#mkt-1"),
            "old search": ("", "?q=agents", "ai/?q=agents"),
            "old sort": ("", "?order=asc&gclid=g", "ai/?order=asc&gclid=g"),
            "malformed part kept": ("", "?tab=daily&%E0%A4%A=1", "gazette/?%E0%A4%A=1"),
            # Everything else stays on the hub.
            "plain hub": ("", "", None),
            "empty query": ("", "?", None),
            "unknown id": ("#nope", "", None),
            "malformed hash": ("#%E0%A4%A", "", None),
            "tracking only": ("", "?utm_source=n&fbclid=x", None),
            "unknown id with tracking": ("#nope", "?gclid=g", None),
        }
        got = self.run_js(HUB, "return CASES.map(([h, s]) => hubTarget(EPS, h, s));".replace(
            "CASES", json.dumps([c[:2] for c in cases.values()])))
        for (label, (_, _, want)), to in zip(cases.items(), got):
            with self.subTest(case=label):
                self.assertEqual(to, want)

    def test_redirects_land_on_a_page_that_exists(self) -> None:
        got = self.run_js(HUB, "return Object.values(PAGE.legacyTabs).concat(EPS.map(pageFor));")
        for page in got:
            with self.subTest(page=page):
                self.assertTrue((DOCS / page / "index.html").is_file(), page)

    def test_the_feeds_links_land_on_their_show_page(self) -> None:
        # Feeds stay as they are (podcast apps keep these URLs): their channel and item links
        # (?tab=marketing, ?tab=daily, #<id>) still reach the episode, through the hub.
        data = json.loads((DOCS / "episodes.json").read_text(encoding="utf-8"))
        links = []
        for key, meta in feed.FEEDS.items():
            if meta.get("show") != feed.PODCAST_SHOW:
                continue
            root = ET.parse(DOCS / meta["file"]).getroot()
            channel = root.find("channel")
            links.append((key, None, channel.findtext("link")))
            for item in list(channel.iter("item"))[:5]:
                links.append((key, item.findtext("guid"), item.findtext("link")))
        cases = []
        for key, guid, link in links:
            parts = urlsplit(link)
            self.assertEqual(parts.path, "/podcast/")
            cases.append([f"#{parts.fragment}" if parts.fragment else "", f"?{parts.query}" if parts.query else ""])
        got = self.run_js(HUB, f"return {json.dumps(cases)}.map(([h, s]) => hubTarget(EPS, h, s));", eps=data["episodes"])
        by_id = {e["id"]: e for e in data["episodes"]}
        channel_page = {"buildwiz": None, "marketing": "marketing/", "gazette": "gazette/"}
        for (key, guid, link), to in zip(links, got):
            with self.subTest(link=link):
                if guid is None:
                    self.assertEqual(to, channel_page[key])
                else:
                    self.assertEqual(to, f"{pages.show_page(by_id[guid])}#{guid}")

    def test_show_pages_forward_other_shows_episodes(self) -> None:
        forward = {key: self.run_js(path, "return EPS.filter((e) => !onPage(e)).map((e) => [e.id, pageFor(e)]);")
                   for key, path in SHOW_PAGES.items()}
        self.assertEqual(dict(forward["ai"]), {"mkt-1": "../marketing/", "daily-1": "../gazette/",
                                               "tale-fr": "../stories/fr/", "tale-en": "../stories/en/"})
        self.assertEqual(dict(forward["marketing"])["daily-1"], "../gazette/")
        self.assertEqual(dict(forward["gazette"])["ai-1"], "../ai/")
        # A story page sends a Build Wiz AI Show id to the hub, which sends it on (two steps).
        en = self.run_js(DOCS / "stories" / "en" / "index.html", "return [pageFor(EPS[5]), pageFor(EPS[0])];")
        self.assertEqual(en, ["../../", "../../"])


class StaticPagesTest(unittest.TestCase):
    """The hub's and the show pages' HTML."""

    def test_show_pages(self) -> None:
        for key, name, page, accent in SHOWS[:3]:
            with self.subTest(page=key):
                path = SHOW_PAGES[key]
                html = path.read_text(encoding="utf-8")
                url = BASE + page
                self.assertIn(f'<link rel="canonical" href="{url}">', html)
                self.assertIn(f'<meta property="og:url" content="{url}">', html)
                self.assertIn(f'<meta property="og:site_name" content="{name}">', html)
                image = re.search(r'<meta property="og:image" content="([^"]+)">', html).group(1)
                self.assertTrue((DOCS / image.removeprefix(BASE)).is_file(), image)
                ld = json.loads(re.search(r'<script type="application/ld\+json">\n(.*?)\n</script>', html, re.S).group(1))
                self.assertEqual((ld["@type"], ld["name"], ld["url"]), ("PodcastSeries", name, url))
                self.assertTrue((DOCS / ld["webFeed"].removeprefix(BASE)).is_file())
                rss = re.search(r'<link rel="alternate" type="application/rss\+xml" title="[^"]+" href="([^"]+)">', html).group(1)
                self.assertEqual(urljoin(url, rss), ld["webFeed"])
                self.assertIn(f'<body class="{key}-show">', html)
                # site.js lists the page's episodes and fills in its podcast-app links (SHOWS).
                config = show_page_config(path)
                self.assertIn(f'key: "{key}",', config)
                self.assertIn('data: "../episodes.json",', config)
                self.assertNotIn("legacyTabs", config)
                self.assertIn('<p class="show-link" id="show-links" hidden></p>', html)
                self.assertNotIn("open.spotify.com", html)   # the links come from one config only
                self.assertEqual(html.count("googletagmanager.com/gtag/js?id=G-FZV5YX8YPT"), 1)
                self.assertIn('<script src="../share.js?v=202611130200"></script>\n<script src="../site.js?v=202612112100"></script>', html)

    def test_every_new_page_has_the_five_item_switcher(self) -> None:
        targets = [BASE, BASE + "ai/", BASE + "marketing/", BASE + "gazette/", BASE + "stories/"]
        for name, path, url, current in [("hub", HUB, BASE, 0)] + [(k, p, BASE + k + "/", i + 1) for i, (k, p) in enumerate(SHOW_PAGES.items())]:
            with self.subTest(page=name):
                html = path.read_text(encoding="utf-8")
                nav = re.search(r'<nav class="shows" aria-label="Podcasts">\n  <div class="wrap shows-inner five">(.*?)</nav>', html, re.S).group(1)
                items = re.findall(r'<a class="show-item[^"]*" href="([^"]+)"( aria-current="page")?>', nav)
                self.assertEqual([urljoin(url, href) for href, _ in items], targets)
                self.assertEqual([i for i, (_, cur) in enumerate(items) if cur], [current])
                for href, _ in items:
                    self.assertTrue((DOCS / urljoin(url, href).removeprefix(BASE) / "index.html").is_file())
                for show in ("Build Wiz AI Show", "Marketing in AI Era Show", "AI Gazette Show", "Once Upon a Time Show"):
                    self.assertIn(f'<span class="sr-only">{show}</span>', nav)

    def test_hub(self) -> None:
        html = HUB.read_text(encoding="utf-8")
        self.assertIn(f'<link rel="canonical" href="{BASE}">', html)
        config = show_page_config(HUB)
        self.assertIn("hub: true,", config)
        self.assertIn('data: "episodes.json",', config)
        # Without site.js the four cards are still links to the four show pages.
        cards = re.findall(r'<li class="show-card ([\w-]+)" data-show="(\w+)"><img class="sc-cover" src="([^"]+)".*?'
                           r'<a class="sc-link" href="([^"]+)">([^<]+)</a>', html)
        self.assertEqual([(key, href, name) for _, key, _, href, name in cards], [(k, p, n) for k, n, p, _ in SHOWS])
        for _, _, cover, _, _ in cards:
            self.assertTrue((DOCS / cover).is_file(), cover)
        ld = json.loads(re.search(r'<script type="application/ld\+json">\n(.*?)\n</script>', html, re.S).group(1))
        self.assertEqual(ld["@type"], "ItemList")
        series = [i["item"] for i in ld["itemListElement"]]
        self.assertEqual([(s["@type"], s["name"], s["url"]) for s in series], [("PodcastSeries", n, BASE + p) for _, n, p, _ in SHOWS])
        for s in series:
            self.assertTrue((DOCS / s["webFeed"].removeprefix(BASE)).is_file(), s["webFeed"])
            self.assertTrue((DOCS / s["image"].removeprefix(BASE)).is_file(), s["image"])
        self.assertEqual(html.count("googletagmanager.com/gtag/js?id=G-FZV5YX8YPT"), 1)
        self.assertIn('<script src="site.js?v=202612112100"></script>', html)
        self.assertIn('<section class="player" id="player"', html)   # the latest episodes play in place
        self.assertNotIn('id="toolbar"', html)
        self.assertNotIn("open.spotify.com", html)

    def test_hub_covers_are_small(self) -> None:
        # The cards' covers: 400 px copies of each show's cover, not the 3000 px artwork.
        for cover in ("cover-400.jpg", "marketing/cover-400.jpg", "gazette/cover-400.jpg", "stories/cover-en-400.jpg"):
            with self.subTest(cover=cover):
                data = (DOCS / cover).read_bytes()
                self.assertEqual(data[:2], b"\xff\xd8")
                self.assertLess(len(data), 60_000)
                self.assertIn(f'"{cover}"', JS)

    def test_accents(self) -> None:
        # Decision 5: green (the existing --accent), amber and blue (their covers'), story gold.
        self.assertIn("--green: #22C55E;", CSS)
        self.assertIn("--accent: var(--green);", CSS)
        self.assertIn(".marketing-show { --accent: #F59E0B;", CSS)
        self.assertIn(".gazette-show { --accent: #38BDF8;", CSS)
        self.assertIn(".story-show { --accent: #F2C46D;", CSS)
        for key, _, _, accent in SHOWS:
            if key in pages.PAGE_SHOWS:
                self.assertEqual(pages.PAGE_SHOWS[key]["accent"], accent)

    def test_site_js_and_pages_py_agree(self) -> None:
        for key, name, page, _ in SHOWS[:3]:
            with self.subTest(show=key):
                self.assertEqual((pages.PAGE_SHOWS[key]["name"], pages.PAGE_SHOWS[key]["page"]), (name, page))
                self.assertRegex(JS, rf'\{{ key: "{key}", name: [^,]+, page: "{re.escape(page)}"')
        self.assertIn('name: "Marketing in AI Era Show"', JS)
        self.assertIn('name: "AI Gazette Show"', JS)
        self.assertEqual((pages.MARKETING_SHOW, pages.GAZETTE_SHOW), (feed.MARKETING_SHOW, feed.GAZETTE_SHOW))


class EpisodePagesTest(unittest.TestCase):
    """Each episode page links back to the show page that lists it (#63)."""

    def test_back_links_per_category(self) -> None:
        cases = {
            "ai-1": ("ai/", "Build Wiz AI Show", "#22C55E", "cover.jpg"),
            "others-1": ("ai/", "Build Wiz AI Show", "#22C55E", "cover.jpg"),
            "none-1": ("ai/", "Build Wiz AI Show", "#22C55E", "cover.jpg"),
            "odd-1": ("ai/", "Build Wiz AI Show", "#22C55E", "cover.jpg"),
            "mkt-1": ("marketing/", "Marketing in AI Era Show", "#F59E0B", "marketing/cover-3000.jpg"),
            "daily-1": ("gazette/", "AI Gazette Show", "#38BDF8", "gazette/cover-3000.jpg"),
            "tale-fr": ("stories/fr/", "Once Upon a Time Show", "#F2C46D", "stories/cover-fr.jpg"),
            "tale-en": ("stories/en/", "Once Upon a Time Show", "#F2C46D", "stories/cover-en.jpg"),
        }
        by_id = {e["id"]: e for e in EPS}
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            (site / "stories").mkdir()
            for lang in ("en", "fr"):
                (site / "stories" / f"cover-{lang}.jpg").write_bytes(b"jpg")
            for ep_id, (page, name, accent, cover) in cases.items():
                with self.subTest(id=ep_id):
                    html = pages.render_page(by_id[ep_id], EPS, site)
                    self.assertIn(f'<a class="show" href="../../{page}">{name}</a>', html)
                    listen = "Écouter sur" if page == "stories/fr/" else "Listen on"
                    self.assertIn(f'<a class="btn" href="../../{page}#{ep_id}">{listen} {name}</a>', html)
                    self.assertNotIn('href="../../#', html)
                    self.assertIn(f"<title>{ep_id} | {name}</title>", html)
                    self.assertIn(f'<meta property="og:site_name" content="{name}">', html)
                    self.assertIn(f'"name": "{name}",\n  "url": "{BASE}{page}"', html)   # partOfSeries
                    self.assertIn(f":root {{ --accent: {accent};", html)
                    self.assertIn(f'<meta property="og:image" content="{BASE}{cover}">', html)
                    # The GA4 parameters keep the episode's own show (its "show" field).
                    share = json.loads(re.search(r"\n  const S = (\{.*?\});\n", html).group(1))
                    self.assertEqual(share["params"]["show"], pages.show_of(by_id[ep_id]))

    def test_live_episode_pages_link_to_their_show_page(self) -> None:
        seen = set()
        for e in pages.site_episodes(DOCS):
            with self.subTest(id=e["id"]):
                html = (DOCS / "episodes" / e["id"] / "index.html").read_text(encoding="utf-8")
                page = pages.show_page(e)
                self.assertIn(f'href="../../{page}#{e["id"]}"', html)
                self.assertNotIn('href="../../#', html)
                self.assertTrue((DOCS / page / "index.html").is_file())
                seen.add(page)
        self.assertTrue({"ai/", "marketing/", "gazette/"} <= seen)


class SitemapTest(unittest.TestCase):
    def test_hub_and_show_pages_with_their_newest_episode(self) -> None:
        eps = [
            ep("a", "ai", published="2026-12-03T06:00:00Z"),
            ep("o", "others", published="2026-12-04T06:00:00Z"),
            ep("m", "marketing", published="2026-12-02T06:00:00Z"),
            ep("d", "daily", published="2026-12-01T06:00:00Z"),
            story("s", "en", published="2026-12-05T06:00:00Z"),
        ]
        root = ET.fromstring(pages.render_sitemap(eps))
        rows = [(u.findtext(f"{SM}loc"), u.findtext(f"{SM}lastmod")) for u in root]
        self.assertEqual(rows[:8], [
            (BASE, "2026-12-05"),                 # the newest episode of any show
            (BASE + "ai/", "2026-12-04"),         # others are on the AI page
            (BASE + "marketing/", "2026-12-02"),
            (BASE + "gazette/", "2026-12-01"),
            (BASE + "stories/", "2026-12-05"),
            (BASE + "stories/en/", "2026-12-05"),
            (BASE + "stories/fr/", None),
            (BASE + "stories/vi/", None),
        ])
        self.assertEqual([loc for loc, _ in rows[8:]], [pages.page_url(e["id"]) for e in eps])

    def test_every_listed_page_exists(self) -> None:
        for u in ET.parse(DOCS / "sitemap.xml").getroot():
            loc = u.findtext(f"{SM}loc")
            with self.subTest(loc=loc):
                self.assertTrue((DOCS / loc.removeprefix(BASE) / "index.html").is_file())


class FeedsUnchangedTest(unittest.TestCase):
    """The RSS feeds stay byte-for-byte as they are (decision 4)."""

    def test_every_feed_renders_as_committed(self) -> None:
        index = json.loads((DOCS / "episodes.json").read_text(encoding="utf-8"))
        for key, meta in feed.FEEDS.items():
            with self.subTest(feed=key):
                committed = (DOCS / meta["file"]).read_bytes()
                built = re.search(rb"<lastBuildDate>([^<]+)</lastBuildDate>", committed).group(1).decode()
                now = parsedate_to_datetime(built)
                self.assertEqual(feed.render_feed(index, key, DOCS, now).encode("utf-8"), committed)

    def test_feed_pages_are_the_old_tabs(self) -> None:
        # The channels still link the old tabs; the hub sends them on (SiteJsInNode).
        self.assertEqual({k: m.get("page") for k, m in feed.FEEDS.items() if m.get("show") == feed.PODCAST_SHOW},
                         {"buildwiz": "", "marketing": "?tab=marketing", "gazette": "?tab=daily"})


class ReadmeTest(unittest.TestCase):
    def test_documented(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Show hub and show pages (#62)", readme)
        for words in ("`SHOWS` in `docs/site.js`", "hubTarget()", "`?tab=marketing`", "/podcast/gazette/"):
            self.assertIn(words, readme)


if __name__ == "__main__":
    unittest.main()
