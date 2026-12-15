[⬅ Back to README](../../README.md) · [All guides](README.md)

# AI providers

Six providers in a fallback chain, free options, and assisted mode (no API key).

## 🤖 Providers & fallback order

Six providers are supported: **AWS Bedrock, Gemini, Claude (Anthropic), ChatGPT (OpenAI), Grok/Groq, and Ollama**. Every AI call (emails, Naukri answers, Wellfound notes, Company Intel summaries and outreach) tries them in order; the first answer that passes the guardrails is used, and if none answers, your profile templates are used.

**Switch each provider on or off** in `.env`:

| Provider | Switch | Default | Needs |
|---|---|---|---|
| Bedrock | `ENABLE_BEDROCK` | on | `AWS_BEARER_TOKEN_BEDROCK` |
| Gemini | `ENABLE_GEMINI` | on | `GEMINI_API_KEY` |
| **Claude** | `ENABLE_CLAUDE` | **off** | `ANTHROPIC_API_KEY` (model `CLAUDE_MODEL`, default `claude-opus-5-5`) |
| **ChatGPT** | `ENABLE_OPENAI` | **off** | `OPENAI_API_KEY` (model `OPENAI_MODEL`, default `gpt-4.1-mini`) |
| Grok / Groq | `ENABLE_GROK` | on | `GROK_API_KEY` |
| Ollama | `ENABLE_OLLAMA` | on | a running Ollama (`OLLAMA_BASE_URL`) |

A provider that's switched on but has no key is skipped. **Order:** `AI_PROVIDER` first, then `AI_FALLBACK_PROVIDER`, then any provider you switched on with `ENABLE_<NAME>=true`, then Grok and Ollama, the same as before. **With no switches set, the order is exactly what it was before Claude/ChatGPT were added.** A test checks this against the old code for 240 setting combinations.

**Pick providers for one run** with `--ai` (exact order; listing a provider turns it on for that run):

```bash
python main.py --profile myname --ai claude,openai                     # LinkedIn: Claude, then ChatGPT
python main.py --naukri --profile myname --ai chatgpt,gemini           # aliases: chatgpt=openai, anthropic=claude
python main.py --company-intel --outreach --dry-run --ai claude          # Claude only (then templates)
```

The same can be fixed for every run with `AI_PROVIDERS=claude,openai,gemini` in `.env`. Each run prints the active chain and every provider's on/off and key status (keys are never printed).

**Claude notes:** it uses the official `anthropic` SDK. `CLAUDE_EFFORT` (`low` by default) sets how much it thinks, and `low` keeps short emails fast and cheap. On models that support it, a request declined by Claude's safety checks is retried on a fallback Claude model automatically; if it's still declined, the next provider in the chain is used. **ChatGPT notes:** `gpt-5*` / `o*` reasoning models are handled automatically (no temperature, extra room for reasoning tokens).

```env
# Primary Provider: bedrock | gemini | claude | openai | grok | ollama
AI_PROVIDER=bedrock

# Automatic Fallback if primary fails or runs out of quota
AI_FALLBACK_PROVIDER=gemini

# ── On/off switches ───────────────────────────────────────
ENABLE_CLAUDE=true
ENABLE_OPENAI=true

# ── Claude & ChatGPT ──────────────────────────────────────
ANTHROPIC_API_KEY=sk-ant-...
CLAUDE_MODEL=claude-opus-5-5
CLAUDE_EFFORT=low
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4.1-mini

# ── Gemini Configuration ──────────────────────────────────
GEMINI_API_KEY=AIzaSy...
GEMINI_MODEL=gemini-2.5-flash

# ── Groq / xAI Grok Configuration ────────────────────────
# GroqCloud and xAI both work: the provider is detected from the key itself.
GROK_API_KEY=gsk_...
GROK_MODEL=openai/gpt-oss-120b

# ── AWS Bedrock Configuration ─────────────────────────────
AWS_REGION=ap-southeast-2
BEDROCK_MODEL_ID=anthropic.claude-3-5-sonnet-20241022-v2:0

# ── Local Ollama Configuration ────────────────────────────
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=gemma3:12b
```


