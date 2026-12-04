/* HyperMind Frontend */

const API = {
  async get(path) {
    const r = await fetch(path, { credentials: "same-origin" });
    return r.json();
  },
  async post(path, body) {
    const r = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(body),
    });
    return r.json();
  },
  async del(path) {
    const r = await fetch(path, { method: "DELETE", credentials: "same-origin" });
    return r.json();
  },
  async mcp(payload) {
    const r = await fetch("/mcp", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(payload),
    });
    return r.json();
  },
};

function toast(msg, type = "success") {
  const el = document.getElementById("toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `toast show ${type}`;
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove("show"), 2800);
}

const TITLES = {
  dashboard: "Overview",
  agents: "Agents",
  memories: "Memories",
  context: "Sessions",
  connections: "Connections",
  mcp: "MCP Console",
};

const SUBTITLES = {
  dashboard: "Shared ledger status",
  agents: "Register and inspect contributors",
  memories: "Store and search the shared ledger",
  context: "Multi-agent working sessions",
  connections: "Tokens & setup for Claude, ChatGPT, Grok, Gemini, Cursor",
  mcp: "Test JSON-RPC tools against /mcp",
};

document.querySelectorAll(".nav-item").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    btn.classList.add("active");
    const view = btn.dataset.view;
    const viewEl = document.getElementById(`view-${view}`);
    if (viewEl) viewEl.classList.add("active");
    const titleEl = document.getElementById("view-title");
    const subEl = document.getElementById("view-sub");
    if (titleEl) titleEl.textContent = TITLES[view] || view;
    if (subEl) subEl.textContent = SUBTITLES[view] || "";
    loadView(view);
  });
});

function loadView(view) {
  if (view === "dashboard") loadDashboard();
  else if (view === "agents") loadAgents();
  else if (view === "memories") loadMemories();
  else if (view === "context") loadContext();
  else if (view === "connections") loadConnections();
}

function esc(str) {
  if (str == null) return "";
  const d = document.createElement("div");
  d.textContent = String(str);
  return d.innerHTML;
}

function setText(id, value) {
  const el = document.getElementById(id);
  if (el) el.textContent = value;
}

async function loadDashboard() {
  const [statsRes, agentsRes, eventsRes] = await Promise.all([
    API.get("/api/stats"),
    API.get("/api/agents"),
    API.get("/api/events"),
  ]);
  const s = statsRes.stats || {};
  setText("stat-agents", s.agents ?? 0);
  setText("stat-memories", s.memories ?? 0);
  setText("stat-shared", s.shared_memories ?? 0);
  setText("stat-sessions", s.context_sessions ?? 0);
  const agentsEl = document.getElementById("dashboard-agents");
  const agents = agentsRes.agents || [];
  if (agentsEl) {
    if (!agents.length) agentsEl.innerHTML = `<div class="empty">No agents yet. Seed demo data or create one.</div>`;
    else agentsEl.innerHTML = agents.map((a) => `<div class="agent-row"><div class="agent-dot" style="background:${a.color || "#7c3aed"}"></div><div class="agent-name">${esc(a.name)}</div><div class="agent-meta">${a.memory_count ?? 0} memories</div></div>`).join("");
  }
  const eventsEl = document.getElementById("dashboard-events");
  const events = eventsRes.events || [];
  if (eventsEl) {
    if (!events.length) eventsEl.innerHTML = `<div class="empty">No activity yet.</div>`;
    else eventsEl.innerHTML = events.slice(0, 12).map((e) => {
      let detail = e.event_type || "";
      if (e.event_type === "remember") detail = "stored memory";
      else if (e.event_type === "recall") detail = `query: "${e.payload?.query || ""}"`;
      else if (e.event_type === "share") detail = "session shared";
      else if (e.event_type === "join") detail = `agent joined: ${e.payload?.name || ""}`;
      return `<div class="event-row"><span class="event-type ${e.event_type || ""}">${esc(e.event_type || "event")}</span><span class="event-detail">${esc(detail)}</span><span class="event-time">${(e.created_at || "").slice(11) || ""}</span></div>`;
    }).join("");
  }
}

