[⬅ Back to guides](README.md)

# 🧠 AI assistant (MCP server)

> 🧪 **Under testing.** This feature is new and still being tried with Antigravity and Claude. Tools, names and
> steps may change. It isn't installed by `requirements.txt`, CI or the Docker image: you add it yourself.

Connect your job-hunt data to an AI app: **Google Antigravity**, **Claude Code** or **Claude Desktop**.
Then ask it things in plain words:

- "Which Naukri and Wellfound jobs from the last 3 days fit my profile? Label each one."
- "Show the LinkedIn emails that got replies this month."
- "What did Company Intel save about Zeta? Do they have an SRE opening?"
- "Which career-site applications failed this week, and why?"
- "Read the newest export CSV and list the DevOps leads."

> **Optional.** Nothing else in Job Applier needs this. The Docker image leaves it out, so it doesn't grow. If you don't install it, every bot and command works
> exactly as before. It's only a way to ask an AI app about the data the bots already saved.

The AI app runs a small local program (`mcp_server.py`). It reads **your own MongoDB and `exports/` folder**.
Nothing goes to a server of ours. What the AI app does with the answers follows that app's own privacy terms.

## What it can and cannot do

- ✅ It reads every source: Naukri, Wellfound, LinkedIn hiring posts, career-site (`--ats-apply`) applications,
  LinkedIn cold emails and replies, Company Intel, Referral Radar, and the CSV files in `exports/`.
- ✅ It can save one thing: a **job label** ("fits me" or "doesn't", with a reason) in the `ai_job_labels` collection.
  These labels become your test set for job matching later.
- ❌ It cannot send email, apply, post, message anyone or delete anything. There is no tool for that.
- ❌ It cannot read `.env`, `profile.env`, your resume, cookies or logs.
- 🔒 Emails and phone numbers are masked (`h***@acme.com`, `98••••••10`).
  To show them in full, add `MCP_SHOW_CONTACTS=true` to your `profile.env`.
- 🔒 Referral asks show first names only: no surnames, profile links or emails.
- 🔒 Your profile is shared without contact details: role, skills, experience, target roles, location, notice period.

## The tools

| Tool | What the AI gets |
|---|---|
| `profile_facts` | Your role, skills, experience, target roles, location, notice period |
| `overview` | Counts across every source |
| `search_jobs` | Saved jobs from all sources (or one), newest first, with applied status and your label |
| `get_job` | One job in full: description or post text, salary, links |
| `save_label` | Saves "fits / doesn't fit" plus a reason (the only write) |
| `list_labels` | The labels saved so far |
| `applications` | Naukri, Wellfound and career-site applications by status |
| `linkedin_outreach` | Cold emails sent, reply status, reply rate |
| `replies` | Replies found in your mailbox (automatic answers left out) |
| `company` | What Company Intel saved about a company |
| `referral_asks` | Referral Radar's drafted and sent asks |
| `list_exports`, `read_export` | The CSV files in `exports/` |

Job ids look like `naukri:123`, `wellfound:abc` or `linkedin:<id>`.

---

## Step 0: before any AI app (do this once)

1. **Install the project** as in [Getting started](GETTING_STARTED.md). Then add the optional MCP package
   (only this feature uses it):
   ```powershell
   cd C:\path\to\job_applier
   .venv\Scripts\python.exe -m pip install -r requirements-mcp.txt
   ```
   Installed with `pip install -e .`? Then `pip install -e ".[mcp]"` does the same.
2. **Start MongoDB.** Open Docker Desktop, wait until it says "running", then:
   ```powershell
   docker start mongodb
   ```
   Tip: run `docker update --restart unless-stopped mongodb` once and it starts with Docker from then on.
3. **Find your two paths.** You will paste them into the AI app. Replace `C:\path\to\job_applier` with your folder.
   - Python: `C:\path\to\job_applier\.venv\Scripts\python.exe`
   - Server: `C:\path\to\job_applier\mcp_server.py`
4. **Test the server by hand.**
   ```powershell
   C:\path\to\job_applier\.venv\Scripts\python.exe C:\path\to\job_applier\mcp_server.py --profile devops
   ```
   - You should see: `[job-applier-mcp] profile devops, database ...: ready on stdio`.
   - The window then waits with no prompt. That is correct: it is waiting for an AI app.
   - Press `Ctrl+C` to stop it. You never need to start it yourself again: the AI app starts it.
5. **Pick the profile.** Use your profile name after `--profile` (`devops`, `fullstack`...).
   Leave `--profile` out to use the root `.env`.

> **Windows paths in JSON:** a backslash must be doubled (`C:\\Users\\...`), or use forward slashes
> (`C:/Users/...`). Both work. A single backslash breaks the file.

---

## Google Antigravity

1. Open Antigravity.
2. Open the agent panel (the chat on the side).
3. Click **…** (more) at the top of the agent panel, then **MCP Servers**.
4. Click **Manage MCP Servers**, then **View raw config**. This opens `mcp_config.json`.
   - In newer versions: **Settings → Customizations → Copy Config File Path**, then open that file.
   - The file is usually `C:\Users\<you>\.gemini\antigravity\mcp_config.json` or
     `C:\Users\<you>\.gemini\config\mcp_config.json`, depending on the version. Create it if it is missing.