## 🆓 No API key? Start here

You don't need a paid AI API. Pick one:

| Option | Cost | Setup |
|---|---|---|
| **Gemini free key** (recommended) | Free (daily limits) | https://aistudio.google.com/apikey → `GEMINI_API_KEY=...` and `AI_PROVIDER=gemini`. Takes 2 minutes, no card needed. |
| **Groq free key** | Free (rate limits) | https://console.groq.com/keys → `GROK_API_KEY=gsk_...` |
| **Ollama** (offline) | Free | Windows/macOS: the installer from https://ollama.com; Linux: `curl -fsSL https://ollama.com/install.sh \| sh`. Then `ollama pull gemma3:12b` (needs ~8–16 GB RAM) |
| **Assisted mode** | Your existing ChatGPT / Claude / Gemini account | `--ai assisted` (see below) |

If no AI is available, the run prints these options once and uses your profile templates.

### 🤝 Assisted mode: use your ChatGPT / Claude / Gemini account (copy-paste)

The app builds each prompt from your profile and the job or company research in MongoDB, **copies it to your clipboard and opens the chat site**. **You** paste it, send it and copy the answer. The app reads the answer back, cleans it, checks it with the same guardrails as every other AI provider, and continues.

```bash
# one email at a time (press Enter after copying each answer)
python main.py --remote-radar --profile myname --ai assisted --dry-run
python main.py --profile myname --ai gemini,assisted                   # LinkedIn: free Gemini API first, you only when it fails
python main.py --naukri --profile myname --ai assisted --assisted-site claude

# Company Intel outreach in batches: ONE paste for up to 10 companies
python main.py --company-intel --profile myname --outreach --assisted-batch export --limit 10
#   → paste the copied pack into a NEW chat, send, copy the whole JSON answer, then:
python main.py --company-intel --profile myname --outreach --assisted-batch import             # reads the clipboard
python main.py --company-intel --profile myname --outreach --assisted-batch import --answers answer.json
python main.py --company-intel --profile myname --outreach --review      # approve / edit / reject them
python main.py --company-intel --profile myname --outreach --send        # send ONLY the approved ones
```

**Clipboard:** works out of the box on Windows and macOS. On Linux, install `xclip` (X11) or `wl-clipboard` (Wayland), e.g. `sudo apt install xclip`; without one, the app writes the prompt to a file and tells you where, and you can paste answers into the terminal with **p**.

While waiting for an answer, you can press **Enter** (read the clipboard), **p** (paste the answer into the terminal and finish with `END`), **s** (skip; the next provider or template is used) or **q** (stop assisted mode for this run).

| Rule | Why |
|---|---|
| The app **never** types into, clicks on or reads the chat websites. You do that. | Automating ChatGPT, Claude or Gemini breaks their terms and could get your account banned. |
| Used only for emails, outreach drafts and X Radar's analysis (`ASSISTED_FOR`; `--ai assisted` on an X command adds `radar`), never for Naukri screening answers or Wellfound intro notes | Those happen inside a live apply with a timeout. |
| Needs a person at the keyboard: switched off in Docker, cron, Task Scheduler and other automated runs | Nobody is there to paste. |
| Every answer goes through the guardrails, and outreach drafts through `validate_draft` again before sending | Text pasted from a chat is just as untrusted as API output. |
| Batch import accepts only companies from the exported pack, never already-emailed ones, and only for the profile that exported it (packs expire after 7 days) | A pasted answer can never add or repeat a recipient. |
| Recipient addresses and your email and phone number are never put in prompts | Privacy: prompts are saved in your chat history. |

Settings (`.env` or `profile.env`): `ENABLE_ASSISTED`, `ASSISTED_SITE=chatgpt|claude|gemini`, `ASSISTED_FOR=email,outreach` (add `radar` for X Radar), `ASSISTED_INPUT=clipboard|paste|file`, `ASSISTED_AUTO_ACCEPT`, `ASSISTED_MAX_PER_RUN`, `ASSISTED_BATCH_SIZE`, `ASSISTED_OPEN_BROWSER`. Prompt and answer files go to `exports/assisted/` (git-ignored).
