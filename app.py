#!/usr/bin/env python3
"""
HyperMind — Shared memory & context for multiple AIs via remote MCP.

Deploy on Render, connect https://YOUR-APP.onrender.com/mcp as a plugin
in Claude / Cursor / ChatGPT. Every connected AI shares the same ledger.
"""

from flask import Flask, render_template, request, jsonify, Response
from flask_cors import CORS
import sqlite3
import json
import uuid
import time
import os
import re
from datetime import datetime
from pathlib import Path
from functools import wraps
from typing import List, Optional

app = Flask(__name__, static_folder="static", template_folder="templates")

# CORS: allow AI clients (Claude, Cursor, ChatGPT, browsers)
CORS(
    app,
    resources={r"/*": {"origins": "*"}},
    supports_credentials=False,
    allow_headers=["Content-Type", "Authorization", "Accept", "MCP-Protocol-Version", "Mcp-Method", "Mcp-Name"],
    methods=["GET", "POST", "OPTIONS", "DELETE"],
)

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

# On Render with a persistent disk, set DATA_DIR=/var/data (or your mount path)
DATA_DIR = Path(os.environ.get("DATA_DIR", str(Path(__file__).parent / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "hypermind.db"

# Optional bearer token. If set, clients must send: Authorization: Bearer <token>
MCP_API_TOKEN = os.environ.get("MCP_API_TOKEN", "").strip()

SERVER_NAME = "HyperMind"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSION = "2025-11-25"  # widely supported by current clients

print(f"[HyperMind] DB={DB_PATH}  auth={'ON' if MCP_API_TOKEN else 'OFF (open)'}")


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def get_db():
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS agents (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            description TEXT,
            color TEXT DEFAULT '#7c3aed',
            created_at REAL,
            last_active REAL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY,
            agent_id TEXT,
            content TEXT NOT NULL,
            kind TEXT DEFAULT 'fact',
            tags TEXT DEFAULT '[]',
            importance REAL DEFAULT 0.5,
            shared INTEGER DEFAULT 1,
            created_at REAL,
            updated_at REAL,
            FOREIGN KEY (agent_id) REFERENCES agents(id)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS context_sessions (
            id TEXT PRIMARY KEY,
            name TEXT,
            agent_ids TEXT DEFAULT '[]',
            shared_context TEXT DEFAULT '',
            created_at REAL,
            updated_at REAL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY,
            event_type TEXT,
            agent_id TEXT,
            payload TEXT,
            created_at REAL
        )
    """)
    # Default shared agent for MCP clients that don't pass agent_id
    existing = cur.execute("SELECT id FROM agents WHERE name = ?", ("Shared",)).fetchone()
    if not existing:
        ts = time.time()
        cur.execute(
            "INSERT INTO agents (id, name, description, color, created_at, last_active) VALUES (?,?,?,?,?,?)",
            ("shared-default", "Shared", "Default agent for MCP clients", "#7c3aed", ts, ts),
        )
    conn.commit()
    conn.close()


def now() -> float:
    return time.time()


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def log_event(event_type: str, agent_id: str = None, payload: dict = None):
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


def row_to_dict(row) -> dict:
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Core memory tools
# ---------------------------------------------------------------------------

def ensure_agent(agent_id: Optional[str] = None, agent_name: Optional[str] = None) -> str:
    """Resolve agent_id; create by name if needed; fall back to Shared."""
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


def tool_remember(
    content: str,
    agent_id: str = None,
    agent_name: str = None,
    kind: str = "fact",
    tags: List[str] = None,
    importance: float = 0.5,
    shared: bool = True,
) -> dict:
    if not content or not str(content).strip():
        return {"error": "content is required"}
    aid = ensure_agent(agent_id, agent_name)
    conn = get_db()
    agent = conn.execute("SELECT id, name FROM agents WHERE id = ?", (aid,)).fetchone()
    mem_id = str(uuid.uuid4())
    ts = now()
    tags = tags or []
    conn.execute(
        """INSERT INTO memories
           (id, agent_id, content, kind, tags, importance, shared, created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (mem_id, aid, content.strip(), kind, json.dumps(tags),
         max(0.0, min(1.0, float(importance))), 1 if shared else 0, ts, ts),
    )
    conn.execute("UPDATE agents SET last_active = ? WHERE id = ?", (ts, aid))
    conn.commit()
    conn.close()
    log_event("remember", aid, {"memory_id": mem_id, "kind": kind})
    return {
        "ok": True,
        "memory_id": mem_id,
        "agent": agent["name"] if agent else aid,
        "content": content.strip(),
        "kind": kind,
        "tags": tags,
        "importance": importance,
        "shared": shared,
        "created_at": iso(ts),
    }


def tool_recall(
    query: str = "",
    agent_id: str = None,
    kind: str = None,
    limit: int = 10,
    only_shared: bool = True,
) -> dict:
    conn = get_db()
    sql = """
        SELECT m.*, a.name as agent_name
        FROM memories m LEFT JOIN agents a ON m.agent_id = a.id
        WHERE 1=1
    """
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


def tool_list_agents() -> dict:
    conn = get_db()
    rows = conn.execute("SELECT * FROM agents ORDER BY created_at").fetchall()
    agents = []
    for r in rows:
        d = row_to_dict(r)
        d["created_at"] = iso(d["created_at"])
        d["last_active"] = iso(d["last_active"]) if d["last_active"] else None
        d["memory_count"] = conn.execute(
            "SELECT COUNT(*) FROM memories WHERE agent_id = ?", (d["id"],)
        ).fetchone()[0]
        agents.append(d)
    conn.close()
    return {"ok": True, "agents": agents}


def tool_create_agent(name: str, description: str = "", color: str = "#7c3aed") -> dict:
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
    return {
        "ok": True,
        "agent": {
            "id": agent_id,
            "name": name.strip(),
            "description": (description or "").strip(),
            "color": color,
            "created_at": iso(ts),
        },
    }


def tool_share_context(session_name: str, context: str, agent_ids: List[str] = None) -> dict:
    conn = get_db()
    session_id = str(uuid.uuid4())
    ts = now()
    agent_ids = agent_ids or []
    conn.execute(
        """INSERT INTO context_sessions (id, name, agent_ids, shared_context, created_at, updated_at)
           VALUES (?,?,?,?,?,?)""",
        (session_id, session_name, json.dumps(agent_ids), context, ts, ts),
    )
    conn.commit()
    conn.close()
    log_event("share", None, {"session_id": session_id})
    return {
        "ok": True,
        "session_id": session_id,
        "name": session_name,
        "agent_ids": agent_ids,
        "context": context,
    }


def tool_get_shared_context(session_id: str = None) -> dict:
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
    rows = conn.execute(
        "SELECT * FROM context_sessions ORDER BY updated_at DESC LIMIT 20"
    ).fetchall()
    sessions = []
    for r in rows:
        d = row_to_dict(r)
        d["agent_ids"] = json.loads(d["agent_ids"] or "[]")
        d["created_at"] = iso(d["created_at"])
        d["updated_at"] = iso(d["updated_at"])
        sessions.append(d)
    conn.close()
    return {"ok": True, "sessions": sessions}


def tool_stats() -> dict:
    conn = get_db()
    stats = {
        "agents": conn.execute("SELECT COUNT(*) FROM agents").fetchone()[0],
        "memories": conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0],
        "shared_memories": conn.execute("SELECT COUNT(*) FROM memories WHERE shared = 1").fetchone()[0],
        "context_sessions": conn.execute("SELECT COUNT(*) FROM context_sessions").fetchone()[0],
        "events": conn.execute("SELECT COUNT(*) FROM events").fetchone()[0],
    }
    conn.close()
    return {"ok": True, "stats": stats}


def tool_delete_memory(memory_id: str) -> dict:
    conn = get_db()
    cur = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
    conn.commit()
    deleted = cur.rowcount
    conn.close()
    return {"ok": True, "deleted": deleted > 0}


# ---------------------------------------------------------------------------
# MCP tool definitions (what clients discover via tools/list)
# ---------------------------------------------------------------------------

MCP_TOOL_DEFS = [
    {
        "name": "remember",
        "description": (
            "Store a memory, fact, insight, or context into the shared HyperMind ledger. "
            "Any other AI connected to this same HyperMind server can later recall it. "
            "Use this to save important information so other AIs can use it."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "The memory / fact / insight to store",
                },
                "agent_name": {
                    "type": "string",
                    "description": "Optional name of the AI storing this (e.g. Claude, Cursor). Auto-created if new.",
                },
                "kind": {
                    "type": "string",
                    "description": "Type: fact | insight | conversation | context",
                    "default": "fact",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional tags for retrieval",
                },
                "importance": {
                    "type": "number",
                    "description": "0.0 to 1.0 importance score",
                    "default": 0.5,
                },
            },
            "required": ["content"],
        },
    },
    {
        "name": "recall",
        "description": (
            "Search the shared HyperMind memory ledger for relevant memories from ANY connected AI. "
            "Use this before answering when prior context from other AIs might help."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query (keywords)",
                },
                "kind": {
                    "type": "string",
                    "description": "Optional filter: fact | insight | conversation | context",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results (default 10)",
                    "default": 10,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "list_agents",
        "description": "List all AI agents that have contributed to the shared HyperMind ledger.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "share_context",
        "description": (
            "Publish a shared working context session that other connected AIs can read. "
            "Use for multi-AI collaboration goals, constraints, or current hypotheses."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_name": {
                    "type": "string",
                    "description": "Short name for this context session",
                },
                "context": {
                    "type": "string",
                    "description": "The shared context text",
                },
            },
            "required": ["session_name", "context"],
        },
    },
    {
        "name": "get_shared_context",
        "description": "List recent shared context sessions from all connected AIs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {
                    "type": "string",
                    "description": "Optional specific session id",
                },
            },
        },
    },
    {
        "name": "stats",
        "description": "Get HyperMind system statistics (agents, memories, sessions).",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def run_tool(name: str, arguments: dict) -> dict:
    arguments = arguments or {}
    if name == "remember":
        return tool_remember(
            content=arguments.get("content", ""),
            agent_id=arguments.get("agent_id"),
            agent_name=arguments.get("agent_name"),
            kind=arguments.get("kind", "fact"),
            tags=arguments.get("tags") or [],
            importance=float(arguments.get("importance", 0.5)),
            shared=bool(arguments.get("shared", True)),
        )
    if name == "recall":
        return tool_recall(
            query=arguments.get("query", ""),
            agent_id=arguments.get("agent_id"),
            kind=arguments.get("kind"),
            limit=int(arguments.get("limit", 10)),
            only_shared=bool(arguments.get("only_shared", True)),
        )
    if name == "list_agents":
        return tool_list_agents()
    if name == "create_agent":
        return tool_create_agent(
            name=arguments.get("name", ""),
            description=arguments.get("description", ""),
            color=arguments.get("color", "#7c3aed"),
        )
    if name == "share_context":
        return tool_share_context(
            session_name=arguments.get("session_name", "Untitled"),
            context=arguments.get("context", ""),
            agent_ids=arguments.get("agent_ids") or [],
        )
    if name == "get_shared_context":
        return tool_get_shared_context(session_id=arguments.get("session_id"))
    if name == "stats":
        return tool_stats()
    return {"error": f"Unknown tool: {name}"}


def tool_result_to_mcp(result: dict) -> dict:
    """Wrap tool result in MCP tools/call content format."""
    if "error" in result:
        return {
            "content": [{"type": "text", "text": f"Error: {result['error']}"}],
            "isError": True,
        }
    text = json.dumps(result, indent=2, default=str)
    return {
        "content": [{"type": "text", "text": text}],
        "isError": False,
    }


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

def check_auth():
    """If MCP_API_TOKEN is set, require Authorization: Bearer <token>."""
    if not MCP_API_TOKEN:
        return True
    auth = request.headers.get("Authorization", "")
    if auth == f"Bearer {MCP_API_TOKEN}":
        return True
    # Also accept ?token= for simple testing
    if request.args.get("token") == MCP_API_TOKEN:
        return True
    return False


def require_auth(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not check_auth():
            return jsonify({"error": "Unauthorized. Send Authorization: Bearer <MCP_API_TOKEN>"}), 401
        return f(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# MCP Streamable HTTP endpoint  (POST /mcp)
# ---------------------------------------------------------------------------

@app.route("/mcp", methods=["POST", "GET", "OPTIONS"])
def mcp_endpoint():
    """
    Streamable HTTP MCP endpoint.

    Clients (Claude, Cursor, ChatGPT) connect to:
        https://YOUR-APP.onrender.com/mcp

    With optional auth:
        Authorization: Bearer <MCP_API_TOKEN>
    """
    if request.method == "OPTIONS":
        return "", 204

    if request.method == "GET":
        # Stateless server: no long-lived SSE stream required
        return jsonify({
            "error": "Method Not Allowed",
            "message": "HyperMind uses Streamable HTTP. POST JSON-RPC messages to this endpoint.",
            "server": SERVER_NAME,
            "version": SERVER_VERSION,
        }), 405

    if not check_auth():
        return jsonify({
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32001, "message": "Unauthorized. Set Authorization: Bearer <token>"},
        }), 401

    try:
        data = request.get_json(force=True, silent=True) or {}
    except Exception:
        return jsonify({
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32700, "message": "Parse error"},
        }), 400

    # Notifications have no id and expect no response body (or empty 202)
    req_id = data.get("id")
    method = data.get("method", "")
    params = data.get("params") or {}

    # --- initialize (2025-era clients still send this) ---
    if method == "initialize":
        client_version = (params.get("protocolVersion") or PROTOCOL_VERSION)
        result = {
            "protocolVersion": client_version if client_version.startswith("202") else PROTOCOL_VERSION,
            "capabilities": {
                "tools": {"listChanged": False},
            },
            "serverInfo": {
                "name": SERVER_NAME,
                "version": SERVER_VERSION,
            },
            "instructions": (
                "HyperMind is a shared memory layer for multiple AIs. "
                "Use 'remember' to store knowledge other AIs can use. "
                "Use 'recall' to search what any connected AI has stored. "
                "All clients connected to this same server share one ledger."
            ),
        }
        return jsonify({"jsonrpc": "2.0", "id": req_id, "result": result})

    # --- notifications (no response needed) ---
    if method.startswith("notifications/") or method == "initialized":
        return "", 202

    # --- ping ---
    if method == "ping":
        return jsonify({"jsonrpc": "2.0", "id": req_id, "result": {}})

    # --- tools/list ---
    if method == "tools/list":
        return jsonify({
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": MCP_TOOL_DEFS},
        })

    # --- tools/call ---
    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            raw = run_tool(tool_name, arguments)
            result = tool_result_to_mcp(raw)
        except Exception as e:
            result = {
                "content": [{"type": "text", "text": f"Internal error: {e}"}],
                "isError": True,
            }
        return jsonify({"jsonrpc": "2.0", "id": req_id, "result": result})

    # --- direct tool methods (convenience / older style) ---
    direct_tools = {
        "remember", "recall", "list_agents", "create_agent",
        "share_context", "get_shared_context", "stats",
    }
    if method in direct_tools:
        try:
            raw = run_tool(method, params)
            # For direct calls return both raw and MCP content shape
            if request.args.get("format") == "raw" or "tools/call" not in (request.headers.get("Mcp-Method") or ""):
                if "error" in raw:
                    return jsonify({
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32000, "message": raw["error"]},
                    })
                return jsonify({"jsonrpc": "2.0", "id": req_id, "result": raw})
            return jsonify({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": tool_result_to_mcp(raw),
            })
        except Exception as e:
            return jsonify({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32603, "message": str(e)},
            })

    return jsonify({
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    })


