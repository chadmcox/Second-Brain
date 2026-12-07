#!/usr/bin/env python3
"""Cowork Skill of the Day: one approved Copilot Cowork skill example each weekday.

Every weekday morning (America/Phoenix) the "Skill of the Day" workflow runs this
script. It picks the next approved, unposted skill from data/cowork_skills.json and
writes:
  docs/skills/<yyyy-mm-dd>-<id>.html   a page of its own, with link-preview tags
  docs/skills/<yyyy-mm-dd>-<id>.txt    the LinkedIn post, ready to paste (plain text)
  docs/data/skills.json                what the "Skill of the Day" tab reads
  docs/feed.xml                        the site's RSS feed, with the new item
It never posts anywhere. You copy the .txt (or use the tab's button) and post by hand.

The library starts empty. The weekly "Find Cowork examples" run drafts skills from the
pages it reads; only skills with status "approved" are ever eligible.
A post shows the skill's name and what it does, and when to use it.

Standard library only.
  python scripts/skill_of_day.py [--date YYYY-MM-DD] [--force ID]
  python scripts/skill_of_day.py --approve id1,id2
"""
from __future__ import annotations

import argparse
import html
import re
import sys
import tomllib
from datetime import date as Date, datetime, timezone
from pathlib import Path
from string import Template
from urllib.parse import urljoin

import prompt_of_day as pod
import usecases as uc

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
LIBRARY = ROOT / "data" / "cowork_skills.json"
ARCHIVE = DOCS / "data" / "skills.json"
PAGES = DOCS / "skills"
DEFAULT_TAGS = ["CopilotCowork", "MicrosoftCopilot", "CoworkSkills"]


def load_library() -> dict:
    return uc.load_json(LIBRARY, {"schema": 1, "cycle": 1, "skills": []})


def pick(skills: list[dict], force: str = "") -> tuple[dict, bool]:
    """The skill to post next, and whether a new cycle starts with it.

    Approved only. Nothing repeats until every approved skill has been used. Skills found
    on more sites (lower tier number) go first, then the order in the library."""
    approved = [s for s in skills if s.get("status") == "approved"]
    if force:
        match = [s for s in skills if s["id"] == force]
        if not match:
            raise ValueError(f"no skill with id '{force}'")
        if match[0].get("status") != "approved":
            raise ValueError(f"'{force}' is {match[0].get('status')}, not approved. Approve it first.")
        return match[0], False
    if not approved:
        raise ValueError("no approved skills")
    pool = [s for s in approved if not s.get("posted_on")]
    new_cycle = not pool
    pool = pool or list(approved)
    position = {s["id"]: i for i, s in enumerate(skills)}
    return min(pool, key=lambda s: (s["tier"], position[s["id"]])), new_cycle


def linkedin_text(skill: dict, n: int, page_url: str, scfg: dict) -> str:
    prefix = f"Cowork skill of the day #{n}: "
    tags = " ".join("#" + re.sub(r"\W", "", t) for t in [t.lstrip("#") for t in scfg.get("hashtags", DEFAULT_TAGS)][:3])
    domains = list(dict.fromkeys(uc.domain(u) for u in skill.get("source_urls", [])))[:3]
    blocks = [
        prefix + pod.clip(skill["name"], pod.HOOK_LIMIT - 1 - len(prefix)),
        skill["summary"].strip(),
        f"Use it when: {skill['use_when'].strip()}",
        ("Inspired by examples shared at " + ", ".join(domains)) if domains else "",
        page_url, tags, pod.CLOSER,
    ]
    return "\n\n".join(b for b in blocks if b)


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
</style>
</head>
<body>
<main class="article">
  <p class="meta"><a href="../#skills">← $site: Skill of the Day</a></p>
  <h1>$name</h1>
  <p class="meta">$date_label · Skill #$n · Works in: $product</p>
  <p class="lead">$summary_text</p>
  <h2>Use it when</h2>
  <p>$use_when</p>
  $extra
</main>
<footer class="footer">
  <p>Not affiliated with Microsoft. Personal project; check any skill against your own policies before you use it.</p>
