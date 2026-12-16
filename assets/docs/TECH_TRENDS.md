[⬅ Back to README](../../README.md) · [All guides](README.md)

# Tech Trends (`--tech-trends`)

What tech people talked about in the last 2 weeks: trending skills and tools, AI products and models, new startups and launches, funding, SaaS, discoveries and research, and the economy. It reads only public sources (no login, no API key, no AI), so it works the same for everyone. Then it uses the trends in your other tools:

- **A report:** an HTML page and 3 CSVs under `exports/`.
- **Companies:** the companies behind funding news, launches and fast-growing open-source orgs go to Company Intel (`--source trends`).
- **X Radar:** also searches the strongest trend words and hashtags.
- **LinkedIn:** also searches `#hiring #<trend>` for the top skill trends.

```shell
python main.py --tech-trends                       # read the sources, show the trends, write the report
python main.py --tech-trends --profile myname      # the same with your profile's settings and database
python main.py --tech-trends --status              # the last run's trends (reads nothing)
python main.py --company-intel --source trends     # research the companies behind the news
```

Run it once or twice a week. Each run takes about a minute.

## Where it reads

| Source (`TRENDS_SOURCES`) | What | How |
|---|---|---|
| `hn` | Hacker News stories with at least `TRENDS_HN_MIN_POINTS` points (default 100), plus Show HN and Launch HN posts | Official HN Search API (Algolia) |
| `github` | New repositories created in the window, most stars first | GitHub's public search API (`GITHUB_TOKEN` raises the limit, optional) |
| `devto` | The window's top dev.to articles | dev.to's public API |
| `lobsters` | Lobsters' hottest stories | Lobsters' public JSON |
| `news` | TechCrunch (startups, venture, AI), Crunchbase News, The Verge AI, Ars Technica, Inc42, YourStory, ET Tech, ET Economy | Public RSS feeds, robots.txt checked before each read |
| X | Popular posts saved by your [X Trends](X.md#x-trends-what-goes-viral---x-trends) runs (`--x-trends`), weighted by their engagement | Read from the database: Tech Trends itself never opens X |

Each source runs on its own: if one fails, the run goes on with the others and says which one failed. Requests go one at a time with a pause between them. They carry a user agent that names the project.

## How a trend is ranked

Every item (a story, repo, article or headline) gets one or more categories from plain word rules. Its terms come from three places: skills and tools from a built-in list (`rust`, `kubernetes`, `mcp`, `ai agents`…), its tags, and names in its title (`DeepSeek-v4.1-Flash`, `GPT-6.3 Astra`). Each term's score is:

- **Weight:** the sum of its items' weights. Hacker News points, GitHub stars and dev.to reactions count on a log scale, so one huge story doesn't drown out everything. A news article counts 1.5.
- **Spread:** × 1.25 for every other source that mentions the term too, so a term on HN, GitHub and dev.to beats one on HN only.
- **Momentum:** compares mentions in the last 7 days with the 7 before. 🆕 new, 📈 rising, ➖ steady or 📉 cooling.

A name in a single small headline is not a trend. Every number in the report can be traced back to the items behind it, and each trend lists its top 3 examples with links.

## The report

`exports/tech_trends_<date>.html` (a named profile adds its name: `tech_trends_myname_<date>.html`) has:

- the top trends with score, mentions, sources and momentum;
- the strongest headlines per category;
- the companies behind the news;
- what X Radar and LinkedIn will search because of the trends.

Three CSVs sit next to it: `_trends.csv` (every trend), `_headlines.csv` and `_companies.csv`. The terminal shows a short version.

Items are saved in MongoDB (`trend_items`, in your profile's database), so momentum can compare this week with last week, even if a source only shows recent items. Items older than `TRENDS_KEEP_DAYS` (60) are deleted. Each run's result is saved in `trend_snapshots` (the last 30 runs are kept). If MongoDB is not running, the report is still written from what was just read.

## Companies behind the news

A company is picked up when:

- **funding:** a headline says it raised money ("Ramp raises $3B", "Dynolt bags $5 Mn in Series A"). The amount and round are kept, and descriptions like "Deeptech startup" are cut off the name;
- **launch:** a Launch HN post (with its YC batch), or a Show HN post on the project's own website. Projects on free hosts (`*.vercel.app`, `*.workers.dev`…) are side projects and are skipped;
- **open source:** a GitHub organisation's new repo has at least 300 stars and the org has its own website.

The website is kept only when the link is the company's own, never a news site or code host. `--company-intel --source trends` researches them like every other source: for companies with only a name, it looks up the website first. Each company keeps why it was picked (`raised $3B — techcrunch_ai`) and the link. `--source all` includes `trends`. Company Intel uses the last Tech Trends run up to `TRENDS_MAX_AGE_DAYS` (7) old; with no recent run it says so and uses nothing from trends.

## Trends in X Radar and LinkedIn

- **X Radar:** a normal `--x-radar` run adds the top `TRENDS_X_TERMS` (6) trend words and `TRENDS_X_HASHTAGS` (4) hashtags to your `X_KEYWORDS` / `X_HASHTAGS`. Cooling trends are left out. A one-off `--keywords` / `--hashtags` run searches only what you typed. `TRENDS_FOR_X=false` turns this off.
- **LinkedIn:** a LinkedIn scrape adds `#hiring #<trend>` for the top `TRENDS_LINKEDIN_QUERIES` (3) skill trends that are not cooling, after your own queries, skipping any already there. `TRENDS_FOR_LINKEDIN=false` turns this off.

Both use the last run up to `TRENDS_MAX_AGE_DAYS` old and log what they added.

## Settings

All optional, in `.env` or your `profile.env`:

| Setting | Default | What |
|---|---|---|
| `TRENDS_DAYS` | `14` | how far back "trending" looks |
| `TRENDS_SOURCES` | `hn,github,devto,lobsters,news` | sources to read |
| `TRENDS_FEEDS` | | extra RSS/Atom feeds, `name\|https://…/feed;name2\|https://…`, added to the built-in ones |
| `TRENDS_SKIP_FEEDS` | | built-in feeds to leave out, e.g. `the_verge_ai,et_economy` |
| `TRENDS_TOP` | `15` | trends and headlines shown per section |
| `TRENDS_HN_MIN_POINTS` | `100` | Hacker News stories below this are left out |
| `TRENDS_MAX_AGE_DAYS` | `7` | how old the last run may be for X, LinkedIn and Company Intel to use it |
| `TRENDS_FOR_X` | `true` | X Radar also searches the top trends |
| `TRENDS_X_TERMS` / `TRENDS_X_HASHTAGS` | `6` / `4` | how many words and hashtags X Radar adds |
| `TRENDS_FOR_LINKEDIN` | `true` | LinkedIn also searches `#hiring #<trend>` |
| `TRENDS_LINKEDIN_QUERIES` | `3` | how many LinkedIn queries are added |
| `TRENDS_KEEP_DAYS` | `60` | stored items older than this are deleted |

Built-in feed names: `techcrunch_startups, techcrunch_venture, techcrunch_ai, crunchbase_news, the_verge_ai, arstechnica, inc42, yourstory, et_tech, et_economy`.
