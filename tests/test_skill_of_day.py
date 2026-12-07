"""Run with:  python -m unittest discover -s tests -p test_skill_of_day.py -v"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect  # noqa: E402
import cowork_examples as ce  # noqa: E402
import llm  # noqa: E402
import prompt_of_day as pod  # noqa: E402
import skill_of_day as sod  # noqa: E402
import usecases as uc  # noqa: E402

PAGE = (ROOT / "tests" / "fixtures" / "cowork-article.html").read_text("utf-8")
CFG = {"site": {"title": "Watch", "url": "https://example.github.io/watch/"},
       "skill_of_day": {"enabled": True, "weekdays_only": True, "max_chars": 1300,
                        "hashtags": ["CopilotCowork", "MicrosoftCopilot", "CoworkSkills"]}}
MONDAY = date(2026, 12, 7)
SECRETS = {"SUMMARY_ENDPOINT": "https://x.invalid/v1", "SUMMARY_API_KEY": "k", "SUMMARY_MODEL": "m"}
NO_SECRETS = {k: "" for k in SECRETS}


def skill(sid, tier=1, status="approved", **kw):
    base = {"id": sid, "task_key": sid, "name": sid.replace("-", " ").title(),
            "summary": "Applies the team's house style to every document that Cowork drafts.",
            "use_when": "You draft documents that others will read.", "tier": tier,
            "original_product": "Copilot Cowork", "source_urls": ["https://example.com/post"],
            "origin": "model", "status": status, "posted_on": ""}
    base.update(kw)
    return base


def weekdays(start, n):
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class Base(unittest.TestCase):
    skills: list = []

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.lib = base / "data" / "cowork_skills.json"
        self.docs = base / "docs"
        uc.write_json(self.lib, {"schema": 1, "cycle": 1, "skills": [dict(s) for s in self.skills]})
        self.patches = [mock.patch.object(sod, "LIBRARY", self.lib), mock.patch.object(sod, "DOCS", self.docs),
                        mock.patch.object(sod, "ARCHIVE", self.docs / "data" / "skills.json"),
                        mock.patch.object(sod, "PAGES", self.docs / "skills"),
                        mock.patch.dict(os.environ, NO_SECRETS)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def library(self):
        return json.loads(self.lib.read_text("utf-8"))

    def run_days(self, n, start=MONDAY):
        return [sod.run(CFG, d, feed=False) for d in weekdays(start, n)]


class DailySkillTests(Base):
    skills = [skill("brand-style", tier=2), skill("my-voice", tier=1), skill("meeting-notes", tier=1),
              skill("draft-only", tier=1, status="draft")]

    def test_lowest_tier_first_and_no_repeat_until_all_used(self):
        ids = [p["id"] for p in self.run_days(3)]
        self.assertEqual(ids, ["my-voice", "meeting-notes", "brand-style"])    # tier, then library order
        self.assertTrue(all(s["posted_on"] for s in self.library()["skills"] if s["status"] == "approved"))
        fourth = self.run_days(1, start=MONDAY + timedelta(days=7))[0]
        self.assertEqual(self.library()["cycle"], 2)                          # a new cycle starts
        self.assertEqual(fourth["id"], "my-voice")
        self.assertEqual(fourth["n"], 4)

    def test_drafts_never_post(self):
        self.assertNotIn("draft-only", [p["id"] for p in self.run_days(6)])
        with self.assertRaisesRegex(ValueError, "not approved"):
            sod.run(CFG, "2026-12-21", force="draft-only", feed=False)
        review = json.loads(sod.ARCHIVE.read_text())["review"]
        self.assertEqual([r["id"] for r in review], ["draft-only"])

    def test_txt_format(self):
        post = self.run_days(1)[0]
        text = (sod.PAGES / "2026-12-07-my-voice.txt").read_text("utf-8")
        self.assertEqual(text.strip(), post["linkedin"])
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], "Cowork skill of the day #1: My Voice")
        self.assertIn("Applies the team's house style to every document that Cowork drafts.", lines)
        self.assertIn("Use it when: You draft documents that others will read.", lines)
        self.assertIn("Inspired by examples shared at example.com", lines)
        self.assertIn("https://example.github.io/watch/skills/2026-12-07-my-voice.html", lines)
        self.assertIn("#CopilotCowork #MicrosoftCopilot #CoworkSkills", lines)
        self.assertEqual(lines[-1], "Personal views, not my employer's.")
        self.assertNotIn("**", text)
        self.assertLess(len(lines[0]), 150)

    def test_page_has_preview_tags_and_footer(self):
        self.run_days(1)
        page = (sod.PAGES / "2026-12-07-my-voice.html").read_text("utf-8")
        for needle in ('property="og:title"', 'property="og:description"', 'property="og:url"',
                       "Not affiliated with Microsoft", "Use it when"):
            self.assertIn(needle, page)

    def test_character_limit_fails_before_writing(self):
        lib = self.library()
        lib["skills"][1]["summary"] = "word " * 300
        lib["skills"][1]["use_when"] = "x"
        uc.write_json(self.lib, lib)
        # summary is over the schema limit, so the library check refuses it first
        with self.assertRaises(pod.LibraryInvalid):
            sod.run(CFG, MONDAY.isoformat(), feed=False)
        too_long = dict(CFG["skill_of_day"], max_chars=100)
        with self.assertRaises(pod.PostTooLong):
            sod.linkedin_text(skill("a"), 1, "https://x.test/p.html", too_long) and \
                pod.check_length(sod.linkedin_text(skill("a"), 1, "https://x.test/p.html", too_long), 100)
        self.assertFalse(sod.PAGES.exists())

    def test_weekend_and_second_run_do_nothing(self):
        self.assertIsNone(sod.run(CFG, "2026-12-12", feed=False))
        self.assertIsNotNone(sod.run(CFG, MONDAY.isoformat(), feed=False))
        self.assertIsNone(sod.run(CFG, MONDAY.isoformat(), feed=False))

    def test_approve_is_all_or_nothing(self):
        with self.assertRaises(pod.LibraryInvalid):
            sod.approve(["draft-only", "missing"])
        self.assertEqual({s["id"]: s["status"] for s in self.library()["skills"]}["draft-only"], "draft")
        sod.approve(["draft-only"])
        self.assertEqual({s["id"]: s["status"] for s in self.library()["skills"]}["draft-only"], "approved")

    def test_feed_includes_skills(self):
        (self.docs / "data").mkdir(parents=True, exist_ok=True)
        (self.docs / "data" / "news.json").write_text(json.dumps({"items": [], "sources": []}))
        sod.run(CFG, MONDAY.isoformat(), feed=False)
        self.assertTrue(collect.rewrite_feed(CFG, self.docs, collect.datetime.now(collect.timezone.utc)))
        feed = (self.docs / "feed.xml").read_text("utf-8")
        self.assertIn("[Skill of the Day] #1 My Voice", feed)
        self.assertIn("https://example.github.io/watch/skills/2026-12-07-my-voice.html", feed)


class EmptyLibraryTests(Base):
    skills = []

    def test_nothing_approved_is_a_clean_no_op(self):
        self.assertIsNone(sod.run(CFG, MONDAY.isoformat(), feed=False))
        self.assertFalse(sod.PAGES.exists())
        self.assertEqual(sod.main.__name__, "main")


class ShippedLibraryTests(unittest.TestCase):
    """The live library, checked in every workflow: it must stay valid as drafts and posts arrive."""

    def test_every_approved_skill_is_valid_and_fits(self):
        lib = json.loads((ROOT / "data" / "cowork_skills.json").read_text("utf-8"))
        ids = [s["id"] for s in lib["skills"]]
        self.assertEqual(len(ids), len(set(ids)))
        for s in lib["skills"]:
            if s["status"] == "approved":
                self.assertEqual(uc.validate_skill(s), [], s["id"])
                text = sod.linkedin_text(s, 999, "https://chadmcox.github.io/Second-Brain/skills/2026-12-07-" + s["id"] + ".html",
                                         {"hashtags": ["CopilotCowork", "MicrosoftCopilot", "CoworkSkills"]})
                self.assertLessEqual(len(text), 1300, s["id"])


# ------------------------------------------------------------- discovery of skills
SKILL_ITEMS = [
    {"name": "House style", "what_it_does": "Applies a team's house style to every document the assistant drafts.",
     "use_when": "Whenever you draft something others will read.", "product": "Copilot Cowork"},
    {"name": "Brand tone", "what_it_does": "Keeps written replies in a consistent brand voice across the team.",
     "use_when": "Replying to customers.", "product": "Claude Cowork"},
    {"name": "x", "what_it_does": "too short"},                              # dropped
]
SKILL_REPLIES = {
    "house style": {"applicable": True, "task_key": "house-style", "name": "House style skill",
                    "summary": "Saves your team's formatting rules once, so every Word document Cowork drafts follows them. Rules live in a OneDrive folder.",
                    "use_when": "You draft documents that others will read."},
    "brand tone": {"applicable": True, "task_key": "house-style", "name": "Brand tone skill",
                   "summary": "Keeps replies in one consistent voice, using a Google Docs style sheet.",
                   "use_when": "You reply to customers."},
}
CE_CFG = {"cowork_examples": {"enabled": True, "max_pages_per_run": 10, "max_page_chars": 12000,
                              "tier1_sources": 4, "tier2_sources": 2, "feed_lookback_days": 14, "keywords": ["skill"]},
          "sources": [{"id": "a", "name": "Example blog", "group": "cowork_examples", "type": "article",
                       "product": "Copilot Cowork", "url": "https://example.com/five-tasks"},
                      {"id": "b", "name": "Other blog", "group": "cowork_examples", "type": "article",
                       "product": "Claude Cowork", "url": "https://other.org/cowork-tasks"}]}


def skill_model(system, user, **kw):
    if system == ce.EXTRACT_SYSTEM:
        return json.dumps({"tasks": [], "skills": SKILL_ITEMS})
    if system == ce.SKILL_SYSTEM:
        out = []
        for i, c in enumerate(json.loads(user)["candidates"]):
            for needle, reply in SKILL_REPLIES.items():
                if needle in c["name"].lower():
                    out.append({"i": i, **reply})
        return json.dumps(out)
    return "[]"


class SkillDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.patches = [mock.patch.object(ce, n, base / rel) for n, rel in [
            ("CANDIDATES", "data/cowork_candidates.json"), ("LIBRARY", "data/cowork_usecases.json"),
            ("SKILLS", "data/cowork_skills.json"), ("ARCHIVE", "docs/data/prompts.json"),
            ("SKILLS_ARCHIVE", "docs/data/skills.json"), ("NEWS", "docs/data/news.json")]]
        self.patches.append(mock.patch.dict(os.environ, NO_SECRETS))
        for p in self.patches:
            p.start()
        self.fetch = lambda url, **kw: PAGE

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def run_ai(self):
        with mock.patch.dict(os.environ, SECRETS), mock.patch.object(llm, "chat", side_effect=skill_model):
            return ce.run(CE_CFG, use_ai=True, fetcher=self.fetch)

    def test_extraction_reads_tasks_and_skills(self):
        self.assertEqual(ce.split_extraction([{"task": "a"}]), ([{"task": "a"}], []))
        self.assertEqual(ce.split_extraction({"tasks": [], "skills": [1]}), ([], [1]))
        self.assertEqual(ce.split_extraction("nope"), (None, []))
        found = ce.clean_skill_candidates(SKILL_ITEMS, {"url": "https://example.com/five-tasks", "product": "Both", "published": "2026-10-27"})
        self.assertEqual([c["name"] for c in found], ["House style", "Brand tone"])      # the short one is dropped
        self.assertEqual(found[0]["source_url"], "https://example.com/five-tasks")
        self.assertEqual(found[0]["status"], "new")

    def test_skills_become_drafts_merged_and_tiered(self):
        result = self.run_ai()
        lib = json.loads(ce.SKILLS.read_text())["skills"]
        self.assertEqual(len(lib), 1)                                   # the same skill from two sites is one entry
        s = lib[0]
        self.assertEqual(s["status"], "draft")                          # never approved by the pipeline
        self.assertEqual(sorted(s["source_urls"]), ["https://example.com/five-tasks", "https://other.org/cowork-tasks"])
        self.assertEqual(s["tier"], 2)
        self.assertEqual(s["original_product"], "Both")
        self.assertEqual(uc.validate_skill(s), [])
        self.assertEqual((result["skill_drafts"], result["skill_merged"]), (1, 3))
        review = json.loads(ce.SKILLS_ARCHIVE.read_text())["review"]
        self.assertEqual([r["title"] for r in review], ["House style skill"])
        self.assertNotIn("summary", review[0])                          # the Review section shows no text

    def test_a_draft_skill_is_not_postable(self):
        self.run_ai()
        with mock.patch.object(sod, "LIBRARY", ce.SKILLS), mock.patch.object(sod, "ARCHIVE", ce.SKILLS_ARCHIVE):
            with self.assertRaises(ValueError):
                sod.pick(json.loads(ce.SKILLS.read_text())["skills"])

    def test_tools_are_mapped_and_copied_wording_is_rejected(self):
        cand = ce.clean_skill_candidates(SKILL_ITEMS[:1], {"url": "https://example.com/u", "product": "Both"})[0]
        mapped, why = ce.build_skill(dict(SKILL_REPLIES["brand tone"]), cand, set(), "unrelated", CE_CFG["cowork_examples"])
        self.assertEqual(why, "")
        self.assertIn("Word style sheet", mapped["summary"])            # Google Docs -> Word
        page_text = ce.read_page("https://example.com/u", self.fetch, 12000)["text"]
        copied = dict(SKILL_REPLIES["house style"], summary=(
            "Some teams save a skill that applies their house style to every document the assistant drafts, so nobody retypes"))
        none, why = ce.build_skill(copied, cand, set(), page_text, CE_CFG["cowork_examples"])
        self.assertIsNone(none)
        self.assertIn("copies wording", why)

    def test_skills_need_a_source_and_a_valid_shape(self):
        self.assertTrue(any("source_urls" in e for e in uc.validate_skill(skill("abc", source_urls=[]))))
        self.assertTrue(uc.validate_skill(skill("abc", summary="short")))
        self.assertTrue(uc.validate_skill(skill("abc", summary="Reads your Gmail inbox and files each message for you.")))
        self.assertEqual(uc.validate_skill(skill("abc")), [])

    def test_without_secrets_no_skill_is_drafted(self):
        with mock.patch.object(llm, "chat") as chat:
            result = ce.run(CE_CFG, use_ai=True, fetcher=self.fetch)
        chat.assert_not_called()
        self.assertEqual(result["skill_drafts"], 0)
        self.assertFalse(ce.SKILLS.exists())


if __name__ == "__main__":
    unittest.main()
