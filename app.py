#!/usr/bin/env python3
"""
HyperMind — Shared memory & context for multiple AIs via remote MCP.

Connect Claude, Cursor, ChatGPT (and tokens ready for Grok / Gemini)
to the same /mcp endpoint so they share one memory ledger.
"""

from flask import (
    Flask, render_template, request, jsonify, session, redirect, url_for
)
from flask_cors import CORS
from werkzeug.security import generate_password_hash, check_password_hash
import sqlite3
import json
import uuid
import time
import os
import re
import secrets
import hashlib
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from functools import wraps
from typing import List, Optional

app = Flask(__name__, static_folder="static", template_folder="templates")

DATA_DIR = Path(os.environ.get("DATA_DIR", str(Path(__file__).parent / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "hypermind.db"
MCP_API_TOKEN = os.environ.get("MCP_API_TOKEN", "").strip()
DASHBOARD_USER = os.environ.get("DASHBOARD_USER", "admin").strip()
DASHBOARD_PASS = os.environ.get("DASHBOARD_PASS", "hypermind").strip()
SECRET_KEY = os.environ.get("SECRET_KEY", secrets.token_hex(32))
app.secret_key = SECRET_KEY
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
SERVER_NAME = "HyperMind"
SERVER_VERSION = "1.2.0"
PROTOCOL_VERSION = "2025-11-25"

CORS(
    app,
    resources={r"/*": {"origins": "*"}},
    supports_credentials=True,
    allow_headers=[
        "Content-Type", "Authorization", "Accept",
        "MCP-Protocol-Version", "Mcp-Method", "Mcp-Name",
    ],
    methods=["GET", "POST", "OPTIONS", "DELETE"],
)

print(
    f"[HyperMind] DB={DB_PATH}  "
    f"legacy_token={'ON' if MCP_API_TOKEN else 'OFF'}  "
    f"google_oauth={'ON' if GOOGLE_CLIENT_ID else 'OFF'}"
)

def get_db():
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS agents (
        id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, description TEXT,
        color TEXT DEFAULT '#7c3aed', created_at REAL, last_active REAL)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS memories (
        id TEXT PRIMARY KEY, agent_id TEXT, content TEXT NOT NULL,
        kind TEXT DEFAULT 'fact', tags TEXT DEFAULT '[]', importance REAL DEFAULT 0.5,
        shared INTEGER DEFAULT 1, created_at REAL, updated_at REAL,
        FOREIGN KEY (agent_id) REFERENCES agents(id))""")
    cur.execute("""CREATE TABLE IF NOT EXISTS context_sessions (
        id TEXT PRIMARY KEY, name TEXT, agent_ids TEXT DEFAULT '[]',
        shared_context TEXT DEFAULT '', created_at REAL, updated_at REAL)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS events (
        id TEXT PRIMARY KEY, event_type TEXT, agent_id TEXT, payload TEXT, created_at REAL)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS api_tokens (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, provider TEXT NOT NULL,
        token_hash TEXT NOT NULL, token_prefix TEXT NOT NULL,
        created_at REAL, last_used REAL, revoked INTEGER DEFAULT 0)""")
    cur.execute("""CREATE TABLE IF NOT EXISTS dashboard_users (
        id TEXT PRIMARY KEY, email TEXT UNIQUE, name TEXT, provider TEXT, created_at REAL)""")
    existing = cur.execute("SELECT id FROM agents WHERE name = ?", ("Shared",)).fetchone()
    if not existing:
        ts = time.time()
        cur.execute(
            "INSERT INTO agents (id, name, description, color, created_at, last_active) VALUES (?,?,?,?,?,?)",
            ("shared-default", "Shared", "Default agent for MCP clients", "#7c3aed", ts, ts),
        )
    conn.commit()
    conn.close()

def now():
    return time.time()

def iso(ts):
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

def log_event(event_type, agent_id=None, payload=None):
    try:
        conn = get_db()
        conn.execute(
            "INSERT INTO events (id, event_type, agent_id, payload, created_at) VALUES (?,?,?,?,?)",
            (str(uuid.uuid4()), event_type, agent_id, json.dumps(payload or {}), now()),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass

def row_to_dict(row):
    return dict(row) if row else None

def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def ensure_agent(agent_id=None, agent_name=None):
    conn = get_db()
    if agent_id:
        row = conn.execute("SELECT id FROM agents WHERE id = ?", (agent_id,)).fetchone()
        if row:
            conn.close()
            return agent_id
    if agent_name:
        row = conn.execute("SELECT id FROM agents WHERE name = ?", (agent_name,)).fetchone()
        if row:
            conn.close()
            return row["id"]
        aid = str(uuid.uuid4())
        ts = now()
        conn.execute(
            "INSERT INTO agents (id, name, description, color, created_at, last_active) VALUES (?,?,?,?,?,?)",
            (aid, agent_name.strip(), f"Auto-created for {agent_name}", "#7c3aed", ts, ts),
        )
        conn.commit()
        conn.close()
        return aid
    conn.close()
    return "shared-default"

def tool_remember(content, agent_id=None, agent_name=None, kind="fact", tags=None, importance=0.5, shared=True):
    if not content or not str(content).strip():
        return {"error": "content is required"}
    aid = ensure_agent(agent_id, agent_name)
    conn = get_db()
    agent = conn.execute("SELECT id, name FROM agents WHERE id = ?", (aid,)).fetchone()
    mem_id = str(uuid.uuid4())
    ts = now()
    tags = tags or []
    conn.execute(
        """INSERT INTO memories (id, agent_id, content, kind, tags, importance, shared, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (mem_id, aid, content.strip(), kind, json.dumps(tags),
         max(0.0, min(1.0, float(importance))), 1 if shared else 0, ts, ts),
    )
    conn.execute("UPDATE agents SET last_active = ? WHERE id = ?", (ts, aid))
    conn.commit()
    conn.close()
    log_event("remember", aid, {"memory_id": mem_id, "kind": kind})
    return {"ok": True, "memory_id": mem_id, "agent": agent["name"] if agent else aid,
            "content": content.strip(), "kind": kind, "tags": tags, "importance": importance,
            "shared": shared, "created_at": iso(ts)}

def tool_recall(query="", agent_id=None, kind=None, limit=10, only_shared=True):
    conn = get_db()
    sql = "SELECT m.*, a.name as agent_name FROM memories m LEFT JOIN agents a ON m.agent_id = a.id WHERE 1=1"
    params = []
    if only_shared:
        sql += " AND m.shared = 1"
    if kind:
        sql += " AND m.kind = ?"
        params.append(kind)
    if agent_id:
        sql += " AND m.agent_id = ?"
        params.append(agent_id)
    sql += " ORDER BY m.importance DESC, m.created_at DESC"
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    query_terms = set(re.findall(r"\w+", (query or "").lower()))
    results = []
    for row in rows:
        d = row_to_dict(row)
        d["tags"] = json.loads(d["tags"] or "[]")
        d["created_at"] = iso(d["created_at"])
        d["updated_at"] = iso(d["updated_at"])
        d["shared"] = bool(d["shared"])
        score = float(d["importance"])
        content_lower = d["content"].lower()
        tag_str = " ".join(d["tags"]).lower()
        if query_terms:
            matches = sum(1 for t in query_terms if t in content_lower or t in tag_str)
            if matches == 0 and query:
                continue
            score += matches * 0.3
        d["relevance"] = round(min(score, 1.5), 3)
        results.append(d)
    results.sort(key=lambda x: x["relevance"], reverse=True)
    results = results[: int(limit or 10)]
    log_event("recall", agent_id, {"query": query, "hits": len(results)})
    return {"ok": True, "query": query, "count": len(results), "memories": results}

def tool_list_agents():
    conn = get_db()
    rows = conn.execute("SELECT * FROM agents ORDER BY created_at").fetchall()
    agents = []
    for r in rows:
        d = row_to_dict(r)
        d["created_at"] = iso(d["created_at"])
        d["last_active"] = iso(d["last_active"]) if d["last_active"] else None
        d["memory_count"] = conn.execute("SELECT COUNT(*) FROM memories WHERE agent_id = ?", (d["id"],)).fetchone()[0]
        agents.append(d)
    conn.close()
    return {"ok": True, "agents": agents}

def tool_create_agent(name, description="", color="#7c3aed"):
    if not name or not name.strip():
        return {"error": "name is required"}
    conn = get_db()
    if conn.execute("SELECT id FROM agents WHERE name = ?", (name.strip(),)).fetchone():
        conn.close()
        return {"error": f"Agent '{name}' already exists"}
    agent_id = str(uuid.uuid4())
    ts = now()
    conn.execute(
        "INSERT INTO agents (id, name, description, color, created_at, last_active) VALUES (?,?,?,?,?,?)",
        (agent_id, name.strip(), (description or "").strip(), color, ts, ts),
    )
    conn.commit()
    conn.close()
    log_event("join", agent_id, {"name": name})
    return {"ok": True, "agent": {"id": agent_id, "name": name.strip(), "description": (description or "").strip(), "color": color, "created_at": iso(ts)}}

def tool_share_context(session_name, context, agent_ids=None):
    conn = get_db()
    session_id = str(uuid.uuid4())
    ts = now()
    agent_ids = agent_ids or []
    conn.execute(
        """INSERT INTO context_sessions (id, name, agent_ids, shared_context, created_at, updated_at) VALUES (?,?,?,?,?,?)""",
        (session_id, session_name, json.dumps(agent_ids), context, ts, ts),
    )
    conn.commit()
    conn.close()
    log_event("share", None, {"session_id": session_id})
    return {"ok": True, "session_id": session_id, "name": session_name, "agent_ids": agent_ids, "context": context}

def tool_get_shared_context(session_id=None):
    conn = get_db()
    if session_id:
        row = conn.execute("SELECT * FROM context_sessions WHERE id = ?", (session_id,)).fetchone()
        conn.close()
        if not row:
            return {"error": "Session not found"}
        d = row_to_dict(row)
        d["agent_ids"] = json.loads(d["agent_ids"] or "[]")
        d["created_at"] = iso(d["created_at"])
        d["updated_at"] = iso(d["updated_at"])
        return {"ok": True, "session": d}
    rows = conn.execute("SELECT * FROM context_sessions ORDER BY updated_at DESC LIMIT 20").fetchall()
    sessions = []
    for r in rows:
        d = row_to_dict(r)
        d["agent_ids"] = json.loads(d["agent_ids"] or "[]")
        d["created_at"] = iso(d["created_at"])
        d["updated_at"] = iso(d["updated_at"])
        sessions.append(d)
    conn.close()
    return {"ok": True, "sessions": sessions}

def tool_stats():
    conn = get_db()
    stats = {
        "agents": conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0],
        "memories": conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0],
        "shared_memories": conn.execute("SELECT COUNT(*) FROM memories WHERE shared = 1").fetchone()[0],
        "context_sessions": conn.execute("SELECT COUNT(*) FROM context_sessions").fetchone()[0],
        "events": conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
        "api_tokens": conn.execute("SELECT COUNT(*) FROM api_tokens WHERE revoked = 0").fetchone()[0],
    }
    conn.close()
    return {"ok": True, "stats": stats}

def tool_delete_memory(memory_id):
    conn = get_db()
    cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
    conn.commit()
    deleted = cur.rowcount
    conn.close()
    return {"ok": True, "deleted": deleted > 0}

MCP_TOOL_DEFS = [
    {"name": "remember", "description": "Store a memory into the shared HyperMind ledger.",
     "inputSchema": {"type": "object", "properties": {
         "content": {"type": "string"}, "agent_name": {"type": "string"},
         "kind": {"type": "string", "default": "fact"},
         "tags": {"type": "array", "items": {"type": "string"}},
         "importance": {"type": "number", "default": 0.5}}, "required": ["content"]}},
    {"name": "recall", "description": "Search the shared HyperMind memory ledger.",
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string"}, "kind": {"type": "string"},
         "limit": {"type": "integer", "default": 10}}, "required": ["query"]}},
    {"name": "list_agents", "description": "List AI agents on the ledger.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "share_context", "description": "Publish a shared working context session.",
     "inputSchema": {"type": "object", "properties": {
         "session_name": {"type": "string"}, "context": {"type": "string"}},
         "required": ["session_name", "context"]}},
    {"name": "get_shared_context", "description": "List recent shared context sessions.",
     "inputSchema": {"type": "object", "properties": {"session_id": {"type": "string"}}}},
    {"name": "stats", "description": "Get HyperMind statistics.",
     "inputSchema": {"type": "object", "properties": {}}},
]

