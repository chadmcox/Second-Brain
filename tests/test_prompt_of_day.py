"""Run with:  python -m unittest discover -s tests -p test_prompt_of_day.py -v"""
import json
import os
import sys
import tempfile
import tomllib
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import collect  # noqa: E402
import llm  # noqa: E402
import prompt_of_day as pod  # noqa: E402
import usecases as uc  # noqa: E402

CFG = {"site": {"title": "Watch", "url": "https://example.github.io/watch/"},
       "prompt_of_day": {"enabled": True, "weekdays_only": True, "max_chars": 1300,
                         "hashtags": ["CopilotCowork", "MicrosoftCopilot"]}}
MONDAY = date(2026, 12, 7)
NO_SECRETS = {"SUMMARY_ENDPOINT": "", "SUMMARY_API_KEY": "", "SUMMARY_MODEL": ""}
SECRETS = {"SUMMARY_ENDPOINT": "https://x.invalid/v1", "SUMMARY_API_KEY": "k", "SUMMARY_MODEL": "m"}


def case(cid, cat, tier=1, status="approved", **kw):
    base = {"id": cid, "task_key": cid, "title": cid.replace("-", " ").title(), "category": cat, "tier": tier,
            "cadence": "On demand", "m365_sources": ["Outlook mail"], "prerequisites": [],
            "copilot_prompt": f"Review my mail and draft replies for {cid}. Show me before sending.",
            "problem": "Mail piles up.", "why_it_helps": "You review instead of write.", "tip": "Start small.",
            "claimed_time_saved": "", "original_product": "Both", "source_urls": [], "origin": "seed",
            "status": status, "posted_on": ""}
    base.update(kw)
    return base


def weekdays(start: date, n: int):
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