async function loadAgents() {
  const res = await API.get("/api/agents");
  const agents = res.agents || [];
  const el = document.getElementById("agents-list");
  if (!el) return;
  if (!agents.length) { el.innerHTML = `<div class="empty">No agents registered yet.</div>`; return; }
  el.innerHTML = agents.map((a) => `<div class="agent-card"><div class="agent-card-header"><div class="agent-avatar" style="background:${a.color || "#7c3aed"}">${(a.name || "?")[0].toUpperCase()}</div><div><div class="agent-card-name">${esc(a.name)}</div><div class="agent-card-desc">${esc(a.description || "No description")}</div></div></div><div class="agent-card-stats"><div class="agent-card-stat"><strong>${a.memory_count ?? 0}</strong> memories</div><div class="agent-card-stat">Active ${a.last_active ? a.last_active.slice(0, 16) : "—"}</div></div></div>`).join("");
}

const formAgent = document.getElementById("form-agent");
if (formAgent) {
  formAgent.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = document.getElementById("agent-name").value.trim();
    const description = document.getElementById("agent-desc").value.trim();
    const color = document.getElementById("agent-color").value;
    const res = await API.post("/api/agents", { name, description, color });
    if (res.ok) { toast(`Agent "${name}" created`); e.target.reset(); document.getElementById("agent-color").value = "#7c3aed"; loadAgents(); }
    else toast(res.error || "Failed", "error");
  });
}

async function populateAgentSelects() {
  const res = await API.get("/api/agents");
  const agents = res.agents || [];
  const sel = document.getElementById("mem-agent");
  if (sel) {
    const current = sel.value;
    sel.innerHTML = `<option value="">Select agent…</option>` + agents.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("");
    if (current) sel.value = current;
  }
  const ctxEl = document.getElementById("ctx-agents");
  if (ctxEl) {
    ctxEl.innerHTML = agents.map((a) => `<label class="agent-check"><input type="checkbox" name="ctx-agent" value="${a.id}" /><span style="color:${a.color || "#7c3aed"}">●</span> ${esc(a.name)}</label>`).join("");
  }
}

async function loadMemories(query = "") {
  await populateAgentSelects();
  const res = await API.get(`/api/memories?q=${encodeURIComponent(query)}&limit=50`);
  const memories = res.memories || [];
  const el = document.getElementById("memories-list");
  if (!el) return;
  if (!memories.length) { el.innerHTML = `<div class="empty">${query ? "No matching memories." : "No memories yet."}</div>`; return; }
  el.innerHTML = memories.map((m) => `<div class="memory-item" data-id="${m.id}"><div class="memory-top"><span class="memory-agent">${esc(m.agent_name || "unknown")}</span><span class="memory-kind">${esc(m.kind || "fact")}</span><span class="memory-importance">★ ${m.importance ?? 0.5}</span></div><div class="memory-content">${esc(m.content)}</div><div class="memory-footer"><div class="memory-tags">${(m.tags || []).map((t) => `<span class="tag">${esc(t)}</span>`).join("")}${m.shared ? "" : '<span class="tag">private</span>'}</div><div style="display:flex;align-items:center;gap:10px"><span class="memory-time">${esc(m.created_at || "")}</span><button class="btn btn-danger" onclick="deleteMemory('${m.id}')">Delete</button></div></div></div>`).join("");
}

async function deleteMemory(id) {
  const res = await API.del(`/api/memories/${id}`);
  if (res.ok) { toast("Memory deleted"); loadMemories(document.getElementById("mem-search")?.value || ""); }
  else toast(res.error || "Delete failed", "error");
}

const formMemory = document.getElementById("form-memory");
if (formMemory) {
  formMemory.addEventListener("submit", async (e) => {
    e.preventDefault();
    const agent_id = document.getElementById("mem-agent").value;
    const content = document.getElementById("mem-content").value.trim();
    const kind = document.getElementById("mem-kind").value;
    const importance = parseFloat(document.getElementById("mem-importance").value) || 0.5;
    const tags = document.getElementById("mem-tags").value.split(",").map((t) => t.trim()).filter(Boolean);
    const shared = document.getElementById("mem-shared").checked;
    if (!agent_id) { toast("Select an agent", "error"); return; }
    const res = await API.post("/api/memories", { agent_id, content, kind, tags, importance, shared });
    if (res.ok) { toast("Memory stored"); document.getElementById("mem-content").value = ""; document.getElementById("mem-tags").value = ""; loadMemories(); }
    else toast(res.error || "Failed", "error");
  });
}