</footer>
</body>
</html>
""")


def render_page(post: dict, site: str, page_url: str) -> str:
    e = html.escape
    extra = ""
    if post["source_urls"]:
        links = ", ".join(f"<a href=\"{e(u)}\" rel=\"noopener noreferrer\">{e(uc.domain(u))}</a>" for u in post["source_urls"])
        extra = f"<p>Inspired by examples shared at {links}. The wording here is our own.</p>"
    return PAGE.substitute(
        title=e(post["hook_title"]), site=e(site), summary=e(pod.clip(post["summary"], 200)),
        og_url=f'<meta property="og:url" content="{e(page_url)}">\n' if page_url else "",
        date=e(post["date"]), date_label=e(datetime.fromisoformat(post["date"]).strftime("%b %d, %Y").replace(" 0", " ")),
        n=post["n"], product=e(post["original_product"]), name=e(post["name"]),
        summary_text=e(post["summary"]), use_when=e(post["use_when"]), extra=extra)


def check_library(lib: dict) -> None:
    seen, problems = set(), []
    for skill in lib.get("skills", []):
        errs = uc.validate_skill(skill) if skill.get("status") == "approved" else []
        if skill.get("id") in seen:
            errs.append("duplicate id")
        seen.add(skill.get("id"))
        problems += [f"{skill.get('id', '?')}: {e}" for e in errs]
    if problems:
        raise pod.LibraryInvalid("data/cowork_skills.json has problems:\n  " + "\n  ".join(problems))


def save_archive(archive: dict, lib: dict) -> None:
    archive["generated"] = pod.now_iso()
    archive["review"] = uc.skill_review_rows(lib.get("skills", []))
    uc.write_json(ARCHIVE, archive)


def run(cfg: dict, today: str, force: str = "", feed: bool = True) -> dict | None:
    scfg = cfg.get("skill_of_day", {})
    if not scfg.get("enabled", True):
        print("Skill of the Day is turned off in config.toml.")
        return None
    day = Date.fromisoformat(today)
    lib = load_library()
    check_library(lib)
    archive = uc.load_json(ARCHIVE, {"posts": []})
    posts = [p for p in archive.get("posts", []) if isinstance(p, dict)]
    skills = lib["skills"]
    if not force:
        if scfg.get("weekdays_only", True) and day.weekday() >= 5:
            print(f"{today} is a weekend: nothing to post.")
            return None
        if any(p["date"] == today for p in posts):
            print(f"Already posted for {today}.")
            return None
        if not any(s.get("status") == "approved" for s in skills):
            print("No approved skills yet: nothing to post. Drafts wait in the Review section until approved.")
            save_archive(archive, lib)
            return None
    replaced = next((p for p in posts if p["date"] == today), None) if force else None
    if replaced:
        posts.remove(replaced)
        for s in skills:
            if s["id"] == replaced["id"]:
                s["posted_on"] = ""
        for ext in ("html", "txt"):
            (PAGES / f"{today}-{replaced['id']}.{ext}").unlink(missing_ok=True)

    skill, new_cycle = pick(skills, force)
    if new_cycle:
        for s in skills:
            if s.get("status") == "approved":
                s["posted_on"] = ""
        lib["cycle"] = int(lib.get("cycle", 1)) + 1
    n = replaced["n"] if replaced else max([p["n"] for p in posts] + [0]) + 1

    site_cfg = cfg.get("site", {})
    base = scfg.get("site_link_base") or (site_cfg.get("url", "").rstrip("/") + "/skills/" if site_cfg.get("url") else "")
    if not base:
        raise ValueError("set site.url (or [skill_of_day] site_link_base) so the post can link to its page")
    name = f"{today}-{skill['id']}"
    page_url = urljoin(base.rstrip("/") + "/", f"{name}.html")
    text = linkedin_text(skill, n, page_url, scfg)
    pod.check_length(text, int(scfg.get("max_chars", 1300)))         # before anything is written

    post = {"n": n, "date": today, "id": skill["id"], "name": skill["name"], "tier": skill["tier"],
            "original_product": skill["original_product"], "cycle": int(lib.get("cycle", 1)),
            "page": f"skills/{name}.html", "linkedin": text, "summary": skill["summary"],
            "use_when": skill["use_when"], "source_urls": skill.get("source_urls", []),
            "hook_title": text.splitlines()[0]}
    PAGES.mkdir(parents=True, exist_ok=True)
    (PAGES / f"{name}.html").write_text(render_page(post, site_cfg.get("title", "Skill of the Day"), page_url), "utf-8")
    (PAGES / f"{name}.txt").write_text(text + "\n", "utf-8")
    skill["posted_on"] = today
    uc.write_json(LIBRARY, lib)
    posts.append(post)
    archive["posts"] = sorted(posts, key=lambda p: (p["date"], p["n"]), reverse=True)
    save_archive(archive, lib)
    if feed:
        import collect
        collect.rewrite_feed(cfg, DOCS, datetime.now(timezone.utc))
    print(f"+ #{n} {skill['name']} (tier {skill['tier']}), {len(text)} characters")
    return post


def approve(ids: list[str]) -> list[str]:
    """Flip draft skills to approved. All or nothing."""
    lib = load_library()
    by_id = {s["id"]: s for s in lib["skills"]}
    problems = []
    for sid in ids:
        skill = by_id.get(sid)
        if not skill:
            problems.append(f"{sid}: no such skill")
        elif skill.get("status") != "draft":
            problems.append(f"{sid}: is {skill.get('status')}, only drafts can be approved")
        else:
            problems += [f"{sid}: {e}" for e in uc.validate_skill({**skill, "status": "approved"})]
    if problems:
        raise pod.LibraryInvalid("Nothing approved:\n  " + "\n  ".join(problems))
    for sid in ids:
        by_id[sid]["status"] = "approved"
    uc.write_json(LIBRARY, lib)
    save_archive(uc.load_json(ARCHIVE, {"posts": []}), lib)
    return ids


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--date", default="", help="post for this date (YYYY-MM-DD); default today in Phoenix")
    ap.add_argument("--force", default="", help="post this skill id today, ignoring the order")
    ap.add_argument("--approve", default="", help="comma-separated draft ids to approve (posts nothing)")
    args = ap.parse_args()
    cfg = tomllib.loads((ROOT / "config.toml").read_text("utf-8"))
    try:
        if args.approve.strip():
            print("Approved: " + ", ".join(approve([s.strip() for s in args.approve.split(",") if s.strip()])))
            return 0
        run(cfg, args.date or datetime.now(pod.PHOENIX).date().isoformat(), force=args.force.strip())
    except (pod.PostTooLong, pod.LibraryInvalid, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