class Base(unittest.TestCase):
    cases: list = []

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.lib = base / "data" / "cowork_usecases.json"
        self.docs = base / "docs"
        uc.write_json(self.lib, {"schema": 1, "cycle": 1, "usecases": [dict(c) for c in self.cases]})
        self.patches = [mock.patch.object(pod, "LIBRARY", self.lib),
                        mock.patch.object(pod, "DOCS", self.docs),
                        mock.patch.object(pod, "ARCHIVE", self.docs / "data" / "prompts.json"),
                        mock.patch.object(pod, "PAGES", self.docs / "prompts"),
                        mock.patch.dict(os.environ, NO_SECRETS)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def run_days(self, n, start=MONDAY, **kw):
        return [pod.run(CFG, d, use_ai=False, feed=False, **kw) for d in weekdays(start, n)]

    def library(self):
        return json.loads(self.lib.read_text("utf-8"))


class SelectionTests(Base):
    cases = [case("a", "Briefing"), case("b", "Briefing"), case("c", "Triage"), case("d", "Meetings", tier=2)]

    def test_tier_first_then_category_rotation(self):
        ids = [p["id"] for p in self.run_days(4)]
        # tier 1 first; Briefing has the most left so it starts, then the category rule moves on
        self.assertEqual(ids, ["a", "c", "b", "d"])

    def test_same_category_never_two_days_running(self):
        cats = [p["category"] for p in self.run_days(4)]
        self.assertTrue(all(x != y for x, y in zip(cats, cats[1:])))

    def test_no_repeat_until_all_used_then_new_cycle(self):
        first = [p["id"] for p in self.run_days(4)]
        self.assertEqual(sorted(first), ["a", "b", "c", "d"])           # each exactly once
        self.assertTrue(all(c["posted_on"] for c in self.library()["usecases"]))
        fifth = self.run_days(1, start=MONDAY + timedelta(days=7))[0]
        self.assertEqual(self.library()["cycle"], 2)
        self.assertEqual(fifth["cycle"], 2)
        self.assertEqual(sum(1 for c in self.library()["usecases"] if c["posted_on"]), 1)   # only the new one
        self.assertNotEqual(fifth["category"], "Meetings")             # d was the last post of cycle 1

    def test_post_numbers_keep_counting_across_cycles(self):
        self.assertEqual([p["n"] for p in self.run_days(6)], [1, 2, 3, 4, 5, 6])


class JourneyOrderTests(Base):
    """Email first, then scheduled routines, then research and reporting."""
    sched = "Every weekday at 7 AM, build the list for [project]. Show me before sharing."
    plain = "Build the list for [project] from my files. Show me before sharing."
    cases = [
        case("research", "Research", tier=1, stage="Graduate", copilot_prompt=plain),
        case("routine", "Ops", tier=1, stage="Build", copilot_prompt=plain),
        case("mail-late", "Triage", tier=3, stage="Start"),
        case("briefing", "Briefing", tier=3, stage="Start", cadence="Weekdays 7 AM", copilot_prompt=sched),
    ]

    def test_journey_order_beats_tier(self):
        # Start first (scheduled before on-demand at the same tier), then Build, then Graduate,
        # even though the Graduate item is tier 1.
        self.assertEqual([p["id"] for p in self.run_days(4)], ["briefing", "mail-late", "routine", "research"])

    def test_posts_record_their_stage(self):
        self.assertEqual(self.run_days(1)[0]["stage"], "Start")

    def test_tier_order_can_be_switched_back_in_config(self):
        cfg = dict(CFG, prompt_of_day={**CFG["prompt_of_day"], "order": "tier"})
        ids = [pod.run(cfg, d, use_ai=False, feed=False)["id"] for d in weekdays(MONDAY, 4)]
        self.assertEqual(ids[:2], ["research", "routine"])             # tier 1 first, journey ignored

    def test_stage_rules(self):
        f = uc.stage_for
        self.assertEqual(f({"category": "Research"}), "Graduate")
        self.assertEqual(f({"category": "Reporting", "copilot_prompt": "Email me the report"}), "Graduate")
        self.assertEqual(f({"category": "Briefing"}), "Start")
        self.assertEqual(f({"category": "Sales", "copilot_prompt": "Draft replies to my inbox"}), "Start")
        self.assertEqual(f({"category": "Ops", "copilot_prompt": "Compare stock levels in a workbook"}), "Build")
        self.assertTrue(uc.is_scheduled({"cadence": "Fridays 2:00 PM"}))
        self.assertFalse(uc.is_scheduled({"cadence": "On demand"}))
        self.assertTrue(uc.validate(case("x", "Ops", stage="Later")))


class ReviewGateTests(Base):
    cases = [case("ok", "Briefing"), case("draft", "Triage", status="draft", origin="model",
                                          source_urls=["https://example.com/x"]),
             case("na", "Ops", status="not_applicable", origin="model", not_applicable_reason="Needs a desktop",
                  source_urls=["https://example.com/y"])]

    def test_drafts_and_not_applicable_never_publish(self):
        posts = self.run_days(6)
        self.assertEqual({p["id"] for p in posts}, {"ok"})
        self.assertFalse((pod.PAGES / f"{MONDAY.isoformat()}-draft.html").exists())

    def test_forcing_a_draft_is_refused(self):
        with self.assertRaisesRegex(ValueError, "not approved"):
            pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False, force="draft")

    def test_review_rows_hide_prompt_text(self):
        pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False)
        review = json.loads(pod.ARCHIVE.read_text())["review"]
        self.assertEqual([r["id"] for r in review], ["draft"])
        self.assertNotIn("copilot_prompt", review[0])

    def test_approve_flips_drafts_all_or_nothing(self):
        with self.assertRaises(pod.LibraryInvalid):
            pod.approve(["draft", "missing"], feed=False)
        self.assertEqual({c["id"]: c["status"] for c in self.library()["usecases"]}["draft"], "draft")
        pod.approve(["draft"], feed=False)
        self.assertEqual({c["id"]: c["status"] for c in self.library()["usecases"]}["draft"], "approved")
        with self.assertRaises(pod.LibraryInvalid):                      # not a draft any more
            pod.approve(["ok"], feed=False)


