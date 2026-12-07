# Repository protection (maintainers)

These rulesets keep every branch and release tag protected while anyone can still contribute through a fork
and a pull request. They are applied once in the GitHub UI (or with `gh`); the files here are the source of truth.

| Ruleset | Applies to | What it enforces |
|---|---|---|
| [`protected-branches.json`](protected-branches.json) | `main` (default branch) and `majorChange` | Changes only through a pull request with all CI checks green and all review threads resolved, linear history; no force-push, no deletion |
| [`all-branches.json`](all-branches.json) | Every other branch except `dependabot/**` | Only maintainers can create, push to or delete a branch; nobody can force-push |
| [`release-tags.json`](release-tags.json) | `v*` tags | Only maintainers can create, move or delete a release tag (a `v*` tag publishes the Docker image) |

**Maintainers** means the repository **Admin** role. It can bypass these rules (`bypass_mode: always`), so you can
still push directly, and merge any pull request: tick *Merge without waiting for requirements to be met* when CI
is red or still running. Everyone else contributes through a fork: they never need write access, and only a
maintainer can merge their pull request.

**While there is one maintainer**, pull requests need no approving review: GitHub never lets you approve your own
pull request, and only you can merge, so merging is the review. A pull request with green CI merges with the
normal button. Branches don't have to be up to date with `main` either (`strict_required_status_checks_policy:
false`); the **Update branch** button is there when you want it.

## Apply the rulesets

**In the browser:** *Settings → Rules → Rulesets → New ruleset → Import a ruleset*, pick one JSON file, review it,
and press **Create**. Repeat for all three files.

**Or with the GitHub CLI** (run from the repository root):

```bash
gh api -X POST repos/{owner}/{repo}/rulesets --input .github/rulesets/protected-branches.json
gh api -X POST repos/{owner}/{repo}/rulesets --input .github/rulesets/all-branches.json
gh api -X POST repos/{owner}/{repo}/rulesets --input .github/rulesets/release-tags.json
```

The required checks are the job names in [`ci.yml`](../workflows/ci.yml). If you rename a job, update
`protected-branches.json` and the ruleset in the UI, or pull requests will wait for a check that never runs.

## Other settings to switch on once

| Where | Setting |
|---|---|
| *Settings → General → Pull Requests* | Allow **squash merging** and **rebase merging** only (linear history); **Always suggest updating pull request branches**; **Automatically delete head branches** |
| *Settings → Actions → General* | **Require approval for all external contributors** before their workflows run; workflow permissions **Read repository contents** |
| *Settings → Advanced Security* (or *Code security*) | **Private vulnerability reporting**, **Dependabot alerts**, **Dependabot security updates**, **Secret scanning** and **Push protection** |
| *Settings → Collaborators* | Keep outside contributors without write access: the fork workflow needs none |

**When you add a second maintainer** (write access), require a review so nobody merges alone. In
`protected-branches.json` set `required_approving_review_count` to `1`, `require_code_owner_review`,
`dismiss_stale_reviews_on_push` and `strict_required_status_checks_policy` to `true`, add them to
[`CODEOWNERS`](../CODEOWNERS), and update the ruleset (`gh api -X PUT repos/{owner}/{repo}/rulesets/<id> --input ...`,
ids from `gh api repos/{owner}/{repo}/rulesets`). To make maintainers use pull requests too, change `bypass_mode` to
`pull_request`.