5. Paste this. If the file already has servers, add only the `"job-applier"` block inside `"mcpServers"`.
   ```json
   {
     "mcpServers": {
       "job-applier": {
         "command": "C:/path/to/job_applier/.venv/Scripts/python.exe",
         "args": ["C:/path/to/job_applier/mcp_server.py", "--profile", "devops"]
       }
     }
   }
   ```
6. Save the file.
7. Go back to **Manage MCP Servers** and click **Refresh** if you see it. If the server isn't listed, restart Antigravity.
8. Check: `job-applier` is listed with 13 tools and no red error.
9. Try it in the agent chat: **"Use job-applier: give me my overview."**

Antigravity asks before it uses a tool, unless you allowed it. Allow the read tools. `save_label` is the only one that saves.

---

## Claude Code (terminal or VS Code)

1. Open a terminal.
2. Add the server for your user (all folders):
   ```powershell
   claude mcp add job-applier --scope user -- "C:\path\to\job_applier\.venv\Scripts\python.exe" "C:\path\to\job_applier\mcp_server.py" --profile devops
   ```
   - Everything after `--` is the command Claude Code runs.
   - Use `--scope local` instead to add it only for the folder you are in.
3. Check it:
   ```powershell
   claude mcp list
   ```
   You should see `job-applier: ... ✓ Connected`.
4. Start `claude` (or open the Claude Code panel in VS Code) and type `/mcp`: `job-applier` shows as connected.
5. Ask: **"Use job-applier: which jobs from the last 3 days fit my profile?"**

To remove it: `claude mcp remove job-applier --scope user`.

> Don't commit a `.mcp.json` into this repo: it would hold your folder path and profile name.

---

## Claude Desktop

1. Open Claude Desktop.
2. Go to **Settings → Developer → Edit Config**. This opens `claude_desktop_config.json`.
   - The normal install keeps it at `%APPDATA%\Claude\claude_desktop_config.json`.
   - The Microsoft Store install keeps it under `%LOCALAPPDATA%\Packages\Claude_...\LocalCache\Roaming\Claude\`.
     **Edit Config** always opens the right one.
3. Paste this. If the file already has content, add only the `"job-applier"` block inside `"mcpServers"`.
   ```json
   {
     "mcpServers": {
       "job-applier": {
         "command": "C:/path/to/job_applier/.venv/Scripts/python.exe",
         "args": ["C:/path/to/job_applier/mcp_server.py", "--profile", "devops"]
       }
     }
   }
   ```
4. Save the file.
5. **Quit Claude Desktop fully**: right-click its icon in the taskbar tray, then **Quit**. Closing the window is not enough.
6. Open it again.
7. Check: click the **+** (or tools / connectors) button in the chat box. `job-applier` is listed with its tools.
8. Ask: **"Use job-applier: show the LinkedIn emails that got replies."**

---

## Turn it off

- Remove the `job-applier` block from the AI app's config, then restart the app. That's all.
- To remove the package too: `.venv\Scripts\python.exe -m pip uninstall mcp`. The rest of Job Applier doesn't use it.
- The labels it saved stay in `ai_job_labels` until you delete them. Nothing else reads them yet.

## Several profiles

Add one block per profile, each with its own name:

```json
"job-applier-devops":    { "command": "...python.exe", "args": [".../mcp_server.py", "--profile", "devops"] },
"job-applier-fullstack": { "command": "...python.exe", "args": [".../mcp_server.py", "--profile", "fullstack"] }
```

Instead of `--profile` you can set `"env": { "JOB_APPLIER_PROFILE": "devops" }`.

## Good prompts to start with

- "Read my profile_facts, then check the 20 newest Naukri jobs. Save a label for each with a one-line reason."
- "Which Wellfound jobs did I not apply to yet that fit me?"
- "Compare my LinkedIn reply rate this month with all time."
- "For every company with a reply, show what Company Intel knows."
- "Which referral asks are still drafts? Rank them by score."

The AI suggests commands (like `python main.py --profile devops --naukri --latest`). You run them yourself.

## Troubleshooting

| Problem | Fix |
|---|---|
| Tools answer `Is MongoDB running?` | Start Docker Desktop, then `docker start mongodb` |
| Server shows red / "failed to start" | Check both paths. Run the Step 0 test command by hand and read the error |
| `Profile 'x' not found` | Use a folder name from `profiles/` after `--profile` |
| "The AI assistant (MCP server) is optional and isn't installed" | Run `.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt` |
| JSON error after saving | Double each backslash, or use forward slashes. Check commas between blocks |
| Server not listed | Refresh the MCP list or restart the app. Claude Desktop needs a full Quit |
| Emails show as `a***@...` | That's the default masking. Set `MCP_SHOW_CONTACTS=true` in `profile.env` to show them |

Logs: the server writes its log to stderr, which the AI app keeps.
Claude Desktop: `%APPDATA%\Claude\logs\mcp-server-job-applier.log`.