class LinkedInTests(Base):
    cases = [case("sample", "Briefing", cadence="Weekdays 7:30 AM",
                  copilot_prompt="Every weekday at 7:30 AM, draft a briefing of my meetings. Show me before sending.")]

    def test_txt_format(self):
        post = self.run_days(1)[0]
        text = (pod.PAGES / "2026-12-07-sample.txt").read_text("utf-8")
        self.assertEqual(text.strip(), post["linkedin"])
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], "Cowork prompt of the day #1: Sample")
        self.assertLess(len(lines[0]), 150)
        self.assertIn("Try this in Copilot Cowork:\nEvery weekday at 7:30 AM, draft a briefing", text)
        self.assertIn("Why it works: You review instead of write.", text)
        self.assertIn("Tip: Start small.", text)
        self.assertIn("https://example.github.io/watch/prompts/2026-12-07-sample.html", lines)
        self.assertIn("#CopilotCowork #MicrosoftCopilot #Productivity", lines)
        self.assertEqual(lines[-1], "Personal views, not my employer's.")
        self.assertNotIn("**", text)
        self.assertNotIn("```", text)
        self.assertNotIn("One source reports", text)                    # no claim, no number
        self.assertNotIn("Inspired by", text)                           # seed: no public source
        self.assertLessEqual(len([w for w in text.split() if w.startswith("#") and len(w) > 1 and w[1].isalpha()]), 3)

    def test_page_has_preview_tags_and_footer(self):
        self.run_days(1)
        page = (pod.PAGES / "2026-12-07-sample.html").read_text("utf-8")
        for needle in ('property="og:title"', 'property="og:description"', 'property="og:url"',
                       "Not affiliated with Microsoft", "Every weekday at 7:30 AM"):
            self.assertIn(needle, page)

    def test_sourced_claim_and_attribution(self):
        c = self.library()["usecases"][0]
        c.update(origin="model", source_urls=["https://www.example.com/post"],
                 claimed_time_saved={"text": "cut it from 4 hours to 30 minutes", "url": "https://www.example.com/post"})
        text = pod.linkedin_text(c, 3, "https://x.test/p.html", CFG["prompt_of_day"])
        self.assertIn('One source reports "cut it from 4 hours to 30 minutes" (example.com).', text)
        self.assertIn("Inspired by examples shared at example.com", text)

    def test_character_limit_fails_the_build_and_writes_nothing(self):
        lib = self.library()
        lib["usecases"][0]["copilot_prompt"] = "Every weekday at 7:30 AM, draft this. " + "word " * 300
        uc.write_json(self.lib, lib)
        with self.assertRaises(pod.PostTooLong):
            pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False)
        self.assertFalse(pod.PAGES.exists())
        self.assertFalse(pod.ARCHIVE.exists())
        self.assertEqual(self.library()["usecases"][0]["posted_on"], "")
        self.assertEqual(pod.main.__name__, "main")
        with self.assertRaises(pod.PostTooLong):
            pod.check_length("x" * 1301, 1300)
        pod.check_length("x" * 1300, 1300)

    def test_weekend_skipped_and_one_post_per_day(self):
        self.assertIsNone(pod.run(CFG, "2026-12-12", use_ai=False, feed=False))      # Saturday
        self.assertIsNotNone(pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False))
        self.assertIsNone(pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False))   # same day again

    def test_force_replaces_the_same_day_and_keeps_its_number(self):
        lib = self.library()
        lib["usecases"].append(case("other", "Finance"))
        uc.write_json(self.lib, lib)
        first = pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False)
        forced = pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False, force="other" if first["id"] != "other" else "sample")
        self.assertEqual(forced["n"], first["n"])
        archive = json.loads(pod.ARCHIVE.read_text())["posts"]
        self.assertEqual([p["id"] for p in archive], [forced["id"]])
        self.assertFalse((pod.PAGES / f"2026-12-07-{first['id']}.txt").exists())
        posted = {c["id"]: c["posted_on"] for c in self.library()["usecases"]}
        self.assertEqual(posted[first["id"]], "")
        self.assertEqual(posted[forced["id"]], MONDAY.isoformat())


