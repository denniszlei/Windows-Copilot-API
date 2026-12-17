# Windows Copilot API — with Microsoft 365 Premium support

An **unofficial**, OpenAI-compatible bridge for the **consumer** Copilot web
experience at [copilot.com](https://copilot.com) (formerly copilot.microsoft.com).
It turns the chat in your own signed-in Microsoft account into a local
OpenAI-format API — no OpenAI key, no per-token billing — for personal use.

> Fork of [sums001/Windows-Copilot-API](https://github.com/sums001/Windows-Copilot-API)
> adding Microsoft 365 **Premium** (consumer) tier support, explicit model
> selection, image input, and stateful conversation continuation. All changes
> were verified live against a Microsoft 365 Premium account (Dec 2026 protocol).

> **Unofficial project.** Not affiliated with or endorsed by Microsoft.
> It automates the consumer Copilot web experience, which may conflict with
> Microsoft's terms of service. Use it responsibly, within the free/premium
> allowances of your own account, and at your own risk.

## What's different in this fork

| Capability | Upstream | This fork |
|---|---|---|
| Account tier | Free consumer (`OfficeWebFreeConsumerCopilot`) | **Premium consumer** (`OfficeWebPremiumConsumerCopilot`, default) — the free route is a dead end (canned apology) on Premium accounts |
| Model choice | Single `copilot` model (Auto) | `auto`, `quick`, `think-deeper`, `mai-flash`, `gpt-6.2`, `gpt-6.2-sol` |
| Image input | Not supported | `image_url` parts (data URL / https) via the web client's `UploadFile` flow |
| Multi-turn | Transcript flattened into each new conversation | Optional **stateful continuation**: pass back `conversation_id` and only the new turn is sent |
| Browser for login | Playwright's bundled Chromium only | Optional reuse of a system Edge/Chrome via env vars (no download) |
| Dec 2026 client frames | — | Matches the current web client: `gpts` scenario, `adsPreferences`, and a `Metrics` frame sent with each chat invocation |

## Model selection

The model picker in the Copilot web UI maps to wire "tones" as follows
(captured from the Premium web client, verified live):

| API model id | Wire tone | Meaning |
|---|---|---|
| `copilot` / `auto` | `Magic` | Copilot decides model + reasoning per prompt |
| `quick` | `Chat` | Quick response |
| `think-deeper` | `Reasoning` | Think deeper |
| `mai-flash` | `Mai_Auto` | Microsoft's own MAI Flash model |
| `gpt-6.2` | `Gpt_62_Chat` | GPT-6.2 (chat entry) |
| `gpt-6.2-sol` | `Gpt_62_Sol_Reasoning` | GPT-6.2 Sol |

Unknown model ids fall back to Auto instead of erroring, so existing clients
that send `model="copilot"` keep working.

## Requirements

- Python 3.9+
- A **personal** Microsoft account (outlook.com/hotmail.com/live.com, or a
  Gmail/Apple account used as a Microsoft account) signed in to copilot.com.
  Work/school (Entra) accounts belong to the separate M365 Copilot service and
  are **not** supported here — for those, see the enterprise proxies
  (e.g. `cramt/m365-copilot-proxy`).
- Windows, macOS, or Linux.

## Setup (local login)

```bash
git clone https://github.com/denniszlei/Windows-Copilot-API.git
cd Windows-Copilot-API
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Pick **one** browser option for the one-time login:

```bash
# Option A: Playwright's bundled Chromium (one-time download)
playwright install chromium

# Option B: reuse your installed Edge/Chrome instead (no download)
#   PowerShell:  $env:COPILOT_BROWSER_CHANNEL = "msedge"
#   bash:        export COPILOT_BROWSER_CHANNEL=msedge
#   …or point at an exact binary: COPILOT_BROWSER_PATH=C:\path\to\msedge.exe
```

> Windows note: if launching the browser fails with
> `EPERM … mkdtemp '…\AppData\Local\Temp\playwright-artifacts-…'`, your system
> Temp dir is not writable by Python (ACLs/antivirus). Redirect it for the
> session:
> `mkdir .tmp -Force; $env:TEMP = "$PWD\.tmp"; $env:TMP = "$PWD\.tmp"`.

Then sign in once (a browser window opens; it closes by itself):

```bash
python -m copilot login
```

This saves `session/token.json` (chat access token ~8h + refresh token + account
id). Afterwards **no browser is needed**: chat and token renewal are plain HTTP.

## Usage

### Command line

```bash
python -m copilot ask "Reply with exactly one word: pong"
python -m copilot ask --model mai-flash "Summarize this in one sentence: …"
python -m copilot ask --tier free "…"        # free-account routing instead of premium
```

### Python library

```python
from copilot import CopilotClient

client = CopilotClient()  # premium tier by default; CopilotClient(tier="free") if needed

r1 = client.chat("My favorite color is blue. Remember it.", model="gpt-6.2-sol")
print(r1.text, r1.conversation_id)

# Stateful continuation: send only the new question, keep the server thread
r2 = client.chat("What did I say my favorite color is?", conversation_id=r1.conversation_id)

# Image input (bytes, data URL, https URL, or local path in library use)
r3 = client.chat("What color is the shape?", images=[open("img.png", "rb").read()],
                 model="gpt-6.2-sol")
for chunk in client.stream("Tell me a joke", model="quick"):
    print(chunk, end="", flush=True)
```

### OpenAI-compatible server

```bash
python app.py     # -> http://127.0.0.1:8000/v1
```

```bash
curl.exe http://localhost:8000/v1/models
curl.exe http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"mai-flash","messages":[{"role":"user","content":"Hello"}]}'
```

Endpoints: `POST /v1/chat/completions` (streaming supported),
`GET /v1/models`.

**Authentication:** set the `API_KEY` environment variable on the server and
clients must send it as `Authorization: Bearer <key>` (the `x-api-key` header
is also accepted) — mismatched or missing keys get an OpenAI-shaped `401`.
When `API_KEY` is unset, any/no key is accepted, which is convenient locally
but means **don't expose the port** in that state.

**Stateful continuation over the API:** responses include a top-level
`conversation_id` (also on the final streaming chunk). Pass it back as
`conversation_id` on the next request (e.g. via the SDK's `extra_body`) and
only the latest user message is sent into that server-side thread. Without it,
each request starts a fresh Copilot conversation with the full transcript
flattened into one prompt — standard OpenAI clients behave this way by default.

**Image input over the API:** use standard `image_url` content parts with a
`data:` URL or an `https://` URL:

```json
{"model": "gpt-6.2-sol", "messages": [{"role": "user", "content": [
  {"type": "text", "text": "What color is the shape?"},
  {"type": "image_url", "image_url": {"url": "data:image/png;base64,...."}}
]}]}
```

## Token lifecycle & headless deployment

`load_auth()` recovers in this order:

1. Cached access token, while fresh;
2. **Plain-HTTP refresh** with the stored refresh token (no browser);
3. Headless re-mint from the signed-in browser profile (`session/profile`);
4. Interactive browser login (local use only; the server disables this).

### Deploying on a headless server — `token.json` is enough (with two rules)

Log in **locally** once, then copy **only** `session/token.json` to the server
(keep it on a writable, persistent volume). The server then runs browser-free
and self-renews: every refresh persists the new token pair back to
`session/token.json`.

1. **Single-writer rule.** Refresh tokens rotate: a successful refresh
   supersedes the previous refresh token. Do not use the same token family from
   two copies/places at once (e.g. don't keep refreshing locally from a second
   copy) — the other copy's refresh will be rejected. After any local re-login,
   stop the server, upload the fresh `token.json`, then restart it.
2. **Make `token.json` durable.** If the deployed copy is lost (container
   rebuilt without the volume), the rotated family is gone with it and you are
   back to step "re-login locally".

### When the refresh token dies — the fallback re-sign

If the refresh token is revoked/expired, the server cannot self-heal without a
signed-in browser profile. Options, in order of preference:

1. **Re-login locally and re-upload `token.json`** — always works, works
   cross-platform. This is the recommended recovery.
2. **Ship the browser profile too** — copying `session/profile/` (plus
   `session/session_cookies.json`) to the server lets the headless fallback
   re-mint tokens automatically. This only works if the profile was created by
   the **same OS/browser family** the server runs (e.g. a Linux Chromium
   profile on a Linux server). A Windows Edge profile copied to a Linux
   Chromium will not decrypt its cookies (DPAPI) — don't rely on it.
3. **One-time login on the server itself** via VNC/display to create a native
   profile there (then option 2 applies for the future).

Docker: run the login on the host first, mount the host `session/` directory
read-write into the container (`docker-compose.yml` does this), and let the
container renew over HTTP. If the refresh token expires, repeat the host login
and copy the fresh `token.json` in.

### Verifying refresh works

`probe_refresh.py` forces the cached token to look expired so the HTTP refresh
path must mint a new one, then chats with it. It prints only booleans/lengths
(and writes a local `token.json.bak` backup — that file contains secrets; keep
it local and delete it when done). Note the probe consumes one refresh
rotation: afterwards, re-sync `token.json` to wherever else you use it.

## Configuration

| Env var | Default | Meaning |
|---|---|---|
| `API_KEY` | unset | If set, `/v1/*` requires this key (`Authorization: Bearer …` or `x-api-key`); unset accepts any key |
| `COPILOT_TIER` | `premium` | `premium` \| `free` \| `paid_consumer` (see `copilot/protocol.py`) |
| `COPILOT_LOCALE` | `en-us` | Locale sent with each message (e.g. `zh-cn`) |
| `COPILOT_BROWSER_CHANNEL` | unset | `msedge` / `chrome` to reuse a system browser for login |
| `COPILOT_BROWSER_PATH` | unset | Exact browser binary path (wins over the channel) |
| `RATE_LIMIT_RPM` / `RATE_LIMIT_BURST` | `12` / `4` | Self-imposed request pacing (0 disables) |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | Server bind |

## Notes & limitations

- **Unofficial.** Automating the consumer web client may violate Microsoft's
  terms; accounts can be rate-limited. Personal bridge, not a gateway:
  upstream calls are serialized (keep concurrency ~1–4), default pacing is
  12 rpm, and the free/premium daily allowances of your account apply.
- **One account per process.** `session/` holds a single login. Token files,
  browser profiles, and cookies are secrets — never commit or share them
  (`session/` is git-ignored).
- **Images:** `image_url` parts with `data:`/`https://` URLs only (the server
  never reads local paths on behalf of API callers). PDF/Office file parts are
  not supported.
- **No role channel:** system/developer messages are folded into the prompt
  text, as upstream.
- The Dec 2026 web-client frame shape (`gpts`, `adsPreferences`, `Metrics`
  frame, current `variants`) is replicated in `copilot/protocol.py`. If
  Microsoft changes the protocol, recapture with `python tests/diagnostic.py`
  (it logs the chat socket and `UploadFile` requests, redacted) and update
  that file.
- Troubleshooting canned replies ("Sorry, I wasn't able to respond…"): that is
  the server's dead-route response, not a crash. Check you are on the
  `premium` tier with a Premium account (or `free` with a free account), and
  that the `tone` you selected exists for your tier.

## License

MIT — see `LICENSE`. Based on
[sums001/Windows-Copilot-API](https://github.com/sums001/Windows-Copilot-API);
thanks to the upstream author for the original reverse-engineering.
