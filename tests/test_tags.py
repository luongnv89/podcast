"""Episode tags (podcast #69): extraction, the override file, backfill, publish, pages, site.js.

Standard library only, no network. The checks that run site.js's own code need ``node`` and
are skipped without it. The behaviour in a browser (filter row, chips, ``?tag=`` links, 1280
and 375 px) is checked with headless Chromium, see the PR.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from media_fake import FakeMedia

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
JS = (DOCS / "site.js").read_text(encoding="utf-8")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tags = _load("tags")
pages = _load("pages")
publish = _load("publish")


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if not isinstance(data, str) else data, encoding="utf-8")


def vocab(**groups) -> "tags.Vocabulary":
    """A small vocabulary: ``podcast=[{...tags}]`` / ``story=[...]``, plus fallback and redundant."""
    data = {"groups": [], "fallback": {"ai": "AI", "daily": "AI News", "marketing": "Marketing", "story": "Bedtime Story"},
            "redundant": {"marketing": ["Marketing"]}}
    for scope, specs in groups.items():
        for spec in specs:
            data["groups"].append({"name": scope, "scope": scope, "tags": spec})
    return tags.Vocabulary(data)


def ep(title: str = "", summary: list[str] | None = None, description: str = "", **extra) -> dict:
    e = {"id": "x", "title": title, "summary": summary or [], "description": description, "category": "ai",
         "show": "Build Wiz AI Show", "format": "podcast-2host", "language": "en"}
    e.update(extra)
    return e


V = vocab(podcast=[{
    "AI Agents": ["ai agent", "ai agents", "agents"],
    "Meta": ["=Meta"],
    "OpenAI": ["openai", "chatgpt"],
    "Anthropic": ["anthropic", "=Claude"],
    "Evals": ["evals"],
    "Security": ["security"],
    "Startups": ["startup", "startups"],
    "Video": ["video"],
    "Marketing": ["marketing"],
    "AI": ["=AI"],
    "Research": {"match_label": False, "aliases": ["papers"]},
}], story=[{
    "Aesop": {"aliases": ["aesop", "ésope"], "implies": ["Fable"]},
    "Fable": ["fable"],
    "Animals": ["lion", "souris", "sư tử"],
}])


class SlugTest(unittest.TestCase):
    def test_slugs(self) -> None:
        cases = {"AI Agents": "ai-agents", "Barker & Sinclair": "barker-sinclair", "Fine-Tuning": "fine-tuning",
                 "a16z": "a16z", "Ésope": "esope", "  --X--  ": "x", "": "", None: "", "Tiếng Việt": "tieng-viet"}
        for label, want in cases.items():
            with self.subTest(label=label):
                self.assertEqual(tags.slug(label), want)
                self.assertEqual(pages.tag_slug(label), want)


class ExtractionTest(unittest.TestCase):
    def test_word_boundaries_and_case(self) -> None:
        # "AI" (exact case) never inside a word; "agents" not inside "agentsmith"; =Meta only in its case
        # and not inside a hyphenated word.
        self.assertEqual(tags.extract(ep("Paid plans for agentsmith"), V), ["AI"])  # nothing: the fallback
        self.assertEqual(tags.scores(ep("Paid plans for agentsmith, reopenaid"), V), [])
        self.assertEqual([t for t, _, _ in tags.scores(ep("The meta lesson"), V)], [])
        self.assertEqual([t for t, _, _ in tags.scores(ep("Meta-Harness wins"), V)], [])
        self.assertEqual([t for t, _, _ in tags.scores(ep("Meta ships ads; AI agents too"), V)], ["Meta", "AI Agents", "AI"])
        # Case-insensitive otherwise, typographic apostrophes and line breaks are plain text.
        self.assertEqual(tags.extract(ep("OPENAI’s plan", ["anthropic\nreplies"]), V), ["OpenAI", "Anthropic"])
        self.assertEqual(tags.extract(ep("ai\nagents in a line break"), V), ["AI Agents"])

    def test_label_can_be_left_out(self) -> None:
        self.assertEqual([t for t, _, _ in tags.scores(ep("New research on video"), V)], ["Video"])
        self.assertIn("Research", tags.extract(ep("Ten papers explained"), V))

    def test_ranking_title_then_summary_then_description(self) -> None:
        e = ep("Startups now", ["Evals matter.", "Also OpenAI."], "Security first. OpenAI again.")
        # Security is in the description only: not enough on a podcast episode (MIN_SCORE 4).
        self.assertEqual(tags.extract(e, V), ["Startups", "OpenAI", "Evals"])
        got = {t: (s, where) for t, s, where in tags.scores(e, V)}
        self.assertEqual(got["OpenAI"], (6, ["summary", "description"]))
        self.assertEqual(got["Startups"], (8, ["title"]))
        self.assertNotIn("Security", got)
        # A tie goes to the one found first in the text.
        self.assertEqual(tags.extract(ep("Video and security"), V)[:2], ["Video", "Security"])
        self.assertEqual(tags.extract(ep("Security and video"), V)[:2], ["Security", "Video"])

    def test_cap(self) -> None:
        e = ep("AI agents, Meta, OpenAI, Claude, evals, security, startups and video")
        self.assertEqual(len(tags.extract(e, V)), tags.MAX_TAGS)
        # "AI" and "AI agents" start at the same place: the vocabulary's order decides.
        self.assertEqual(tags.extract(e, V), ["AI Agents", "AI", "Meta", "OpenAI", "Anthropic", "Evals"])

    def test_sources_alone_are_not_enough_but_add_up(self) -> None:
        e = ep("Plain title", sources=[{"title": "OpenAI on video"}])
        self.assertEqual(tags.extract(e, V), ["AI"])  # the fallback
        e = ep("Plain title", ["We test the video."], sources=[{"title": "Security, and OpenAI on video"}])
        self.assertEqual(tags.extract(e, V), ["Video"])
        self.assertEqual(tags.scores(e, V)[0][1], 5)

    def test_tagline_and_music_lines_are_not_read(self) -> None:
        e = ep("Plain", description="Hook.\n\nSources: X\nMusic: Startups by Video (CC BY)\nBig AI ideas for startups. luongnv.com/podcast")
        self.assertEqual(tags.extract(e, V), ["AI"])
        self.assertNotIn("startups", tags.fields(e)["description"].lower())

    def test_fallback_and_redundant(self) -> None:
        self.assertEqual(tags.extract(ep("Plain", category="daily"), V), ["AI News"])
        self.assertEqual(tags.extract(ep("Plain", category="marketing"), V), ["Marketing"])
        # Marketing on a marketing episode only when nothing else is left.
        self.assertEqual(tags.extract(ep("Marketing video", category="marketing"), V), ["Video"])
        self.assertEqual(tags.extract(ep("Marketing", category="marketing"), V), ["Marketing"])
        self.assertEqual(tags.extract(ep("Marketing video", category="ai"), V), ["Marketing", "Video"])
        self.assertEqual(tags.extract(ep("Plain", category=None), V), ["AI"])

    def test_stories_use_story_groups_in_english(self) -> None:
        fr = ep("Le Lion et la Souris (d'après Ésope)", category="bedtime", format="bedtime-story", language="fr",
                show="Once Upon a Time Show")
        vi = dict(fr, title="Sư tử và chuột nhắt (theo Aesop)", language="vi")
        en = dict(fr, title="The Lion and the Mouse (after Aesop): AI agents at bedtime", language="en")
        for story in (fr, vi, en):
            with self.subTest(lang=story["language"]):
                # Aesop implies Fable, ranked just after it; the podcast vocabulary is not used.
                self.assertEqual(tags.extract(story, V), ["Animals", "Aesop", "Fable"])
        self.assertEqual(tags.extract(dict(fr, title="Bonne nuit"), V), ["Bedtime Story"])
        # A story's source address counts (as a source).
        src = dict(fr, title="La fable", summary=["D'après Ésope."], source={"url": "https://read.gov/aesop/007.html"})
        self.assertEqual(tags.extract(src, V), ["Fable", "Aesop"])
        self.assertEqual(dict((t, s) for t, s, _ in tags.scores(src, V))["Aesop"], 5)

    def test_vocabulary_errors(self) -> None:
        with self.assertRaises(ValueError):   # implies a tag that does not exist
            tags.Vocabulary({"groups": [{"name": "x", "scope": "story", "tags": {"Aesop": {"aliases": [], "implies": ["Fables"]}}}]})
        with self.assertRaises(ValueError):
            tags.Vocabulary({"groups": [{"name": "x", "scope": "web", "tags": {}}]})
        with self.assertRaises(ValueError):
            tags.Vocabulary({"groups": [{"name": "x", "scope": "podcast", "tags": {"!!": ["x"]}}]})

    def test_live_vocabulary(self) -> None:
        live = tags.vocabulary()
        labels = [label for scope in live.tags.values() for label, _, _ in scope]
        self.assertEqual(len(labels), len(set(labels)), "a label is in two groups")
        self.assertEqual(len({tags.slug(t) for t in labels}), len(labels), "two labels share a slug")
        for label in ("AI Agents", "Evals", "AI Safety", "Coding Agents", "Open Source", "Marketing", "Video",
                      "Storytelling", "Sales", "Investing", "Startups", "Security", "Research", "OpenAI", "Anthropic",
                      "Google", "Microsoft", "Meta", "LangChain", "xAI", "Nvidia", "Fairy Tale", "Fable", "Folk Tale",
                      "Andersen", "Brothers Grimm", "Aesop", "Beatrix Potter", "Personal Finance"):
            self.assertIn(label, labels)
        for scope in live.tags.values():
            for label, _, implies in scope:
                for implied in implies:
                    self.assertIn(implied, labels, f"{label} implies an unknown tag")


# The people and organisations of a podcast vocabulary, as tags.json marks them.
VP = tags.Vocabulary({
    "groups": [
        {"name": "topics", "scope": "podcast", "tags": {
            "AI Agents": ["ai agents", "agents"], "Evals": ["evals"], "Memory": ["memories"],
            "Research": {"match_label": False, "min_score": 9, "aliases": ["paper", "papers"],
                         "unless": ["white paper"]}}},
        {"name": "organisations", "kind": "organisation", "scope": "podcast", "tags": {
            "Anthropic": ["anthropic"], "LangChain": ["langchain"], "Uber": ["uber", "uber engineering"],
            "Hugging Face": ["hugging face"]}},
        {"name": "people", "kind": "person", "scope": "podcast", "tags": {
            "Sydney Runkle": ["sydney runkle"], "Harrison Chase": ["harrison chase"],
            "Simon Willison": ["simon willison"], "Jensen Huang": ["jensen huang"], "Dex Horthy": ["dex horthy", "dexhorthy"]}},
        {"name": "story", "scope": "story", "tags": {"Aesop": ["aesop"]}},
    ],
    "fallback": {"ai": "AI", "daily": "AI News", "story": "Bedtime Story"},
})

# A description as publish.py writes it: hook, "In this episode", Sources, tagline.
REAL = ("LangChain's guide shows how to keep always-on AI agents on track.\n\n"
        "In this episode:\n- Goals, triggers and memories\n- Designed and observed behaviour\n\n"
        "{label} Sydney Runkle and Harrison Chase; Anthropic; Simon Willison\n"
        "Big AI ideas, made clear for builders. luongnv.com/podcast")


def src(author: str, title: str = "A post") -> dict:
    return {"source": {"title": title, "author": author}, "sources": [{"title": title, "author": author}]}


class SourcesLineTest(unittest.TestCase):
    def test_podcast_description_is_read_without_its_sources_line(self) -> None:
        for label in ("Sources:", "Source:", "Sources :", "Nguồn:", "SOURCES:"):
            with self.subTest(label=label):
                e = ep("Persistent agents", ["Why always-on agents drift."], REAL.format(label=label),
                       **src("Someone"))
                text = tags.fields(e)["description"]
                self.assertNotIn("Anthropic", text)
                self.assertIn("In this episode", text)
                self.assertIn("memories", text)
                # Anthropic and Simon Willison only in the Sources line: no tag (they were 2 + 0 + ...).
                got = [t for t, _, _ in tags.scores(e, VP)]
                self.assertEqual(got, ["AI Agents"])

    def test_a_story_keeps_its_sources_line(self) -> None:
        story = ep("The Lion and the Mouse", description="A tale.\n\nSources: Aesop's Fables\nMusic: X",
                   category="bedtime", format="bedtime-story", show="Once Upon a Time Show")
        self.assertIn("Aesop", tags.fields(story)["description"])
        self.assertEqual(tags.extract(story, VP), ["Aesop"])   # description only: 2 is a story's minimum

    def test_minimum_score_per_scope_and_per_tag(self) -> None:
        self.assertEqual(tags.MIN_SCORE, {"podcast": 4, "story": 2})
        self.assertEqual(tags.extract(ep("Plain", description="Evals and agents."), VP), ["AI"])
        self.assertEqual(tags.extract(ep("Plain", ["Evals."]), VP), ["Evals"])
        # Research asks for 9 here: a title hit alone (8) is not enough, a title and a summary are.
        self.assertEqual(tags.extract(ep("Ten papers"), VP), ["AI"])
        self.assertEqual(tags.extract(ep("Ten papers", ["The paper."]), VP), ["Research"])
        # A white paper is not a paper.
        self.assertEqual(tags.extract(ep("A white paper", ["The white paper."]), VP), ["AI"])
        with self.assertRaises(ValueError):
            tags.Vocabulary({"groups": [{"name": "x", "scope": "podcast", "tags": {"X": {"aliases": [], "min_score": "4"}}}]})
        with self.assertRaises(ValueError):
            tags.Vocabulary({"groups": [{"name": "x", "scope": "podcast", "tags": {"X": {"aliases": [], "unless": "y"}}}]})


class PeopleTest(unittest.TestCase):
    def test_a_quoted_guest_is_not_a_tag(self) -> None:
        e = ep("Persistent agents", ["Guests bring Simon Willison's lethal trifecta."], **src("Someone"))
        self.assertNotIn("Simon Willison", tags.extract(e, VP))
        # ...unless they are in the title,
        e = ep("Simon Willison on agents", ["Simon Willison's lethal trifecta."], **src("Someone"))
        self.assertIn("Simon Willison", tags.extract(e, VP))
        # ...or on AI Gazette Show, where the people in the news are the story.
        news = ep("Plain", ["Jensen Huang before Congress."], category="daily", **src("The AI Gazette"))
        self.assertEqual(tags.extract(news, VP), ["Jensen Huang"])
        self.assertNotIn("Jensen Huang", tags.extract(dict(news, category="ai"), VP))

    def test_the_lead_author_scores_more_than_a_co_author(self) -> None:
        authors = "Sydney Runkle, Victor Moreira, Harrison Chase and Nathan Drezner"
        e = ep("Building persistent agents", ["Agents that run for weeks.", "Harrison Chase adds memories."],
               REAL.format(label="Sources:"), **src(authors))
        got = {t: (s, where) for t, s, where in tags.scores(e, VP)}
        # Sydney Runkle is only in the sources (1), plus the lead author's bonus.
        self.assertEqual(got["Sydney Runkle"], (1 + tags.AUTHOR_BONUS, ["sources", "lead author"]))
        # Harrison Chase, a co-author, may be a tag (summary 4 + sources 1), without the bonus.
        self.assertEqual(got["Harrison Chase"], (5, ["summary", "sources"]))
        self.assertNotIn("Simon Willison", got)
        ranked = tags.extract(e, VP)
        self.assertLess(ranked.index("AI Agents"), ranked.index("Sydney Runkle"))
        # A co-author found only in the sources is not enough.
        e2 = ep("Building persistent agents", ["Agents that run for weeks."], **src(authors))
        self.assertEqual(tags.extract(e2, VP), ["AI Agents", "Sydney Runkle"])

    def test_lead_author_in_the_title_keeps_the_title_rank(self) -> None:
        e = ep("Evals for agents (Sydney Runkle)", ["Evals, by Sydney Runkle."],
               **src("Sydney Runkle (@sydneyrunkle)", title="On evals"))
        got = {t: (s, w) for t, s, w in tags.scores(e, VP)}
        # Title 8 + summary 4 + sources 1, no bonus: a tie with Evals, which comes first in the title.
        self.assertEqual(got["Sydney Runkle"], (13, ["title", "summary", "sources", "lead author"]))
        self.assertEqual(tags.extract(e, VP), ["Evals", "Sydney Runkle", "AI Agents"])

    def test_lead_author_by_handle(self) -> None:
        e = ep("Why software factories fail", ["Agents need specs."], **src("dex (@dexhorthy)"))
        self.assertEqual(tags.extract(e, VP), ["Dex Horthy", "AI Agents"])   # 1 + bonus 4, then summary 4


class GuestClauseTest(unittest.TestCase):
    """The summary's "Guests bring ..." clause names the supporting sources, not the episode."""

    def test_the_clause_runs_to_the_end_of_its_sentence(self) -> None:
        cases = {
            "Guests bring METR's trial and Anthropic's paper.": "",
            "Bob unpacks evals. Guests bring METR's trial. Then a tip.": "Bob unpacks evals. Then a tip.",
            "Agents file bugs as papercuts; guests weigh benchmark evidence.": "Agents file bugs as papercuts;",
            "Metaphors for attention, with guests on Jay Alammar's Illustrated Transformer.":
                "Metaphors for attention, with",
            # Abbreviations and initials do not end the sentence.
            "Guests bring He et al. on code quality, and Becker et al.'s trial. Then Evals.": "Then Evals.",
            "Guests add the Amazon v. Perplexity ruling. Then Evals.": "Then Evals.",
            "Guests bring Paul J. Zak on tension. Then Evals.": "Then Evals.",
            "Guests Maya, Theo and Sam bring a survey.": "",
            "Les invités apportent une étude. Puis Evals.": "Les Puis Evals.",
            "Khách mời mang đến một nghiên cứu. Rồi Evals.": "Rồi Evals.",
            "A guestbook is not a guest.": "A guestbook is not a",
            "No one else.": "No one else.",
        }
        for text, want in cases.items():
            with self.subTest(text=text):
                self.assertEqual(tags.without_guests(text), want)

    def test_topics_and_companies_from_the_clause_are_not_tags(self) -> None:
        e = ep("Persistent agents", ["Why always-on agents drift.",
                                     "Guests bring Anthropic's paper and LangChain's evals."], **src("Someone"))
        self.assertEqual(tags.extract(e, VP), ["AI Agents"])
        self.assertNotIn("Anthropic", tags.fields(e)["summary"])
        # The same names in the episode's own sentences still count.
        e = ep("Persistent agents", ["Anthropic and LangChain on evals.",
                                     "Guests bring Simon Willison."], **src("Someone"))
        self.assertEqual(tags.extract(e, VP), ["AI Agents", "Anthropic", "LangChain", "Evals"])

    def test_a_story_summary_is_read_whole(self) -> None:
        story = ep("A tale", ["Guests at the feast meet Aesop's lion."],
                   category="bedtime", format="bedtime-story", show="Once Upon a Time Show")
        self.assertIn("Aesop", tags.fields(story)["summary"])
        self.assertEqual(tags.extract(story, VP), ["Aesop"])

    def test_live_data_keeps_no_guest_clause(self) -> None:
        data = json.loads((DOCS / "episodes.json").read_text(encoding="utf-8"))
        for e in data["episodes"]:
            if not tags.is_story(e):
                with self.subTest(id=e["id"]):
                    self.assertIsNone(re.search(r"(?i)\bguests?\b", tags.fields(e)["summary"]))


