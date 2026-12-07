# Copilot & Agent Watch

A small news site that lives in a GitHub repository. Once a day a GitHub Action
reads official Microsoft blogs and competitor news pages, keeps the posts about the products
you track, optionally writes a short AI summary of each, and publishes the result with GitHub
Pages.

It tracks Microsoft 365 Copilot, Copilot Studio, GitHub Copilot, Copilot Cowork, Copilot Autopilot, Microsoft Foundry, Agent 365, Entra and
Defender, plus OpenAI, Anthropic, Google, xAI, Meta, Mistral, NVIDIA, AMD, Hugging Face, Salesforce and
CrowdStrike.

No servers and no packages to install: the collector uses only the Python standard library.

## Set it up

1. Create a new repository on GitHub (public, so Pages is free) and upload everything in this
   folder, keeping the folder structure. The `.github` folder must be included.
2. Open **Settings → Pages**. Under *Build and deployment* choose **Deploy from a branch**,
   branch **main**, folder **/docs**, and save.
3. Open the **Actions** tab. The *Update news* workflow starts on the first upload; if it has
   not, select it and choose **Run workflow**. It takes about a minute.
4. Open the address shown in Settings → Pages. Optional: put that address in `site.url` in
   `config.toml` so the site's own RSS feed links back to it.

If the workflow fails at the last step with a permission error, open **Settings → Actions →
General → Workflow permissions** and choose **Read and write permissions**.

## What you get

- **Overview**: one row per product and per competitor showing posts per day for four weeks,
  the week's key items, and the latest post for each product.
- **Upcoming**: a release calendar from Microsoft's Release Communications MCP server:
  Microsoft 365 roadmap dates for Copilot, Copilot Studio, Work IQ, Entra and Purview, recent
  Foundry, Azure Copilot and security updates. Edit `[upcoming]` in
  `config.toml` to change what it asks for.
- **Microsoft** and **Competitors**: a day-by-day timeline you can filter by product or
  company, status (Preview, Generally available, Frontier, Retiring), period and search text.
  Posts that arrived since your last visit are marked New.
- **Threat intel**: AI-related threats and security incidents from Microsoft Threat
  Intelligence, The Record, BleepingComputer and The Hacker News.
- **Videos**: Copilot videos from official Microsoft and GitHub YouTube channels.
- **Community**: public GitHub projects for Copilot Studio, Microsoft 365 Copilot and GitHub
  Copilot, ranked by recent stars. Pin or hide projects under `[community]` in `config.toml`.
