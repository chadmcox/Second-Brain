"""Run with:  python -m unittest discover -s tests -p test_cowork_examples.py -v"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import cowork_examples as ce  # noqa: E402
import llm  # noqa: E402
import prompt_of_day as pod  # noqa: E402
import usecases as uc  # noqa: E402

PAGE = (ROOT / "tests" / "fixtures" / "cowork-article.html").read_text("utf-8")
NOW = datetime(2026, 12, 7, 13, 20, tzinfo=timezone.utc)
SECRETS = {"SUMMARY_ENDPOINT": "https://x.invalid/v1", "SUMMARY_API_KEY": "k", "SUMMARY_MODEL": "m"}
NO_SECRETS = {k: "" for k in SECRETS}

CFG = {
    "cowork_examples": {"enabled": True, "max_pages_per_run": 10, "max_page_chars": 12000,
                        "tier1_sources": 4, "tier2_sources": 2, "feed_lookback_days": 14,
                        "keywords": ["schedule", "scheduled", "recurring", "skill", "plugin", "use case", "workflow", "prompt"]},
    "sources": [
        {"id": "ce-a", "name": "Example blog", "group": "cowork_examples", "type": "article",
         "product": "Copilot Cowork", "url": "https://example.com/five-tasks"},
        {"id": "ce-b", "name": "Other blog", "group": "cowork_examples", "type": "article",
         "product": "Claude Cowork", "url": "https://other.org/cowork-tasks"},
        {"id": "news-1", "name": "Some news", "group": "microsoft", "type": "rss", "url": "https://news.test/feed"},
    ],
}

EXTRACTED = [
    {"task": "Gather a one-screen morning digest of calendar, mail and chat every weekday",
     "cadence": "Every weekday at 7:30 AM", "inputs": ["Google Calendar", "Gmail", "Slack"],
     "output": "A one-screen note", "product": "Both"},
    {"task": "Assemble the weekly status report from a spreadsheet, a board and chat",
     "cadence": "Fridays", "inputs": ["Excel", "Jira"], "output": "A draft report",
     "time_saved_text": "cut the weekly report from 4 hours to 30 minutes", "time_saved_context": "the weekly report"},
    {"task": "Process receipts from a folder into a spreadsheet of vendors and amounts",
     "cadence": "On demand", "inputs": ["folder"], "output": "A spreadsheet",
     "time_saved_text": "saves 10 hours a week"},                       # not on the page: must be dropped
    {"task": "Rearrange windows and click through a consumer shopping site", "cadence": "On demand",
     "inputs": ["desktop"], "output": "n/a"},
    {"task": "x"},                                                       # too short: dropped
]

REPLIES = {
    "morning digest": {"applicable": True, "task_key": "morning-briefing-digest", "title": "Morning digest",
                       "category": "Briefing", "cadence": "Weekdays 7:30 AM",
                       "m365_sources": ["Google Calendar", "Gmail", "Slack channels"], "prerequisites": [],
                       "copilot_prompt": "Every weekday at 7:30 AM, check Google Calendar, Gmail and the Slack channels I follow, then draft a one-screen note for my review and save it to my [OneDrive folder].",
                       "problem": "The day starts with hunting through several tools.",
                       "why_it_helps": "One note shows what needs you first.", "tip": "List the people who matter."},
    "weekly status": {"applicable": True, "task_key": "weekly-status-board", "title": "Weekly status from a board",
                      "category": "Reporting", "cadence": "Fridays 2:00 PM", "m365_sources": ["Excel", "Teams chats"],
                      "prerequisites": [],
                      "copilot_prompt": "Every Friday at 2 PM, draft the status for [project] from [workbook] and the Jira board, and show me the draft before anything is shared.",
                      "problem": "Status reports mean gathering the same facts weekly.",
                      "why_it_helps": "The draft arrives filled in.", "tip": "Fix the template first."},
    "receipts": {"applicable": True, "task_key": "receipt-sheet", "title": "Receipts to a spreadsheet",
                 "category": "Finance", "cadence": "On demand", "m365_sources": ["OneDrive folder", "Excel"],
                 "prerequisites": [],
                 "copilot_prompt": "Read the receipts in [folder] and list date, vendor and amount in a workbook. Flag anything unusual and show me the totals.",
                 "problem": "Typing receipts is slow.", "why_it_helps": "Receipts become rows.", "tip": "Spot-check a few."},
    "shopping": {"applicable": False, "reason": "Needs control of a desktop and a consumer shopping site",
                 "title": "Browse a shopping site", "task_key": "consumer-shopping"},
}


def model(system, user, **kw):
    if system == ce.EXTRACT_SYSTEM:
        return json.dumps(EXTRACTED)
    out = []
    for i, c in enumerate(json.loads(user)["candidates"]):
        for needle, reply in REPLIES.items():
            if needle in c["task"].lower():
                out.append({"i": i, **reply})
    return json.dumps(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.patches = [mock.patch.object(ce, "CANDIDATES", base / "data" / "cowork_candidates.json"),
                        mock.patch.object(ce, "LIBRARY", base / "data" / "cowork_usecases.json"),
                        mock.patch.object(ce, "ARCHIVE", base / "docs" / "data" / "prompts.json"),
                        mock.patch.object(ce, "SKILLS", base / "data" / "cowork_skills.json"),
                        mock.patch.object(ce, "SKILLS_ARCHIVE", base / "docs" / "data" / "skills.json"),
                        mock.patch.object(ce, "NEWS", base / "docs" / "data" / "news.json"),
                        mock.patch.dict(os.environ, NO_SECRETS)]
        for p in self.patches:
            p.start()
        self.fetch = lambda url, **kw: PAGE

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def read(self, path):
        return json.loads(path.read_text("utf-8"))

    def run_ai(self, cfg=CFG):
        with mock.patch.dict(os.environ, SECRETS), mock.patch.object(llm, "chat", side_effect=model):
            return ce.run(cfg, use_ai=True, fetcher=self.fetch, now=NOW)


class ExtractionTests(Base):
    def test_candidates_from_a_saved_page(self):
        page = ce.read_page("https://example.com/five-tasks", self.fetch, 12000)
        self.assertEqual(page["title"], "Five tasks worth scheduling in Cowork")
        self.assertTrue(page["published"].startswith("2026-10-27"))
        self.assertNotIn("do not read this", page["text"])             # scripts are skipped
        cands = ce.clean_candidates(EXTRACTED, {"url": "https://example.com/five-tasks", "product": "Copilot Cowork",
                                                "published": page["published"]}, page["text"])
        self.assertEqual(len(cands), 4)                                # the one-word task is dropped
        digest, report, receipts, shopping = cands
        self.assertEqual(digest["cadence"], "Every weekday at 7:30 AM")
        self.assertEqual(digest["source_url"], "https://example.com/five-tasks")
        self.assertTrue(digest["source_date"].startswith("2026-10-27"))
        self.assertEqual(report["time_saved"]["text"], "cut the weekly report from 4 hours to 30 minutes")
        self.assertEqual(receipts["time_saved"], "")                   # a claim not on the page is never kept
        self.assertEqual(len({c["id"] for c in cands}), 4)

    def test_thin_pages_are_reported_not_guessed(self):
        with self.assertRaisesRegex(RuntimeError, "JavaScript"):
            ce.read_page("https://x.test", lambda u, **k: "<html><body><div id=app></div></body></html>", 12000)

    def test_feed_posts_are_matched_on_cowork_plus_a_keyword(self):
        recent = (NOW - timedelta(days=3)).isoformat()
        items = [
            {"title": "Scheduled tasks arrive in Cowork", "url": "https://n.test/1", "published": recent, "source": "s"},
            {"title": "Cowork is here", "url": "https://n.test/2", "published": recent, "source": "s"},
            {"title": "New skill for Copilot", "url": "https://n.test/3", "published": recent, "source": "s"},
            {"title": "Cowork scheduled tasks roadmap item", "url": "https://n.test/5", "kind": "roadmap",
             "published": recent, "source": "m365-roadmap"},
            {"title": "Cowork plugin guide", "url": "https://n.test/4",
             "published": (NOW - timedelta(days=40)).isoformat(), "source": "s"},
        ]
        self.assertEqual([m["url"] for m in ce.feed_matches(items, CFG["cowork_examples"], NOW)], ["https://n.test/1"])


class ToolMappingTests(unittest.TestCase):
    def test_mapping_table(self):
        cases = {
            "Post it in the Slack channel #ops": "Post it in the Teams channel #ops",
            "Search Gmail": "Search Outlook",
            "Check Google Calendar": "Check Outlook calendar",
            "Save to Google Drive": "Save to OneDrive or SharePoint",
            "Open the Google Sheets budget": "Open the Excel budget",
            "Use the Zoom transcripts": "Use the Teams meeting transcripts",
            "Read the local folder": "Read the OneDrive or SharePoint folder",
            "Log it in Notion": "Log it in OneNote or Loop",
            "Track it in Asana": "Track it in Planner or a SharePoint list",
        }
        for before, after in cases.items():
            self.assertEqual(uc.apply_tool_map(before)[0], after)

    def test_crm_and_unmapped_tools_become_prerequisites(self):
        text, prereqs = uc.apply_tool_map("Pull deals from Salesforce")
        self.assertEqual(text, "Pull deals from Dynamics 365 or a CRM plugin")
        self.assertTrue(any("CRM plugin or Power Platform connector" in p for p in prereqs))
        text, prereqs = uc.apply_tool_map("Open the Jira board")
        self.assertEqual(text, "Open the Jira board")                  # no pretending it is built in
        self.assertEqual(prereqs, ["A plugin or Power Platform connector for Jira (not built in)"])

    def test_ordinary_words_are_left_alone(self):
        self.assertEqual(uc.apply_tool_map("Use a linear model; the notion of slack time")[0],
                         "Use a linear model; the notion of slack time")


class ValidationTests(unittest.TestCase):
    def draft(self, **kw):
        base = {"id": "t", "task_key": "t", "title": "T", "category": "Ops", "tier": 3, "cadence": "On demand",
                "m365_sources": ["Outlook mail"], "prerequisites": [], "problem": "p", "why_it_helps": "w", "tip": "t",
                "copilot_prompt": "Read my mail and draft replies for my review.", "claimed_time_saved": "",
                "original_product": "Both", "source_urls": ["https://example.com/a"], "origin": "model",
                "status": "draft", "posted_on": ""}
        base.update(kw)
        return base

    def test_a_valid_draft_passes(self):
        self.assertEqual(uc.validate(self.draft()), [])

    def test_entries_without_a_source_url_are_rejected(self):
        self.assertTrue(any("source_urls" in e for e in uc.validate(self.draft(source_urls=[]))))

    def test_unsafe_scheduled_or_foreign_prompts_are_rejected(self):
        self.assertTrue(uc.validate(self.draft(copilot_prompt="Send the reply to every customer who wrote in today.")))
        self.assertTrue(uc.validate(self.draft(cadence="Weekdays 7 AM", copilot_prompt="Read my mail and draft replies for review.")))
        self.assertTrue(uc.validate(self.draft(copilot_prompt="Read my Gmail and draft replies for my review.")))

    def test_claim_needs_a_source_and_stays_short(self):
        good = {"text": "4 hours to 30 minutes", "url": "https://example.com/a"}
        self.assertEqual(uc.validate(self.draft(claimed_time_saved=good)), [])
        self.assertTrue(uc.validate(self.draft(claimed_time_saved={"text": "x", "url": "https://elsewhere.test/"})))
        self.assertTrue(uc.validate(self.draft(claimed_time_saved={"text": "x" * 200, "url": good["url"]})))

    def test_copying_a_source_is_detected(self):
        source = "Every weekday at 7:30 AM the assistant reads the calendar, the unread mail from a short list of people"
        self.assertTrue(uc.shares_run("Every weekday at 7:30 AM the assistant reads the calendar, the unread mail from a short list", source))
        self.assertFalse(uc.shares_run("Check my calendar and mail each morning and leave a note", source))


class PipelineTests(Base):
    def test_drafts_are_created_deduped_and_tiered(self):
        result = self.run_ai()
        lib = self.read(ce.LIBRARY)["usecases"]
        by_key = {u["task_key"]: u for u in lib}
        self.assertEqual(set(by_key), {"morning-briefing-digest", "weekly-status-board", "receipt-sheet", "consumer-shopping"})
        self.assertEqual(result["drafts"], 3)
        self.assertEqual(result["merged"], 4)                          # the second site repeats all four tasks
        digest = by_key["morning-briefing-digest"]
        self.assertEqual(digest["status"], "draft")                    # never approved by the pipeline
        self.assertEqual(sorted(digest["source_urls"]), ["https://example.com/five-tasks", "https://other.org/cowork-tasks"])
        self.assertEqual(digest["tier"], 2)                            # two distinct sites
        self.assertEqual(by_key["receipt-sheet"]["tier"], 2)
        self.assertEqual(digest["original_product"], "Both")
        for u in lib:
            self.assertEqual(uc.validate(u), [], u["id"])

    def test_tools_are_mapped_and_connectors_named(self):
        self.run_ai()
        by_key = {u["task_key"]: u for u in self.read(ce.LIBRARY)["usecases"]}
        digest = by_key["morning-briefing-digest"]
        self.assertNotRegex(digest["copilot_prompt"], r"Gmail|Slack|Google")
        self.assertIn("Outlook calendar", digest["copilot_prompt"])
        self.assertIn("Teams channels", digest["copilot_prompt"])
        self.assertTrue(by_key["weekly-status-board"]["prerequisites"])    # Jira needs a connector
        self.assertIn("Jira", by_key["weekly-status-board"]["prerequisites"][0])

    def test_time_saved_comes_from_the_page_and_is_attributed(self):
        self.run_ai()
        by_key = {u["task_key"]: u for u in self.read(ce.LIBRARY)["usecases"]}
        self.assertEqual(by_key["weekly-status-board"]["claimed_time_saved"],
                         {"text": "cut the weekly report from 4 hours to 30 minutes", "url": "https://example.com/five-tasks"})
        self.assertEqual(by_key["receipt-sheet"]["claimed_time_saved"], "")          # invented claim was dropped

    def test_not_applicable_path(self):
        self.run_ai()
        shop = next(u for u in self.read(ce.LIBRARY)["usecases"] if u["task_key"] == "consumer-shopping")
        self.assertEqual(shop["status"], "not_applicable")
        self.assertIn("consumer shopping site", shop["not_applicable_reason"])
        archive = self.read(ce.ARCHIVE)
        self.assertNotIn("consumer-shopping", [r["id"] for r in archive["review"]])
        self.assertEqual(len(archive["review"]), 3)                    # only the drafts are shown for review
        self.assertNotIn("copilot_prompt", archive["review"][0])

    def test_drafts_never_reach_prompt_of_the_day(self):
        self.run_ai()
        lib = self.read(ce.LIBRARY)["usecases"]
        with self.assertRaises(ValueError):
            pod.pick(lib, [])                                          # nothing approved, nothing to post
        lib[0]["status"] = "approved"
        picked, _ = pod.pick(lib, [])
        self.assertEqual(picked["id"], lib[0]["id"])

    def test_wording_copied_from_a_source_is_rejected(self):
        cand = ce.clean_candidates(EXTRACTED[:1], {"url": "https://example.com/five-tasks", "product": "Both",
                                                   "published": ""}, "x")[0]
        reply = dict(REPLIES["morning digest"], copilot_prompt=(
            "Every weekday at 7:30 AM the assistant reads the calendar, the unread mail from a short list of "
            "people and the Slack channels a manager follows, then leaves a note. Show me before sending."))
        case, why = ce.build_use_case(reply, cand, set(), PAGE and ce.read_page("u", self.fetch, 12000)["text"], CFG["cowork_examples"])
        self.assertIsNone(case)
        self.assertIn("copies wording", why)

    def test_merging_into_an_approved_use_case_keeps_its_reviewed_text(self):
        approved = {"id": "morning-briefing", "task_key": "morning-briefing", "title": "Morning briefing", "tier": 1,
                    "status": "approved", "origin": "seed", "copilot_prompt": "Every weekday at 7:30 AM, brief me.",
                    "source_urls": [], "claimed_time_saved": "", "original_product": "Both"}
        before = dict(approved)
        cand = {"source_url": "https://example.com/a", "product": "Claude Cowork",
                "time_saved": {"text": "4 hours to 30 minutes", "context": ""}}
        ce.merge_into(approved, cand, CFG["cowork_examples"])
        self.assertEqual(approved["source_urls"], ["https://example.com/a"])
        self.assertEqual(approved["tier"], 1)                          # never demoted by source count
        self.assertEqual(approved["copilot_prompt"], before["copilot_prompt"])
        self.assertEqual(approved["claimed_time_saved"], "")           # a claim needs review first
        self.assertEqual(approved["status"], "approved")

    def test_tier_thresholds(self):
        self.assertEqual([uc.tier_for(n) for n in (1, 2, 3, 4, 7)], [3, 2, 2, 1, 1])

    def test_second_run_is_quiet(self):
        self.run_ai()
        first = self.read(ce.LIBRARY)
        with mock.patch.dict(os.environ, SECRETS), mock.patch.object(llm, "chat", side_effect=AssertionError("no model call")):
            ce.run(CFG, use_ai=True, fetcher=self.fetch, now=NOW)       # unchanged pages: nothing to do
        self.assertEqual(self.read(ce.LIBRARY), first)

    def test_feed_posts_are_read_too(self):
        (ce.NEWS.parent).mkdir(parents=True, exist_ok=True)
        ce.NEWS.write_text(json.dumps({"items": [{"title": "Scheduled tasks in Cowork", "url": "https://n.test/post",
                                                  "published": (NOW - timedelta(days=2)).isoformat(), "source": "tc"}]}))
        self.run_ai()
        urls = {p["url"] for p in self.read(ce.CANDIDATES)["pages"]}
        self.assertIn("https://n.test/post", urls)


class NoSecretsTests(Base):
    def test_pages_are_listed_as_pending_and_nothing_is_transformed(self):
        with mock.patch.object(llm, "chat") as chat:
            result = ce.run(CFG, use_ai=True, fetcher=self.fetch, now=NOW)
        chat.assert_not_called()
        self.assertEqual(result["drafts"], 0)
        self.assertFalse(ce.LIBRARY.exists())                          # no use case was created
        archive = self.read(ce.ARCHIVE)
        self.assertFalse(archive["discovery"]["ai"])
        self.assertEqual(archive["discovery"]["pending_pages"], 2)
        self.assertEqual({p["status"] for p in archive["discovery"]["pages"]}, {"pending"})
        self.assertEqual(archive["review"], [])

    def test_a_failing_page_is_reported_and_the_others_carry_on(self):
        def fetch(url, **kw):
            if "other.org" in url:
                raise RuntimeError("HTTP 403")
            return PAGE
        ce.run(CFG, use_ai=False, fetcher=fetch, now=NOW)
        status = {p["name"]: p["status"] for p in self.read(ce.ARCHIVE)["discovery"]["pages"]}
        self.assertEqual(status, {"Example blog": "pending", "Other blog": "failed"})

    def test_daily_collector_skips_the_example_group(self):
        import collect
        cfg = {"sources": CFG["sources"]}
        kept = [s["id"] for s in cfg["sources"] if s.get("enabled", True) and s.get("group") != "cowork_examples"]
        self.assertEqual(kept, ["news-1"])
        self.assertIn('group") != "cowork_examples"', Path(collect.__file__).read_text("utf-8").replace("'", '"'))


class ConfigTests(unittest.TestCase):
    def test_shipped_config_has_the_example_group(self):
        import tomllib
        cfg = tomllib.loads((ROOT / "config.toml").read_text("utf-8"))
        pages = [s for s in cfg["sources"] if s.get("group") == "cowork_examples"]
        self.assertGreaterEqual(len(pages), 1)
        self.assertTrue(all(s["url"].startswith("https://") and s["type"] == "article" for s in pages))
        self.assertEqual(len({s["id"] for s in cfg["sources"]}), len(cfg["sources"]))     # ids stay unique
        self.assertIn("enabled", cfg["cowork_examples"])
        self.assertGreater(cfg["prompt_of_day"]["max_chars"], 0)


if __name__ == "__main__":
    unittest.main()
