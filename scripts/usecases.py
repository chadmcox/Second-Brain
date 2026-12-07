"""Shared rules for Copilot Cowork use cases (standard library only).

Used by prompt_of_day.py (the daily post) and cowork_examples.py (the weekly
discovery). Holds the schema check, the Microsoft 365 tool-mapping table, tiering
and the guard against copying a source's wording.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

CATEGORIES = ["Briefing", "Triage", "Meetings", "Reporting", "Research", "Sales",
              "Finance", "Ops", "HR", "Marketing", "Engineering", "Skills"]
PRODUCTS = ["Copilot Cowork", "Claude Cowork", "Both"]
STATUSES = ["draft", "approved", "not_applicable"]
# The adoption path seen in practice: people start with email, most usage then comes from
# scheduled tasks, and they graduate to research and reporting. Used to order the daily pick.
STAGES = ["Start", "Build", "Graduate"]

CONNECTOR_NOTE = "A plugin or Power Platform connector for {tool} (not built in)"

# Tools from other ecosystems and what they become in Microsoft 365.
# Each row: pattern, replacement, prerequisite to add (or "").
# Specific phrases come before the bare product names.
TOOL_MAP: list[tuple[re.Pattern, str, str]] = [
    (re.compile(p), r, q) for p, r, q in [
        (r"\bSlack (channels?|threads?|messages?|DMs?)\b", r"Teams \1", ""),
        (r"\bSlack\b", "Teams", ""),
        (r"\bGmail\b", "Outlook", ""),
        (r"\bGoogle Calendar\b", "Outlook calendar", ""),
        (r"\bGoogle Drive\b", "OneDrive or SharePoint", ""),
        (r"\bGoogle Docs?\b", "Word", ""),
        (r"\bGoogle Sheets?\b", "Excel", ""),
        (r"\bDropbox\b", "OneDrive or SharePoint", ""),
        (r"\blocal (folders?|files?)\b", r"OneDrive or SharePoint \1", ""),
        (r"\b(?:Zoom|Krisp|Otter|Fireflies)(?: meeting)? (?:transcripts?|recordings?)\b",
         "Teams meeting transcripts", ""),
        (r"\bZoom\b", "Teams", ""),
        (r"\b(?:Asana|Linear)\b", "Planner or a SharePoint list", ""),
        (r"\bNotion\b", "OneNote or Loop", ""),
        (r"\b(?:HubSpot|Pipedrive|Salesforce)\b", "Dynamics 365 or a CRM plugin",
         "A CRM plugin or Power Platform connector if your CRM is not Dynamics 365"),
    ]
]
# Tools with no Microsoft 365 equivalent: kept in the text, named as a prerequisite.
NEEDS_CONNECTOR = ["Jira", "Zendesk", "ServiceNow", "Trello", "Airtable", "Confluence",
                   "Stripe", "QuickBooks", "Shopify", "Intercom", "Monday.com", "Figma"]

# Names that must not survive in a Copilot Cowork prompt (they have a mapping above).
FOREIGN = re.compile(r"\b(Slack|Gmail|Google (Calendar|Drive|Docs?|Sheets?)|Dropbox|Notion|Asana|"
                     r"Linear|Zoom|Krisp|HubSpot|Pipedrive|Salesforce)\b")

RISKY = re.compile(r"\b(send|post|forward|delete|decline|accept|cancel|publish|reply to)\b(?! me\b)", re.I)
SAFE = re.compile(r"draft|don'?t send|do not send|for my review|show me|before (applying|building|sending)|"
                  r"approve|nothing is sent|without sending", re.I)


def apply_tool_map(text: str) -> tuple[str, list[str]]:
    """Rewrite other ecosystems' tool names as Microsoft 365 ones. Returns (text, prerequisites)."""
    prereqs: list[str] = []
    for pat, repl, prereq in TOOL_MAP:
        if pat.search(text):
            text = pat.sub(repl, text)
            if prereq and prereq not in prereqs:
                prereqs.append(prereq)
    for tool in NEEDS_CONNECTOR:
        if re.search(rf"\b{re.escape(tool)}\b", text):
            note = CONNECTOR_NOTE.format(tool=tool)
            if note not in prereqs:
                prereqs.append(note)
    return text, prereqs