class AuthorTagTest(unittest.TestCase):
    CASES = {
        "Nicolò Tognoni (@Nicolo_Tognoni)": "Nicolò Tognoni",   # handle in brackets
        "Jane Example": "Jane Example",                          # single author
        "Ada Lovelace, Alan Turing and Grace Hopper": "Ada Lovelace",   # first listed only
        "Ada Lovelace and Alan Turing": "Ada Lovelace",
        "Ada Lovelace & Alan Turing": "Ada Lovelace",
        "Xin Yu et al.": "Xin Yu",
        "Xin Yu et al": "Xin Yu",
        "GREG EXAMPLE (@greg)": "Greg Example",                  # shouting fixed, deterministically
        "Ludwig van Beethoven": "Ludwig van Beethoven",
        "Noah (@antibearthesis)": None,                          # a bare first name is a poor tag
        "tarunyaa (@tarunyaa_)": None,
        "Microsoft": None,                                       # organisations
        "LangChain": None,
        "Uber Engineering (@UberEng)": None,
        "The AI Gazette": None,
        "The Kobeissi Letter (@KobeissiLetter)": None,
        "Build Wiz AI Show": None,
        "Hugging Face": None,                                    # an organisation tag
        "Victor In Public (@victorinpublic)": None,              # not a name
        "The Startup Ideas Podcast (SIP) 🧃 (@startupideaspod)": None,
        "Sydney Runkle (@sydneyrunkle)": None,                   # in the vocabulary: its own tag
        "dex (@dexhorthy)": None,
        "Agent 007": None,
        "": None,
    }

    def test_names(self) -> None:
        for author, want in self.CASES.items():
            with self.subTest(author=author):
                self.assertEqual(tags.author_tag(ep("T", **src(author)), VP), want)
        self.assertIsNone(tags.author_tag(ep("T"), VP))   # no source at all
        self.assertEqual(tags.lead_author(ep("T", **src("A B (@ab), C D"))), "A B (@ab)")

    def test_a_one_word_name_spelled_out_by_handle_and_title(self) -> None:
        cases = [
            ("Ahmad (@TheAhmadOsman)", "LLMs 101: Tokens and KV Cache (Ahmad Osman)", "Ahmad Osman"),
            ("sam (@SamuelBeek)", "Instagram Growth Without Ads (Samuel Beek)", "Samuel Beek"),
            ("sam (@SamuelBeek)", "Instagram Growth Without Ads", None),           # not in the title
            ("sam (@SamuelBeek)", "Instagram Growth (samuel beek)", None),         # not as written
            ("Bob (@SamuelBeek)", "Instagram Growth (Samuel Beek)", None),         # not their name
            ("Ryan (@ryangrowthh)", "Commanding Attention (Ryan Growthh)", None),  # one case: no words
            ("Noah (@antibearthesis)", "Count Your Months (@antibearthesis)", None),
            ("Ahmad", "LLMs 101 (Ahmad Osman)", None),                             # no handle
            ("Ahmad (@TheAhmadOsman)", "LLMs 101 (The Ahmad Osman)", "Ahmad Osman"),
        ]
        for author, title, want in cases:
            with self.subTest(author=author, title=title):
                self.assertEqual(tags.author_tag(ep(title, **src(author)), VP), want)
        e = ep("LLMs 101 (Ahmad Osman)", ["Ahmad Osman's guide to agents."], **src("Ahmad (@TheAhmadOsman)"))
        self.assertEqual(tags.extract(e, VP), ["Ahmad Osman", "AI Agents"])

    def test_the_author_is_tagged_and_the_same_every_time(self) -> None:
        e = ep("Why evals fail", ["Evals that judge nothing."], **src("Nicolò Tognoni (@Nicolo_Tognoni)"))
        self.assertEqual(tags.extract(e, VP), ["Evals", "Nicolò Tognoni"])
        self.assertEqual([tags.extract(e, VP) for _ in range(3)], [["Evals", "Nicolò Tognoni"]] * 3)
        got = {t: (s, w) for t, s, w in tags.scores(e, VP)}
        self.assertEqual(got["Nicolò Tognoni"], (1 + tags.AUTHOR_BONUS, ["sources", "lead author"]))
        # Not on a story, whose author is a story tag or nothing.
        story = dict(e, category="bedtime", format="bedtime-story", show="Once Upon a Time Show")
        self.assertIsNone(tags.author_tag(story, VP))
        self.assertNotIn("Nicolò Tognoni", tags.extract(story, VP))

    def test_live_vocabulary_trims(self) -> None:
        live = tags.vocabulary()
        self.assertEqual(live.kind["Simon Willison"], "person")
        self.assertEqual(live.kind["LangChain"], "organisation")
        for summary, tag in (("KV cache, the model's working memory.", "Memory"),
                             ("Rules for frontier AI labs.", "Superintelligence"),
                             ("Our customers love it.", "Sales"),
                             ("Researchers at a lab found it.", "Research"),
                             ("LangChain's white paper on agents.", "Research"),
                             ("Investors cheer, jobs and hiring too.", "Investing"),
                             ("Investors cheer, jobs and hiring too.", "Careers")):
            with self.subTest(summary=summary, tag=tag):
                self.assertNotIn(tag, tags.extract(ep("Plain", [summary]), live))
        self.assertIn("Memory", tags.extract(ep("Plain", ["Agent memory that lasts."]), live))
        self.assertIn("Research", tags.extract(ep("Plain", ["The paper proves it."]), live))

    def test_live_story_vocabulary_beatrix_potter_and_small_animals(self) -> None:
        live = tags.vocabulary()
        story = {"category": "bedtime", "format": "bedtime-story", "show": "Once Upon a Time Show"}
        for lang, title, summary in (
                ("en", "The Tale of Peter Rabbit (after Beatrix Potter)", ["Friendly sparrows help him home."]),
                ("fr", "Pierre Lapin (d'après Beatrix Potter)", ["Les moineaux l'aident."]),
                ("vi", "Thỏ Peter (theo Beatrix Potter)", ["Được chim sẻ cổ vũ."])):
            with self.subTest(lang=lang):
                e = ep(title, summary, language=lang, **story)
                self.assertEqual(sorted(tags.extract(e, live)), ["Animals", "Beatrix Potter"])
        for word in ("rabbit", "rabbits", "lapin", "sparrow", "moineau", "chim sẻ", "thỏ"):
            with self.subTest(word=word):
                self.assertEqual(tags.extract(ep(f"A {word}", **story), live), ["Animals"])