const btnSearch = document.getElementById("btn-search");
if (btnSearch) btnSearch.addEventListener("click", () => loadMemories(document.getElementById("mem-search").value));
const memSearch = document.getElementById("mem-search");
if (memSearch) memSearch.addEventListener("keydown", (e) => { if (e.key === "Enter") loadMemories(e.target.value); });

async function loadContext() {
  await populateAgentSelects();
  const res = await API.get("/api/context");
  const sessions = res.sessions || [];
  const el = document.getElementById("sessions-list");
  if (!el) return;
  if (!sessions.length) { el.innerHTML = `<div class="empty">No context sessions yet.</div>`; return; }
  const agentsRes = await API.get("/api/agents");
  const agentMap = {};
  (agentsRes.agents || []).forEach((a) => (agentMap[a.id] = a.name));
  el.innerHTML = sessions.map((s) => {
    const names = (s.agent_ids || []).map((id) => agentMap[id] || id.slice(0, 8)).join(", ");
    return `<div class="session-item"><div class="session-name">${esc(s.name)}</div><div class="session-context">${esc(s.shared_context)}</div><div class="session-meta">Agents: ${esc(names)} · ${esc(s.created_at || "")}</div></div>`;
  }).join("");
}

const formContext = document.getElementById("form-context");
if (formContext) {
  formContext.addEventListener("submit", async (e) => {
    e.preventDefault();
    const session_name = document.getElementById("ctx-name").value.trim();
    const context = document.getElementById("ctx-content").value.trim();
    const agent_ids = [...document.querySelectorAll('input[name="ctx-agent"]:checked')].map((c) => c.value);
    if (!agent_ids.length) { toast("Select at least one agent", "error"); return; }
    const res = await API.post("/api/context", { session_name, agent_ids, context });
    if (res.ok) { toast("Context session created"); e.target.reset(); loadContext(); }
    else toast(res.error || "Failed", "error");
  });
}

let lastMcpUrl = "";

async function loadConnections() {
  const [tokRes, guideRes] = await Promise.all([API.get("/api/tokens"), API.get("/api/connection-guides")]);
  lastMcpUrl = guideRes.mcp_url || "";
  const list = document.getElementById("tokens-list");
  const tokens = (tokRes.tokens || []).filter((t) => !t.revoked);
  if (list) {
    if (!tokens.length) list.innerHTML = `<div class="empty">No tokens yet. Generate one for Claude, Cursor, ChatGPT, Grok, or Gemini.</div>`;
    else {
      list.innerHTML = tokens.map((t) => `<div class="agent-row"><div class="agent-name">${esc(t.name)} <span class="memory-kind">${esc(t.provider)}</span></div><div class="agent-meta">${esc(t.token_prefix)} · ${esc(t.created_at || "")}</div><button class="btn btn-danger" data-revoke="${t.id}">Revoke</button></div>`).join("");
      list.querySelectorAll("[data-revoke]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const res = await API.del(`/api/tokens/${btn.dataset.revoke}`);
          if (res.ok) { toast("Token revoked"); loadConnections(); } else toast("Revoke failed", "error");
        });
      });
    }
  }
  const guidesEl = document.getElementById("guides-list");
  if (guidesEl) {
    const guides = guideRes.guides || [];
    guidesEl.innerHTML = guides.map((g) => {
      const status = g.status === "supported" ? `<span class="memory-agent">supported</span>` : g.status === "partial" ? `<span class="tag">partial</span>` : `<span class="tag">token ready</span>`;
      const steps = (g.steps || []).map((s) => `<li style="margin:4px 0 4px 18px">${esc(s)}</li>`).join("");
      const cfg = g.config ? `<pre class="console-out" style="min-height:auto;max-height:180px;margin:10px 20px 16px">${esc(JSON.stringify(g.config, null, 2))}</pre>` : "";
      return `<div class="session-item"><div class="session-name">${esc(g.label)} ${status}</div><ol style="color:var(--text-muted);font-size:13px;padding:0">${steps}</ol>${cfg}</div>`;
    }).join("");
  }
}

