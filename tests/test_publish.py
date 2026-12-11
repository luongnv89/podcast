"""Tests for scripts/publish.py: the sources and guests of an episode entry.

Standard library only, no network: ``python3 -m unittest discover -s tests``.
Each test builds a fake delivered DropCast job and a fake site in a temp folder.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from media_fake import FakeMedia

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("publish", ROOT / "scripts" / "publish.py")
assert _spec is not None and _spec.loader is not None
publish = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(publish)

MAIN = {
    "title": "Why cities are bringing back quiet hours",
    "author": "Jane Example",
    "url": "https://example.com/articles/quiet-hours",
    "published": "2026-10-01",
    "kind": "article",
}
EXTRA = {
    "id": "rivers-study",
    "title": "A study of quiet",
    "url": "https://example.org/studies/quiet",
    "author": "Sam Rivers",
}
HOSTS = [
    {"id": "host_a", "name": "Bob", "role": "host-curious"},
    {"id": "host_b", "name": "Alice", "role": "host-expert"},
]
MAYA = {"id": "maya", "name": "Maya", "role": "guest-maya", "presents": ["rivers-study"]}


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class EpisodeCreditsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.site = self.tmp / "docs"
        self.job = self.tmp / "2026-11-05_quiet-hours"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_job(self, sources, speakers, result=None, fact_check_pass=None, music=None) -> None:
        job = self.job
        script = {
            "title": "Quiet hours",
            "format": "podcast-2host",
            "language": "en",
            "show": {"hosts": {"host_a": "Bob", "host_b": "Alice"}},
            "sources": sources,
            "speakers": speakers,
        }
        if fact_check_pass is not None:
            script["fact_check_pass"] = fact_check_pass
        _write(job / "script.json", script)
        _write(job / "source.json", MAIN)
        _write(job / "job.json", {"steps": {"render": {"status": "done"}}})
        run = {"engine": "openrouter", "episode": "episode.mp3", "duration_s": 300,
               "finished": "2026-11-05T10:00:00Z"}
        if music is not None:
            run["music"] = music
        _write(job / "run.json", run)
        _write(job / "result.json", result if result is not None else {"status": "awaiting"})
        (job / "episode.mp3").write_bytes(b"ID3fake")

    def entry(self) -> dict:
        entry, _ = publish.episode_entry(self.job, self.site, media=FakeMedia())
        return entry

    def test_single_source_entry_has_no_new_keys(self) -> None:
        self.make_job([MAIN["url"]], HOSTS)
        entry = self.entry()
        self.assertNotIn("sources", entry)
        self.assertNotIn("guests", entry)
        self.assertEqual(entry["source"]["url"], MAIN["url"])

    def test_extra_sources_from_script_and_fetched_page(self) -> None:
        listed = dict(EXTRA, author=None)  # a null listed author is read from the page
        self.make_job([MAIN["url"], listed], [*HOSTS, MAYA])
        _write(self.job / "sources" / "rivers-study" / "source.json",
               {"id": "rivers-study", "author": "Sam Rivers", "title": "A study of quiet"})
        entry = self.entry()
        self.assertEqual(
            entry["sources"],
            [
                {"title": MAIN["title"], "author": MAIN["author"], "url": MAIN["url"]},
                {"title": EXTRA["title"], "author": "Sam Rivers", "url": EXTRA["url"]},
            ],
        )
        self.assertEqual(entry["guests"], [{"name": "Maya", "presents": ["A study of quiet"]}])
        # The main source keeps its existing field.
        self.assertEqual(entry["source"]["title"], MAIN["title"])

    def test_result_delivery_sources_preferred(self) -> None:
        result = {
            "status": "delivered",
            "delivery": {
                "sources": [
                    {"id": "main", "title": "file notes.md", "author": None, "url": None,
                     "label": "file notes.md"},
                    {"id": "rivers-study", "title": "A Study of Quiet (delivered)",
                     "author": "Sam Rivers", "url": EXTRA["url"]},
                ]
            },
        }
        self.make_job([MAIN["url"], EXTRA], [*HOSTS, MAYA], result=result)
        entry = self.entry()
        # The main source still comes from source.json (no local file label).
        self.assertEqual(entry["sources"][0]["title"], MAIN["title"])
        self.assertEqual(entry["sources"][1]["title"], "A Study of Quiet (delivered)")
        self.assertEqual(entry["guests"][0]["presents"], ["A Study of Quiet (delivered)"])
        self.assertNotIn("label", json.dumps(entry["sources"]))

    def test_stale_result_sources_ignored(self) -> None:
        result = {"delivery": {"sources": [{"id": "main", "title": "x", "url": None}]}}
        self.make_job([MAIN["url"], EXTRA], [*HOSTS, MAYA], result=result)
        entry = self.entry()
        self.assertEqual([s["title"] for s in entry["sources"]], [MAIN["title"], EXTRA["title"]])

    def test_fact_check_report_fills_missing_fields(self) -> None:
        listed = {"id": "rivers-study", "title": None, "url": EXTRA["url"], "author": None}
        report = {"sources": [dict(EXTRA, claims=2, supported=2)]}
        self.make_job([MAIN["url"], listed], HOSTS, fact_check_pass=report)
        entry = self.entry()
        self.assertEqual(entry["sources"][1],
                         {"title": EXTRA["title"], "author": "Sam Rivers", "url": EXTRA["url"]})
        self.assertNotIn("guests", entry)

    def test_symlinked_fetched_source_not_read(self) -> None:
        outside = self.tmp / "elsewhere" / "source.json"
        _write(outside, {"author": "Someone Else", "title": "Not this"})
        listed = {"id": "rivers-study", "title": None, "url": EXTRA["url"], "author": None}
        self.make_job([MAIN["url"], listed], HOSTS)
        (self.job / "sources").mkdir()
        (self.job / "sources" / "rivers-study").symlink_to(outside.parent)
        entry = self.entry()
        self.assertEqual(entry["sources"][1],
                         {"title": "rivers-study", "author": None, "url": EXTRA["url"]})

    def test_index_round_trip_keeps_keys(self) -> None:
        self.make_job([MAIN["url"], EXTRA], [*HOSTS, MAYA])
        entry = self.entry()
        self.assertTrue(publish.update_index(self.site, [entry]))
        saved = json.loads((self.site / "episodes.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["episodes"][0]["sources"], entry["sources"])
        self.assertEqual(saved["episodes"][0]["guests"], entry["guests"])

class RobustCreditsTest(EpisodeCreditsTest):
    """Review of PR #8: bad fields never crash a publish run, links stay http(s)."""

    def test_badly_formed_fields_do_not_crash(self) -> None:
        maya = dict(MAYA, presents=[{"id": "rivers-study"}, "rivers-study"])
        result = {"delivery": "not a dict"}
        self.make_job([MAIN["url"], EXTRA], [*HOSTS, maya], result=result,
                      fact_check_pass="not a dict")
        entry = self.entry()
        self.assertEqual(entry["guests"], [{"name": "Maya", "presents": [EXTRA["title"]]}])

    def test_sources_value_that_is_not_a_list(self) -> None:
        self.make_job(5, HOSTS)
        self.assertNotIn("sources", self.entry())

    def test_symlinked_sources_folder_not_read(self) -> None:
        listed = dict(EXTRA, author=None)
        self.make_job([MAIN["url"], listed], HOSTS)
        outside = self.tmp / "elsewhere"
        _write(outside / "rivers-study" / "source.json", {"author": "Someone Else"})
        (self.job / "sources").symlink_to(outside, target_is_directory=True)
        self.assertIsNone(self.entry()["sources"][1]["author"])

    def test_delivered_null_title_is_filled_from_the_fetched_page(self) -> None:
        result = {"delivery": {"sources": [
            {"id": "main", "title": "x", "url": None},
            {"id": "rivers-study", "title": None, "author": None, "url": None},
        ]}}
        listed = {"id": "rivers-study", "title": None, "url": EXTRA["url"], "author": None}
        self.make_job([MAIN["url"], listed], [*HOSTS, MAYA], result=result)
        _write(self.job / "sources" / "rivers-study" / "source.json",
               {"id": "rivers-study", "author": "Sam Rivers", "title": "A study of quiet"})
        entry = self.entry()
        self.assertEqual(entry["sources"][1],
                         {"title": EXTRA["title"], "author": "Sam Rivers", "url": EXTRA["url"]})
        self.assertEqual(entry["guests"][0]["presents"], [EXTRA["title"]])

    def test_only_http_links_are_published(self) -> None:
        listed = dict(EXTRA, url="javascript:alert(1)")
        self.make_job([MAIN["url"], listed], HOSTS)
        self.assertIsNone(self.entry()["sources"][1]["url"])


