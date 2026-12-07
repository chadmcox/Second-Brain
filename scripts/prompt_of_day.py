#!/usr/bin/env python3
"""Cowork Prompt of the Day: one approved Copilot Cowork use case each weekday.

Every weekday morning (America/Phoenix) the "Prompt of the Day" workflow runs this
script. It picks the next approved, unposted use case from data/cowork_usecases.json
and writes:
  docs/prompts/<yyyy-mm-dd>-<id>.html   a page of its own, with link-preview tags
  docs/prompts/<yyyy-mm-dd>-<id>.txt    the LinkedIn post, ready to paste (plain text)
  docs/data/prompts.json                what the "Prompt of the Day" tab reads
  docs/feed.xml                         the site's RSS feed, with the new item
It never posts anywhere. You copy the .txt (or use the tab's button) and post by hand.

Only use cases with status "approved" are eligible. Drafts from the weekly discovery
run wait in the Review section until you approve them.

Standard library only.
  python scripts/prompt_of_day.py [--no-ai] [--date YYYY-MM-DD] [--force ID]
  python scripts/prompt_of_day.py --approve id1,id2
"""
from __future__ import annotations

import argparse
import html
import re
import sys
import tomllib
from collections import Counter
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path
from string import Template
from urllib.parse import urljoin

import llm
import usecases as uc

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
LIBRARY = ROOT / "data" / "cowork_usecases.json"
ARCHIVE = DOCS / "data" / "prompts.json"
PAGES = DOCS / "prompts"
PHOENIX = timezone(timedelta(hours=-7))      # Arizona stays on MST all year

DEFAULT_TAGS = ["CopilotCowork", "MicrosoftCopilot"]
CATEGORY_TAGS = {"Briefing": "Productivity", "Triage": "Productivity", "Meetings": "Meetings",
                 "Reporting": "Reporting", "Research": "Research", "Sales": "Sales",
                 "Finance": "Finance", "Ops": "Operations", "HR": "HR", "Marketing": "Marketing",
                 "Engineering": "Engineering", "Skills": "AIskills"}
CLOSER = "Personal views, not my employer's."
HOOK_LIMIT = 150


class PostTooLong(Exception):
    """The LinkedIn text is over max_chars. The build stops rather than post a cut-off text."""


class LibraryInvalid(Exception):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def clip(text: str, n: int) -> str:
    text = text.strip()
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


# ------------------------------------------------------------------ selection
def pick(usecases: list[dict], posts: list[dict], force: str = "", order: str = "journey") -> tuple[dict, bool]:
    """The use case to post next, and whether a new cycle starts with it.

    posts is the archive, newest first. Rules: approved only; nothing repeats until
    every approved one has been used; never the same category two posts in a row.
    order = "journey" (default): Start (email, inbox, calendar, briefings) before Build
    (other routines) before Graduate (research and reporting); within a stage, lowest
    tier first, and a scheduled task before an on-demand one at the same tier.
    order = "tier": the same without the stage. Remaining ties go to the category with
    the most left, so none is stranded at the end, then to the order in the library.
    """
    approved = [u for u in usecases if u.get("status") == "approved"]
    if force:
        match = [u for u in usecases if u["id"] == force]
        if not match:
            raise ValueError(f"no use case with id '{force}'")
        if match[0].get("status") != "approved":
            raise ValueError(f"'{force}' is {match[0].get('status')}, not approved. Approve it first.")
        return match[0], False
    if not approved:
        raise ValueError("no approved use cases")
    pool = [u for u in approved if not u.get("posted_on")]
    new_cycle = not pool
    if new_cycle:
        pool = list(approved)
    previous = posts[0]["category"] if posts else ""
    allowed = [u for u in pool if u["category"] != previous] or pool
    left = Counter(u["category"] for u in pool)
    position = {u["id"]: i for i, u in enumerate(usecases)}

    def rank(u: dict) -> tuple:
        stage = (uc.STAGES.index(u.get("stage") or uc.stage_for(u)),) if order == "journey" else ()
        return stage + (u["tier"], 0 if uc.is_scheduled(u) else 1, -left[u["category"]], position[u["id"]])
    return min(allowed, key=rank), new_cycle


