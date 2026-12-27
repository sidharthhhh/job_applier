[⬅ Back to README](../../README.md) · [All guides](README.md)

# Referral Radar (`--referrals`)

A referral beats a cold application. Referral Radar finds who you already know at the companies with openings for you, picks the 2 best people to ask at each one, and writes a short message you review and send yourself.

- **Openings:** the jobs already saved by Company Intel, `--apply-links` and Naukri (its "apply on company site" jobs). Each is checked again for your role, experience and countries, as `--ats-apply` does (a job with no location listed is kept). Closed jobs and jobs older than 45 days are left out. Jobs you already applied to stay in, marked "(applied)": a referral still helps there.
- **People:** your LinkedIn connections (LinkedIn's own export of your data), the people you list yourself (alumni, ex-colleagues, friends), the authors of hiring posts the LinkedIn bot already saved, and your GitHub network. Someone found in two places becomes one person with both ties. **Nothing is scraped and nothing is sent.** You send every message yourself.

```shell
python main.py --import-connections ~/Downloads/Connections.csv --profile myname   # once a month
python main.py --referrals --profile myname --dry-run     # see who it would ask (template messages, nothing saved)
python main.py --referrals --profile myname               # draft the asks → exports/referrals_myname.csv
python main.py --referrals "Razorpay" --profile myname    # one company (says so when nothing there fits you)
python main.py --referrals --mark 12 sent --profile myname
python main.py --referrals --status --profile myname      # people by source, asks, funnel, follow-ups due
python main.py --referrals --open --profile myname        # also open LinkedIn searches for companies where you know nobody
```

Your own list (`profiles/myname/contacts.txt`), the hiring posts and your GitHub network (`YOUR_GITHUB`) are read on every run: no extra command.

## 1. Get your connections from LinkedIn

LinkedIn → **Settings** → **Data privacy** → **Get a copy of your data** → tick only **Connections** → Request archive. LinkedIn emails you when it's ready, usually within a day. Unzip it and import `Connections.csv`:

```shell
python main.py --import-connections ~/Downloads/Connections.csv --profile myname
```

It keeps each person's name, company, job title, profile link, the date you connected, and their email if they let connections see it. It also works out whether they work in your field and how senior they are. Import a fresh export every month or so, since people change jobs. `--status` reminds you when yours is over a month old.

Importing again updates everyone's company and title. Someone in your earlier export but missing from the new one is marked "no longer connected": they stay saved with their asks, but are never suggested, and `--status` counts them apart.

## 2. More people you know

### Your own list

LinkedIn doesn't mark who you worked with or studied with, and some of them aren't LinkedIn connections at all. List them in `profiles/<you>/contacts.txt` (never committed), one per line. Copy [`profiles/_template/contacts.txt.example`](../../profiles/_template/contacts.txt.example) to start:

```text
# name | company | how you know them | job title (optional) | LinkedIn link or email (optional)
Priya Sharma | Razorpay | colleague, Infosys | Senior SRE | https://www.linkedin.com/in/priya-sharma
Amit Jain | Zeta | alumni, NIT Kurukshetra
```

- **How you know them** starts with `colleague`, `alumni` or `friend`. Anything else counts as someone you know.
- **The rest goes into the message**, so keep it short: "colleague, Infosys" becomes "It's been a while since we worked together at Infosys".
- **It's read on every run**, so editing the file is enough. A line without a company is reported. A `.csv` with a header row (`name, company, how, title, link`) works too, and so does another path in `REFERRAL_CONTACTS_FILE`.

### Hiring-post authors

People who posted that their company is hiring want messages. Referral Radar reads the posts the LinkedIn bot already saved (the last 60 days, `REFERRAL_POST_DAYS`); nothing new is scraped. A poster counts when the post shows their LinkedIn profile and their company:

- **Their company** is the domain of a work email in the post (careers@razorpay.com is Razorpay, never gmail.com) or a link to the company's own site.
- **Their role:** the job title the bot read from the post is kept only when it reads as one. "skilled DevOps Engineer to join our team…" becomes "DevOps Engineer", and a person's name becomes nothing. A post for your kind of role counts much more than one for another role.
- **Emailed already:** when the LinkedIn bot already emailed the address in their post, the reasons say so. The post's address is never put in the referrals CSV, so nobody is emailed twice.
- **The ask:** a poster you aren't connected to is asked to pass your profile to the hiring team or tell you the best way to apply, not for a referral.

### Your GitHub network

The people you follow on GitHub and the people who follow you, from `YOUR_GITHUB` in `profile.env`. Their public name, company and job title (the first line of their bio) come from GitHub's public API and are looked up again after 30 days. Nothing else of theirs is kept, and their email is never taken: GitHub's rules forbid using its data for unsolicited email.

- **Limits:** without a `GITHUB_TOKEN`, GitHub allows 60 requests an hour, so at most 50 profiles are looked up per run (`REFERRAL_GITHUB_MAX_LOOKUPS`) and a big network fills in over a few runs.
- **Who's dropped:** someone you stopped following, who doesn't follow you, isn't suggested again.
- **When it runs:** `--dry-run` doesn't call GitHub. `REFERRAL_GITHUB=false` turns it off.

### The same person in two places

Your Priya from the export and your list's "Priya Sharma | Razorpay | colleague" are one person, with both ties. People are joined by their LinkedIn profile link, or, without one, by the same full name at the same company. When two people at a company share a name, nothing is joined. An ask stays with its person when you add their LinkedIn link to your list later.

Nobody whose email (or its domain) is on your do-not-contact list (`--do-not-contact`) is suggested.

## 3. 2nd-degree: an intro through someone you know

At most companies hiring for you, you won't know anyone yet. Someone you know often does, and an intro from them is the warmest way in. LinkedIn's rules forbid scraping its people search, so a normal run keeps you in the loop: it never opens or reads a LinkedIn page itself. To have the bot look at one company for you instead, see [Let the bot look at one company](#let-the-bot-look-at-one-company---find-people) below.

1. **Search:** for each company with openings for you but nobody to ask, the run lists a LinkedIn people search for 2nd-degree people in your field there, best first. The top 5 are shown and all of them go to `exports/referrals_search_<you>.csv`:
   ```text
   🔎 Nobody to ask yet at 61 companies with openings for you. …
      Accenture (12 openings): https://www.linkedin.com/search/results/people/?keywords=DevOps+%22accenture%22&network=…
   ```
   Add `--open` and the top searches open in your browser, where you're signed in.
2. **Pick:** on LinkedIn, look at who's there and which of your connections you share ("Priya Sharma is a mutual connection").
3. **Add them to your list** with `via` and that mutual connection, as their name appears in your LinkedIn export or their LinkedIn link:
   ```text
   Ravi Kumar | Razorpay | via Priya Sharma | Senior SRE | https://www.linkedin.com/in/ravi-kumar
   ```
4. **The next run** writes the message to Priya, not to Ravi. It asks whether she'd be comfortable introducing you, and offers a short note she can forward. It never suggests you already know Ravi. The CSV's `via` and `via_url` columns say who to send it to.

What's checked:

- **Finding the mutual:** they're looked up among the people you can write to (your export and your list), by LinkedIn link or by a name only one of them has. When they aren't found, the ask is still drafted and the run says so.
- **Not pestering them:** an intro is an ask of the mutual connection too. One intro waits per mutual at a time, and none while you've asked them anything else in the last 90 days.
- **Score:** a 2nd-degree person scores 25 for the connection plus field and seniority, so add their job title.

### Let the bot look at one company (`--find-people`)

You found a job you want. Give the company, and the bot looks at its people on LinkedIn for you, with your LinkedIn bot's saved login, then drafts the asks:

```shell
python main.py --referrals --find-people "Razorpay" --profile you
python main.py --referrals --find-people https://www.linkedin.com/company/razorpay --profile you   # the exact page
python main.py --referrals --find-people "Razorpay" --job-url "https://…/jobs/123"   # the job's link in the asks
python main.py --referrals --find-people "Razorpay" --dry-run    # what it would open; LinkedIn isn't opened
```

1. **One company per run.** It finds the company's LinkedIn page (from its link, or LinkedIn's company search; when no result is named exactly like the company, the candidates are listed for you to run again with the right link). Then it opens that company's **People** tab with your field's word (`/company/razorpay/people/?keywords=devops`): people who work there now.
2. **One results page, read only.** About 12 people, with what each card shows: name, headline, connection degree and the mutual connection LinkedIn names. No profile is opened, nothing is clicked, no connection request or message is sent.
3. **Each person, by how you're connected:**
   - **1st-degree:** a direct ask, as for your connections.
   - **2nd-degree with a mutual connection shown:** the intro ask goes to that mutual connection (found among your saved connections or your list), as above.
   - **3rd-degree, or no mutual shown:** a short **connection request note** (at most 200 characters, no link) that you send with Connect. The CSV's `send_as` column says `connection note`.
4. **Scored and drafted as usual**, for that company only. When no saved opening of Referral Radar's fits there, your saved Naukri or Wellfound jobs at that company are used, else one opening in your own role (add `--job-url` for its link).

The limits, because LinkedIn's people pages are its most watched pages and free accounts have a monthly search limit:

- **At most 10 companies a day** (`REFERRAL_FIND_PER_DAY`), **at least 3 minutes apart** (`REFERRAL_FIND_GAP_MINUTES`; run it sooner and it tells you when). The run says how many searches you've done this month.
- **The same company within 30 days** is answered from the people saved then, without opening LinkedIn (`REFERRAL_FIND_CACHE_DAYS`; `--refresh` searches again), whether you type the name you used or LinkedIn's name for it ("TCS" / "Tata Consultancy Services"). A search that found nobody isn't remembered: try another word with `REFERRAL_FIND_WORDS`.
- **Stops at once** on a login, checkpoint or captcha page, or LinkedIn's "you've reached the search limit" notice. It's never worked around.
- **Never at the same time as a LinkedIn run** on that profile: it uses the same browser profile, and waits for it.
- People found this way are kept for 120 days (`REFERRAL_FIND_KEEP_DAYS`), then left out: people move on.

> ⚠️ This reads LinkedIn with your account, which LinkedIn's terms don't allow; it's the same trade-off as the LinkedIn bot. Keep it to the companies you really want.

## 4. Who gets asked

For every company with openings, each person you know there gets a score out of 100, and the reasons are shown:

| | Points |
|---|---|
| **Connection:** how you know them (the best tie): a 1st-degree connection 40 · ex-colleague or friend (your list) 30 · 2nd-degree via a mutual connection 25 (the ask goes to the mutual) · alumni (your list) 20 · posted that they're hiring 20 · you follow each other on GitHub 20 · someone you know (your list) 15 · GitHub, one way 10 | up to 40 |
| **Field:** your role family (DevOps ~ SRE ~ Platform ~ Cloud…, as in `YOUR_ROLE` / `SIMILAR_ROLES`) 25 · another engineering role 15 · hiring for your kind of role (a poster with no title) 15 · recruiter / HR 10 · anything else 3 | up to 25 |
| **Seniority:** senior / lead / staff / manager 20 · mid-level 12 · director and above 10 (busy) · junior 5 | up to 20 |
| **Signals:** posted that they're hiring for your kind of role 15 (another role 5) · same team words as the job (e.g. "platform") 10 · each extra tie (also your ex-colleague…) 5 · email shared with you 5 | up to 15 |

The best 2 at each company get an ask (`REFERRAL_PEOPLE_PER_COMPANY`), and each ask lists up to 3 of that company's roles, the best fit first. People below 50 points aren't asked (`REFERRAL_MIN_SCORE`). At most 10 new asks are drafted per run (`REFERRAL_MAX_NEW_ASKS`, or `--limit N`). Someone you wrote to isn't suggested again for 90 days, for any company (`REFERRAL_COOLDOWN_DAYS`). Nobody has two unsent drafts at once, even when one company shows up under two names.

Drafts follow the openings. When an unsent draft's openings close or get too old, or its person is no longer connected, the next run marks it `expired` and drops it from the CSV. If that company has a fitting opening again, the draft comes back under the same number. A run that finds no openings at all, for example because the database is empty, expires nothing.

## 5. Company names

The same company is written many ways. Naukri's "IG Infotech India Pvt Ltd" is your contact's "IG Group", and "Accenture Solutions Pvt Ltd" is "Accenture".

- **What's ignored:** legal words (Pvt, Ltd, Inc, AG…) and, after the first word, generic ones (India, Technologies, Solutions, Group…). So "Tech Mahindra" stays "Tech Mahindra", and "Tata Technologies" isn't "Tata Consultancy Services". An acronym in brackets ("… (TIAA)") and the company's website name count too.
- **Built in:** a few well-known names are already joined: TCS, HCLTech, LTIMindtree (LTI, Mindtree), JPMorgan, AWS / Amazon, Google Cloud / Google, Meta / Facebook. Larsen & Toubro is a separate company from LTIMindtree.
- **No guessing:** only equal names match. When a name only looks close, the run asks you:
  > ❔ Same company? opening at "Deloitte" ~ your contacts at "Deloitte Consulting": if so, add "Deloitte = Deloitte Consulting" to profiles/myname/company_aliases.txt
- **Your own list:** write one pair per line in `profiles/<you>/company_aliases.txt` (never committed):
  ```text
  IG Infotech India Pvt Ltd = IG Group
  Embitel Technologies = diconium
  ```

## 6. The message

Each ask is a short LinkedIn message: who you are, the role, one reason you fit (from your skills), and an easy-to-refuse ask to refer you or point you to the right person. A recruiter is asked whether they're the right person to talk to instead. The roles' links and your sign-off are added after the text, so a link is never made up.

It says how you know them only as the tie says it: "It's been a while since we worked together at Infosys", "We're both NIT Kurukshetra alumni", "I came across your recent post about hiring at TCS", "We follow each other on GitHub". It never invents a shared history. A 2nd-degree ask is written to your mutual connection instead (see section 3).

- **Who writes it:** your AI chain (one call per ask). Without AI, or with `REFERRAL_AI=false`, an honest template is used, and `--dry-run` always uses the template.
- **What the AI sees:** only the person's first name, job title, company and how you know them (with the short detail from your list); for an intro, also your mutual connection's first name. Never a surname, profile link, email or a post's text.
- **Rewriting:** `--redraft` rewrites the messages you haven't sent, with your AI chain or, when AI is off, the template.
- **Checked:** AI text with a link, an email address, a phone number or more than 120 words is thrown away and the template is used.

## 7. Send, then mark

Open `exports/referrals_<you>.csv`. Each row has the person, their profile link (and email when shared), why they were picked, the roles and the message. For an intro, `via` and `via_url` name your mutual connection: send it to them (the email column is theirs then). Send the ones you like yourself, on LinkedIn (or by email when they shared one), then tell it what happened:

```shell
python main.py --referrals --mark 12 sent
python main.py --referrals --mark 12 replied --mark 15 skip
```

Statuses: `sent`, `followed_up`, `replied`, `referred` (or `introduced`), `interview`, `declined`, `skip`. Skipping an ask frees the slot, so the next best person at that company is suggested on the next run. An `expired` draft can still be marked, e.g. if you sent it from an older CSV. Five days after `sent` with no reply, the run reminds you to send one short follow-up (`REFERRAL_FOLLOWUP_DAYS`). `--status` shows the funnel: asked → answered → referred → interviews.

## Settings (`profile.env`, all optional)

```ini
REFERRAL_PEOPLE_PER_COMPANY=2   # people asked per company
REFERRAL_MAX_NEW_ASKS=10        # new asks drafted per run (--limit N for one run)
REFERRAL_MIN_SCORE=50           # people scoring less aren't asked
REFERRAL_COOLDOWN_DAYS=90       # someone you wrote to isn't suggested again for this long
REFERRAL_FOLLOWUP_DAYS=5        # remind you to follow up after this many days without a reply
REFERRAL_MAX_JOB_AGE_DAYS=45    # openings older than this are left out (0 = any age)
REFERRAL_AI=true                # false = template messages only
REFERRAL_CONTACTS_FILE=         # your own list somewhere else (default profiles/<you>/contacts.txt)
REFERRAL_POST_DAYS=60           # hiring-post authors from the last N days of saved posts
REFERRAL_GITHUB=true            # your GitHub network, from YOUR_GITHUB (false = off)
REFERRAL_GITHUB_USER=           # a GitHub login other than YOUR_GITHUB's
REFERRAL_GITHUB_MAX_LOOKUPS=50  # GitHub profiles looked up per run
REFERRAL_GITHUB_REFRESH_DAYS=30 # look a GitHub profile up again after this many days
REFERRAL_SEARCH_LINKS=10        # LinkedIn searches listed for companies where you know nobody (0 = none)
REFERRAL_SEARCH_WORDS=          # what the searches look for besides the company (default: YOUR_ROLE's first word)
REFERRAL_OPEN_MAX=5             # searches --open opens in your browser
REFERRAL_FIND_PER_DAY=10        # --find-people: companies searched on LinkedIn per day
REFERRAL_FIND_GAP_MINUTES=3     # --find-people: minutes between two searches
REFERRAL_FIND_CACHE_DAYS=30     # --find-people: a company searched this recently uses the people saved then
REFERRAL_FIND_MAX_PEOPLE=12     # --find-people: people kept from the one results page
REFERRAL_FIND_WORDS=            # --find-people: the People tab's search word (default: YOUR_ROLE's first word)
REFERRAL_FIND_KEEP_DAYS=120     # --find-people: people found this way are used for this long
```

## Privacy

- **Where it's kept:** your connections' data stays on your computer, in your MongoDB (`referral_people`, `referral_asks`), in `exports/` and in `profiles/<you>/contacts.txt`, none of which is ever committed.
- **What leaves:** only a first name, job title, company and how you know them go to your AI provider, and only when it drafts a message. Your GitHub login goes to GitHub's public API to list your followers and the people you follow; nothing else is sent anywhere.
- **Safe to open:** names and titles are other people's text, so a CSV cell starting with `=`, `+`, `-` or `@` gets a leading `'` and a spreadsheet won't run it as a formula.
- **Nothing automatic:** a normal run never opens or reads a LinkedIn page, makes no connection request and sends no message; `--open` only hands search links to your own browser. Only `--find-people COMPANY` has the bot read LinkedIn: one company's People page per run, capped, read only (no profile opened, nothing clicked or sent). Automating LinkedIn is how accounts get restricted, and a personal message from you works better anyway.
