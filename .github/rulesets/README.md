# Repository protection (maintainers)

These rulesets keep every branch and release tag protected while anyone can still contribute through a fork
and a pull request. They are applied once in the GitHub UI (or with `gh`); the files here are the source of truth.

| Ruleset | Applies to | What it enforces |
|---|---|---|
| [`protected-branches.json`](protected-branches.json) | `main` (default branch) and `majorChange` | Changes only through a pull request with 1 approving review from a code owner, all review threads resolved, all CI checks green on an up-to-date branch, linear history; no force-push, no deletion |
| [`all-branches.json`](all-branches.json) | Every branch except `dependabot/**` | Only maintainers can create, push to or delete a branch; nobody can force-push |
| [`release-tags.json`](release-tags.json) | `v*` tags | Only maintainers can create, move or delete a release tag (a `v*` tag publishes the Docker image) |

**Maintainers** means the repository **Admin** role. It can bypass these rules (`bypass_mode: always`), so you can
still push and merge directly. Everyone else contributes through a fork: they never need write access.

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

To tighten later: change `bypass_mode` to `pull_request` in `protected-branches.json`, so maintainers must also use
pull requests (they can still merge without a second reviewer).