- **Models**: the newest release of each frontier model family with list prices, the change
  against the previous release, and what it is for (from OpenRouter's public listing).
- **Blog**: one introduction post for every project folder in the
  [Copilot repository](https://github.com/chadmcox/Copilot): what it is for, who it helps,
  what you need and what you get, never the install steps. The *Update blog* workflow checks
  the repository each morning and writes a post for any new folder that has a readme. Each
  post has its own page (with link-preview tags, so it shows a card when shared) and a
  ready-to-paste LinkedIn version: use **Copy LinkedIn post** on the Blog tab, or open
  `docs/blog/<folder>.txt`. Posts are written once; to rewrite one, run *Update blog* by hand
  and type the folder name. Settings are under `[blog]` in `config.toml`. With the AI
  secrets below, a model writes the posts; without them, they are built from the readme.
- **Prompt of the Day**: one Copilot Cowork prompt each weekday, with a page of its own
  (link-preview tags included), a ready-to-paste LinkedIn version and a feed item. Today's
  prompt sits at the top with **Copy LinkedIn post** and **Copy prompt** buttons, followed by an
  archive you can filter by category and by the product the idea first appeared in. A
  **Review** section lists drafts waiting for approval. Nothing is ever posted to LinkedIn for
  you. The library is `data/cowork_usecases.json`; settings are under `[prompt_of_day]` in
  `config.toml`. See "Prompt of the Day" below.
- **Skill of the Day**: one Copilot Cowork skill example each weekday (its name, what it does and
  when to use it), with a page, a ready-to-paste LinkedIn version and a feed item. It works like
  Prompt of the Day, from `data/cowork_skills.json`, which starts empty. See "Skill of the Day" below.
- **Sources**: every source, how many posts it contributed, and whether the last read worked.
- **`feed.xml`**: everything as one RSS feed, including the sites that have no feed of their
  own, so you can also follow it from a feed reader.

## Change what it tracks

Everything is in [`config.toml`](config.toml). Edit it on github.com; saving starts a run.

- **Add a product**: copy a `[[topics]]` block and set the words that identify it. `none`
  lists phrases that rule a post out (this is how Windows Autopilot is kept away from
  Copilot Autopilot).
- **Add a theme**: a `[[topics]]` block with `theme = true` tags posts from every company
  (personal agents and decision models are set up this way).
- **Add a site with an RSS feed**: copy a `[[sources]]` block with `type = "rss"`.
- **Add a page for Cowork examples**: copy a block with `group = "cowork_examples"` at the end of `config.toml`. Use `type = "article"` for one page, or `rss` or `page` for a feed or listing.
- **Add a site without a feed**: use `type = "page"`, point `url` at its news listing and set
  `link_pattern` to a regular expression that matches the path of its posts. The collector
  opens each new post once to read its title, description and date.
- **Turn a source off**: add `enabled = false` to its block.
- **Change how often it runs**: edit the `cron` line in `.github/workflows/update.yml`.

## Prompt of the Day

Two workflows feed the Prompt of the Day tab. Nothing is posted anywhere: you copy the LinkedIn
text from the tab (or open `docs/prompts/<date>-<id>.txt`) and post it yourself.

**Find Cowork examples** (weekly, Mondays 6:20 am Phoenix) reads the pages in the
`cowork_examples` source group of `config.toml`, plus any new post in the tracked feeds that
mentions Cowork together with schedule, scheduled, recurring, skill, plugin, use case, workflow
or prompt. With the AI secrets set, a model extracts candidate examples into
`data/cowork_candidates.json` (task, cadence, inputs, output, product, source and date, plus a
time-saved phrase only when the page states one and the phrase is found word for word on the
page) and rewrites each as a Copilot Cowork use case in `data/cowork_usecases.json`:

- Other tools are mapped to Microsoft 365 (Slack to Teams, Gmail to Outlook, Google Drive to
  OneDrive or SharePoint, Zoom transcripts to Teams transcripts, HubSpot or Salesforce to
  Dynamics 365 or a CRM plugin). A tool with no equivalent is kept and listed as a prerequisite
  that needs a plugin or Power Platform connector.
- Prompts say when to run in plain language ("Every weekday at 7:30 AM"), draft instead of
  sending, ask for the top 3 or 5, and name where to save output.
- The wording is the model's own: any entry that repeats 12 words in a row from its source is
  rejected, and every entry must carry a source link. Examples that cannot work (local
  desktop or browser control, personal finance, consumer sites) are saved as `not_applicable`
  with a reason.
- The same task found on several sites becomes one use case that keeps every source link.
  Tier 1 means four or more distinct sites, tier 2 two or three, tier 3 one (`tier1_sources`
  and `tier2_sources` in `[cowork_examples]`).

Without the AI secrets the pages are still read and listed as pending on the Sources page, and
nothing is transformed. **Nothing unreviewed is published.**

**Review gate.** New use cases are `status = "draft"` and arrive as a pull request. A draft is
never eligible for posting. To approve one, either change its `status` to `"approved"` on
github.com, or run **Prompt of the Day > Run workflow** with `approve_ids` set to the ids
(comma-separated); that approves them and posts nothing. The weekly run waits while a
`cowork-examples/` pull request is open, so close or merge it first. The pull request step
needs *Settings > Actions > General > Workflow permissions > Allow GitHub Actions to create and
approve pull requests*.

**Prompt of the Day** (weekdays, 6:05 am Phoenix) picks the next approved, unposted use case.
The order follows how people adopt Cowork: email is where most start, most usage then comes from
scheduled tasks, and people graduate to research and reporting. Each use case has a `stage`:
**Start** (email, inbox, calendar, briefings), **Build** (other routines) or **Graduate**
(research and reporting). Start comes before Build before Graduate; within a stage, lower tier
first and a scheduled task before an on-demand one. It never posts the same category two days
running, and nothing repeats until every approved use case has been used (then a new cycle
starts). Set `order = "tier"` under `[prompt_of_day]` to ignore stages and order by tier only. It writes the page, the `.txt`, the archive
(`docs/data/prompts.json`) and the feed items, and records `posted_on` in the library. To post a
specific one, run the workflow by hand with `use_case_id`. If the LinkedIn text is longer than
`max_chars` (1,300), the run fails and publishes nothing.

The LinkedIn text is plain text: a hook ("Cowork prompt of the day #n: title"), the problem,
"Try this in Copilot Cowork:" and the prompt, "Why it works:", "Tip:", a time-saved line only
when a source reports one ("One source reports ..."), "Inspired by examples shared at ..." when
the idea came from a public page, the link, up to three hashtags and "Personal views, not my
employer's." as the last line. With the AI secrets, a model may reword only the hook and the
problem sentence; the prompt text always comes from the library, and the model's output is
rejected if it adds a number, a time-saved claim, markdown or hype wording.

Run it on your own machine:

    python scripts/prompt_of_day.py --no-ai --date 2026-12-07   # writes into data/ and docs/
    python scripts/cowork_examples.py --no-ai                   # reads the pages, no AI
    python scripts/prompt_of_day.py --approve some-id,other-id  # approve drafts

## Skill of the Day

Same idea as Prompt of the Day, for reusable skills. The **Find Cowork examples** run also looks
for skills, plugins and saved instruction sets on the pages it reads, rewrites each in its own
words as a Copilot Cowork skill example and adds it to `data/cowork_skills.json` as a
**draft**. The library starts empty, drafts arrive in the same weekly pull request, and a skill
is never posted until you approve it: change its `status` to `"approved"` on github.com, or run
**Skill of the Day > Run workflow** with `approve_ids` (that approves and posts nothing).

**Skill of the Day** (weekdays, 6:10 am Phoenix) picks the next approved, unposted skill, found
on the most sites first, and nothing repeats until all have been used. With none approved it does
nothing. It writes `docs/skills/<date>-<id>.html`, the `.txt` for LinkedIn, `docs/data/skills.json`
and the feed item. A post is plain text: the skill's name, what it does, "Use it when:", "Inspired
by examples shared at ..." and the link, up to three hashtags, and "Personal views, not my
employer's." Settings are under `[skill_of_day]`. To post a specific skill, run the workflow with
`skill_id`.

## AI summaries (optional)

Without any setup the site shows each publisher's own excerpt. To add AI-written summaries,
a "key item" rating and "competes with" tags, give the workflow an OpenAI-compatible chat
completions endpoint. In **Settings → Secrets and variables → Actions**, add:

| Secret | Value |
| --- | --- |
| `SUMMARY_ENDPOINT` | e.g. `https://<resource>.openai.azure.com/openai/v1/chat/completions` (Azure OpenAI / Microsoft Foundry), or any OpenAI-compatible URL |
| `SUMMARY_API_KEY` | the key for that endpoint |
| `SUMMARY_MODEL` | the model or deployment name, e.g. `gpt-4.1-mini` |

Each run summarises at most `max_per_run` posts in batches and catches up over the following
runs. If the endpoint fails, the site still updates. The Sources page reports what happened.

Model output is checked before it is stored and is only ever shown as plain text. It can
still be wrong: treat summaries as a pointer to the source, not a replacement for it.

## Run it on your own machine

    python scripts/collect.py --no-ai        # needs Python 3.11 or newer
    python -m http.server --directory docs   # then open http://localhost:8000
    python -m unittest discover -s tests     # the collector's, blog's and Prompt of the Day tests

## Good to know

- Status labels are detected from wording in the title and opening lines, so an occasional
  post will be labelled wrongly or not at all.
- A site can change its layout or block automated readers. When that happens the source shows
  as failed on the Sources page and the others carry on.
- This is a personal project and is not affiliated with Microsoft or any company it lists.
  The page says so in its footer; keep that if you publish it.