# ---------------------------------------------------------------------------
# REST API (dashboard)
# ---------------------------------------------------------------------------

@app.route("/api/agents", methods=["GET"])
def api_list_agents():
    return jsonify(tool_list_agents())


@app.route("/api/agents", methods=["POST"])
def api_create_agent():
    data = request.get_json() or {}
    return jsonify(tool_create_agent(
        name=data.get("name", ""),
        description=data.get("description", ""),
        color=data.get("color", "#7c3aed"),
    ))


@app.route("/api/memories", methods=["GET"])
def api_list_memories():
    return jsonify(tool_recall(
        query=request.args.get("q", ""),
        kind=request.args.get("kind"),
        limit=int(request.args.get("limit", 50)),
        only_shared=False,
    ))


@app.route("/api/memories", methods=["POST"])
def api_create_memory():
    data = request.get_json() or {}
    return jsonify(tool_remember(
        content=data.get("content", ""),
        agent_id=data.get("agent_id"),
        agent_name=data.get("agent_name"),
        kind=data.get("kind", "fact"),
        tags=data.get("tags") or [],
        importance=float(data.get("importance", 0.5)),
        shared=bool(data.get("shared", True)),
    ))


@app.route("/api/memories/<memory_id>", methods=["DELETE"])
def api_delete_memory(memory_id):
    return jsonify(tool_delete_memory(memory_id))