def domain(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def is_scheduled(case: dict) -> bool:
    return not str(case.get("cadence", "")).lower().startswith("on demand")


EMAIL_WORDS = re.compile(r"\b(e-?mails?|inbox|mailbox|reminders?|repl(?:y|ies))\b", re.I)


def stage_for(case: dict) -> str:
    """Start: email, inbox, calendar and briefings. Graduate: research and reporting.
    Build: every other routine, which is where scheduled tasks mostly live."""
    if case.get("category") in ("Research", "Reporting"):
        return "Graduate"
    if case.get("category") in ("Briefing", "Triage") or EMAIL_WORDS.search(case.get("copilot_prompt", "")):
        return "Start"
    return "Build"


def tier_for(distinct_sources: int, tier1_at: int = 4, tier2_at: int = 2) -> int:
    """1 = appears in many sources, 2 = several, 3 = few."""
    return 1 if distinct_sources >= tier1_at else 2 if distinct_sources >= tier2_at else 3


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def shares_run(candidate: str, source_text: str, n: int = 12) -> bool:
    """True when candidate repeats n or more words in a row from source_text."""
    a, b = words(candidate), words(source_text)
    if len(a) < n or len(b) < n:
        return False
    grams = {tuple(b[i:i + n]) for i in range(len(b) - n + 1)}
    return any(tuple(a[i:i + n]) in grams for i in range(len(a) - n + 1))


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "item"


def validate(uc: dict) -> list[str]:
    """Problems with one use case; empty when it is fine to keep."""
    errs: list[str] = []
    def need(key: str) -> bool:
        if not isinstance(uc.get(key), str) or not uc[key].strip():
            errs.append(f"{key} is missing")
            return False
        return True

    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", str(uc.get("id", ""))):
        errs.append("id must be lowercase words joined by hyphens")
    if uc.get("status") not in STATUSES:
        errs.append(f"status must be one of {STATUSES}")
    if uc.get("category") not in CATEGORIES:
        errs.append(f"category must be one of {CATEGORIES}")
    if uc.get("original_product") not in PRODUCTS:
        errs.append(f"original_product must be one of {PRODUCTS}")
    if uc.get("stage", STAGES[0]) not in STAGES:
        errs.append(f"stage must be one of {STAGES}")
    if uc.get("tier") not in (1, 2, 3):
        errs.append("tier must be 1, 2 or 3")
    if need("title") and len(uc["title"]) > 70:
        errs.append("title is over 70 characters")
    urls = uc.get("source_urls")
    if not isinstance(urls, list) or any(not (isinstance(u, str) and u.startswith("https://")) for u in urls):
        errs.append("source_urls must be a list of https links")
        urls = []
    if uc.get("origin") != "seed" and not urls:
        errs.append("source_urls needs at least one link")          # no source, no entry
    if uc.get("status") == "not_applicable":
        need("not_applicable_reason")
        return errs
    need("cadence")
    for key in ("problem", "why_it_helps", "tip"):
        need(key)
    if not (isinstance(uc.get("m365_sources"), list) and uc["m365_sources"]
            and all(isinstance(s, str) and s for s in uc["m365_sources"])):
        errs.append("m365_sources must list at least one Microsoft 365 source")
    if not isinstance(uc.get("prerequisites"), list):
        errs.append("prerequisites must be a list")
    claim = uc.get("claimed_time_saved", "")
    if claim != "":
        if not (isinstance(claim, dict) and isinstance(claim.get("text"), str) and claim["text"].strip()
                and isinstance(claim.get("url"), str) and claim["url"].startswith("https://")):
            errs.append("claimed_time_saved must be blank or {text, url}")
        elif len(claim["text"]) > 160:
            errs.append("claimed_time_saved text is over 160 characters")
        elif claim["url"] not in urls:
            errs.append("claimed_time_saved url must be one of source_urls")
    if need("copilot_prompt"):
        prompt = uc["copilot_prompt"]
        if len(prompt) < 30:
            errs.append("copilot_prompt is too short")
        if FOREIGN.search(prompt):
            errs.append("copilot_prompt still names a non-Microsoft 365 tool")
        scheduled = not str(uc.get("cadence", "")).lower().startswith("on demand")
        if scheduled and not re.search(r"\b(every|each)\b", prompt, re.I):
            errs.append("a scheduled use case must say when in the prompt, e.g. 'Every weekday at 7:30 AM'")
        if uc.get("origin") != "seed" and RISKY.search(prompt) and not SAFE.search(prompt):
            errs.append("prompt acts (send, post, delete...) without a draft-first instruction")
    return errs


def load_json(path: Path, default: dict) -> dict:
    try:
        data = json.loads(path.read_text("utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", "utf-8")


def review_rows(usecases: list[dict]) -> list[dict]:
    """What the site's Review section may show: no prompt text, drafts only."""
    return [{"id": u["id"], "title": u["title"], "category": u["category"], "tier": u["tier"],
             "original_product": u["original_product"], "source_urls": u.get("source_urls", [])}
            for u in usecases if u.get("status") == "draft"]


SKILL_STATUSES = ["draft", "approved"]


def validate_skill(skill: dict) -> list[str]:
    """Problems with one skill example; empty when it is fine to keep."""
    errs: list[str] = []
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", str(skill.get("id", ""))):
        errs.append("id must be lowercase words joined by hyphens")
    if skill.get("status") not in SKILL_STATUSES:
        errs.append(f"status must be one of {SKILL_STATUSES}")
    if skill.get("original_product") not in PRODUCTS:
        errs.append(f"original_product must be one of {PRODUCTS}")
    if skill.get("tier") not in (1, 2, 3):
        errs.append("tier must be 1, 2 or 3")
    name, summary, use_when = (str(skill.get(k) or "").strip() for k in ("name", "summary", "use_when"))
    if not 3 <= len(name) <= 60:
        errs.append("name must be 3 to 60 characters")
    if not 20 <= len(summary) <= 320:
        errs.append("summary (what the skill does) must be 20 to 320 characters")
    if not use_when or len(use_when) > 160:
        errs.append("use_when must be one line under 160 characters")
    if FOREIGN.search(f"{name} {summary} {use_when}"):
        errs.append("text still names a non-Microsoft 365 tool")
    urls = skill.get("source_urls")
    if not isinstance(urls, list) or any(not (isinstance(u, str) and u.startswith("https://")) for u in urls):
        errs.append("source_urls must be a list of https links")
    elif skill.get("origin") != "seed" and not urls:
        errs.append("source_urls needs at least one link")
    return errs


def skill_review_rows(skills: list[dict]) -> list[dict]:
    """Drafts only, as the site's Review section may show them."""
    return [{"id": x["id"], "title": x["name"], "tier": x["tier"], "original_product": x["original_product"],
             "source_urls": x.get("source_urls", [])} for x in skills if x.get("status") == "draft"]