class OverrideTest(unittest.TestCase):
    def test_parse(self) -> None:
        text = "# hand fixes\n+openai\nMy Topic  # kept as written\n-Video\n\n+OpenAI\n-  \n+C#\n"
        self.assertEqual(tags.parse_override(text, V), {"add": ["OpenAI", "My Topic", "C#"], "remove": ["Video"]})
        self.assertIsNone(tags.parse_override("# nothing\n\n", V))

    def test_apply(self) -> None:
        e = ep("Video for startups", ["Security."])
        self.assertEqual(tags.extract(e, V), ["Video", "Startups", "Security"])
        self.assertEqual(tags.episode_tags(e, {"add": ["My Topic", "Security"], "remove": ["video"]}, V),
                         ["My Topic", "Security", "Startups"])
        # Added tags come first and survive the cap; a removed tag lets the next one in.
        many = ep("AI agents, Meta, OpenAI, Claude, evals, security, startups and video")
        got = tags.episode_tags(many, {"add": ["Zeta"], "remove": ["AI"]}, V)
        self.assertEqual(got, ["Zeta", "AI Agents", "Meta", "OpenAI", "Anthropic", "Evals"])
        # Removing every tag leaves the category's fallback (even a removed one); a malformed
        # override is ignored.
        self.assertEqual(tags.episode_tags(ep("Video"), {"remove": ["Video"]}, V), ["AI"])
        self.assertEqual(tags.episode_tags(ep("Video", category="daily"), {"remove": ["Video", "AI News"]}, V), ["AI News"])
        self.assertEqual(tags.episode_tags(e, {"add": "nope"}, V), tags.extract(e, V))

    def test_redundant_tags_stay_out(self) -> None:
        mkt = ep("Marketing growth with video", category="marketing")
        self.assertEqual(tags.extract(mkt, V), ["Video"])
        self.assertEqual(tags.episode_tags(mkt, {"add": ["Sales"]}, V), ["Sales", "Video"])
        self.assertEqual(tags.episode_tags(mkt, {"add": ["Marketing"]}, V), ["Marketing", "Video"])

    def test_job_file_and_kept_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            job = Path(tmp)
            e = ep("Video for startups")
            self.assertEqual(tags.entry_tags(e, job), {"tags": tags.extract(e)})
            (job / "tags.txt").write_text("+Zeta\n-Startups\n", encoding="utf-8")
            got = tags.entry_tags(e, job)
            self.assertEqual(got["tags_override"], {"add": ["Zeta"], "remove": ["Startups"]})
            self.assertEqual(got["tags"][0], "Zeta")
            self.assertNotIn("Startups", got["tags"])
            # Without the job folder, the entry's own override is applied; with it, the folder
            # decides (no tags.txt, no override).
            kept = dict(e, tags_override=got["tags_override"])
            self.assertEqual(tags.entry_tags(kept, job / "gone"), got)
            (job / "tags.txt").unlink()
            self.assertEqual(tags.entry_tags(kept, job), {"tags": tags.extract(e)})


class BackfillTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.site = Path(self._tmp.name) / "docs"
        self.jobs = Path(self._tmp.name) / "jobs"
        self.entries = [
            ep("OpenAI's new agents", id="a", published="2026-12-02", file_name="a.mp3", extra={"kept": True}),
            ep("Plain", id="b", category="daily", published="2026-12-01"),
            ep("Video", id="c", tags_override={"add": ["Kept"], "remove": []}),
        ]
        self.index = {"version": 1, "updated": "2026-12-01T00:00:00Z", "episodes": self.entries}
        _write(self.site / "episodes.json", json.dumps(self.index, indent=2, ensure_ascii=False) + "\n")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def saved(self) -> dict:
        return json.loads((self.site / "episodes.json").read_text(encoding="utf-8"))

    def test_adds_only_tags_and_is_idempotent(self) -> None:
        changed, report = tags.backfill(self.site)
        self.assertTrue(changed)
        self.assertEqual([r["id"] for r in report], ["a", "b", "c"])
        data = self.saved()
        self.assertEqual(data["updated"], "2026-12-01T00:00:00Z")
        for before, after in zip(self.entries, data["episodes"]):
            self.assertEqual({k: v for k, v in after.items() if k != "tags"}, before)
            self.assertTrue(1 <= len(after["tags"]) <= tags.MAX_TAGS)
            self.assertEqual(list(after)[-1], "tags")   # appended: the rest of the entry keeps its lines
        self.assertEqual(data["episodes"][0]["tags"], ["OpenAI", "AI Agents"])
        self.assertEqual(data["episodes"][1]["tags"], ["AI News"])
        self.assertEqual(data["episodes"][2]["tags"], ["Kept", "Video"])
        text = (self.site / "episodes.json").read_bytes()
        self.assertEqual(tags.backfill(self.site), (False, []))
        self.assertEqual((self.site / "episodes.json").read_bytes(), text)

    def test_dry_run_and_job_files(self) -> None:
        self.assertTrue(tags.backfill(self.site, dry_run=True)[0])
        self.assertNotIn("tags", self.saved()["episodes"][0])
        (self.jobs / "a").mkdir(parents=True)
        (self.jobs / "a" / "tags.txt").write_text("-OpenAI\n", encoding="utf-8")
        tags.backfill(self.site, self.jobs)
        a = self.saved()["episodes"][0]
        self.assertEqual((a["tags"], a["tags_override"]), (["AI Agents"], {"add": [], "remove": ["OpenAI"]}))
        # Without the job folder the kept override still applies; deleting the file drops it.
        self.assertEqual(tags.backfill(self.site, self.jobs / "elsewhere"), (False, []))
        (self.jobs / "a" / "tags.txt").unlink()
        self.assertTrue(tags.backfill(self.site, self.jobs)[0])
        a = self.saved()["episodes"][0]
        self.assertEqual(a["tags"], ["OpenAI", "AI Agents"])
        self.assertNotIn("tags_override", a)

    def test_cli(self) -> None:
        out = subprocess.run(["python3", str(ROOT / "scripts" / "tags.py"), "show", "nope"], capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(out.returncode, 1)
        self.assertEqual(json.loads(out.stdout)[0]["error"], "not in episodes.json")
        out = subprocess.run(["python3", str(ROOT / "scripts" / "tags.py")], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 2)

    def test_publish_backfill_recomputes_tags(self) -> None:
        changed, filled = publish.backfill(self.site, self.jobs)
        self.assertTrue(changed)
        self.assertEqual({f["id"]: f.get("tags") for f in filled}["a"], ["OpenAI", "AI Agents"])
        self.assertEqual(publish.backfill(self.site, self.jobs), (False, []))


class PublishWritesTagsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.site = tmp / "docs"
        self.job = tmp / "2026-11-05_agents"
        _write(self.job / "script.json", {"title": "OpenAI's agents get evals", "format": "podcast-2host", "language": "en",
                                          "show": {"hosts": {"host_a": "Bob", "host_b": "Alice"}}})
        _write(self.job / "source.json", {"title": "A post", "author": "Jane Example", "url": "https://example.com/p"})
        _write(self.job / "job.json", {"steps": {"render": {"status": "done"}}})
        _write(self.job / "run.json", {"engine": "openrouter", "episode": "episode.mp3", "duration_s": 300,
                                       "finished": "2026-11-05T10:00:00Z"})
        (self.job / "summary.txt").write_text("Security of AI agents.\nLine two.\n", encoding="utf-8")
        (self.job / "episode.mp3").write_bytes(b"ID3fake")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def entry(self) -> dict:
        return publish.episode_entry(self.job, self.site, media=FakeMedia())[0]

    def test_tags_written(self) -> None:
        entry = self.entry()
        # AI agents is in the title, the summary and the description; OpenAI in the title only.
        # The source's author, a person not in the vocabulary, is tagged too.
        self.assertEqual(entry["tags"], ["AI Agents", "OpenAI", "Evals", "Security", "Jane Example"])
        self.assertNotIn("tags_override", entry)

    def test_override_file_and_republish(self) -> None:
        (self.job / "tags.txt").write_text("+Field Notes\n-Security\n", encoding="utf-8")
        entry = self.entry()
        self.assertEqual(entry["tags"], ["Field Notes", "AI Agents", "OpenAI", "Evals", "Jane Example"])
        self.assertEqual(entry["tags_override"], {"add": ["Field Notes"], "remove": ["Security"]})
        # Published again after tags.txt is deleted: the override is gone.
        publish.update_index(self.site, [entry])
        (self.job / "tags.txt").unlink()
        again = self.entry()
        self.assertEqual(again["tags"], ["AI Agents", "OpenAI", "Evals", "Security", "Jane Example"])
        self.assertNotIn("tags_override", again)


class LiveDataTest(unittest.TestCase):
    def test_every_episode_has_one_to_six_tags(self) -> None:
        eps = json.loads((DOCS / "episodes.json").read_text(encoding="utf-8"))["episodes"]
        self.assertGreater(len(eps), 100)
        for e in eps:
            with self.subTest(id=e["id"]):
                self.assertIsInstance(e.get("tags"), list)
                self.assertTrue(1 <= len(e["tags"]) <= tags.MAX_TAGS)
                self.assertEqual(len({tags.slug(t) for t in e["tags"]}), len(e["tags"]))

    def test_episode_pages_show_the_tags(self) -> None:
        for e in pages.site_episodes(DOCS)[:20]:
            with self.subTest(id=e["id"]):
                html = (DOCS / "episodes" / e["id"] / "index.html").read_text(encoding="utf-8")
                self.assertIn('<ul class="tags"', html)


class EpisodePageTest(unittest.TestCase):
    def test_chips_link_to_the_filtered_show_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            pod = ep("T", id="pod-1", published="2026-12-01T00:00:00Z", tags=["AI Agents", "Barker & Sinclair", "ai agents", 3])
            html = pages.render_page(pod, [pod], site)
            self.assertIn('<ul class="tags" aria-label="Tags"><li><a href="../../ai/?tag=ai-agents">AI Agents</a></li>'
                          '<li><a href="../../ai/?tag=barker-sinclair">Barker &amp; Sinclair</a></li></ul>', html)
            self.assertIn(".tags a:focus-visible", html)
            daily = dict(pod, category="daily", tags=["NSA"])
            self.assertIn('href="../../gazette/?tag=nsa"', pages.render_page(daily, [daily], site))
            fr = dict(pod, show="Once Upon a Time Show", format="bedtime-story", language="fr", category="bedtime", tags=["Fable"])
            self.assertIn('<ul class="tags" aria-label="Thèmes"><li><a href="../../stories/fr/?tag=fable">Fable</a>',
                          pages.render_page(fr, [fr], site))
            vi = dict(fr, language="vi")
            self.assertIn('aria-label="Chủ đề"><li><a href="../../stories/vi/?tag=fable">', pages.render_page(vi, [vi], site))
            bare = dict(pod, tags=[])
            self.assertNotIn('class="tags"', pages.render_page(bare, [bare], site))
            self.assertNotIn(".tags {", pages.render_page(bare, [bare], site))


def block(start: str, end: str) -> str:
    return JS[JS.index(start):JS.index(end)]


HARNESS = """
const PAGE = Object.assign({ tabs: [], pages: {}, legacyTabs: {} }, __PAGE__);
globalThis.location = { search: __SEARCH__, pathname: "/podcast/ai/", hash: "#ep-1" };
let wrote = null;
globalThis.history = { replaceState(a, b, url) { wrote = url; } };
__WORDS____FOLD____SORT__
const EPS = __EPS__;
let units = EPS.map((e) => {
  e._hay = fold([e.title, ...tagsOf(e)].join(" \\n "));
  const u = { versions: [e], sel: e, chosen: e, grouped: false };
  u._cat = catOf(e);
  return u;
});
const shown = () => units.filter(matches).map((u) => u.sel.id);
console.log(JSON.stringify((() => { __BODY__ })()));
"""

EPS = [
    {"id": "a", "title": "Agents at work", "published": "2026-12-03", "tags": ["AI Agents", "OpenAI"]},
    {"id": "b", "title": "Claude evals", "published": "2026-12-02", "tags": ["Evals", "Anthropic", "AI Agents"]},
    {"id": "c", "title": "Plain", "published": "2026-12-01", "tags": ["Fine-Tuning", 7, "", "Ésope"]},
    {"id": "d", "title": "No tags", "published": "2026-11-30"},
]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class SiteJsTagsInNode(unittest.TestCase):
    def run_js(self, body: str, search: str = "", page: dict | None = None):
        script = (HARNESS.replace("__PAGE__", json.dumps(page or {})).replace("__SEARCH__", json.dumps(search))
                  .replace("__WORDS__", block("  const TEXT = {", "  // ---------- end of words"))
                  .replace("__FOLD__", re.search(r"^  const fold = .*\n", JS, re.M).group(0))
                  .replace("__SORT__", block("  // ---------- Tab, search and sort state", "  function mark("))
                  .replace("__EPS__", json.dumps(EPS)).replace("__BODY__", body))
        out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_slugs_match_python(self) -> None:
        labels = ["AI Agents", "Barker & Sinclair", "Fine-Tuning", "a16z", "Ésope", "  --X--  ", "Tiếng Việt", "", "C++ / Rust"]
        self.assertEqual(self.run_js(f"return {json.dumps(labels)}.map(tagSlug);"), [tags.slug(t) for t in labels])

    def test_counts(self) -> None:
        got = self.run_js("return tagCounts(units);")
        self.assertEqual([(c["slug"], c["label"], c["n"]) for c in got], [
            ("ai-agents", "AI Agents", 2), ("anthropic", "Anthropic", 1), ("esope", "Ésope", 1),
            ("evals", "Evals", 1), ("fine-tuning", "Fine-Tuning", 1), ("openai", "OpenAI", 1)])

    def test_filter_and_search_combine(self) -> None:
        got = self.run_js("""
const at = (tag, q = "") => { state.tag = tag; state.q = q; return shown(); };
return { all: at(""), agents: at("ai-agents"), both: at("ai-agents", "claude"), none: at("evals", "agents at"),
         byTagText: at("", "fine tuning"), unknown: at("nope"), label: tagLabel("esope"), missing: tagLabel("nope") };
""")
        self.assertEqual(got["all"], ["a", "b", "c", "d"])
        self.assertEqual(got["agents"], ["a", "b"])
        self.assertEqual(got["both"], ["b"])
        self.assertEqual(got["none"], [])
        self.assertEqual(got["byTagText"], ["c"])   # the search reads the tags too
        self.assertEqual(got["unknown"], [])
        self.assertEqual((got["label"], got["missing"]), ("Ésope", "nope"))

    def test_url_state(self) -> None:
        got = self.run_js("""
readUrl();
const read = { tag: state.tag, q: state.q };
writeUrl();
const first = wrote;
state.tag = ""; writeUrl();
return { read, first, cleared: wrote };
""", search="?q=claude&tag=AI%20Agents&utm_source=x")
        # A label in the link is read as its slug; the URL keeps the slug and the hash.
        self.assertEqual(got["read"], {"tag": "ai-agents", "q": "claude"})
        self.assertEqual(got["first"], "/podcast/ai/?q=claude&tag=ai-agents#ep-1")
        self.assertEqual(got["cleared"], "/podcast/ai/?q=claude#ep-1")
        self.assertEqual(self.run_js("readUrl(); return state.tag;", search="?tag="), "")
        self.assertEqual(self.run_js("readUrl(); return state.tag;", search="?tag=%C3%89sope"), "esope")

    def test_words_in_each_language(self) -> None:
        got = self.run_js("""
return Object.fromEntries(Object.entries(TEXT).map(([k, t]) => [k, [t.tags, t.filterTags, t.allTags, t.moreTags(3),
  t.fewerTags, t.noMatchTag("Fable"), t.noMatchBoth("q", "Fable"), t.clearFilters]]));
""")
        self.assertEqual(set(got), {"en", "fr", "vi"})
        for lang, words in got.items():
            with self.subTest(lang=lang):
                self.assertTrue(all(isinstance(w, str) and w for w in words))
                self.assertIn("Fable", words[5])
                self.assertIn("3", words[3])
        self.assertEqual(got["en"][:3], ["Tags", "Filter by tag", "All"])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TagLinksSurviveRedirects(unittest.TestCase):
    def run_js(self, page: str, body: str, eps: list):
        html = (DOCS / page).read_text(encoding="utf-8")
        config = re.search(r"window\.SHOW_PAGE = \{.*?\n  \};", html, re.S).group(0)
        script = ("const window = {};\n" + config + "\nconst location = { href: 'https://luongnv.com/podcast/' };\n"
                  + block("  const BUILD_SHOW = ", "  // ---------- Words on the page")
                  + block("  // ---------- Which page lists an episode", "  // ---------- end of page routing")
                  + f"const EPS = {json.dumps(eps)};\nconsole.log(JSON.stringify((() => {{{body}}})()));")
        out = subprocess.run(["node", "-"], input=script, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_story_chooser_passes_the_tag_on(self) -> None:
        story = {"id": "s-fr", "show": "Once Upon a Time Show", "format": "bedtime-story", "language": "fr"}
        got = self.run_js("stories/index.html", """
return [chooserTarget(EPS, "", "?tag=fable&fbclid=1", ["fr-FR"]), chooserTarget(EPS, "#s-fr", "?tag=fable", []),
        chooserTarget(EPS, "", "?fbclid=1", ["fr"])];
""", [story])
        self.assertEqual(got, ["fr/?tag=fable", "fr/?tag=fable#s-fr", None])

    def test_hub_link_with_an_episode_keeps_the_tag(self) -> None:
        got = self.run_js("index.html", 'return [hubTarget(EPS, "#d-1", "?tag=nsa"), hubTarget(EPS, "", "?tab=daily&tag=nsa")];',
                          [{"id": "d-1", "category": "daily", "show": "Build Wiz AI Show", "format": "podcast-2host"}])
        self.assertEqual(got, ["gazette/?tag=nsa#d-1", "gazette/?tag=nsa"])


class SiteFilesTest(unittest.TestCase):
    def test_filter_row_and_chips_are_accessible(self) -> None:
        self.assertIn('"aria-pressed": "false"', block("  function tagChip(", "  function buildTags("))
        self.assertIn('role: "group", "aria-label": T.filterTags', JS)
        self.assertIn('"aria-expanded": "false"', block("  function buildTags(", "  // The pressed state"))
        css = (DOCS / "site.css").read_text(encoding="utf-8")
        self.assertIn('.chip[aria-pressed="true"]', css)
        self.assertIn(".chip:focus-visible", css)
        self.assertIn(".ep-tags { position: relative; z-index: 1;", css)   # above the title's click layer
        self.assertIn("      chips,\n      svg([\"M6 9l6 6 6-6\"], \"chev\"),", JS)   # a grid row of their own

    def test_feeds_do_not_carry_tags(self) -> None:
        for feed in [DOCS / "feed.xml", *(DOCS / "stories").glob("feed-*.xml"), *DOCS.glob("*/feed.xml")]:
            text = feed.read_text(encoding="utf-8")
            self.assertNotIn("<category>", text)
            self.assertNotIn("itunes:keywords", text)