const formToken = document.getElementById("form-token");
if (formToken) {
  formToken.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = document.getElementById("token-name").value.trim();
    const provider = document.getElementById("token-provider").value;
    const res = await API.post("/api/tokens", { name, provider });
    if (res.ok && res.secret) {
      const box = document.getElementById("token-secret-box");
      const secretEl = document.getElementById("token-secret");
      if (box) box.style.display = "block";
      if (secretEl) secretEl.textContent = res.secret;
      lastMcpUrl = res.mcp_url || lastMcpUrl;
      toast("Token created — copy it now");
      e.target.reset();
      loadConnections();
    } else toast(res.error || "Failed to create token", "error");
  });
}

const btnCopyToken = document.getElementById("btn-copy-token");
if (btnCopyToken) btnCopyToken.addEventListener("click", async () => {
  const t = document.getElementById("token-secret")?.textContent || "";
  if (t) { await navigator.clipboard.writeText(t); toast("Token copied"); }
});
const btnCopyMcp = document.getElementById("btn-copy-mcp");
if (btnCopyMcp) btnCopyMcp.addEventListener("click", async () => {
  if (lastMcpUrl) { await navigator.clipboard.writeText(lastMcpUrl); toast("MCP URL copied"); }
});

const MCP_SAMPLES = {
  "tools/list": { jsonrpc: "2.0", id: 1, method: "tools/list", params: {} },
  list_agents: { jsonrpc: "2.0", id: 2, method: "list_agents", params: {} },
  stats: { jsonrpc: "2.0", id: 3, method: "stats", params: {} },
  recall: { jsonrpc: "2.0", id: 4, method: "recall", params: { query: "MCP protocol", limit: 5 } },
  remember: { jsonrpc: "2.0", id: 5, method: "remember", params: { agent_id: "REPLACE_WITH_AGENT_ID", content: "Stored via MCP.", kind: "fact", tags: ["mcp"], importance: 0.7, shared: true } },
};

document.querySelectorAll(".pill-btn, .mcp-tool-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const tool = btn.dataset.tool;
    let sample = structuredClone(MCP_SAMPLES[tool] || MCP_SAMPLES["tools/list"]);
    if (tool === "remember") {
      const res = await API.get("/api/agents");
      const agents = res.agents || [];
      if (agents.length) sample.params.agent_id = agents[0].id;
    }
    const reqEl = document.getElementById("mcp-request");
    if (reqEl) reqEl.value = JSON.stringify(sample, null, 2);
  });
});

const btnMcpSend = document.getElementById("btn-mcp-send");
if (btnMcpSend) {
  btnMcpSend.addEventListener("click", async () => {
    const raw = document.getElementById("mcp-request").value;
    let payload;
    try { payload = JSON.parse(raw); } catch { toast("Invalid JSON", "error"); return; }
    const res = await API.mcp(payload);
    const out = document.getElementById("mcp-response");
    if (out) out.textContent = JSON.stringify(res, null, 2);
  });
}

const btnSeed = document.getElementById("btn-seed");
if (btnSeed) btnSeed.addEventListener("click", async () => {
  const res = await API.post("/api/seed", {});
  if (res.ok) { toast(res.message || "Demo data seeded"); loadDashboard(); }
  else toast("Seed failed", "error");
});

const btnRefresh = document.getElementById("btn-refresh");
if (btnRefresh) btnRefresh.addEventListener("click", () => {
  const active = document.querySelector(".nav-item.active");
  loadView(active?.dataset.view || "dashboard");
  toast("Refreshed");
});

const btnLogout = document.getElementById("btn-logout");
if (btnLogout) btnLogout.addEventListener("click", async () => {
  try { await API.post("/api/auth/logout", {}); } catch (_) {}
  window.location.href = "/login";
});

loadDashboard();