class AiWordingTests(Base):
    cases = [case("sample", "Briefing", title="Top 5 mail triage")]

    def reply(self, hook, situation):
        return json.dumps({"hook": hook, "situation": situation})

    def test_no_secrets_builds_from_the_template(self):
        with mock.patch.object(llm, "chat") as chat:
            post = pod.run(CFG, MONDAY.isoformat(), use_ai=True, feed=False)       # AI allowed, secrets absent
        chat.assert_not_called()
        self.assertFalse(post["ai"])
        self.assertIn("Mail piles up.", post["linkedin"])
        self.assertTrue(post["linkedin"].startswith("Cowork prompt of the day #1: Top 5 mail triage"))

    def test_model_only_changes_hook_and_situation(self):
        good = self.reply("Cowork prompt of the day #1: Top 5 mail triage", "Your inbox keeps growing while you work on other things.")
        with mock.patch.dict(os.environ, SECRETS), mock.patch.object(llm, "chat", return_value=good):
            post = pod.run(CFG, MONDAY.isoformat(), use_ai=True, feed=False)
        self.assertTrue(post["ai"])
        self.assertIn("Your inbox keeps growing while you work on other things.", post["linkedin"])
        self.assertIn("Review my mail and draft replies for sample. Show me before sending.", post["linkedin"])  # verbatim

    def test_bad_model_output_falls_back_to_the_template(self):
        bad = [
            self.reply("Cowork prompt of the day #1: Top 5 mail triage", "It saves 3 hours every week."),     # invented number
            self.reply("Cowork prompt of the day #1: Top 5 mail triage", "It saves time."),                  # unsourced savings
            self.reply("Cowork prompt of the day #1: Top 5 mail triage", "A **bold** claim."),               # markdown
            self.reply("Cowork prompt of the day #1: Top 5 mail triage", "A seamless inbox."),               # hype
            self.reply("Cowork prompt of the day #1: Top 5 mail triage", "One. Two. Three."),                # too long
            self.reply("Prompt of the day: Triage", "Mail piles up."),                                       # wrong prefix
            self.reply("Cowork prompt of the day #1: " + "x" * 160, "Mail piles up."),                       # hook too long
            "not json",
        ]
        for reply in bad:
            with self.subTest(reply=reply[:60]), mock.patch.dict(os.environ, SECRETS), \
                    mock.patch.object(llm, "chat", return_value=reply):
                self.assertIsNone(pod.polish(self.library()["usecases"][0], 1))

    def test_numbers_already_in_the_library_are_allowed(self):
        c = self.library()["usecases"][0]
        ok = self.reply("Cowork prompt of the day #7: Top 5 mail triage", "Sort the 5 messages that matter.")
        self.assertIsNotNone(pod.valid_polish(ok, c, 7))


class RealLibraryTests(unittest.TestCase):
    """The shipped library: every approved entry is valid and fits LinkedIn's limit."""

    @classmethod
    def setUpClass(cls):
        cls.lib = json.loads((ROOT / "data" / "cowork_usecases.json").read_text("utf-8"))
        cls.cfg = tomllib.loads((ROOT / "config.toml").read_text("utf-8"))

    # These run against the live library in every workflow, so they must keep passing as drafts
    # arrive, entries are approved and posts are made: no exact counts of anything that changes.
    def test_the_fifty_seed_use_cases_are_present_and_valid(self):
        seeds = [c for c in self.lib["usecases"] if c.get("origin") == "seed"]
        self.assertEqual(len(seeds), 50)
        self.assertEqual(len({c["id"] for c in self.lib["usecases"]}), len(self.lib["usecases"]))
        for c in seeds:
            self.assertEqual(uc.validate(c), [], c["id"])

    def test_every_approved_use_case_is_valid_and_fits_the_limit(self):
        pod_cfg = self.cfg["prompt_of_day"]
        approved = [c for c in self.lib["usecases"] if c["status"] == "approved"]
        self.assertGreaterEqual(len(approved), 50)
        for c in approved:
            self.assertEqual(uc.validate(c), [], c["id"])
            text = pod.linkedin_text(c, 999, "https://chadmcox.github.io/Second-Brain/prompts/2026-12-07-" + c["id"] + ".html", pod_cfg)
            self.assertLessEqual(len(text), pod_cfg["max_chars"], c["id"])
            self.assertLess(len(text.splitlines()[0]), 150, c["id"])


class FeedTests(Base):
    cases = [case("sample", "Briefing")]

    def test_prompt_items_reach_feed_xml(self):
        (self.docs / "data").mkdir(parents=True, exist_ok=True)
        (self.docs / "data" / "news.json").write_text(json.dumps({"items": [], "sources": []}))
        pod.run(CFG, MONDAY.isoformat(), use_ai=False, feed=False)
        self.assertTrue(collect.rewrite_feed(CFG, self.docs, collect.datetime.now(collect.timezone.utc)))
        feed = (self.docs / "feed.xml").read_text("utf-8")
        self.assertIn("[Prompt of the Day] #1 Sample", feed)
        self.assertIn("https://example.github.io/watch/prompts/2026-12-07-sample.html", feed)


if __name__ == "__main__":
    unittest.main()