def run_tool(name, arguments):
    arguments = arguments or {}
    if name == "remember":
        return tool_remember(content=arguments.get("content", ""), agent_id=arguments.get("agent_id"),
            agent_name=arguments.get("agent_name"), kind=arguments.get("kind", "fact"),
            tags=arguments.get("tags") or [], importance=float(arguments.get("importance", 0.5)),
            shared=bool(arguments.get("shared", True)))
    if name == "recall":
        return tool_recall(query=arguments.get("query", ""), agent_id=arguments.get("agent_id"),
            kind=arguments.get("kind"), limit=int(arguments.get("limit", 10)),
            only_shared=bool(arguments.get("only_shared", True)))
    if name == "list_agents":
        return tool_list_agents()
    if name == "create_agent":
        return tool_create_agent(name=arguments.get("name", ""), description=arguments.get("description", ""),
            color=arguments.get("color", "#7c3aed"))
    if name == "share_context":
        return tool_share_context(session_name=arguments.get("session_name", "Untitled"),
            context=arguments.get("context", ""), agent_ids=arguments.get("agent_ids") or [])
    if name == "get_shared_context":
        return tool_get_shared_context(session_id=arguments.get("session_id"))
    if name == "stats":
        return tool_stats()
    if name == "delete_memory":
        return tool_delete_memory(arguments.get("memory_id", ""))
    return {"error": f"Unknown tool: {name}"}