# ----------------------------------------------------------------- LinkedIn
def hashtags(category: str, pod: dict) -> str:
    base = [t.lstrip("#") for t in pod.get("hashtags", DEFAULT_TAGS)][:2]
    extra = {**CATEGORY_TAGS, **pod.get("category_tags", {})}.get(category, "")
    return " ".join("#" + re.sub(r"\W", "", t) for t in base + ([extra] if extra else []))[:200]


def hook_for(title: str, n: int) -> str:
    prefix = f"Cowork prompt of the day #{n}: "
    return prefix + clip(title, HOOK_LIMIT - 1 - len(prefix))


def source_line(claim, urls: list[str]) -> list[str]:
    lines = []
    if isinstance(claim, dict) and claim.get("text"):
        lines.append(f"One source reports \"{claim['text'].strip()}\" ({uc.domain(claim['url'])}).")
    domains = list(dict.fromkeys(uc.domain(u) for u in urls))[:3]
    if domains:
        lines.append("Inspired by examples shared at " + ", ".join(domains))
    return lines


def linkedin_text(case: dict, n: int, page_url: str, pod: dict,
                  hook: str | None = None, situation: str | None = None) -> str:
    situation = situation or case.get("problem") or \
        f"A repeatable {case['category'].lower()} task you can hand to Copilot Cowork."
    blocks = [
        hook or hook_for(case["title"], n),
        situation.strip(),
        "Try this in Copilot Cowork:\n" + case["copilot_prompt"].strip(),
        "\n".join([f"Why it works: {case['why_it_helps'].strip()}", f"Tip: {case['tip'].strip()}"]
                  + source_line(case.get("claimed_time_saved", ""), case.get("source_urls", []))),
        page_url,
        hashtags(case["category"], pod),
        CLOSER,
    ]
    return "\n\n".join(b for b in blocks if b)


def check_length(text: str, limit: int) -> None:
    if len(text) > limit:
        raise PostTooLong(f"LinkedIn post is {len(text)} characters; the limit is {limit}")


# ------------------------------------------------------------------ AI wording
POLISH_SYSTEM = """You polish two lines of a LinkedIn post about a Microsoft Copilot Cowork prompt.
You are given the prompt's title and the problem it solves. Answer with JSON only:
{"hook": "Cowork prompt of the day #N: <title>", "situation": "one or two plain sentences on the problem it solves"}
Rules: the hook starts exactly with the prefix given and is under 150 characters. Plain text only:
no markdown, no emoji, no hashtags. No hype words. Do not add numbers, statistics or any claim about
time saved. Do not mention the prompt text itself."""

_HYPE = re.compile(r"\b(revolutionary|game[- ]?changer|unlock|supercharge|seamless|10x)\b", re.I)
_SAVINGS = re.compile(r"\b(saves?|saved|saving|faster|quicker)\b", re.I)


def valid_polish(reply: str, case: dict, n: int) -> dict | None:
    """The model's two lines if they pass every check, otherwise None."""
    data = llm.parse_json(reply)
    if not isinstance(data, dict):
        return None
    hook, situation = data.get("hook"), data.get("situation")
    if not (isinstance(hook, str) and isinstance(situation, str)):
        return None
    hook, situation = hook.strip(), re.sub(r"\s+", " ", situation).strip()
    prefix = f"Cowork prompt of the day #{n}: "
    if not hook.startswith(prefix) or len(hook) >= HOOK_LIMIT or "\n" in hook:
        return None
    if not situation or len(situation) > 320 or len(re.findall(r"[.!?](?:\s|$)", situation)) > 2:
        return None
    both = hook + " " + situation
    if re.search(r"[*_`#<>\[\]]", both[len(prefix) - 1:]) or _HYPE.search(both):
        return None
    allowed = set(re.findall(r"\d+", " ".join(
        [case["title"], case.get("problem", ""), case["why_it_helps"], case["tip"], case["copilot_prompt"]])
        + f" {n}"))
    if any(d not in allowed for d in re.findall(r"\d+", both)):
        return None                                   # an invented number
    if not case.get("claimed_time_saved") and _SAVINGS.search(both):
        return None                                   # an unsourced time-saved claim
    return {"hook": hook, "situation": situation}