@app.route("/api/context", methods=["GET"])
def api_get_context():
    return jsonify(tool_get_shared_context(request.args.get("session_id")))


@app.route("/api/context", methods=["POST"])
def api_share_context():
    data = request.get_json() or {}
    return jsonify(tool_share_context(
        session_name=data.get("session_name", "Untitled Session"),
        context=data.get("context", ""),
        agent_ids=data.get("agent_ids") or [],
    ))


@app.route("/api/stats", methods=["GET"])
def api_stats():
    return jsonify(tool_stats())


@app.route("/api/events", methods=["GET"])
def api_events():
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM events ORDER BY created_at DESC LIMIT 30"
    ).fetchall()
    events = []
    for r in rows:
        d = row_to_dict(r)
        d["payload"] = json.loads(d["payload"] or "{}")
        d["created_at"] = iso(d["created_at"])
        events.append(d)
    conn.close()
    return jsonify({"ok": True, "events": events})


@app.route("/api/seed", methods=["POST"])
def api_seed():
    agents_data = [
        {"name": "Atlas", "description": "Knowledge & research agent", "color": "#7c3aed"},
        {"name": "Nova", "description": "Creative & ideation agent", "color": "#06b6d4"},
        {"name": "Cipher", "description": "Code & systems agent", "color": "#10b981"},
    ]
    created = []
    for a in agents_data:
        res = tool_create_agent(**a)
        if res.get("ok"):
            created.append(res["agent"])
    if len(created) < 3:
        return jsonify({"ok": True, "message": "Already seeded", "agents": tool_list_agents()["agents"]})

    atlas, nova, cipher = created[0]["id"], created[1]["id"], created[2]["id"]
    samples = [
        (atlas, "HyperMind uses MCP so multiple AIs share one durable memory ledger.", "fact", ["mcp"], 0.9),
        (atlas, "Any AI connected to the same HyperMind /mcp URL can remember and recall.", "fact", ["share"], 0.9),
        (nova, "Good shared context includes goals, constraints, and current hypotheses.", "insight", ["context"], 0.7),
        (nova, "Agents collaborate by writing insights others later recall.", "insight", ["collab"], 0.75),
        (cipher, "Deploy HyperMind on Render and connect the /mcp URL in Claude, Cursor, ChatGPT.", "fact", ["deploy"], 0.85),
        (cipher, "JSON-RPC 2.0 over Streamable HTTP is the remote MCP transport.", "fact", ["mcp"], 0.85),
    ]
    for aid, content, kind, tags, imp in samples:
        tool_remember(content=content, agent_id=aid, kind=kind, tags=tags, importance=imp)
    tool_share_context(
        session_name="HyperMind Core",
        context="We are running HyperMind as a shared memory MCP server. All connected AIs share one ledger.",
        agent_ids=[atlas, nova, cipher],
    )
    return jsonify({"ok": True, "message": "Demo data seeded", "agents": created})


@app.route("/health")
def health():
    return jsonify({"status": "ok", "server": SERVER_NAME, "version": SERVER_VERSION})


@app.route("/")
def index():
    return render_template("index.html")


# ---------------------------------------------------------------------------
# Boot
# ---------------------------------------------------------------------------

init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print("=" * 60)
    print(f"  {SERVER_NAME} v{SERVER_VERSION}")
    print(f"  Dashboard : http://127.0.0.1:{port}")
    print(f"  MCP URL   : http://127.0.0.1:{port}/mcp")
    print(f"  Auth      : {'Bearer token required' if MCP_API_TOKEN else 'Open (set MCP_API_TOKEN to lock)'}")
    print("=" * 60)
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