def tool_result_to_mcp(result):
    if "error" in result:
        return {"content": [{"type": "text", "text": f"Error: {result['error']}"}], "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(result, indent=2)}], "isError": False}

def extract_bearer():
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return request.args.get("token") or None

def token_is_valid(raw):
    if not raw:
        if not MCP_API_TOKEN:
            conn = get_db()
            n = conn.execute("SELECT COUNT(*) FROM api_tokens WHERE revoked = 0").fetchone()[0]
            conn.close()
            return n == 0
        return False
    if MCP_API_TOKEN and secrets.compare_digest(raw, MCP_API_TOKEN):
        return True
    th = hash_token(raw)
    conn = get_db()
    row = conn.execute("SELECT id FROM api_tokens WHERE token_hash = ? AND revoked = 0", (th,)).fetchone()
    if row:
        conn.execute("UPDATE api_tokens SET last_used = ? WHERE id = ?", (now(), row["id"]))
        conn.commit()
        conn.close()
        return True
    conn.close()
    return False

def check_mcp_auth():
    return token_is_valid(extract_bearer())

def dashboard_logged_in():
    return bool(session.get("dash_user"))

def require_dashboard(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not dashboard_logged_in():
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "Unauthorized"}), 401
            return redirect(url_for("login_page"))
        return f(*args, **kwargs)
    return wrapper