def polish(case: dict, n: int) -> dict | None:
    reply = llm.chat(POLISH_SYSTEM, "Prefix: " + f"Cowork prompt of the day #{n}: " + "\n"
                     + f"Title: {case['title']}\nProblem: {case.get('problem', '')}\n"
                     f"Why it helps: {case['why_it_helps']}", max_tokens=300, temperature=0.4)
    return valid_polish(reply, case, n) if reply else None


# ----------------------------------------------------------------------- page
PAGE = Template("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title | $site</title>
<meta name="description" content="$summary">
<meta property="og:type" content="article">
<meta property="og:title" content="$title">
<meta property="og:description" content="$summary">
<meta property="og:site_name" content="$site">
${og_url}<meta property="article:published_time" content="$date">
<meta name="twitter:card" content="summary">
<link rel="stylesheet" href="../style.css">
<style>
  .article { max-width: 44rem; margin: 0 auto; padding: 2.5rem 1rem 2rem; }
  .article h1 { font: 700 clamp(1.9rem, 5vw, 2.8rem)/1.05 var(--display); letter-spacing: -0.02em; margin: 0.4rem 0 0.8rem; }
  .article h2 { font-size: 1.25rem; margin-top: 2rem; }
  .article .meta { color: var(--muted); margin: 0; }
  .article .lead { font-size: 1.2rem; }
  .article li { margin-bottom: 0.35rem; }
  .article pre.prompt { white-space: pre-wrap; word-break: break-word; font: inherit; margin: 0 0 0.8rem; padding: 1rem 1.2rem; border-left: 3px solid var(--accent); background: var(--surface); }
</style>
</head>
<body>
<main class="article">
  <p class="meta"><a href="../#prompts">← $site: Prompt of the Day</a></p>
  <h1>$title</h1>
  <p class="meta">$date_label · Prompt #$n · $category · Works in: $product</p>
  <p class="lead">$problem</p>
  <h2>Try this in Copilot Cowork</h2>
  <pre class="prompt" id="prompt">$prompt</pre>
  <p><button class="tool" type="button" id="copy">Copy prompt</button></p>
  <h2>Why it works</h2>
  <p>$why</p>
  <h2>Tip</h2>
  <p>$tip</p>
  $needs
  $extra
</main>
<footer class="footer">
  <p>Not affiliated with Microsoft. Personal project; prompts are suggestions, so review what Cowork produces before you rely on it.</p>
</footer>
<script>
  document.getElementById("copy").addEventListener("click", function () {
    var b = this, t = document.getElementById("prompt").textContent;
    function done(ok) { b.textContent = ok ? "Copied" : "Copy failed: select the text"; setTimeout(function () { b.textContent = "Copy prompt"; }, 2500); }
    if (navigator.clipboard) navigator.clipboard.writeText(t).then(function () { done(true); }, function () { done(false); });
    else done(false);
  });
</script>
</body>
</html>
""")


def render_page(post: dict, site: str, page_url: str) -> str:
    e = html.escape
    needs = list(post["m365_sources"]) + [f"Prerequisite: {p}" for p in post["prerequisites"]]
    extra = []
    claim = post.get("claimed_time_saved")
    if isinstance(claim, dict) and claim.get("text"):
        extra.append(f"<p>One source reports \"{e(claim['text'])}\" "
                     f"(<a href=\"{e(claim['url'])}\" rel=\"noopener noreferrer\">{e(uc.domain(claim['url']))}</a>). "
                     "We have not measured this ourselves.</p>")
    if post["source_urls"]:
        links = ", ".join(f"<a href=\"{e(u)}\" rel=\"noopener noreferrer\">{e(uc.domain(u))}</a>"
                          for u in post["source_urls"])
        extra.append(f"<p>Inspired by examples shared at {links}. The wording here is our own.</p>")
    return PAGE.substitute(
        title=e(post["hook_title"]), site=e(site), summary=e(clip(post["problem"] + " " + post["why"], 200)),
        og_url=f'<meta property="og:url" content="{e(page_url)}">\n' if page_url else "",
        date=e(post["date"]), date_label=e(datetime.fromisoformat(post["date"]).strftime("%b %d, %Y").replace(" 0", " ")),
        n=post["n"], category=e(post["category"]), product=e(post["original_product"]),
        problem=e(post["problem"]), prompt=e(post["prompt"]), why=e(post["why"]), tip=e(post["tip"]),
        needs=("<h2>What you need</h2>\n  <ul>" + "".join(f"<li>{e(x)}</li>" for x in needs) + "</ul>") if needs else "",
        extra="\n  ".join(extra))


# ------------------------------------------------------------------------ run
def load_library() -> dict:
    return uc.load_json(LIBRARY, {"schema": 1, "cycle": 1, "usecases": []})


def check_library(lib: dict) -> None:
    """Stop when an approved use case is broken; a bad edit on github.com must not post."""
    seen, problems = set(), []
    for case in lib.get("usecases", []):
        cid = case.get("id", "?")
        errs = uc.validate(case) if case.get("status") == "approved" else []
        if cid in seen:
            errs.append("duplicate id")
        seen.add(cid)
        problems += [f"{cid}: {e}" for e in errs]
    if problems:
        raise LibraryInvalid("data/cowork_usecases.json has problems:\n  " + "\n  ".join(problems))


def save_archive(archive: dict, lib: dict) -> None:
    archive["generated"] = now_iso()
    archive["review"] = uc.review_rows(lib.get("usecases", []))
    uc.write_json(ARCHIVE, archive)


def run(cfg: dict, today: str, use_ai: bool = True, force: str = "", feed: bool = True) -> dict | None:
    pod = cfg.get("prompt_of_day", {})
    if not pod.get("enabled", True):
        print("Prompt of the Day is turned off in config.toml.")
        return None
    day = Date.fromisoformat(today)
    lib = load_library()
    check_library(lib)
    archive = uc.load_json(ARCHIVE, {"posts": []})
    posts = [p for p in archive.get("posts", []) if isinstance(p, dict)]
    cases = lib["usecases"]

    replaced = None
    if not force:
        if pod.get("weekdays_only", True) and day.weekday() >= 5:
            print(f"{today} is a weekend: nothing to post.")
            return None
        if any(p["date"] == today for p in posts):
            print(f"Already posted for {today}.")
            return None
    else:
        replaced = next((p for p in posts if p["date"] == today), None)
        if replaced:
            posts.remove(replaced)
            for case in cases:
                if case["id"] == replaced["id"]:
                    case["posted_on"] = ""
            for ext in ("html", "txt"):
                (PAGES / f"{today}-{replaced['id']}.{ext}").unlink(missing_ok=True)

    case, new_cycle = pick(cases, posts, force, pod.get("order", "journey"))
    if new_cycle:
        for c in cases:
            if c.get("status") == "approved":
                c["posted_on"] = ""
        lib["cycle"] = int(lib.get("cycle", 1)) + 1
    n = replaced["n"] if replaced else max([p["n"] for p in posts] + [0]) + 1

    site_cfg = cfg.get("site", {})
    base = pod.get("site_link_base") or (site_cfg.get("url", "").rstrip("/") + "/prompts/" if site_cfg.get("url") else "")
    if not base:
        raise ValueError("set site.url (or [prompt_of_day] site_link_base) so the post can link to its page")
    base = base.rstrip("/") + "/"
    name = f"{today}-{case['id']}"
    page_url = urljoin(base, f"{name}.html")

    polished = polish(case, n) if use_ai and llm.configured() else None
    text = linkedin_text(case, n, page_url, pod, polished and polished["hook"], polished and polished["situation"])
    check_length(text, int(pod.get("max_chars", 1300)))          # before anything is written

    post = {
        "n": n, "date": today, "id": case["id"], "title": case["title"], "category": case["category"],
        "tier": case["tier"], "stage": case.get("stage") or uc.stage_for(case), "original_product": case["original_product"], "cadence": case["cadence"],
        "cycle": int(lib.get("cycle", 1)), "page": f"prompts/{name}.html", "linkedin": text,
        "hook_title": hook_for(case["title"], n), "prompt": case["copilot_prompt"],
        "problem": (polished or {}).get("situation") or case.get("problem", ""),
        "why": case["why_it_helps"], "tip": case["tip"], "m365_sources": case["m365_sources"],
        "prerequisites": case["prerequisites"], "source_urls": case.get("source_urls", []),
        "claimed_time_saved": case.get("claimed_time_saved", ""), "ai": bool(polished),
    }
    PAGES.mkdir(parents=True, exist_ok=True)
    (PAGES / f"{name}.html").write_text(render_page(post, site_cfg.get("title", "Prompt of the Day"), page_url), "utf-8")
    (PAGES / f"{name}.txt").write_text(text + "\n", "utf-8")

    case["posted_on"] = today
    uc.write_json(LIBRARY, lib)
    posts.append(post)
    archive["posts"] = sorted(posts, key=lambda p: (p["date"], p["n"]), reverse=True)
    save_archive(archive, lib)
    if feed:
        import collect
        collect.rewrite_feed(cfg, DOCS, datetime.now(timezone.utc))
    print(f"+ #{n} {case['title']} ({case['category']}, tier {case['tier']}), "
          f"{len(text)} characters, {'AI wording' if polished else 'template'}")
    return post


def approve(ids: list[str], feed: bool = True) -> list[str]:
    """Flip drafts to approved. All or nothing: any problem stops everything."""
    lib = load_library()
    by_id = {c["id"]: c for c in lib["usecases"]}
    problems = []
    for cid in ids:
        case = by_id.get(cid)
        if not case:
            problems.append(f"{cid}: no such use case")
        elif case.get("status") != "draft":
            problems.append(f"{cid}: is {case.get('status')}, only drafts can be approved")
        else:
            errs = uc.validate({**case, "status": "approved"})
            problems += [f"{cid}: {e}" for e in errs]
    if problems:
        raise LibraryInvalid("Nothing approved:\n  " + "\n  ".join(problems))
    for cid in ids:
        by_id[cid]["status"] = "approved"
    uc.write_json(LIBRARY, lib)
    save_archive(uc.load_json(ARCHIVE, {"posts": []}), lib)
    return ids


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--no-ai", action="store_true", help="build the post from the template only")
    ap.add_argument("--date", default="", help="post for this date (YYYY-MM-DD); default today in Phoenix")
    ap.add_argument("--force", default="", help="post this use case id today, ignoring rotation")
    ap.add_argument("--approve", default="", help="comma-separated draft ids to approve (posts nothing)")
    args = ap.parse_args()
    cfg = tomllib.loads((ROOT / "config.toml").read_text("utf-8"))
    try:
        if args.approve.strip():
            done = approve([s.strip() for s in args.approve.split(",") if s.strip()])
            print("Approved: " + ", ".join(done))
            return 0
        run(cfg, args.date or datetime.now(PHOENIX).date().isoformat(), use_ai=not args.no_ai, force=args.force.strip())
    except (PostTooLong, LibraryInvalid, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
