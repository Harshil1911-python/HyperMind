# HyperMind — Shared AI Memory via MCP

One remote MCP server. Connect **Claude**, **Cursor**, **ChatGPT**, and other MCP clients so they share the same memory ledger.

Tokens are ready for **Grok** and **Gemini** as well (native remote MCP client support from those products is still limited).

```
Claude   ──┐
Cursor   ──┼──►  https://YOUR-APP.onrender.com/mcp  ──►  shared memory
ChatGPT  ──┤
Grok*    ──┤
Gemini*  ──┘
```

\* Token + guides included; full native MCP client support depends on the provider.

---

## Dashboard login

| | Default (change on Render) |
|--|--|
| Username | `admin` |
| Password | `hypermind` |

Env vars: `DASHBOARD_USER`, `DASHBOARD_PASS`, `SECRET_KEY`.

Optional **Google OAuth** for dashboard login:
- `GOOGLE_CLIENT_ID`
- `GOOGLE_CLIENT_SECRET`
- `GOOGLE_REDIRECT_URI` (e.g. `https://YOUR-APP.onrender.com/auth/google/callback`)
- `PUBLIC_BASE_URL` (e.g. `https://YOUR-APP.onrender.com`)

---

## 1. Deploy on Render

### Option A — Blueprint

1. Render Dashboard → **New** → **Blueprint**
2. Connect this repo (`render.yaml`)
3. After deploy, copy generated secrets from **Environment**

### Option B — Manual Web Service

1. **New** → **Web Service** → this repo  
2. Build: `pip install -r requirements.txt`  
3. Start: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 120`  
4. Env vars:
   - `MCP_API_TOKEN` — optional legacy global token
   - `DASHBOARD_USER` / `DASHBOARD_PASS` / `SECRET_KEY`
   - `DATA_DIR` — e.g. `/opt/render/project/src/data`
   - Optional Google OAuth vars above

**MCP endpoint:** `https://YOUR-APP.onrender.com/mcp`

**Note:** Free tier disk is ephemeral. Attach a Persistent Disk for durable memory.

---

## 2. Connect AIs (Connections tab)

In the dashboard → **Connections**:

1. Generate a named token (Claude / Cursor / ChatGPT / Grok / Gemini / Custom)
2. Copy the secret (shown once) and the MCP URL
3. Paste into the client:

### Claude
Customize → Connectors → Add custom connector → URL `…/mcp` → Bearer token

### Cursor (`~/.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "hypermind": {
      "url": "https://YOUR-APP.onrender.com/mcp",
      "headers": { "Authorization": "Bearer YOUR_TOKEN" }
    }
  }
}
```

### ChatGPT
Add custom MCP server → URL + Bearer (where the product supports it)

### Grok / Gemini
Create provider-labeled tokens for bridges or future native MCP support.  
Dashboard Google sign-in is only for the HyperMind UI, not for Gemini-as-MCP-client.

---

## 3. Shared tools

| Tool | Effect |
|------|--------|
| `remember` | Write fact/insight to shared ledger |
| `recall` | Search memories from any connected AI |
| `share_context` | Publish multi-agent working session |
| `get_shared_context` | Read sessions |
| `list_agents` / `stats` | Inspect contributors |

---

## Local run

```bash
pip install -r requirements.txt
export DASHBOARD_USER=admin DASHBOARD_PASS=hypermind
python app.py
```

- Login: http://127.0.0.1:5000/login  
- App: http://127.0.0.1:5000/app  
- MCP: http://127.0.0.1:5000/mcp  

---

## Security

- Prefer **named tokens** per client (Connections tab); revoke anytime
- Legacy `MCP_API_TOKEN` still works if set
- Change `DASHBOARD_PASS` and `SECRET_KEY` in production
- Prototype: one shared ledger (no per-team isolation yet)