@app.route("/mcp", methods=["POST", "GET", "OPTIONS"])
def mcp_endpoint():
    if request.method == "OPTIONS":
        return "", 204
    if request.method == "GET":
        return jsonify({"server": SERVER_NAME, "version": SERVER_VERSION, "protocol": PROTOCOL_VERSION,
                        "transport": "streamable-http",
                        "message": "POST JSON-RPC. Auth: Authorization: Bearer <token>"})
    if not check_mcp_auth():
        return jsonify({"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32001, "message": "Unauthorized. Send Authorization: Bearer <token>"}}), 401
    try:
        data = request.get_json(force=True, silent=True) or {}
    except Exception:
        return jsonify({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}), 400
    req_id = data.get("id")
    method = data.get("method", "")
    params = data.get("params") or {}
    if method.startswith("notifications/") or method == "initialized":
        return "", 202
    if method == "ping":
        return jsonify({"jsonrpc": "2.0", "id": req_id, "result": {}})
    if method == "initialize":
        result = {"protocolVersion": PROTOCOL_VERSION, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                  "instructions": "HyperMind shared memory. Use remember/recall across AIs."}
        return jsonify({"jsonrpc": "2.0", "id": req_id, "result": result})
    if method == "tools/list":
        return jsonify({"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOL_DEFS}})
    if method == "tools/call":
        try:
            raw = run_tool(params.get("name", ""), params.get("arguments") or {})
            result = tool_result_to_mcp(raw)
        except Exception as e:
            result = {"content": [{"type": "text", "text": f"Internal error: {e}"}], "isError": True}
        return jsonify({"jsonrpc": "2.0", "id": req_id, "result": result})
    direct_tools = {"remember", "recall", "list_agents", "create_agent", "share_context", "get_shared_context", "stats"}
    if method in direct_tools:
        try:
            raw = run_tool(method, params)
            if "error" in raw:
                return jsonify({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": raw["error"]}})
            return jsonify({"jsonrpc": "2.0", "id": req_id, "result": raw})
        except Exception as e:
            return jsonify({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(e)}})
    return jsonify({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}})

@app.route("/")
def index():
    if dashboard_logged_in():
        return redirect(url_for("app_page"))
    return redirect(url_for("login_page"))

@app.route("/login")
def login_page():
    if dashboard_logged_in():
        return redirect(url_for("app_page"))
    return render_template("login.html", google_oauth=bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET))

@app.route("/app")
@require_dashboard
def app_page():
    return render_template("index.html")

@app.route("/api/auth/login", methods=["POST"])
def api_login():
    data = request.get_json(force=True, silent=True) or {}
    username = (data.get("username") or "").strip()
    password = data.get("password") or ""
    if username == DASHBOARD_USER and password == DASHBOARD_PASS:
        session["dash_user"] = username
        session["dash_provider"] = "password"
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "Invalid credentials"}), 401

@app.route("/api/auth/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True})

@app.route("/api/auth/me", methods=["GET"])
def api_me():
    if not dashboard_logged_in():
        return jsonify({"ok": False}), 401
    return jsonify({"ok": True, "user": session.get("dash_user"), "provider": session.get("dash_provider", "password")})

def _public_base():
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    return request.host_url.rstrip("/")

@app.route("/auth/google")
def google_oauth_start():
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        return "Google OAuth is not configured.", 400
    redirect_uri = GOOGLE_REDIRECT_URI or f"{_public_base()}/auth/google/callback"
    params = {"client_id": GOOGLE_CLIENT_ID, "redirect_uri": redirect_uri, "response_type": "code",
              "scope": "openid email profile", "access_type": "online", "prompt": "select_account"}
    return redirect("https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode(params))

@app.route("/auth/google/callback")
def google_oauth_callback():
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        return redirect(url_for("login_page"))
    code = request.args.get("code")
    if not code:
        return redirect(url_for("login_page"))
    redirect_uri = GOOGLE_REDIRECT_URI or f"{_public_base()}/auth/google/callback"
    token_data = {"code": code, "client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET,
                  "redirect_uri": redirect_uri, "grant_type": "authorization_code"}
    try:
        req = urllib.request.Request("https://oauth2.googleapis.com/token",
            data=urllib.parse.urlencode(token_data).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
        with urllib.request.urlopen(req, timeout=15) as resp:
            tok = json.loads(resp.read().decode())
        access = tok.get("access_token")
        if not access:
            return redirect(url_for("login_page"))
        ureq = urllib.request.Request("https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {access}"})
        with urllib.request.urlopen(ureq, timeout=15) as resp:
            userinfo = json.loads(resp.read().decode())
        email = userinfo.get("email") or ""
        name = userinfo.get("name") or email
        conn = get_db()
        row = conn.execute("SELECT id FROM dashboard_users WHERE email = ?", (email,)).fetchone()
        if not row:
            conn.execute("INSERT INTO dashboard_users (id, email, name, provider, created_at) VALUES (?,?,?,?,?)",
                         (str(uuid.uuid4()), email, name, "google", now()))
            conn.commit()
        conn.close()
        session["dash_user"] = email
        session["dash_provider"] = "google"
        session["dash_name"] = name
        return redirect(url_for("app_page"))
    except Exception as e:
        print(f"[HyperMind] Google OAuth error: {e}")
        return redirect(url_for("login_page"))

PROVIDERS = [
    {"id": "claude", "label": "Claude", "note": "Anthropic — full MCP support"},
    {"id": "cursor", "label": "Cursor", "note": "Cursor IDE — full MCP support"},
    {"id": "chatgpt", "label": "ChatGPT", "note": "OpenAI — custom MCP where available"},
    {"id": "grok", "label": "Grok", "note": "xAI — token ready; native remote MCP limited"},
    {"id": "gemini", "label": "Gemini", "note": "Google — token ready; use bridges"},
    {"id": "custom", "label": "Custom", "note": "Any other MCP client"},
]

@app.route("/api/tokens", methods=["GET"])
@require_dashboard
def api_list_tokens():
    conn = get_db()
    rows = conn.execute("SELECT id, name, provider, token_prefix, created_at, last_used, revoked FROM api_tokens ORDER BY created_at DESC").fetchall()
    conn.close()
    tokens = []
    for r in rows:
        d = row_to_dict(r)
        d["created_at"] = iso(d["created_at"])
        d["last_used"] = iso(d["last_used"]) if d["last_used"] else None
        d["revoked"] = bool(d["revoked"])
        tokens.append(d)
    return jsonify({"ok": True, "tokens": tokens, "providers": PROVIDERS})

@app.route("/api/tokens", methods=["POST"])
@require_dashboard
def api_create_token():
    data = request.get_json(force=True, silent=True) or {}
    name = (data.get("name") or "").strip() or "API token"
    provider = (data.get("provider") or "custom").strip().lower()
    if provider not in {p["id"] for p in PROVIDERS}:
        provider = "custom"
    raw = f"hm_{provider}_{secrets.token_urlsafe(32)}"
    tid = str(uuid.uuid4())
    ts = now()
    conn = get_db()
    conn.execute("""INSERT INTO api_tokens (id, name, provider, token_hash, token_prefix, created_at, last_used, revoked)
                    VALUES (?,?,?,?,?,?,?,0)""",
                 (tid, name, provider, hash_token(raw), raw[:12] + "…", ts, None))
    conn.commit()
    conn.close()
    log_event("token_create", None, {"provider": provider, "name": name})
    return jsonify({"ok": True, "token": {"id": tid, "name": name, "provider": provider,
                    "token_prefix": raw[:12] + "…", "created_at": iso(ts)},
                    "secret": raw, "mcp_url": f"{_public_base()}/mcp"})

@app.route("/api/tokens/<token_id>", methods=["DELETE"])
@require_dashboard
def api_revoke_token(token_id):
    conn = get_db()
    conn.execute("UPDATE api_tokens SET revoked = 1 WHERE id = ?", (token_id,))
    conn.commit()
    conn.close()
    return jsonify({"ok": True})

@app.route("/api/connection-guides", methods=["GET"])
@require_dashboard
def api_connection_guides():
    base = _public_base()
    mcp = f"{base}/mcp"
    return jsonify({"ok": True, "mcp_url": mcp, "guides": [
        {"provider": "claude", "label": "Claude", "status": "supported",
         "steps": ["Claude → Customize → Connectors → Add custom connector", f"URL: {mcp}", "Auth: Bearer <Claude token>"],
         "config": {"url": mcp, "headers": {"Authorization": "Bearer YOUR_TOKEN"}}},
        {"provider": "cursor", "label": "Cursor", "status": "supported",
         "steps": ["Edit ~/.cursor/mcp.json", "Add hypermind server block", "Restart Cursor"],
         "config": {"mcpServers": {"hypermind": {"url": mcp, "headers": {"Authorization": "Bearer YOUR_TOKEN"}}}}},
        {"provider": "chatgpt", "label": "ChatGPT", "status": "partial",
         "steps": ["Add custom MCP server where enabled", f"URL: {mcp}", "Bearer token from Connections"],
         "config": {"url": mcp, "headers": {"Authorization": "Bearer YOUR_TOKEN"}}},
        {"provider": "grok", "label": "Grok", "status": "token_ready",
         "steps": ["Native remote MCP client support is limited", "Create a Grok token for bridges/future use"],
         "config": {"url": mcp, "headers": {"Authorization": "Bearer YOUR_TOKEN"}}},
        {"provider": "gemini", "label": "Gemini", "status": "token_ready",
         "steps": ["Native third-party remote MCP not generally available", "Token ready for bridges; Google OAuth is dashboard-only"],
         "config": {"url": mcp, "headers": {"Authorization": "Bearer YOUR_TOKEN"}}},
    ]})

@app.route("/api/agents", methods=["GET"])
@require_dashboard
def api_list_agents():
    return jsonify(tool_list_agents())

@app.route("/api/agents", methods=["POST"])
@require_dashboard
def api_create_agent():
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(tool_create_agent(name=data.get("name", ""), description=data.get("description", ""), color=data.get("color", "#7c3aed")))

@app.route("/api/memories", methods=["GET"])
@require_dashboard
def api_list_memories():
    return jsonify(tool_recall(query=request.args.get("q", ""), limit=int(request.args.get("limit", 50)), only_shared=False))

@app.route("/api/memories", methods=["POST"])
@require_dashboard
def api_create_memory():
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(tool_remember(content=data.get("content", ""), agent_id=data.get("agent_id"),
        agent_name=data.get("agent_name"), kind=data.get("kind", "fact"),
        tags=data.get("tags") or [], importance=float(data.get("importance", 0.5)),
        shared=bool(data.get("shared", True))))

@app.route("/api/memories/<memory_id>", methods=["DELETE"])
@require_dashboard
def api_delete_memory(memory_id):
    return jsonify(tool_delete_memory(memory_id))

@app.route("/api/context", methods=["GET"])
@require_dashboard
def api_get_context():
    return jsonify(tool_get_shared_context(request.args.get("session_id")))

@app.route("/api/context", methods=["POST"])
@require_dashboard
def api_share_context():
    data = request.get_json(force=True, silent=True) or {}
    return jsonify(tool_share_context(session_name=data.get("session_name", "Untitled Session"),
        context=data.get("context", ""), agent_ids=data.get("agent_ids") or []))

@app.route("/api/stats", methods=["GET"])
@require_dashboard
def api_stats():
    return jsonify(tool_stats())

@app.route("/api/events", methods=["GET"])
@require_dashboard
def api_events():
    conn = get_db()
    rows = conn.execute("SELECT * FROM events ORDER BY created_at DESC LIMIT 30").fetchall()
    events = []
    for r in rows:
        d = row_to_dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        d["created_at"] = iso(d["created_at"])
        events.append(d)
    conn.close()
    return jsonify({"ok": True, "events": events})

@app.route("/api/seed", methods=["POST"])
@require_dashboard
def api_seed():
    agents_data = [
        {"name": "Claude", "description": "Anthropic Claude", "color": "#d97706"},
        {"name": "ChatGPT", "description": "OpenAI ChatGPT", "color": "#10b981"},
        {"name": "Grok", "description": "xAI Grok", "color": "#06b6d4"},
        {"name": "Gemini", "description": "Google Gemini", "color": "#3b82f6"},
    ]
    created = []
    for a in agents_data:
        res = tool_create_agent(**a)
        if res.get("ok"):
            created.append(res["agent"])
    if len(created) < 2:
        return jsonify({"ok": True, "message": "Already seeded", "agents": tool_list_agents()["agents"]})
    samples = [
        (created[0]["id"], "HyperMind shares one memory ledger across Claude, ChatGPT, Cursor, and other MCP clients.", "fact", ["mcp", "share"], 0.9),
        (created[1]["id"] if len(created) > 1 else created[0]["id"], "Use remember to store facts; use recall before answering when prior multi-AI context helps.", "insight", ["usage"], 0.85),
    ]
    for aid, content, kind, tags, imp in samples:
        tool_remember(content=content, agent_id=aid, kind=kind, tags=tags, importance=imp)
    tool_share_context(session_name="Multi-AI Shared Brain",
        context="All connected AIs share this HyperMind ledger. Prefer recall before inventing facts already stored.",
        agent_ids=[c["id"] for c in created])
    return jsonify({"ok": True, "message": "Demo data seeded", "agents": created})

@app.route("/health")
def health():
    return jsonify({"status": "ok", "server": SERVER_NAME, "version": SERVER_VERSION})

init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print("=" * 60)
    print(f"  {SERVER_NAME} v{SERVER_VERSION}")
    print(f"  Dashboard : http://127.0.0.1:{port}/login")
    print(f"  MCP URL   : http://127.0.0.1:{port}/mcp")
    print("=" * 60)
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
