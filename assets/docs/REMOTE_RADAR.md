[⬅ Back to README](../../README.md) · [All guides](README.md)

# Global Remote / Contract Radar (`--remote-radar`)

Pulls roles in your field from public remote-job APIs (`RR_SOURCES`: Himalayas, Remotive, Jobicy, RemoteOK, HN "Who is hiring", WeWorkRemotely, Working Nomads, Arbeitnow). It keeps worldwide-eligible roles that match your keywords and experience (contract/freelance first) and exports all links to `exports/remote_contract_jobs.csv` (`exports/remote_contract_jobs_k8s.csv` with `--k8s`; a named profile adds its name, e.g. `remote_contract_jobs_myname.csv`, so profiles never overwrite each other's export). Then it cold-emails any founder/recruiter emails found, after MX verification. No login needed.

```shell
python main.py --remote-radar --profile devops --dry-run           # fetch + CSV + preview emails
python main.py --remote-radar --profile devops                     # fetch + CSV + send emails
python main.py --remote-radar --profile devops --limit 5           # max 5 emails this run (daily MAX_EMAILS_PER_DAY still applies)
python main.py --remote-radar --profile devops --scrape-only       # fetch + CSV only
python main.py --remote-radar --profile devops --no-email          # same, explicit
python main.py --remote-radar --profile devops --apply-only        # skip fetch, use saved jobs
python main.py --remote-radar --profile devops --k8s               # Kubernetes roles only
python main.py --remote-radar --profile devops --sources himalayas --dry-run   # one job board only
python main.py --remote-radar --profile devops --sources himalayas,remotive    # several boards
python main.py --remote-radar --profile devops --k8s --scrape-only --open  # find jobs + open every apply link in your browser
python main.py --remote-radar --profile devops --title devops --scrape-only  # only titles containing "DevOps" (e.g. --title devops,sre)
python main.py --remote-radar --profile devops --status            # saved jobs, found emails, sends (fetches and sends nothing)
```

Jobs restricted to a region (US-only, EU-only…) and senior/staff/lead titles are filtered out when `RR_MAX_TARGET_EXPERIENCE <= 3` (a word of your own titles never counts as senior: a "Team Lead" profile keeps lead roles). Nothing about any field is built in: every list below is your profile's answer, and when left out it comes from your `YOUR_ROLE` titles (and `TARGET_ROLE_KEYWORDS`). A job must have one of your titles in its **title** (`RR_TITLE_KEYWORDS`) and one of `RR_TARGET_ROLE_KEYWORDS` in its title or description. `RR_EXCLUDE_TITLE_KEYWORDS` rejects titles, unless they also have a word of `RR_EXCLUDE_UNLESS` (e.g. a DevOps profile rejects "machine learning" unless "platform", so "Machine Learning Platform Engineer" stays). Boards with categories are queried with yours (`RR_BOARD_CATEGORIES`, e.g. `remotive:devops,jobicy-industry:devops,remoteok:kubernetes,wwr:remote-devops-sysadmin-jobs`; prefixes `remotive:`, `jobicy-industry:`, `jobicy:`, `remoteok:`, `wwr:`). Without them, each board gives its latest listings in every field and the title filter keeps yours. Manager-level titles and country locks written in the title ("Remote, UK", "Eligible in Bulgaria") are skipped. Sales, legal and support titles are skipped too, unless they share a word with your own titles (a support specialist keeps "Customer Support" jobs). A `--k8s` run is a narrower view: it never deletes the jobs your normal runs saved.

`--sources` limits a run to specific boards (`himalayas, remotive, jobicy, remoteok, hn_hiring, weworkremotely, workingnomads, arbeitnow`) and exports to `exports/remote_contract_jobs_<sources>.csv`. Boards with search (Himalayas) are queried with `RR_SEARCH_KEYWORDS` (default: your `YOUR_ROLE` titles; `--k8s` uses `RR_KUBERNETES_SEARCH_KEYWORDS`). Himalayas jobs count only if open worldwide or to India.

> **Applying on Himalayas:** Himalayas has no single native form, because its Apply button goes to each company's own site (Greenhouse, Lever, Workday...), and its pages block bots (Cloudflare). Remote Radar finds and filters the jobs, gives you the apply links (console + CSV), and emails any recruiter addresses it finds. You submit the application on the company site.
