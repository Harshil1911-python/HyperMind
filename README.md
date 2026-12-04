# HyperMind — Shared AI Memory via MCP

One remote MCP server. Connect it as a plugin in **Claude**, **Cursor**, **ChatGPT**, and any other MCP client.  
Every connected AI reads and writes the **same** memory ledger — so context is shared across all of them.

```
Claude  ──┐
Cursor  ──┼──►  https://YOUR-APP.onrender.com/mcp  ──►  shared memory
ChatGPT ──┘
```

---

## Dashboard login

| | Default (change on Render) |
|--|--|
| Username | `admin` |
| Password | `hypermind` |

Set env vars `DASHBOARD_USER` / `DASHBOARD_PASS` / `SECRET_KEY` in production.

---

## 1. Deploy on Render

### Option A — Blueprint

1. In [Render Dashboard](https://dashboard.render.com) → **New** → **Blueprint**.
2. Connect this repo. Render reads `render.yaml`.
3. After deploy, open **Environment** and copy `MCP_API_TOKEN` and `DASHBOARD_PASS`.

### Option B — Manual Web Service

1. **New** → **Web Service** → this repo.
2. Build: `pip install -r requirements.txt`
3. Start: `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 120`
4. Env vars:
   - `MCP_API_TOKEN` — long random secret for MCP clients
   - `DASHBOARD_USER` / `DASHBOARD_PASS` — login for the web UI
   - `SECRET_KEY` — Flask session secret
   - `DATA_DIR` — optional, e.g. `/opt/render/project/src/data`

**MCP endpoint:** `https://YOUR-APP.onrender.com/mcp`

**Note:** Free tier disk is ephemeral. Attach a Persistent Disk for durable memory, or use Postgres later.

---

## 2. Connect as a plugin

### Claude
Customize → Connectors → Add custom connector → URL `https://.../mcp`  
Auth: Bearer `MCP_API_TOKEN` if set.

### Cursor (`~/.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "hypermind": {
      "url": "https://YOUR-APP.onrender.com/mcp",
      "headers": { "Authorization": "Bearer YOUR_MCP_API_TOKEN" }
    }
  }
}
```

### ChatGPT
Plugins → Add custom MCP server → paste `/mcp` URL → Bearer token if required.

---

## 3. Shared context

Once multiple AIs connect to the **same** URL:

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

- Always set `MCP_API_TOKEN` before sharing the public URL.
- Change `DASHBOARD_PASS` and `SECRET_KEY` on Render.
- Prototype: no per-user isolation on the ledger — one team, one shared brain.
