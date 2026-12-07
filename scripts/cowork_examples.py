#!/usr/bin/env python3
"""Find Cowork examples: the weekly discovery run behind "Cowork Prompt of the Day".

Once a week the "Find Cowork examples" workflow runs this script. It
  1. reads the pages in the cowork_examples source group (see config.toml), plus any new
     post in the other tracked feeds that mentions Cowork with schedule, skill, plugin,
     use case, workflow or prompt;
  2. extracts candidate examples (task, cadence, inputs, output, any time-saved claim,
     product, source URL and date) into data/cowork_candidates.json;
  3. rewrites each candidate as a Copilot Cowork use case in your own words, mapping
     other tools to Microsoft 365, and adds it to data/cowork_usecases.json as a DRAFT;
  4. does the same for reusable skills it finds, adding drafts to data/cowork_skills.json
     (the Skill of the Day library).

Extraction and rewriting need the AI endpoint (SUMMARY_ENDPOINT, SUMMARY_API_KEY,
SUMMARY_MODEL). Without them, pages are still read and listed as pending on the Sources
page, and no use case is created. Drafts are never posted: they wait for review (see
prompt_of_day.py --approve).

Standard library only.   python scripts/cowork_examples.py [--no-ai]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import collect
import llm
import usecases as uc

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
CANDIDATES = ROOT / "data" / "cowork_candidates.json"
LIBRARY = ROOT / "data" / "cowork_usecases.json"
SKILLS = ROOT / "data" / "cowork_skills.json"
SKILLS_ARCHIVE = DOCS / "data" / "skills.json"
ARCHIVE = DOCS / "data" / "prompts.json"
NEWS = DOCS / "data" / "news.json"

BATCH = 6
MAX_CANDIDATES_PER_PAGE = 12
MAX_SKILLS_PER_PAGE = 6
CLAIM_LIMIT = 120          # a time-saved phrase is kept verbatim, so it stays short


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


# ------------------------------------------------------------------ discovery
def keyword_pattern(keywords: list[str]) -> re.Pattern:
    return re.compile(r"\b(" + "|".join(re.escape(k) for k in keywords) + r")\b", re.I)


def feed_matches(items: list[dict], ce: dict, now: datetime) -> list[dict]:
    """New posts from the tracked feeds that mention Cowork together with a keyword."""
    kw = keyword_pattern(ce.get("keywords", ["schedule", "scheduled", "recurring", "skill", "plugin",
                                              "use case", "workflow", "prompt"]))
    cutoff = now - timedelta(days=int(ce.get("feed_lookback_days", 14)))
    out = []
    for i in items:
        if i.get("kind", "post") != "post":
            continue                                  # roadmap rows, release notes and videos hold no examples
        text = f"{i.get('title', '')} {i.get('summary', '')} {i.get('excerpt', '')}"
        when = collect.parse_date(i.get("published", ""))
        if not (re.search(r"\bcowork\b", text, re.I) and kw.search(text)) or not when or when < cutoff:
            continue
        claude_only = re.search(r"\bclaude\b", text, re.I) and not re.search(r"\bcopilot\b", text, re.I)
        out.append({"url": i["url"], "source": "feed:" + i.get("source", ""), "name": (i.get("title") or i.get("source", "Tracked feed"))[:90],
                    "product": "Claude Cowork" if claude_only else "Copilot Cowork"})
    return out


def page_targets(cfg: dict, news_items: list[dict], now: datetime, fetcher) -> tuple[list[dict], list[dict]]:
    """(pages to read, sources that could not be opened)."""
    ce = cfg.get("cowork_examples", {})
    targets, failed = [], []
    for src in cfg.get("sources", []):
        if src.get("group") != "cowork_examples" or not src.get("enabled", True):
            continue
        base = {"source": src["id"], "name": src.get("name", src["id"]), "product": src.get("product", "Both")}
        kind = src.get("type", "article")
        try:
            if kind == "article":
                targets.append({**base, "url": src["url"]})
            elif kind == "rss":
                for e in collect.parse_feed(fetcher(src["url"]), src["url"])[: int(src.get("max_new", 5))]:
                    targets.append({**base, "url": e["url"]})
            elif kind == "page":
                for e in collect.parse_listing(fetcher(src["url"]), src["url"], src["link_pattern"])[: int(src.get("max_new", 5))]:
                    targets.append({**base, "url": e["url"]})
        except (RuntimeError, ValueError, OSError) as exc:
            failed.append({"url": src["url"], "name": base["name"], "error": str(exc)})
    targets += feed_matches(news_items, ce, now)
    seen, unique = set(), []
    for t in targets:
        if t["url"] not in seen:
            seen.add(t["url"])
            unique.append(t)
    return unique, failed


def read_page(url: str, fetcher, max_chars: int) -> dict:
    raw = fetcher(url)
    meta = collect.parse_article(raw)
    text = collect.strip_html(raw)
    if len(text) < 200:
        raise RuntimeError("the page has almost no readable text (it may need JavaScript)")
    text = text[:max_chars]
    return {"title": meta["title"], "published": collect.iso(meta["published"]) if meta["published"] else "",
            "text": text, "hash": hashlib.sha256(text.encode()).hexdigest()[:16]}


# ----------------------------------------------------------------- extraction
EXTRACT_SYSTEM = """You read one web page about Copilot Cowork or Claude Cowork and list (a) the concrete
tasks people delegate or schedule and (b) the reusable skills, plugins or saved instruction sets people
create or install for it (for example a skill that applies a brand guide or writes in someone's voice).
Answer with one JSON object only: {"tasks": [...], "skills": [...]}, at most 12 tasks and 6 skills.
Each task: {"task": "one sentence in your own words", "cadence": "e.g. Every weekday at 7:30 AM, or On demand",
 "inputs": ["tools or systems the task uses"], "output": "what it produces, in your own words",
 "time_saved_text": "", "time_saved_context": "", "product": "Copilot Cowork, Claude Cowork or Both"}
Each skill: {"name": "short name", "what_it_does": "one or two sentences in your own words",
 "use_when": "one line on when to use it", "product": "Copilot Cowork, Claude Cowork or Both"}
Rules: only specific tasks and skills, not marketing claims. Do not copy sentences from the page. Leave
time_saved_text empty unless the page states a saving as a number (for example hours or percent):
then copy that phrase exactly as written on the page, under 120 characters, and put what it refers to
in time_saved_context in your own words. Never calculate or estimate a saving yourself."""


def split_extraction(reply) -> tuple[list | None, list]:
    """(tasks, skills) from the model's reply. A bare list is read as tasks only."""
    if isinstance(reply, list):
        return reply, []
    if isinstance(reply, dict) and isinstance(reply.get("tasks"), list):
        return reply["tasks"], reply["skills"] if isinstance(reply.get("skills"), list) else []
    return None, []


def clean_skill_candidates(items, page: dict) -> list[dict]:
    out = []
    for raw in (items if isinstance(items, list) else [])[:MAX_SKILLS_PER_PAGE]:
        if not isinstance(raw, dict):
            continue
        name = re.sub(r"\s+", " ", str(raw.get("name") or "")).strip()
        what = re.sub(r"\s+", " ", str(raw.get("what_it_does") or "")).strip()
        if not (3 <= len(name) <= 60 and 20 <= len(what) <= 320):
            continue
        out.append({
            "id": hashlib.sha1(f"{page['url']}|skill|{squash(name)}".encode()).hexdigest()[:10],
            "name": name, "what_it_does": what,
            "use_when": re.sub(r"\s+", " ", str(raw.get("use_when") or "")).strip()[:160],
            "product": raw.get("product") if raw.get("product") in uc.PRODUCTS else page.get("product", "Both"),
            "source_url": page["url"], "source_date": page.get("published", ""),
            "status": "new", "skill_id": "", "note": "",
        })
    return out


def clean_candidates(items, page: dict, text: str) -> list[dict]:
    """Validated candidates from the model's list. A time-saved phrase must appear on the page."""
    if not isinstance(items, list):
        return []
    haystack = squash(text)
    out = []
    for raw in items[:MAX_CANDIDATES_PER_PAGE]:
        if not isinstance(raw, dict) or not isinstance(raw.get("task"), str):
            continue
        task = re.sub(r"\s+", " ", raw["task"]).strip()
        if not 8 <= len(task) <= 240:
            continue
        inputs = [re.sub(r"\s+", " ", x).strip()[:80] for x in raw.get("inputs") or [] if isinstance(x, str) and x.strip()][:8]
        claim = ""
        phrase = raw.get("time_saved_text")
        if isinstance(phrase, str) and phrase.strip():
            phrase = re.sub(r"\s+", " ", phrase).strip()
            if len(phrase) <= CLAIM_LIMIT and squash(phrase) in haystack and re.search(r"\d", phrase):
                ctx = raw.get("time_saved_context")
                claim = {"text": phrase, "context": re.sub(r"\s+", " ", ctx).strip()[:160] if isinstance(ctx, str) else ""}
        product = raw.get("product") if raw.get("product") in uc.PRODUCTS else page.get("product", "Both")
        out.append({
            "id": hashlib.sha1(f"{page['url']}|{squash(task)}".encode()).hexdigest()[:10],
            "task": task,
            "cadence": re.sub(r"\s+", " ", str(raw.get("cadence") or "On demand")).strip()[:80],
            "inputs": inputs,
            "output": re.sub(r"\s+", " ", str(raw.get("output") or "")).strip()[:240],
            "time_saved": claim, "product": product,
            "source_url": page["url"], "source_date": page.get("published", ""),
            "status": "new", "use_case_id": "", "note": "",
        })
    return out


# ------------------------------------------------------------------ transform
TRANSFORM_SYSTEM = """You turn examples of Copilot Cowork or Claude Cowork tasks into Copilot Cowork use cases
for Microsoft 365. Input: a JSON object with "candidates" (each has "i") and "existing_keys" (task keys
already in the library). Answer with a JSON list, one object per candidate:
{"i": 0, "applicable": true, "task_key": "short-hyphenated-task-name", "title": "under 60 characters",
 "category": "Briefing|Triage|Meetings|Reporting|Research|Sales|Finance|Ops|HR|Marketing|Engineering|Skills",
 "cadence": "e.g. Weekdays 7:30 AM, or On demand",
 "m365_sources": ["Outlook mail", "Teams chats and channels", "..."],
 "prerequisites": ["plugins or connectors that are needed and not built in"],
 "copilot_prompt": "the prompt, with [bracket] placeholders",
 "problem": "one sentence on the problem it solves",
 "why_it_helps": "one sentence", "tip": "one practical tip"}
or {"i": 0, "applicable": false, "reason": "why it cannot work in Copilot Cowork"}.
Reuse an existing task_key when the candidate is the same task as one already listed.
Tool mapping: Slack -> Teams chats and channels; Gmail -> Outlook mail; Google Calendar -> Outlook
calendar; Google Drive, Docs, Sheets, Dropbox or local folders -> OneDrive or SharePoint, Word, Excel;
Notion, Asana, Linear -> Planner, Loop, a SharePoint list or OneNote; Zoom or Krisp transcripts -> Teams
meeting transcripts; HubSpot, Pipedrive, Salesforce -> Dynamics 365 or a CRM plugin or connector. Anything
else: keep the name and list "a plugin or Power Platform connector for <tool>" under prerequisites.
Do not pretend a connector is built in.
Write the schedule the way Copilot Cowork accepts it, in plain language inside the prompt, for example
"Every weekday at 7:30 AM, ...". For email, Teams posts, calendar changes and deletes, say "draft, don't
send" or "show me before applying". Ask for the top 3 or 5 rather than everything. Say where to save
output (a OneDrive folder or SharePoint site). Write everything in your own words and never copy
sentences from the sources. If the task needs local desktop or browser control, personal finance or a
consumer site, answer applicable: false with a reason. Do not mention time saved or any numbers
the sources did not give you."""


def unique_id(base: str, taken: set[str]) -> str:
    cand, k = base, 2
    while cand in taken:
        cand, k = f"{base}-{k}", k + 1
    return cand


def retier(case: dict, ce: dict) -> None:
    computed = uc.tier_for(len({uc.domain(u) for u in case["source_urls"]}),
                           int(ce.get("tier1_sources", 4)), int(ce.get("tier2_sources", 2)))
    case["tier"] = min(case["tier"], computed) if case.get("origin") == "seed" else computed


def build_use_case(reply: dict, cand: dict, taken: set[str], page_text: str, ce: dict) -> tuple[dict | None, str]:
    """A validated draft from one model reply, or (None, reason)."""
    key = uc.slugify(str(reply.get("task_key") or reply.get("title") or cand["task"]))[:60]
    base = {"task_key": key, "category": reply.get("category") if reply.get("category") in uc.CATEGORIES else "Ops",
            "tier": 3, "original_product": cand["product"], "source_urls": [cand["source_url"]],
            "origin": "model", "posted_on": "", "claimed_time_saved": ""}
    title = re.sub(r"\s+", " ", str(reply.get("title") or "")).strip()[:70]
    if reply.get("applicable") is False:
        case = {**base, "id": unique_id(uc.slugify(title or key)[:50], taken), "title": title or key,
                "status": "not_applicable", "not_applicable_reason": str(reply.get("reason") or "").strip()[:240]}
        errs = uc.validate(case)
        return (None, "; ".join(errs)) if errs else (case, "")
    prereqs = [str(p).strip() for p in reply.get("prerequisites") or [] if isinstance(p, str) and p.strip()]
    texts = {}
    for field in ("copilot_prompt", "problem", "why_it_helps", "tip"):
        value = reply.get(field)
        if not isinstance(value, str):
            return None, f"{field} is missing"
        texts[field], extra = uc.apply_tool_map(re.sub(r"\s+", " ", value).strip())
        prereqs += [p for p in extra if p not in prereqs]
    sources = []
    for s in reply.get("m365_sources") or []:
        if isinstance(s, str) and s.strip():
            mapped, extra = uc.apply_tool_map(s.strip())
            sources.append(mapped)
            prereqs += [p for p in extra if p not in prereqs]
    if uc.shares_run(" ".join(texts.values()), page_text):
        return None, "copies wording from the source page"
    claim = ""
    if cand.get("time_saved"):
        claim = {"text": cand["time_saved"]["text"], "url": cand["source_url"]}
    case = {**base, "id": unique_id(uc.slugify(title or key)[:50], taken), "title": title,
            "status": "draft", "cadence": str(reply.get("cadence") or cand["cadence"]).strip()[:80],
            "m365_sources": list(dict.fromkeys(sources)), "prerequisites": list(dict.fromkeys(prereqs)),
            "copilot_prompt": texts["copilot_prompt"], "problem": texts["problem"],
            "why_it_helps": texts["why_it_helps"], "tip": texts["tip"], "claimed_time_saved": claim}
    case["stage"] = uc.stage_for(case)
    retier(case, ce)
    errs = uc.validate(case)
    return (None, "; ".join(errs)) if errs else (case, "")


def merge_into(existing: dict, cand: dict, ce: dict) -> None:
    """Same task seen again: keep every source and let the source count set the tier.
    An approved use case keeps its reviewed wording, and gets no time-saved claim."""
    if cand["source_url"] not in existing["source_urls"]:
        existing["source_urls"].append(cand["source_url"])
    if existing.get("status") == "draft" and not existing.get("claimed_time_saved") and cand.get("time_saved"):
        existing["claimed_time_saved"] = {"text": cand["time_saved"]["text"], "url": cand["source_url"]}
    if existing.get("original_product") not in ("Both", cand["product"]):
        existing["original_product"] = "Both"
    retier(existing, ce)


def ensure_texts(urls: list[str], texts: dict[str, str], fetcher, ce: dict) -> None:
    for url in urls:
        if url not in texts:
            try:
                texts[url] = read_page(url, fetcher, int(ce.get("max_page_chars", 12000)))["text"]
            except (RuntimeError, ValueError, OSError):
                texts[url] = ""


def transform(cands: list[dict], texts: dict[str, str], lib: dict, ce: dict, fetcher) -> dict:
    """Turn status "new" candidates into drafts (or merge them). Returns counts."""
    cases = lib["usecases"]
    counts = {"drafts": 0, "merged": 0, "not_applicable": 0, "rejected": 0}
    todo = [c for c in cands if c["status"] == "new"]
    ensure_texts([c["source_url"] for c in todo], texts, fetcher, ce)    # the copy check needs the page text
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        keys = sorted({u.get("task_key") or u["id"] for u in cases})[:150]
        payload = {"candidates": [{"i": i, "task": c["task"], "cadence": c["cadence"], "inputs": c["inputs"],
                                   "output": c["output"], "product": c["product"],
                                   "source": uc.domain(c["source_url"])} for i, c in enumerate(batch)],
                   "existing_keys": keys}
        reply = llm.chat(TRANSFORM_SYSTEM, json.dumps(payload, ensure_ascii=False), max_tokens=3500, temperature=0.3)
        items = llm.parse_json(reply) if reply else None
        if not isinstance(items, list):
            continue                                  # leave them "new"; the next run tries again
        by_i = {r.get("i"): r for r in items if isinstance(r, dict)}
        for i, cand in enumerate(batch):
            r = by_i.get(i)
            if not r:
                continue
            taken = {u["id"] for u in cases}
            case, why = build_use_case(r, cand, taken, texts.get(cand["source_url"], ""), ce)
            if case is None:
                cand.update(status="rejected", note=why[:200])
                counts["rejected"] += 1
                continue
            twin = next((u for u in cases if (u.get("task_key") or u["id"]) == case["task_key"]), None)
            if twin:
                merge_into(twin, cand, ce)
                cand.update(status="merged", use_case_id=twin["id"])
                counts["merged"] += 1
            else:
                cases.append(case)
                cand.update(status="not_applicable" if case["status"] == "not_applicable" else "drafted",
                            use_case_id=case["id"])
                counts["not_applicable" if case["status"] == "not_applicable" else "drafts"] += 1
    return counts


# --------------------------------------------------------------------- skills
SKILL_SYSTEM = """You turn examples of Cowork skills into short skill examples for Copilot Cowork users in
Microsoft 365. Input: a JSON object with "candidates" (each has "i") and "existing_keys". Answer with a JSON
list, one object per candidate:
{"i": 0, "applicable": true, "task_key": "short-hyphenated-skill-name", "name": "under 50 characters",
 "summary": "one or two sentences on what the skill does", "use_when": "one line on when to use it"}
or {"i": 0, "applicable": false, "reason": "why it does not apply to Copilot Cowork"}.
Reuse an existing task_key when the candidate is the same skill as one already listed. Write in your own
words and never copy sentences from the sources. Describe files and apps in Microsoft 365 terms (Outlook,
Teams, OneDrive, SharePoint, Word, Excel, PowerPoint); name a plugin or connector when one would be needed.
Do not mention numbers, time saved or results the sources did not give you."""


def build_skill(reply: dict, cand: dict, taken: set[str], page_text: str, ce: dict) -> tuple[dict | None, str]:
    name = re.sub(r"\s+", " ", str(reply.get("name") or "")).strip()[:60]
    parts = {}
    for field in ("summary", "use_when"):
        value = reply.get(field)
        if not isinstance(value, str):
            return None, f"{field} is missing"
        parts[field], _ = uc.apply_tool_map(re.sub(r"\s+", " ", value).strip())
    if uc.shares_run(" ".join(parts.values()), page_text):
        return None, "copies wording from the source page"
    skill = {"id": unique_id(uc.slugify(name)[:50], taken), "task_key": uc.slugify(str(reply.get("task_key") or name))[:60],
             "name": name, "summary": parts["summary"], "use_when": parts["use_when"], "tier": 3,
             "original_product": cand["product"], "source_urls": [cand["source_url"]],
             "origin": "model", "status": "draft", "posted_on": ""}
    retier(skill, ce)
    errs = uc.validate_skill(skill)
    return (None, "; ".join(errs)) if errs else (skill, "")


def transform_skills(cands: list[dict], texts: dict[str, str], lib: dict, ce: dict, fetcher) -> dict:
    skills = lib["skills"]
    counts = {"skill_drafts": 0, "skill_merged": 0, "skill_rejected": 0}
    todo = [c for c in cands if c["status"] == "new"]
    ensure_texts([c["source_url"] for c in todo], texts, fetcher, ce)
    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        payload = {"candidates": [{"i": i, "name": c["name"], "what_it_does": c["what_it_does"], "use_when": c["use_when"],
                                   "product": c["product"], "source": uc.domain(c["source_url"])} for i, c in enumerate(batch)],
                   "existing_keys": sorted({s.get("task_key") or s["id"] for s in skills})[:150]}
        reply = llm.chat(SKILL_SYSTEM, json.dumps(payload, ensure_ascii=False), max_tokens=2500, temperature=0.3)
        items = llm.parse_json(reply) if reply else None
        if not isinstance(items, list):
            continue
        by_i = {r.get("i"): r for r in items if isinstance(r, dict)}
        for i, cand in enumerate(batch):
            r = by_i.get(i)
            if not r:
                continue
            if r.get("applicable") is False:
                cand.update(status="not_applicable", note=str(r.get("reason") or "")[:200])
                continue
            skill, why = build_skill(r, cand, {s["id"] for s in skills}, texts.get(cand["source_url"], ""), ce)
            if skill is None:
                cand.update(status="rejected", note=why[:200])
                counts["skill_rejected"] += 1
                continue
            twin = next((s for s in skills if (s.get("task_key") or s["id"]) == skill["task_key"]), None)
            if twin:
                if cand["source_url"] not in twin["source_urls"]:
                    twin["source_urls"].append(cand["source_url"])
                if twin.get("original_product") not in ("Both", cand["product"]):
                    twin["original_product"] = "Both"
                retier(twin, ce)
                cand.update(status="merged", skill_id=twin["id"])
                counts["skill_merged"] += 1
            else:
                skills.append(skill)
                cand.update(status="drafted", skill_id=skill["id"])
                counts["skill_drafts"] += 1
    return counts


# ------------------------------------------------------------------------ run
def run(cfg: dict, use_ai: bool = True, fetcher=None, now: datetime | None = None) -> dict:
    ce = cfg.get("cowork_examples", {})
    if not ce.get("enabled", True):
        print("Cowork examples are turned off in config.toml.")
        return {}
    fetcher = fetcher or collect.fetch
    now = now or datetime.now(timezone.utc)
    store = uc.load_json(CANDIDATES, {"pages": [], "candidates": []})
    pages = {p["url"]: p for p in store.get("pages", [])}
    cands = list(store.get("candidates", []))
    skill_cands = list(store.get("skill_candidates", []))
    known_ids = {c["id"] for c in cands} | {c["id"] for c in skill_cands}
    news = uc.load_json(NEWS, {"items": []}).get("items", [])
    ai = use_ai and llm.configured()
    max_chars = int(ce.get("max_page_chars", 12000))

    targets, failed = page_targets(cfg, news, now, fetcher)
    for f in failed:
        pages[f["url"]] = {**pages.get(f["url"], {}), "url": f["url"], "name": f["name"], "status": "failed",
                           "error": f["error"], "checked": now_iso(), "count": pages.get(f["url"], {}).get("count", 0)}
    texts: dict[str, str] = {}
    for t in targets[: int(ce.get("max_pages_per_run", 25))]:
        url, old = t["url"], pages.get(t["url"], {})
        try:
            page = read_page(url, fetcher, max_chars)
        except (RuntimeError, ValueError, OSError) as exc:
            pages[url] = {**old, "url": url, "name": t["name"], "product": t["product"], "status": "failed",
                          "error": str(exc)[:200], "checked": now_iso(), "count": old.get("count", 0)}
            print(f"- {t['name']}: {exc}")
            continue
        texts[url] = page["text"]
        rec = {"url": url, "name": t["name"], "source": t["source"], "product": t["product"],
               "title": page["title"], "published": page["published"], "hash": page["hash"],
               "checked": now_iso(), "error": "", "status": old.get("status", "pending") if old.get("status") != "failed" else "pending",
               "count": old.get("count", 0)}
        redo = page["hash"] != old.get("hash") or rec["status"] != "extracted"
        if ai and redo:
            reply = llm.chat(EXTRACT_SYSTEM, json.dumps({"url": url, "title": page["title"], "text": page["text"]},
                                                        ensure_ascii=False), max_tokens=3000, temperature=0.2)
            tasks, skill_items = split_extraction(llm.parse_json(reply) if reply else None)
            if tasks is not None:
                meta = {"url": url, "product": t["product"], "published": page["published"]}
                fresh = [c for c in clean_candidates(tasks, meta, page["text"]) if c["id"] not in known_ids]
                fresh_skills = [c for c in clean_skill_candidates(skill_items, meta) if c["id"] not in known_ids]
                cands += fresh
                skill_cands += fresh_skills
                known_ids |= {c["id"] for c in fresh + fresh_skills}
                rec.update(status="extracted", count=sum(1 for c in cands + skill_cands if c["source_url"] == url))
                print(f"+ {t['name']}: {len(fresh)} new candidate(s), {len(fresh_skills)} skill(s)")
            else:
                rec["status"] = "pending"
        elif not ai and redo:
            rec["status"] = "pending"
        pages[url] = rec

    counts = {"drafts": 0, "merged": 0, "not_applicable": 0, "rejected": 0}
    lib = uc.load_json(LIBRARY, {"schema": 1, "cycle": 1, "usecases": []})
    if ai and any(c["status"] == "new" for c in cands):
        counts = transform(cands, texts, lib, ce, fetcher)
        uc.write_json(LIBRARY, lib)
    skill_lib = uc.load_json(SKILLS, {"schema": 1, "cycle": 1, "skills": []})
    counts.update({"skill_drafts": 0, "skill_merged": 0, "skill_rejected": 0})
    if ai and any(c["status"] == "new" for c in skill_cands):
        counts.update(transform_skills(skill_cands, texts, skill_lib, ce, fetcher))
        uc.write_json(SKILLS, skill_lib)

    uc.write_json(CANDIDATES, {"generated": now_iso(), "pages": sorted(pages.values(), key=lambda p: p["url"]),
                               "candidates": cands, "skill_candidates": skill_cands})
    pending_pages = sum(1 for p in pages.values() if p["status"] == "pending")
    archive = uc.load_json(ARCHIVE, {"posts": []})
    archive["review"] = uc.review_rows(lib["usecases"])
    archive["discovery"] = {
        "generated": now_iso(), "ai": ai, "candidates": len(cands) + len(skill_cands),
        "waiting": sum(1 for c in cands + skill_cands if c["status"] == "new"), "pending_pages": pending_pages,
        "pages": [{"name": p.get("name", p["url"]), "url": p["url"], "status": p["status"],
                   "error": p.get("error", ""), "count": p.get("count", 0), "product": p.get("product", "")}
                  for p in sorted(pages.values(), key=lambda p: p.get("name", ""))],
    }
    archive["generated"] = now_iso()
    uc.write_json(ARCHIVE, archive)
    skills_archive = uc.load_json(SKILLS_ARCHIVE, {"posts": []})
    skills_archive["review"] = uc.skill_review_rows(skill_lib["skills"])
    skills_archive["generated"] = now_iso()
    uc.write_json(SKILLS_ARCHIVE, skills_archive)
    print(f"{len(pages)} pages, {len(cands)} candidates, {counts['drafts']} new draft(s), "
          f"{counts['merged']} merged, {counts['not_applicable']} not applicable, {counts['rejected']} rejected; "
          f"{len(skill_cands)} skill candidates, {counts['skill_drafts']} new skill draft(s)"
          + ("" if ai else ". No AI secrets: pages are listed as pending and nothing was transformed."))
    return {**counts, "pages": len(pages), "candidates": len(cands), "skill_candidates": len(skill_cands),
            "pending_pages": pending_pages}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-ai", action="store_true", help="read pages only; do not extract or transform")
    args = ap.parse_args()
    cfg = tomllib.loads((ROOT / "config.toml").read_text("utf-8"))
    run(cfg, use_ai=not args.no_ai)
    return 0


if __name__ == "__main__":
    sys.exit(main())