CREDIT = (
    '"Music Box Theme" by Kevin MacLeod (incompetech.com), licensed under Creative '
    "Commons: By Attribution 4.0 License http://creativecommons.org/licenses/by/4.0/"
)


class MusicCreditTest(EpisodeCreditsTest):
    """Licensed music credited per episode, from run.json ``music.credit``."""

    def test_credit_is_published(self) -> None:
        music = {"title": "Music Box Theme", "author": "Kevin MacLeod",
                 "licence": "CC-BY-4.0", "source": "incompetech.com", "credit": f"  {CREDIT} "}
        self.make_job([MAIN["url"]], HOSTS, music=music)
        entry = self.entry()
        self.assertEqual(entry["music_credit"], CREDIT)
        self.assertTrue(publish.update_index(self.site, [entry]))
        saved = json.loads((self.site / "episodes.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["episodes"][0]["music_credit"], CREDIT)

    def test_republishing_the_same_credit_changes_nothing(self) -> None:
        music = {"title": "Music Box Theme", "author": "Kevin MacLeod",
                 "licence": "CC-BY-4.0", "source": "incompetech.com", "credit": CREDIT}
        self.make_job([MAIN["url"]], HOSTS, music=music)
        self.assertTrue(publish.update_index(self.site, [self.entry()]))
        before = (self.site / "episodes.json").read_text(encoding="utf-8")
        self.assertFalse(publish.update_index(self.site, [self.entry()]))
        self.assertEqual((self.site / "episodes.json").read_text(encoding="utf-8"), before)

    def test_run_json_wins_over_result_json(self) -> None:
        # result.json is not final when DropCast calls the publisher: never read from it.
        result = {"status": "awaiting", "music": {"credit": "stale"}}
        self.make_job([MAIN["url"]], HOSTS, result=result, music={"credit": CREDIT})
        self.assertEqual(self.entry()["music_credit"], CREDIT)

    def test_no_credit_no_key(self) -> None:
        for music in (None, {"credit": None}, {"credit": ""}, {"credit": "   "},
                      {"credit": 5}, {"title": "Theme"}, "not a dict", []):
            with self.subTest(music=music):
                self.make_job([MAIN["url"]], HOSTS, music=music)  # None: no music key
                self.assertNotIn("music_credit", self.entry())


JPG = b"\xff\xd8\xff\xe0fake-jpeg"


def _art(folder: Path, files=("wide", "square", "thumb"), alt: str | None = "A girl in a red cap.") -> None:
    (folder / "illustration").mkdir(parents=True, exist_ok=True)
    for name in files:
        (folder / "illustration" / f"{name}.jpg").write_bytes(JPG + name.encode())
    if alt is not None:
        (folder / "illustration" / "alt.txt").write_text(f"  {alt}\n", encoding="utf-8")


class IllustrationTest(EpisodeCreditsTest):
    """One story illustration, shared by its language versions (docs/art/<key>/)."""

    GROUP = "2026-11-06_little-red-cap"

    def story_job(self, group: str | None = GROUP) -> None:
        self.make_job([MAIN["url"]], HOSTS)
        script = json.loads((self.job / "script.json").read_text(encoding="utf-8"))
        script["format"] = "bedtime-story"
        if group is not None:
            script["story_group"] = group
        _write(self.job / "script.json", script)

    def sibling(self, name: str, group: str = GROUP) -> Path:
        folder = self.tmp / name
        _write(folder / "script.json", {"title": name, "story_group": group})
        return folder

    def test_own_folder(self) -> None:
        self.story_job(group=None)
        _art(self.job)
        self.assertEqual(publish.find_illustration(self.job), self.job / "illustration")
        entry, changed = publish.episode_entry(self.job, self.site, media=FakeMedia())
        key = self.job.name  # no story group: the episode id
        self.assertEqual(entry["image"], {"square": f"art/{key}/square.jpg", "wide": f"art/{key}/wide.jpg",
                                          "thumb": f"art/{key}/thumb.jpg", "alt": "A girl in a red cap."})
        for name in ("wide", "square", "thumb"):
            dest = self.site / "art" / key / f"{name}.jpg"
            self.assertEqual(dest.read_bytes(), JPG + name.encode())
            self.assertIn(dest, changed)
        # The same bytes again: nothing to copy, nothing changed.
        _, again = publish.episode_entry(self.job, self.site, media=FakeMedia())
        self.assertFalse([p for p in again if "/art/" in str(p)])

    def test_group_fallback(self) -> None:
        self.story_job()
        other = self.sibling("2026-11-06_little-red-cap-en")
        _art(other, alt=None)
        self.sibling("2026-11-06_unrelated", group="other")
        _art(self.tmp / "2026-11-06_unrelated")
        self.assertEqual(publish.find_illustration(self.job), other / "illustration")
        entry, changed = publish.episode_entry(self.job, self.site, media=FakeMedia())
        self.assertEqual(entry["image"]["wide"], f"art/{self.GROUP}/wide.jpg")
        self.assertIsNone(entry["image"]["alt"])
        self.assertEqual(len([p for p in changed if "/art/" in str(p)]), 3)

    def test_incomplete_folder_ignored(self) -> None:
        self.story_job()
        _art(self.job, files=("wide", "square"))  # no thumb
        first = self.sibling("2026-11-06_little-red-cap-a")
        _art(first, files=("wide", "thumb"))
        second = self.sibling("2026-11-06_little-red-cap-b")
        _art(second)
        self.assertEqual(publish.find_illustration(self.job), second / "illustration")
        (second / "illustration" / "thumb.jpg").unlink()
        self.assertIsNone(publish.find_illustration(self.job))
        self.assertNotIn("image", publish.episode_entry(self.job, self.site, media=FakeMedia())[0])

    def test_unsafe_key_rejected(self) -> None:
        for key in ("../evil", "a/b", "..", "a..b", "", ".hidden", "a\\b", None, 5):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    publish.art_key(key)
        self.assertEqual(publish.art_key("2026-11-06_little-red-cap"), "2026-11-06_little-red-cap")
        self.story_job(group="../evil")
        _art(self.job)
        entry, changed = publish.episode_entry(self.job, self.site, media=FakeMedia())
        self.assertNotIn("image", entry)
        self.assertTrue(entry["_art_problems"])
        self.assertFalse((self.tmp / "evil").exists())
        self.assertFalse((self.site / "art").exists())

    def test_no_art_no_key(self) -> None:
        self.story_job()
        entry = self.entry()
        self.assertNotIn("image", entry)
        self.assertNotIn("_art_problems", entry)

    def test_previous_image_is_kept(self) -> None:
        self.story_job()
        image = {"square": f"art/{self.GROUP}/square.jpg", "wide": f"art/{self.GROUP}/wide.jpg",
                 "thumb": f"art/{self.GROUP}/thumb.jpg", "alt": "Kept."}
        _write(self.site / "episodes.json", {"episodes": [{"id": self.job.name, "image": image}]})
        self.assertEqual(self.entry()["image"], image)
        # An unsafe path in the old entry is not carried over.
        bad = dict(image, wide="../../etc/passwd")
        _write(self.site / "episodes.json", {"episodes": [{"id": self.job.name, "image": bad}]})
        self.assertNotIn("image", self.entry())

    def test_backfill_fills_images(self) -> None:
        jobs = self.tmp / "jobs"
        en = jobs / f"{self.GROUP}-en"
        _write(en / "script.json", {"story_group": self.GROUP})
        _art(en)
        _write(jobs / self.GROUP / "script.json", {"story_group": self.GROUP})  # vi: no art
        episodes = [
            {"id": self.GROUP, "story_group": self.GROUP, "description": "d", "file_name": "f.mp3"},
            {"id": f"{self.GROUP}-fr", "story_group": self.GROUP, "description": "d", "file_name": "f.mp3"},
            {"id": f"{self.GROUP}-en", "story_group": self.GROUP, "description": "d", "file_name": "f.mp3"},
            {"id": "pod", "description": "d", "file_name": "f.mp3", "tags": ["AI"]},  # tagged already (#69)
        ]
        _write(self.site / "episodes.json", {"version": 1, "episodes": episodes})
        art: list[Path] = []
        changed, filled = publish.backfill(self.site, jobs, art)
        self.assertTrue(changed)
        self.assertEqual([f["id"] for f in filled], [e["id"] for e in episodes[:3]])
        self.assertEqual({f["image"] for f in filled}, {f"art/{self.GROUP}"})
        self.assertEqual(sorted(p.name for p in art), ["square.jpg", "thumb.jpg", "wide.jpg"])
        saved = json.loads((self.site / "episodes.json").read_text(encoding="utf-8"))["episodes"]
        for entry in saved[:3]:
            self.assertEqual(entry["image"]["thumb"], f"art/{self.GROUP}/thumb.jpg")
            self.assertEqual(entry["image"]["alt"], "A girl in a red cap.")
        self.assertNotIn("image", saved[3])
        self.assertEqual(publish.backfill(self.site, jobs), (False, []))


STORY = "Once Upon a Time Show"
BUILD = "Build Wiz AI Show"


class ShowRoutingTest(EpisodeCreditsTest):
    """Stories go to Once Upon a Time Show (DropCast #129); podcasts stay Build Wiz AI Show."""

    def make_show_job(self, fmt, script_show=None, brief_show=None, result=None) -> None:
        self.make_job([MAIN["url"]], HOSTS, result=result)
        script = json.loads((self.job / "script.json").read_text(encoding="utf-8"))
        script["format"] = fmt
        if script_show is not None:
            script["show"] = dict(script["show"], name=script_show)
        _write(self.job / "script.json", script)
        if brief_show is not None:
            _write(self.job / "brief.json", {"format": fmt, "show": brief_show})

    def test_podcast_unchanged(self) -> None:
        for fmt in ("podcast-2host", "solo-explainer"):
            with self.subTest(fmt=fmt):
                self.make_show_job(fmt, BUILD, {"name": BUILD, "register": "show"})
                self.assertEqual(self.entry()["show"], BUILD)

    def test_story_job_goes_to_the_story_show(self) -> None:
        for fmt in ("bedtime-story", "storytelling"):
            with self.subTest(fmt=fmt):
                register = "bedtime" if fmt == "bedtime-story" else "story"
                self.make_show_job(fmt, STORY, {"name": STORY, "register": register})
                self.assertEqual(self.entry()["show"], STORY)

    def test_legacy_story_with_the_build_wiz_name_is_routed_by_format(self) -> None:
        # A story briefed before #126: script.json and brief.json both say Build Wiz AI Show.
        self.make_show_job("bedtime-story", BUILD, {"name": BUILD, "register": "bedtime"})
        entry = self.entry()
        self.assertEqual(entry["show"], STORY)
        self.assertEqual(entry["category"], "bedtime")
        self.make_show_job("storytelling", BUILD)  # no brief.json at all
        self.assertEqual(self.entry()["show"], STORY)

    def test_story_named_by_the_brief_or_script_only(self) -> None:
        # A story format this site does not know yet, named by its brief or script.
        self.make_show_job("fable", None, {"name": STORY, "register": "story"})
        self.assertEqual(self.entry()["show"], STORY)
        self.make_show_job("fable", STORY)
        self.assertEqual(self.entry()["show"], STORY)

    def test_old_or_unknown_show_names_publish_as_build_wiz(self) -> None:
        self.make_show_job("podcast-2host", "The AI Show", {"name": "The AI Show"})
        self.assertEqual(self.entry()["show"], BUILD)
        (self.job / "brief.json").write_text("not json", encoding="utf-8")
        self.assertEqual(self.entry()["show"], BUILD)

    def test_result_json_is_not_read_for_the_show(self) -> None:
        # result.json is not final when DropCast calls the publisher.
        result = {"status": "awaiting", "delivery": {"show": STORY}}
        self.make_show_job("podcast-2host", BUILD, result=result)
        self.assertEqual(self.entry()["show"], BUILD)

    def test_index_lists_both_shows(self) -> None:
        self.make_show_job("bedtime-story", STORY)
        self.assertTrue(publish.update_index(self.site, [self.entry()]))
        saved = json.loads((self.site / "episodes.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["show"]["name"], BUILD)
        self.assertEqual([s["name"] for s in saved["shows"]], [BUILD, STORY])
        self.assertEqual(saved["shows"][1]["page"], "stories/")
        self.assertEqual(saved["episodes"][0]["show"], STORY)


class StoryGroupTest(EpisodeCreditsTest):
    """One story in several languages (DropCast #136): ``story_group`` and ``language``."""

    def make_story(self, **fields) -> None:
        self.make_job([MAIN["url"]], HOSTS)
        script = json.loads((self.job / "script.json").read_text(encoding="utf-8"))
        script.update(format="bedtime-story", **fields)
        for key in [k for k, v in script.items() if v is None]:
            del script[key]
        _write(self.job / "script.json", script)

    def test_group_and_language_are_copied(self) -> None:
        for lang in ("en", "fr", "vi"):
            with self.subTest(lang=lang):
                self.make_story(story_group="2026-11-05_cinderella", language=lang)
                entry = self.entry()
                self.assertEqual(entry["story_group"], "2026-11-05_cinderella")
                self.assertEqual(entry["language"], lang)

    def test_group_is_trimmed(self) -> None:
        self.make_story(story_group="  2026-11-05_cinderella \n", language="fr")
        self.assertEqual(self.entry()["story_group"], "2026-11-05_cinderella")

    def test_old_job_has_no_group_key(self) -> None:
        self.make_story(language="vi")
        entry = self.entry()
        self.assertNotIn("story_group", entry)
        self.assertEqual(entry["language"], "vi")
        self.make_story(language=None)  # no language at all: English, as before
        self.assertEqual(self.entry()["language"], "en")

    def test_bad_group_values_are_left_out(self) -> None:
        for bad in ("", "   ", 5, ["a"], {"id": "a"}, True):
            with self.subTest(bad=bad):
                self.make_story(story_group=bad, language="en")
                self.assertNotIn("story_group", self.entry())

    def test_result_json_is_not_read_for_the_group(self) -> None:
        self.make_story(language="fr")
        _write(self.job / "result.json", {"status": "delivered", "story_group": "x",
                                          "delivery": {"story_group": "x", "language": "en"}})
        entry = self.entry()
        self.assertNotIn("story_group", entry)
        self.assertEqual(entry["language"], "fr")

    def test_index_round_trip_keeps_the_group(self) -> None:
        self.make_story(story_group="2026-11-05_cinderella", language="vi")
        self.assertTrue(publish.update_index(self.site, [self.entry()]))
        saved = json.loads((self.site / "episodes.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["episodes"][0]["story_group"], "2026-11-05_cinderella")
        self.assertEqual(saved["episodes"][0]["language"], "vi")
        self.assertFalse(publish.update_index(self.site, [self.entry()]))


class DailyCategoryTest(EpisodeCreditsTest):
    """The Daily tab: named by category.txt or --category, kept on re-publish, never guessed."""

    def test_categories_put_daily_after_ai(self) -> None:
        self.assertEqual(publish.CATEGORIES, ("ai", "daily", "bedtime", "marketing", "others"))

    def test_category_txt_daily_is_accepted(self) -> None:
        self.make_job([MAIN["url"]], HOSTS)
        (self.job / "category.txt").write_text("Daily\n", encoding="utf-8")
        self.assertEqual(self.entry()["category"], "daily")

    def test_category_argument_daily_wins(self) -> None:
        self.make_job([MAIN["url"]], HOSTS)
        (self.job / "category.txt").write_text("ai", encoding="utf-8")
        entry, _ = publish.episode_entry(self.job, self.site, "daily", media=FakeMedia())
        self.assertEqual(entry["category"], "daily")

    def test_cli_accepts_category_daily(self) -> None:
        # A valid choice reaches publish.py's own check (one job folder needed); a bad one
        # is refused by argparse itself.
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(publish.main(["--category", "daily"]), 2)
        self.assertIn("--category needs exactly one job folder", err.getvalue())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            publish.main(["--category", "weekly"])

    def test_existing_daily_entry_is_kept(self) -> None:
        self.make_job([MAIN["url"]], HOSTS)
        _write(self.site / "episodes.json",
               {"version": 1, "episodes": [{"id": self.job.name, "category": "daily"}]})
        self.assertEqual(self.entry()["category"], "daily")

    def test_guess_never_returns_daily(self) -> None:
        cases = [
            ("Daily AI news: the last day in agents", ["Today's AI news, daily."], "podcast-2host"),
            ("Daily", ["daily daily daily"], None),
            ("Your daily marketing brief", ["Growth and SEO, every day."], "podcast-2host"),
            ("Daily", [], "bedtime-story"),
        ]
        for title, summary, fmt in cases:
            with self.subTest(title=title):
                self.assertNotEqual(publish.guess_category(title, summary, fmt), "daily")
        self.make_job([MAIN["url"]], HOSTS)
        script = json.loads((self.job / "script.json").read_text(encoding="utf-8"))
        _write(self.job / "script.json", dict(script, title="Daily AI news roundup"))
        self.assertEqual(self.entry()["category"], "ai")  # no category.txt: guessed, not daily


def audio_is_published(e: dict) -> bool:
    """The episode's MP3 is on the site (before podcast #30), a media-repo release asset
    (#30), or on the media repo's GitHub Pages site (#33)."""
    if publish.local_audio_id(e["audio"]):
        return (ROOT / "docs" / e["audio"]).is_file()
    repo = publish.entry_media_repo(e)[0]
    return e["audio"] in (publish.audio_url(repo, e["id"]), publish.pages_url(repo, e["id"])) \
        and bool(e.get("audio_sha256"))


class SiteMigrationTest(unittest.TestCase):
    """The live index after #129: stories moved to their own page, nothing removed."""

    def setUp(self) -> None:
        self.data = json.loads((ROOT / "docs" / "episodes.json").read_text(encoding="utf-8"))
        self.episodes = self.data["episodes"]

    def test_stories_are_on_the_story_show(self) -> None:
        stories = {e["id"] for e in self.episodes if e["show"] == STORY}
        self.assertTrue({"2026-11-04_the-golden-touch",
                         "2026-11-05_cinderella-or-the-little-glass-slipper"} <= stories)
        for e in self.episodes:
            with self.subTest(id=e["id"]):
                story = e.get("format") in publish.STORY_FORMATS
                self.assertEqual(e["show"], STORY if story else BUILD)
                if story:
                    self.assertTrue(audio_is_published(e))

    def test_no_episode_removed(self) -> None:
        self.assertGreaterEqual(len(self.episodes), 10)
        self.assertEqual(len({e["id"] for e in self.episodes}), len(self.episodes))
        for e in self.episodes:
            self.assertTrue(audio_is_published(e), e["id"])

    def test_both_pages_share_the_index_and_script(self) -> None:
        main = (ROOT / "docs" / "ai" / "index.html").read_text(encoding="utf-8")
        stories = (ROOT / "docs" / "stories" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="../stories/"', main)
        self.assertNotIn('id: "bedtime"', main)
        # Both pages load the same shared script and stylesheet, with the same cache-busting version.
        main_v = re.search(r'<script src="\.\./site\.js\?v=(\w+)"></script>', main)
        story_v = re.search(r'<script src="\.\./site\.js\?v=(\w+)"></script>', stories)
        self.assertTrue(main_v and story_v)
        self.assertEqual(main_v.group(1), story_v.group(1))
        self.assertIn(f'href="../site.css?v={main_v.group(1)}"', main)
        self.assertIn(f'href="../site.css?v={main_v.group(1)}"', stories)
        self.assertIn('data: "../episodes.json"', main)
        self.assertIn('data: "../episodes.json"', stories)
        self.assertIn("<h1>Once Upon a <span", stories)
        self.assertEqual([s["name"] for s in self.data["shows"]], [BUILD, STORY])
        self.assertEqual([s["page"] for s in publish.SHOWS], ["ai/", "stories/"])

    def test_each_tab_is_its_own_show_page(self) -> None:
        # The old tabs of Build Wiz AI Show's page are show pages since the hub (podcast #62):
        # ai (and others), daily on AI Gazette Show's, marketing on Marketing in AI Era Show's.
        for key, words in (("ai", '"Big AI ideas, made clear for builders. <strong>Bob</strong>'),
                           ("gazette", "The AI news of the last day, in about eight minutes. <strong>Bob</strong> and "
                                       "<strong>Alice</strong> unpack the stories every morning."),
                           ("marketing", "Marketing, studied one source at a time.")):
            with self.subTest(page=key):
                html = (ROOT / "docs" / key / "index.html").read_text(encoding="utf-8")
                self.assertIn(f'    key: "{key}",\n', html)
                self.assertIn(words.lstrip('"'), html)
                tabs = html[html.index("tabs: ["):html.index("],\n  };")]
                self.assertEqual(re.findall(r'\{ id: "(\w+)"', tabs), ["all"])
        hub = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertIn('legacyTabs: { ai: "ai/", others: "ai/", daily: "gazette/", marketing: "marketing/", bedtime: "stories/" },', hub)

if __name__ == "__main__":
    unittest.main()
