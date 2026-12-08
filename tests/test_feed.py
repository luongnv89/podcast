"""Tests for scripts/feed.py: the Once Upon a Time Show feeds (one per language), the
Build Wiz AI Show feed and the two category shows (Marketing in AI Era Show, AI Gazette
Show, podcast #59).

Standard library only, no network: ``python3 -m unittest discover -s tests``.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("feed", ROOT / "scripts" / "feed.py")
assert _spec is not None and _spec.loader is not None
feed = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(feed)

IT = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
NOW = datetime(2026, 11, 5, 22, 0, tzinfo=timezone.utc)


def story(ep_id: str, lang: str, published: str, **extra) -> dict:
    entry = {
        "id": ep_id,
        "title": f"Story {ep_id}",
        "summary": ["Line one.", "Line two.", "Line three."],
        "show": "Once Upon a Time Show",
        "language": lang,
        "format": "bedtime-story",
        "published": published,
        "duration_s": 403.6,
        "size_bytes": 1234,
        "audio": f"episodes/{ep_id}/episode.mp3",
        "transcript": f"episodes/{ep_id}/transcript.vtt",
        "voices": "OpenRouter · heygen/heygen-voice-1-turbo:free",
        "source": {"title": "Hansel and Gretel", "author": None,
                   "url": "https://sites.pitt.edu/~dash/grimm015.html"},
        "music_credit": "Music by Kevin MacLeod (incompetech.com). CC BY 4.0",
    }
    entry.update(extra)
    return entry


class FeedTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.site = Path(self.tmp.name)
        self.index = {
            "episodes": [
                story("a", "en", "2026-11-05T21:28:03Z"),
                story("a-fr", "fr", "2026-11-05T22:10:03Z"),
                story("a-vi", "vi", "2026-11-05T21:34:30Z"),
                story("b", "en", "2026-11-04T10:00:00Z"),
                story("hidden", "en", "2026-11-06T10:00:00Z", feed=False),
                {"id": "pod", "title": "A podcast", "show": "Build Wiz AI Show", "language": "en",
                 "format": "podcast-2host", "published": "2026-11-07T00:00:00Z",
                 "audio": "episodes/pod/episode.mp3"},
            ]
        }
        (self.site / "episodes.json").write_text(json.dumps(self.index), encoding="utf-8")
        mp3 = self.site / "episodes" / "a" / "episode.mp3"
        mp3.parent.mkdir(parents=True)
        mp3.write_bytes(b"ID3 fake audio")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def channel(self, lang: str) -> ET.Element:
        xml = feed.render_feed(self.index, lang, self.site, NOW)
        root = ET.fromstring(xml.encode("utf-8"))
        channel = root.find("channel")
        assert channel is not None
        return channel

    def test_each_language_gets_only_its_stories_newest_first(self) -> None:
        en = [i.findtext("guid") for i in self.channel("en").findall("item")]
        self.assertEqual(en, ["a", "b"])  # no podcast, no fr/vi, not the opted-out one
        self.assertEqual([i.findtext("guid") for i in self.channel("fr").findall("item")], ["a-fr"])
        self.assertEqual([i.findtext("guid") for i in self.channel("vi").findall("item")], ["a-vi"])

    def test_channel_has_the_tags_spotify_requires(self) -> None:
        for lang in ("en", "fr", "vi"):
            ch = self.channel(lang)
            self.assertEqual(ch.findtext("language"), lang)
            self.assertTrue(ch.findtext("title", "").startswith("Once Upon a Time Show"))
            self.assertEqual(ch.find(f"{IT}owner/{IT}email").text, "buildwizai@gmail.com")
            self.assertTrue(ch.find(f"{IT}image").get("href").endswith(f"stories/cover-{lang}.jpg"))
            cat = ch.find(f"{IT}category")
            self.assertEqual(cat.get("text"), "Kids & Family")
            self.assertEqual(cat[0].get("text"), "Stories for Kids")
            self.assertEqual(ch.findtext(f"{IT}explicit"), "false")

    def test_descriptions_fit_spotify_limit(self) -> None:
        for lang, meta in feed.FEEDS.items():
            self.assertLessEqual(len(meta["description"]), 600, lang)

    def test_item_audio_url_is_versioned_and_notes_credit_source_and_music(self) -> None:
        item = self.channel("en").find("item")
        url = item.find("enclosure").get("url")
        self.assertRegex(url, r"episodes/a/episode\.mp3\?v=[0-9a-f]{8}$")
        self.assertEqual(item.find("enclosure").get("type"), "audio/mpeg")
        self.assertEqual(item.findtext(f"{IT}duration"), "404")
        notes = item.findtext("description")
        self.assertIn("Source: Hansel and Gretel (https://sites.pitt.edu/~dash/grimm015.html)", notes)
        self.assertIn("Kevin MacLeod", notes)
        self.assertIn("Written and voiced with AI", notes)

    def test_write_feeds_ignores_build_date_only_changes(self) -> None:
        first = feed.write_feeds(self.site, NOW)
        # en, fr, vi stories + Build Wiz AI Show + Marketing in AI Era Show + AI Gazette Show
        self.assertEqual(len(first), 6)
        later = datetime(2026, 11, 6, 8, 0, tzinfo=timezone.utc)
        self.assertEqual(feed.write_feeds(self.site, later), [])
        self.index["episodes"].append(story("c", "en", "2026-11-07T00:00:00Z"))
        (self.site / "episodes.json").write_text(json.dumps(self.index), encoding="utf-8")
        changed = feed.write_feeds(self.site, later)
        self.assertEqual([p.name for p in changed], ["feed-en.xml"])

    def test_item_image_from_the_story_illustration(self) -> None:
        square = self.site / "art" / "g" / "square.jpg"
        square.parent.mkdir(parents=True)
        square.write_bytes(b"jpg")
        image = {"square": "art/g/square.jpg", "wide": "art/g/wide.jpg", "thumb": "art/g/thumb.jpg", "alt": None}
        self.index["episodes"][0]["image"] = image
        self.index["episodes"][3]["image"] = dict(image, square="art/missing/square.jpg")
        items = {i.findtext("guid"): i for i in self.channel("en").findall("item")}
        self.assertEqual(items["a"].find(f"{IT}image").get("href"), "https://luongnv.com/podcast/art/g/square.jpg")
        self.assertIsNone(items["b"].find(f"{IT}image"))  # the file is not on the site
        # The channel keeps the show's cover.
        self.assertTrue(self.channel("en").find(f"{IT}image").get("href").endswith("stories/cover-en.jpg"))

    def test_no_item_image_without_a_safe_existing_file(self) -> None:
        for image in (None, {}, {"square": "../../etc/passwd"}, {"square": "art/../x/square.jpg"},
                      {"square": "https://evil.example/x.jpg"}, "art/g/square.jpg"):
            with self.subTest(image=image):
                ep = story("z", "en", "2026-11-05T00:00:00Z", image=image)
                self.assertIsNone(feed.item_image(ep, self.site))
        xml = feed.render_feed(self.index, "en", self.site, NOW)
        self.assertEqual(xml.count("<itunes:image"), 1)  # the channel's only


    def test_build_wiz_feed_holds_only_english_podcasts(self) -> None:
        self.index["episodes"] += [
            {"id": "pod-vi", "title": "Tập", "show": "Build Wiz AI Show", "language": "vi",
             "format": "podcast-2host", "published": "2026-11-08T00:00:00Z",
             "audio": "episodes/pod-vi/episode.mp3"},
            {"id": "pod-old", "title": "Older", "language": "en", "format": "solo-explainer",
             "published": "2026-11-01T00:00:00Z", "audio": "episodes/pod-old/episode.mp3"},
            {"id": "pod-off", "title": "Off", "show": "Build Wiz AI Show", "language": "en",
             "format": "podcast-2host", "published": "2026-11-09T00:00:00Z",
             "audio": "episodes/pod-off/episode.mp3", "feed": False},
        ]
        guids = [i.findtext("guid") for i in self.channel("buildwiz").findall("item")]
        self.assertEqual(guids, ["pod", "pod-old"])  # no story, no Vietnamese, not opted out
        self.assertNotIn("pod", [i.findtext("guid") for i in self.channel("en").findall("item")])

    def test_daily_episode_is_in_neither_the_build_wiz_feed_nor_the_story_feeds(self) -> None:
        self.index["episodes"].append(
            {"id": "daily-1", "title": "AI news, Nov 12", "show": "Build Wiz AI Show",
             "language": "en", "format": "podcast-2host", "category": "daily",
             "published": "2026-11-12T07:50:00Z", "audio": "episodes/daily-1/episode.mp3"})
        guids = [i.findtext("guid") for i in self.channel("buildwiz").findall("item")]
        self.assertEqual(guids, ["pod"])  # #66: the AI Gazette Show has it
        for lang in ("en", "fr", "vi"):
            with self.subTest(lang=lang):
                self.assertNotIn("daily-1", [i.findtext("guid") for i in self.channel(lang).findall("item")])

    def test_build_wiz_channel_tags(self) -> None:
        ch = self.channel("buildwiz")
        self.assertEqual(ch.findtext("title"), "Build Wiz AI Show")
        self.assertEqual(ch.findtext("language"), "en")
        self.assertEqual(ch.findtext("link"), "https://luongnv.com/podcast/")
        self.assertEqual(ch.findtext(f"{IT}author"), "Build Wiz AI Show")
        self.assertEqual(ch.find(f"{IT}owner/{IT}email").text, "buildwizai@gmail.com")
        self.assertEqual(ch.find(f"{IT}image").get("href"), "https://luongnv.com/podcast/cover-3000.jpg")
        cat = ch.find(f"{IT}category")
        self.assertEqual(cat.get("text"), "Technology")
        self.assertEqual(len(cat), 0)
        self.assertEqual(ch.findtext(f"{IT}explicit"), "false")
        self.assertEqual(feed.FEEDS["buildwiz"]["file"], "feed.xml")

    def test_build_wiz_notes_credit_every_source(self) -> None:
        self.index["episodes"][5].update(
            summary=["One.", "Two.", "Three."],
            voices="OpenRouter · heygen/heygen-voice-1-turbo:free",
            sources=[
                {"title": "Main post", "author": "Ann Author", "url": "https://x.com/a/status/1"},
                {"title": "Guest study", "author": None, "url": "https://example.org/study"},
                {"title": "No link", "author": "Bo", "url": "javascript:alert(1)"},
            ],
        )
        item = self.channel("buildwiz").find("item")
        notes = item.findtext("description")
        self.assertIn("Sources:\n- Main post, Ann Author (https://x.com/a/status/1)", notes)
        self.assertIn("- Guest study (https://example.org/study)", notes)
        self.assertIn("- No link, Bo", notes)
        self.assertNotIn("javascript", notes)
        self.assertIn("Written and voiced with AI", notes)


FIXTURES = ROOT / "tests" / "fixtures" / "feeds"
FIXTURE_NOW = datetime(2026, 11, 10, 9, 0, tzinfo=timezone.utc)
# The fixture feeds were rendered by feed.py before podcast #59 (see tests/fixtures/feeds).
EXISTING = {"en": "feed-en.xml", "fr": "feed-fr.xml", "vi": "feed-vi.xml"}
# Build Wiz AI Show's feed before #66, with the marketing and daily episodes still in it.
BUILDWIZ_BEFORE_66 = "feed.xml"
# The show feeds rendered by feed.py before podcast #66.
SHOW_FIXTURES = {"marketing": "marketing-feed.xml", "gazette": "gazette-feed.xml"}
SHOWS = {
    # key: (title, category, subcategory, cover, tab)
    "marketing": ("Marketing in AI Era Show", "Business", "Marketing", "marketing/cover-3000.jpg", "marketing"),
    "gazette": ("AI Gazette Show", "News", "Tech News", "gazette/cover-3000.jpg", "daily"),
}


class ShowFeedsTest(unittest.TestCase):
    """Podcast #59: Marketing in AI Era Show and AI Gazette Show, built from the Build Wiz AI
    Show episodes of one category, and the existing feeds byte-for-byte as before. Podcast
    #66: those episodes leave Build Wiz AI Show's own feed."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.site = Path(self.tmp.name)
        self.index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
        (self.site / "episodes.json").write_text(json.dumps(self.index), encoding="utf-8")
        (self.site / "art" / "g").mkdir(parents=True)
        (self.site / "art" / "g" / "square.jpg").write_bytes(b"jpg")
        (self.site / "episodes" / "s-en").mkdir(parents=True)
        (self.site / "episodes" / "s-en" / "episode.mp3").write_bytes(b"ID3 fixture audio")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def render(self, key: str) -> str:
        return feed.render_feed(self.index, key, self.site, FIXTURE_NOW)

    def channel(self, key: str) -> ET.Element:
        channel = ET.fromstring(self.render(key).encode("utf-8")).find("channel")
        assert channel is not None
        return channel

    def items(self, key: str) -> dict[str, ET.Element]:
        return {i.findtext("guid"): i for i in self.channel(key).findall("item")}

    def test_existing_feeds_are_byte_for_byte_unchanged(self) -> None:
        for key, name in EXISTING.items():
            with self.subTest(key=key):
                self.assertEqual(self.render(key), (FIXTURES / name).read_text(encoding="utf-8"))
                self.assertEqual(Path(feed.FEEDS[key]["file"]).name, name)

    def test_marketing_feed_holds_only_english_marketing_episodes_newest_first(self) -> None:
        guids = [i.findtext("guid") for i in self.channel("marketing").findall("item")]
        # Not the opted-out one, not the Vietnamese one, not ai/daily/no category, no story.
        self.assertEqual(guids, ["mk-1", "mk-2"])

    def test_gazette_feed_holds_daily_and_weekly_episodes_newest_first(self) -> None:
        guids = [i.findtext("guid") for i in self.channel("gazette").findall("item")]
        self.assertEqual(guids, ["weekly-1", "daily-1"])  # not the entry without audio

    def test_show_feeds_are_byte_for_byte_unchanged(self) -> None:
        for key, name in SHOW_FIXTURES.items():
            with self.subTest(key=key):
                self.assertEqual(self.render(key), (FIXTURES / name).read_text(encoding="utf-8"))

    def test_build_wiz_feed_leaves_out_marketing_and_daily_episodes(self) -> None:
        guids = [i.findtext("guid") for i in self.channel("buildwiz").findall("item")]
        # An ai entry and one without a category stay; no marketing, no daily, no weekly.
        self.assertEqual(guids, ["ai-1", "nocat"])

    def test_build_wiz_feed_is_the_old_one_without_the_show_episodes(self) -> None:
        old = (FIXTURES / BUILDWIZ_BEFORE_66).read_text(encoding="utf-8")
        gone = {"weekly-1", "mk-1", "daily-1", "mk-2"}
        blocks = re.findall(r"  <item>\n.*?  </item>\n", old, flags=re.S)
        self.assertEqual(len(blocks), 6)
        expected = old
        for block in blocks:
            if re.search(r'<guid isPermaLink="false">(.*?)</guid>', block).group(1) in gone:
                expected = expected.replace(block, "")
        # Channel and the ai/no-category items byte for byte; only the four items left.
        self.assertEqual(self.render("buildwiz"), expected)

    def test_build_wiz_feed_keeps_any_other_category(self) -> None:
        next(e for e in self.index["episodes"] if e["id"] == "nocat")["category"] = "others"
        self.assertEqual(list(self.items("buildwiz")), ["ai-1", "nocat"])

    def test_an_odd_category_value_breaks_no_feed(self) -> None:
        next(e for e in self.index["episodes"] if e["id"] == "nocat")["category"] = ["marketing"]
        for key in feed.FEEDS:
            with self.subTest(key=key):
                self.render(key)  # no TypeError
        self.assertIn("nocat", self.items("buildwiz"))  # not a show category

    def test_show_categories_are_every_episode_category_in_feeds(self) -> None:
        self.assertEqual(feed.show_categories(), {"marketing", "daily"})

    def test_a_new_show_feed_leaves_the_build_wiz_feed_by_itself(self) -> None:
        tools = dict(next(e for e in self.index["episodes"] if e["id"] == "ai-1"),
                     id="tools-1", category="tools", published="2026-11-09T12:00:00Z")
        self.index["episodes"].append(tools)
        self.assertIn("tools-1", self.items("buildwiz"))  # no show for ``tools`` yet
        show = dict(feed.FEEDS["marketing"], episode_category="tools", file="tools/feed.xml")
        with mock.patch.dict(feed.FEEDS, {"tools": show}):
            self.assertIn("tools", feed.show_categories())
            self.assertEqual(list(self.items("buildwiz")), ["ai-1", "nocat"])
            self.assertEqual(list(self.items("tools")), ["tools-1"])
            self.assertEqual(list(self.items("marketing")), ["mk-1", "mk-2"])
        self.assertIn("tools-1", self.items("buildwiz"))

    def test_a_show_feed_of_another_language_or_show_takes_nothing_from_the_build_wiz_feed(self) -> None:
        others = {
            "ai-vi": dict(feed.FEEDS["marketing"], lang="vi", episode_category="ai", file="ai-vi/feed.xml"),
            "bedtime": dict(feed.FEEDS["en"], episode_category="ai", file="bedtime/feed.xml"),
        }
        for key, meta in others.items():
            with self.subTest(key=key), mock.patch.dict(feed.FEEDS, {key: meta}):
                self.assertEqual(feed.show_categories(), {"marketing", "daily"})
                self.assertEqual(list(self.items("buildwiz")), ["ai-1", "nocat"])

    def test_entry_without_category_is_in_no_show_feed(self) -> None:
        nocat = next(e for e in self.index["episodes"] if e["id"] == "nocat")
        self.assertNotIn("category", nocat)
        for key in SHOWS:
            with self.subTest(key=key):
                self.assertNotIn("nocat", self.items(key))

    def test_feed_false_leaves_every_feed(self) -> None:
        for key, guid in (("marketing", "mk-1"), ("gazette", "daily-1")):
            with self.subTest(key=key):
                self.assertIn(guid, self.items(key))
                next(e for e in self.index["episodes"] if e["id"] == guid)["feed"] = False
                self.assertNotIn(guid, self.items(key))
                self.assertNotIn(guid, self.items("buildwiz"))

    def test_a_story_with_a_show_category_stays_out_of_the_show_feeds(self) -> None:
        for category, key in (("marketing", "marketing"), ("daily", "gazette")):
            with self.subTest(key=key):
                next(e for e in self.index["episodes"] if e["id"] == "s-en")["category"] = category
                self.assertNotIn("s-en", self.items(key))
                self.assertIn("s-en", self.items("en"))

    def test_an_item_is_the_same_episode_it_was_in_the_build_wiz_feed(self) -> None:
        old = ET.parse(FIXTURES / BUILDWIZ_BEFORE_66).getroot().find("channel")
        before = {i.findtext("guid"): i for i in old.findall("item")}
        for key, guid in (("marketing", "mk-1"), ("gazette", "daily-1")):
            with self.subTest(key=key):
                show, main = self.items(key)[guid], before[guid]
                url = show.find("enclosure").get("url")
                sha = next(e for e in self.index["episodes"] if e["id"] == guid)["audio_sha256"]
                self.assertEqual(url, f"https://luongnv.com/podcast-media/{guid}.mp3?v={sha[:8]}")
                self.assertEqual(show.find("enclosure").attrib, main.find("enclosure").attrib)
                self.assertEqual(show.find("enclosure").get("type"), "audio/mpeg")
                for tag in ("title", "description", "pubDate", f"{IT}duration"):
                    self.assertEqual(show.findtext(tag), main.findtext(tag), tag)

    def test_notes_credit_every_source(self) -> None:
        notes = self.items("marketing")["mk-2"].findtext("description")
        self.assertIn("Sources:\n- Study A, A (https://example.com/a)", notes)
        self.assertIn("- Study B (https://example.com/b)", notes)
        self.assertIn("Written and voiced with AI.", notes)
        self.assertEqual(self.items("marketing")["mk-2"].findtext("title"), "Old marketing <episode>")

    def test_channel_tags(self) -> None:
        for key, (title, category, sub, cover, tab) in SHOWS.items():
            with self.subTest(key=key):
                ch = self.channel(key)
                self.assertEqual(ch.findtext("title"), title)
                self.assertEqual(ch.findtext(f"{IT}author"), title)
                self.assertEqual(ch.findtext("language"), "en")
                self.assertEqual(ch.findtext("link"), f"https://luongnv.com/podcast/?tab={tab}")
                self.assertEqual(ch.find(f"{IT}owner/{IT}name").text, "Build Wiz AI")
                self.assertEqual(ch.find(f"{IT}owner/{IT}email").text, "buildwizai@gmail.com")
                image = f"https://luongnv.com/podcast/{cover}"
                self.assertEqual(ch.find(f"{IT}image").get("href"), image)
                self.assertEqual(ch.findtext("image/url"), image)
                cat = ch.find(f"{IT}category")
                self.assertEqual(cat.get("text"), category)
                self.assertEqual([c.get("text") for c in cat], [sub])
                self.assertEqual(ch.findtext(f"{IT}explicit"), "false")
                self.assertEqual(ch.findtext(f"{IT}type"), "episodic")
                self.assertEqual(ch.findtext("description"), feed.FEEDS[key]["description"])
                self.assertEqual(ch.findtext(f"{IT}summary"), feed.FEEDS[key]["description"])
                self_link = ch.find("{http://www.w3.org/2005/Atom}link").get("href")
                self.assertEqual(self_link, f"https://luongnv.com/podcast/{key}/feed.xml")
                self.assertEqual(ch.findtext("lastBuildDate"), "Tue, 10 Nov 2026 09:00:00 +0000")

    def test_item_links_open_the_episode_on_its_tab(self) -> None:
        self.assertEqual(self.items("gazette")["daily-1"].findtext("link"),
                         "https://luongnv.com/podcast/?tab=daily#daily-1")
        self.assertEqual(self.items("marketing")["mk-1"].findtext("link"),
                         "https://luongnv.com/podcast/?tab=marketing#mk-1")

    def test_descriptions_are_under_spotify_limit(self) -> None:
        for key in SHOWS:
            with self.subTest(key=key):
                self.assertLess(len(feed.FEEDS[key]["description"]), 600)

    def test_write_feeds_creates_the_show_folders_and_skips_build_date_only_changes(self) -> None:
        changed = feed.write_feeds(self.site, FIXTURE_NOW)
        names = sorted(p.relative_to(self.site).as_posix() for p in changed)
        self.assertEqual(names, ["feed.xml", "gazette/feed.xml", "marketing/feed.xml",
                                 "stories/feed-en.xml", "stories/feed-fr.xml", "stories/feed-vi.xml"])
        for key in SHOWS:
            ET.parse(self.site / key / "feed.xml")  # valid XML on disk
        later = datetime(2026, 11, 11, 9, 0, tzinfo=timezone.utc)
        self.assertEqual(feed.write_feeds(self.site, later), [])
        # A new daily episode changes the gazette only (#66: not Build Wiz AI Show's feed).
        self.index["episodes"].append(dict(next(e for e in self.index["episodes"] if e["id"] == "daily-1"),
                                           id="daily-2", published="2026-11-11T07:00:00Z"))
        (self.site / "episodes.json").write_text(json.dumps(self.index), encoding="utf-8")
        names = sorted(p.relative_to(self.site).as_posix() for p in feed.write_feeds(self.site, later))
        self.assertEqual(names, ["gazette/feed.xml"])
        # A new ai episode changes Build Wiz AI Show's feed only.
        self.index["episodes"].append(dict(next(e for e in self.index["episodes"] if e["id"] == "ai-1"),
                                           id="ai-2", published="2026-11-11T08:00:00Z"))
        (self.site / "episodes.json").write_text(json.dumps(self.index), encoding="utf-8")
        names = sorted(p.relative_to(self.site).as_posix() for p in feed.write_feeds(self.site, later))
        self.assertEqual(names, ["feed.xml"])

    def test_list_shows_the_new_feeds(self) -> None:
        out = io.StringIO()
        with mock.patch.object(feed, "SITE", self.site), contextlib.redirect_stdout(out):
            self.assertEqual(feed.main(["list"]), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["feeds"]["marketing"]["url"], "https://luongnv.com/podcast/marketing/feed.xml")
        self.assertEqual(report["feeds"]["gazette"]["url"], "https://luongnv.com/podcast/gazette/feed.xml")
        self.assertEqual([e["id"] for e in report["feeds"]["marketing"]["episodes"]], ["mk-1", "mk-2"])
        self.assertEqual([e["id"] for e in report["feeds"]["gazette"]["episodes"]], ["weekly-1", "daily-1"])

    def test_the_site_build_wiz_feed_holds_no_show_episode(self) -> None:
        index = json.loads((feed.SITE / feed.INDEX).read_text(encoding="utf-8"))
        category = {e.get("id"): e.get("category") for e in index["episodes"]}
        channel = ET.parse(feed.SITE / feed.FEEDS["buildwiz"]["file"]).getroot().find("channel")
        guids = [i.findtext("guid") for i in channel.findall("item")]
        self.assertEqual(guids, [e["id"] for e in feed.feed_episodes(index, "buildwiz")])
        self.assertEqual(feed.show_categories(), {"marketing", "daily"})
        self.assertFalse({category[g] for g in guids} & feed.show_categories())
        # Every English Build Wiz AI Show entry not of a show category is in it.
        expected = {e["id"] for e in index["episodes"]
                    if e.get("show") == feed.PODCAST_SHOW and (e.get("language") or "en") == "en"
                    and e.get("audio") and e.get("feed") is not False
                    and e.get("category") not in feed.show_categories()}
        self.assertEqual(set(guids), expected)

    def test_every_channel_cover_is_a_3000_px_jpeg_on_the_site(self) -> None:
        for key, meta in feed.FEEDS.items():
            with self.subTest(key=key):
                data = (feed.SITE / meta["image"]).read_bytes()
                self.assertEqual(data[:2], b"\xff\xd8")  # JPEG
                if key in SHOWS:
                    self.assertEqual(_jpeg_size(data), (3000, 3000))
                    self.assertLess(len(data), 512 * 1024)  # a JPEG, not a PNG: docs/ stays small


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a JPEG's start-of-frame marker."""
    i = 2
    while i + 9 < len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            height = int.from_bytes(data[i + 5:i + 7], "big")
            width = int.from_bytes(data[i + 7:i + 9], "big")
            return width, height
        i += 2 + length
    return None


if __name__ == "__main__":
    unittest.main()
