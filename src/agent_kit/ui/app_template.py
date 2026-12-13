"""Self-Contained Single-File HTML/CSS/JS Application for Agent Kit Mission Control.

Runs identically on TWO surfaces with zero external CDN dependencies (strict CSP-safe):
1. Native Antigravity MCP App (`ui://ak-mission-control/dashboard.html`, SEP-1865 JSON-RPC postMessage bridge)
2. Standalone Real-Time Browser Dashboard (`ak ui`, HTTP REST + Server-Sent Events)
"""

from __future__ import annotations

MISSION_CONTROL_HTML = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="ak-csrf" content="__AK_CSRF_TOKEN__" />
<title>Agent Kit Mission Control</title>
<style>
  :root {
    --bg-primary: var(--color-background-primary, #0f1117);
    --bg-secondary: var(--color-background-secondary, #171a23);
    --bg-tertiary: var(--color-background-tertiary, #202432);
    --fg-primary: var(--color-text-primary, #e6e9f2);
    --fg-secondary: var(--color-text-secondary, #9aa3b8);
    --border-col: var(--color-border-primary, #2b3145);
    --accent: var(--color-background-info, #4f8cff);
    --ok: var(--color-text-success, #2dd4bf);
    --warn: var(--color-text-warning, #f59e0b);
    --err: var(--color-text-danger, #f87171);
    --font: var(--font-sans, system-ui, -apple-system, Segoe UI, Roboto, sans-serif);
  }
  html.light {
    --bg-primary: var(--color-background-primary, #f8fafc);
    --bg-secondary: var(--color-background-secondary, #ffffff);
    --bg-tertiary: var(--color-background-tertiary, #f1f5f9);
    --fg-primary: var(--color-text-primary, #0f172a);
    --fg-secondary: var(--color-text-secondary, #475569);
    --border-col: var(--color-border-primary, #cbd5e1);
    --accent: var(--color-background-info, #2563eb);
    --ok: var(--color-text-success, #0d9488);
    --warn: var(--color-text-warning, #d97706);
    --err: var(--color-text-danger, #dc2626);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 0;
    background: var(--bg-primary);
    color: var(--fg-primary);
    font-family: var(--font);
    font-size: 13px;
    line-height: 1.45;
  }
  .topbar {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 8px; padding: 10px 14px;
    background: var(--bg-secondary);
    border-bottom: 1px solid var(--border-col);
    position: sticky; top: 0; z-index: 20;
  }
  .brand { font-weight: 700; font-size: 14px; display: flex; align-items: center; gap: 8px; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--ok); display: inline-block; }
  .controls { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
  select, input, button {
    background: var(--bg-tertiary);
    color: var(--fg-primary);
    border: 1px solid var(--border-col);
    border-radius: 6px;
    padding: 5px 9px;
    font-size: 12px;
    font-family: inherit;
  }
  button { cursor: pointer; font-weight: 500; transition: opacity 0.15s; }
  button:hover { opacity: 0.88; }
  button.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
  button.ok { background: #0f766e; color: #fff; border-color: #0f766e; }
  button.danger { background: #b91c1c; color: #fff; border-color: #b91c1c; }
  .tabs {
    display: flex; gap: 4px; padding: 8px 14px 0;
    border-bottom: 1px solid var(--border-col);
    background: var(--bg-secondary);
    overflow-x: auto;
  }
  .tab {
    padding: 7px 12px; border-radius: 6px 6px 0 0;
    border: 1px solid transparent; border-bottom: none;
    background: transparent; color: var(--fg-secondary);
    font-weight: 600; cursor: pointer; white-space: nowrap;
  }
  .tab.active {
    background: var(--bg-primary);
    color: var(--fg-primary);
    border-color: var(--border-col);
  }
  .badge-count {
    font-size: 11px; padding: 1px 6px; border-radius: 10px;
    background: var(--bg-tertiary); margin-left: 4px;
  }
  .container { padding: 14px; max-width: 1400px; margin: 0 auto; }
  .grid-dag {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 10px;
  }
  .card {
    background: var(--bg-secondary);
    border: 1px solid var(--border-col);
    border-radius: 8px;
    padding: 11px 12px;
  }
  .node-card { position: relative; border-left: 4px solid var(--border-col); }
  .node-pass { border-left-color: var(--ok); }
  .node-running, .node-pending { border-left-color: var(--warn); }
  .node-fix_required, .node-evidence_required, .node-blocked { border-left-color: var(--err); }
  .node-not_required { opacity: 0.52; }
  .row-between { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
  .pill {
    font-size: 11px; font-family: ui-monospace, Consolas, monospace;
    padding: 2px 6px; border-radius: 4px;
    border: 1px solid var(--border-col);
    background: var(--bg-tertiary);
    text-transform: uppercase;
  }
  .pill-pass { color: var(--ok); border-color: var(--ok); }
  .pill-fix_required, .pill-FAIL, .pill-P0, .pill-P1 { color: var(--err); border-color: var(--err); }
  .pill-running, .pill-pending, .pill-DIAGNOSTIC, .pill-P2 { color: var(--warn); border-color: var(--warn); }
  .mono { font-family: ui-monospace, Consolas, monospace; font-size: 12px; }
  .muted { color: var(--fg-secondary); font-size: 12px; }
  .split-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border-col); vertical-align: top; }
  th { color: var(--fg-secondary); font-weight: 600; }
  pre {
    background: var(--bg-tertiary); padding: 9px; border-radius: 6px;
    border: 1px solid var(--border-col); overflow-x: auto;
    font-size: 12px; white-space: pre-wrap; margin: 6px 0 0;
  }
  .bar-bg { width: 100%; height: 6px; background: var(--bg-tertiary); border-radius: 4px; overflow: hidden; margin-top: 4px; }
  .bar-fill { height: 100%; background: var(--accent); }
  .file-link { color: var(--accent); cursor: pointer; text-decoration: underline; }
  .hidden { display: none !important; }
</style>
</head>
<body>
  <div class="topbar">
    <div class="brand">
      <span class="dot" id="conn-dot"></span>
      <span>Agent Kit Mission Control</span>
      <span class="pill" id="surface-pill">INIT</span>
    </div>
    <div class="controls">
      <select id="project-select" onchange="onProjectChange()" title="Chọn dự án"></select>
      <select id="task-select" onchange="onTaskChange()" title="Chọn task"></select>
      <button onclick="refreshState()">Làm mới</button>
    </div>
  </div>

  <div class="tabs">
    <button class="tab active" id="tab-btn-dag" onclick="switchTab('dag')">
      1. Sơ đồ DAG 3-Tier
    </button>
    <button class="tab" id="tab-btn-gates" onclick="switchTab('gates')">
      2. Review & Test Gates <span class="badge-count" id="badge-findings">0</span>
    </button>
    <button class="tab" id="tab-btn-learn" onclick="switchTab('learn')">
      3. Learning Hub <span class="badge-count" id="badge-learn">0</span>
    </button>
  </div>

  <div class="container">
    <!-- TAB 1: LIVE 3-TIER DAG -->
    <div id="view-dag">
      <div id="task-header" class="card" style="margin-bottom: 12px;"></div>
      <div id="dag-nodes" class="grid-dag"></div>

      <div class="split-2" style="margin-top: 12px;">
        <div class="card">
          <div class="row-between" style="margin-bottom: 6px;">
            <strong>Parallel Specialist Subagents</strong>
            <span class="muted">Antigravity run_workflow</span>
          </div>
          <div id="specialists-box"></div>
        </div>
        <div class="card">
          <div class="row-between" style="margin-bottom: 6px;">
            <strong>Live Event & Firewall Stream</strong>
            <span class="muted">.ai/events.jsonl</span>
          </div>
          <div id="events-box"></div>
        </div>
      </div>
    </div>

    <!-- TAB 2: TEST & REVIEW GATE INSPECTOR -->
    <div id="view-gates" class="hidden">
      <div class="split-2">
        <div class="card">
          <strong>Cổng 1: Deterministic Test Lanes (ak verify)</strong>
          <p class="muted" style="margin: 4px 0 8px;">Phải PASS thực chất trước khi mở cổng Specialist Review.</p>
          <div id="verify-table"></div>
          <div style="margin-top: 12px;">
            <strong>Chữ ký băm SHA-256 File đã Review (Cổng 3)</strong>
            <div id="hashes-table" style="margin-top: 6px;"></div>
          </div>
        </div>
        <div class="card">
          <div class="row-between" style="margin-bottom: 8px;">
            <strong>Cổng 2 & 3: Review Findings (P0 – P3)</strong>
            <select id="finding-filter" onchange="renderGates()">
              <option value="all">Tất cả mức độ</option>
              <option value="blocking">Chỉ P0 / P1 đang mở</option>
              <option value="open">Tất cả đang mở</option>
            </select>
          </div>
          <div id="findings-table"></div>
        </div>
      </div>
    </div>

    <!-- TAB 3: INTERACTIVE LEARNING HUB -->
    <div id="view-learn" class="hidden">
      <div class="card" style="margin-bottom: 12px;">
        <div class="row-between">
          <strong>Hàng đợi Đề xuất Học hỏi & Tự sinh SKILL.md</strong>
          <div class="controls">
            <button class="ok" data-approve-all="true">Duyệt tất cả</button>
            <button class="danger" onclick="rollbackMemory()">Rollback Snapshot gần nhất</button>
          </div>
        </div>
        <div id="proposals-box" style="margin-top: 8px;"></div>
      </div>

      <div class="card" style="margin-bottom: 12px;">
        <strong>Tìm kiếm Kho Ký ức Lịch sử (SQLite FTS5 — 0 Idle Tokens)</strong>
        <div class="controls" style="margin-top: 6px;">
          <input id="fts-input" type="text" placeholder="Nhập từ khóa (vd: MERGE, utf8, sqlfluff, N+1)..." style="flex:1; min-width:200px;" onkeydown="if(event.key==='Enter')searchMemory()" />
          <button class="primary" onclick="searchMemory()">Tìm FTS5</button>
        </div>
        <div id="fts-results" style="margin-top: 8px;"></div>
      </div>

      <div class="split-2">
        <div class="card">
          <div class="row-between">
            <strong>Global Operator Profile (USER.md)</strong>
            <span class="mono muted" id="user-budget-label"></span>
          </div>
          <div class="bar-bg"><div class="bar-fill" id="user-budget-bar"></div></div>
          <pre id="user-md-box"></pre>
        </div>
        <div class="card">
          <div class="row-between">
            <strong>Project Semantic Memory (PROJECT_MEMORY.md)</strong>
            <span class="mono muted" id="proj-budget-label"></span>
          </div>
          <div class="bar-bg"><div class="bar-fill" id="proj-budget-bar"></div></div>
          <pre id="proj-md-box"></pre>
        </div>
      </div>
    </div>
  </div>

<script>
  let STATE = null;
  let ACTIVE_TAB = "dag";
  let SELECTED_REPO = "";
  let SELECTED_TASK = "";
  const IS_HTTP_SERVER = window.location.protocol === "http:" || window.location.protocol === "https:";
  const IS_MCP_APP = !IS_HTTP_SERVER && window.parent && window.parent !== window;

  // --- JSON-RPC postMessage Bridge for Native Antigravity MCP App (SEP-1865) ---
  let rpcNextId = 1;
  const pendingRpc = new Map();

  function applyTheme(ctx) {
    if (!ctx) return;
    if (ctx.theme === "light") document.documentElement.classList.add("light");
    else if (ctx.theme === "dark") document.documentElement.classList.remove("light");
    if (ctx.styles && ctx.styles.variables) {
      for (const [k, v] of Object.entries(ctx.styles.variables)) {
        if (k.startsWith("--") && v) document.documentElement.style.setProperty(k, String(v));
      }
    }
  }

  function sendRpcRequest(method, params) {
    return new Promise((resolve, reject) => {
      const id = rpcNextId++;
      pendingRpc.set(id, { resolve, reject });
      window.parent.postMessage({ jsonrpc: "2.0", id, method, params }, "*");
      setTimeout(() => {
        if (pendingRpc.has(id)) {
          pendingRpc.delete(id);
          reject(new Error("RPC timeout: " + method));
        }
      }, 15000);
    });
  }

  function sendRpcNotification(method, params) {
    window.parent.postMessage({ jsonrpc: "2.0", method, params }, "*");
  }

  if (IS_MCP_APP) {
    document.getElementById("surface-pill").textContent = "ANTIGRAVITY PANE";
    window.addEventListener("message", (ev) => {
      if (ev.source !== window.parent) return;
      const msg = ev.data;
      if (!msg || msg.jsonrpc !== "2.0") return;
      if (msg.id !== undefined && (msg.result !== undefined || msg.error !== undefined)) {
        const waiter = pendingRpc.get(msg.id);
        if (waiter) {
          pendingRpc.delete(msg.id);
          if (msg.error) waiter.reject(msg.error);
          else waiter.resolve(msg.result);
        }
        return;
      }
      if (msg.method === "ping" && msg.id !== undefined) {
        window.parent.postMessage({ jsonrpc: "2.0", id: msg.id, result: {} }, "*");
        return;
      }
      if (msg.method === "ui/notifications/tool-result") {
        const sc = msg.params && msg.params.structuredContent;
        if (sc) updateState(sc);
      } else if (msg.method === "ui/notifications/host-context-changed") {
        applyTheme(msg.params);
      }
    });

    (async () => {
      try {
        const initRes = await sendRpcRequest("ui/initialize", {
          protocolVersion: "2026-01-26",
          appInfo: { name: "Agent Kit Mission Control", version: "1.0.0" },
          appCapabilities: {}
        });
        if (initRes && initRes.hostContext) applyTheme(initRes.hostContext);
        sendRpcNotification("ui/notifications/initialized", {});
        await refreshState();
      } catch (e) {
        console.warn("MCP handshake fallback:", e);
      }
    })();
  } else {
    document.getElementById("surface-pill").textContent = "WEB LIVE SSE";
    refreshState();
    if (typeof EventSource !== "undefined") {
      const es = new EventSource("/api/events/stream");
      es.onmessage = () => refreshState();
      es.onerror = () => { document.getElementById("conn-dot").style.background = "var(--warn)"; };
    }
  }

  async function callBackend(action, payload) {
    if (IS_MCP_APP) {
      const toolMap = {
        state: "ak_app_get_state",
        search: "ak_app_search_memory",
        approve: "ak_app_approve_proposal",
        reject: "ak_app_reject_proposal",
        rollback: "ak_app_rollback_memory"
      };
      const res = await sendRpcRequest("tools/call", {
        name: toolMap[action],
        arguments: payload || {}
      });
      return (res && res.structuredContent) ? res.structuredContent : res;
    } else {
      if (action === "state") {
        const qs = new URLSearchParams();
        if (payload && payload.repo_root) qs.set("repo", payload.repo_root);
        if (payload && payload.task_id) qs.set("task", payload.task_id);
        const r = await fetch("/api/state?" + qs.toString());
        return await r.json();
      }
      const csrfMeta = document.querySelector('meta[name="ak-csrf"]');
      const csrfToken = csrfMeta ? csrfMeta.getAttribute("content") : "";
      const r = await fetch("/api/" + action, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-AK-CSRF": csrfToken || ""
        },
        body: JSON.stringify(payload || {})
      });
      return await r.json();
    }
  }

  async function refreshState() {
    try {
      const data = await callBackend("state", { repo_root: SELECTED_REPO, task_id: SELECTED_TASK });
      if (data && data.project) updateState(data);
    } catch (err) {
      console.error("Refresh failed:", err);
    }
  }

  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  document.addEventListener("click", (ev) => {
    const el = ev.target.closest("[data-open-file],[data-approve-id],[data-approve-all],[data-reject-id]");
    if (!el) return;
    if (el.dataset.openFile) openWorkspaceFile(el.dataset.openFile);
    else if (el.dataset.approveAll) approveProposal("", true);
    else if (el.dataset.approveId) approveProposal(el.dataset.approveId, false);
    else if (el.dataset.rejectId) rejectProposal(el.dataset.rejectId);
  });

  function openWorkspaceFile(relPath) {
    if (!STATE || !relPath) return;
    const normRoot = STATE.repo_root.replace(/\\/g, "/").replace(/\/$/, "");
    const uri = "file:///" + normRoot.replace(/^\//, "") + "/" + relPath.replace(/^\//, "");
    if (IS_MCP_APP) {
      sendRpcRequest("com.google.antigravity/toggle-aux-pane", { tabType: "fileView", uri }).catch(() => {});
    }
  }

  function switchTab(tab) {
    ACTIVE_TAB = tab;
    ["dag", "gates", "learn"].forEach((t) => {
      document.getElementById("view-" + t).classList.toggle("hidden", t !== tab);
      document.getElementById("tab-btn-" + t).classList.toggle("active", t === tab);
    });
  }

  function onProjectChange() {
    SELECTED_REPO = document.getElementById("project-select").value;
    SELECTED_TASK = "";
    refreshState();
  }

  function onTaskChange() {
    SELECTED_TASK = document.getElementById("task-select").value;
    refreshState();
  }

  function updateState(data) {
    STATE = data;
    SELECTED_REPO = data.repo_root;

    // Populate project selector
    const pSel = document.getElementById("project-select");
    pSel.innerHTML = (data.projects || []).map((p) =>
      `<option value="${esc(p.path)}" ${p.path === data.repo_root ? "selected" : ""}>Dự án: ${esc(p.name)}</option>`
    ).join("");

    // Populate task selector
    const tSel = document.getElementById("task-select");
    if (!data.tasks || data.tasks.length === 0) {
      tSel.innerHTML = `<option value="">(Chưa có Task Tier 1/2 — Chế độ Tier 0)</option>`;
    } else {
      const curId = data.selected_task ? data.selected_task.id : "";
      SELECTED_TASK = curId;
      tSel.innerHTML = data.tasks.map((t) =>
        `<option value="${esc(t.id)}" ${t.id === curId ? "selected" : ""}>[${esc(t.status)}] ${esc(t.id)}</option>`
      ).join("");
    }

    const openFindings = (data.findings || []).filter((f) => f.disposition === "open").length;
    document.getElementById("badge-findings").textContent = openFindings;
    const pendingLearn = ((data.learning && data.learning.pending_proposals) || []).length;
    document.getElementById("badge-learn").textContent = pendingLearn;

    renderDag();
    renderGates();
    renderLearning();
  }

  function renderDag() {
    if (!STATE) return;
    const th = document.getElementById("task-header");
    const st = STATE.selected_task;
    if (!st) {
      th.innerHTML = `
        <div class="row-between">
          <div>
            <strong>${esc(STATE.project.name)}</strong> <span class="muted">(${esc(STATE.project.id)})</span>
            <div class="muted" style="margin-top:2px;">Packs đang bật: ${(STATE.project.packs || []).map((p) => `<code>${esc(p)}</code>`).join(", ")}</div>
          </div>
          <span class="pill pill-pass">Tier 0 Ready</span>
        </div>`;
      document.getElementById("dag-nodes").innerHTML = "";
      document.getElementById("specialists-box").innerHTML = `<span class="muted">Tạo task Tier 1/2 bằng <code>ak task new</code> để xem luồng rẽ quạt Subagents.</span>`;
    } else {
      th.innerHTML = `
        <div class="row-between">
          <div>
            <strong>${esc(st.title)}</strong>
            <div class="muted mono" style="margin-top:2px;">${esc(st.id)} • ${esc(st.tier_label)}</div>
          </div>
          <span class="pill pill-${esc(st.status)}">${esc(st.status)}</span>
        </div>`;

      const nodes = (STATE.dag && STATE.dag.nodes) || [];
      document.getElementById("dag-nodes").innerHTML = nodes.map((n) => `
        <div class="card node-card node-${esc(n.status)}">
          <div class="row-between">
            <strong style="font-size:12px;">${esc(n.label)}</strong>
            <span class="pill pill-${esc(n.status)}">${esc(n.status)}</span>
          </div>
          <div class="mono" style="margin-top:6px;">${esc(n.model)}</div>
          <div class="row-between muted" style="margin-top:4px;">
            <span>Effort: ${esc(n.effort)}</span>
            <span>${n.duration_ms ? (n.duration_ms + " ms") : ""}</span>
          </div>
          <div class="muted" style="margin-top:4px;">${esc(n.subtitle || "")}</div>
        </div>
      `).join("");

      const revNode = nodes.find((x) => x.id === "specialist_review");
      const specs = (revNode && revNode.specialists) || [];
      document.getElementById("specialists-box").innerHTML = specs.length === 0
        ? `<span class="muted">Không có Specialist Subagent nào được route.</span>`
        : `<table><thead><tr><th>Specialist</th><th>Model / Effort</th><th>Lý do Route</th></tr></thead><tbody>` +
          specs.map((s) => `<tr>
            <td class="mono">${esc(s.id)}</td>
            <td class="mono">${esc(s.model)} / ${esc(s.effort)}</td>
            <td class="muted">${esc((s.reasons || []).join(", "))}</td>
          </tr>`).join("") + `</tbody></table>`;
    }

    const evs = STATE.events || [];
    document.getElementById("events-box").innerHTML = evs.length === 0
      ? `<span class="muted">Chưa có sự kiện telemetry nào được ghi nhận.</span>`
      : `<table><thead><tr><th>Thời gian</th><th>Sự kiện</th><th>Actor / Model</th><th>Kết quả</th></tr></thead><tbody>` +
        evs.slice(0, 10).map((e) => `<tr>
          <td class="mono muted">${esc((e.timestamp || "").slice(11, 19))}</td>
          <td class="mono">${esc(e.event_type)}</td>
          <td class="muted">${esc(e.model || e.actor)}</td>
          <td><span class="pill pill-${esc(e.status)}">${esc(e.status)}</span></td>
        </tr>`).join("") + `</tbody></table>`;
  }

  function renderGates() {
    if (!STATE) return;
    const lanes = STATE.verify_lanes || [];
    document.getElementById("verify-table").innerHTML = lanes.length === 0
      ? `<span class="muted">Chưa có kết quả chạy <code>ak verify</code> cho task này.</span>`
      : `<table><thead><tr><th>Lane</th><th>Trạng thái</th><th>Files</th><th>Chi tiết</th></tr></thead><tbody>` +
        lanes.map((l) => `<tr>
          <td class="mono">${esc(l.name)}</td>
          <td><span class="pill pill-${esc(l.status)}">${esc(l.status)}</span></td>
          <td class="mono">${esc(l.files_checked)}</td>
          <td class="muted">${esc(l.detail)}</td>
        </tr>`).join("") + `</tbody></table>`;

    const hashes = (STATE.dag && STATE.dag.file_hashes) || {};
    const hEntries = Object.entries(hashes);
    document.getElementById("hashes-table").innerHTML = hEntries.length === 0
      ? `<span class="muted">Chưa có chữ ký SHA-256 từ Adversarial Risk Gate.</span>`
      : `<table><thead><tr><th>File</th><th>SHA-256</th></tr></thead><tbody>` +
        hEntries.map(([f, h]) => `<tr>
          <td><span class="file-link mono" data-open-file="${esc(f)}">${esc(f)}</span></td>
          <td class="mono muted">${esc(String(h).slice(0, 16))}…</td>
        </tr>`).join("") + `</tbody></table>`;

    const mode = document.getElementById("finding-filter").value;
    let list = STATE.findings || [];
    if (mode === "blocking") list = list.filter((f) => (f.severity === "P0" || f.severity === "P1") && f.disposition === "open");
    else if (mode === "open") list = list.filter((f) => f.disposition === "open");

    document.getElementById("findings-table").innerHTML = list.length === 0
      ? `<span class="muted">Không có finding nào khớp bộ lọc.</span>`
      : `<table><thead><tr><th>ID</th><th>Mức</th><th>Trạng thái</th><th>File & Mô tả</th></tr></thead><tbody>` +
        list.map((f) => `<tr>
          <td class="mono">${esc(f.id)}</td>
          <td><span class="pill pill-${esc(f.severity)}">${esc(f.severity)}</span></td>
          <td class="mono">${esc(f.disposition)}</td>
          <td>
            ${f.file ? `<div class="file-link mono" data-open-file="${esc(f.file)}">${esc(f.file)}</div>` : ""}
            <div>${esc(f.summary)}</div>
            ${f.note ? `<div class="muted">↳ ${esc(f.note)}</div>` : ""}
          </td>
        </tr>`).join("") + `</tbody></table>`;
  }

  function renderLearning() {
    if (!STATE || !STATE.learning) return;
    const L = STATE.learning;
    const props = L.pending_proposals || [];
    document.getElementById("proposals-box").innerHTML = props.length === 0
      ? `<span class="muted">Không có đề xuất học hỏi nào đang chờ duyệt.</span>`
      : props.map((p) => `
        <div class="card" style="margin-bottom: 8px; background: var(--bg-tertiary);">
          <div class="row-between">
            <div>
              <span class="pill">${esc(p.kind)}</span>
              <strong style="margin-left:6px;">${esc(p.title)}</strong>
              <span class="muted mono">(${esc(p.id)})</span>
            </div>
            <div class="controls">
              <button class="ok" data-approve-id="${esc(p.id)}">Duyệt</button>
              <button class="danger" data-reject-id="${esc(p.id)}">Từ chối</button>
            </div>
          </div>
          <div style="margin-top:6px;">${esc(p.content)}</div>
          ${p.skill_preview ? `<pre>${esc(p.skill_preview)}</pre>` : ""}
        </div>
      `).join("");

    const uPct = Math.min(100, Math.round((L.user_chars / Math.max(1, L.user_max_chars)) * 100));
    document.getElementById("user-budget-label").textContent = `${L.user_chars} / ${L.user_max_chars} chars (${uPct}%)`;
    document.getElementById("user-budget-bar").style.width = uPct + "%";
    document.getElementById("user-md-box").textContent = L.user_memory || "(Trống)";

    const pPct = Math.min(100, Math.round((L.project_chars / Math.max(1, L.project_max_chars)) * 100));
    document.getElementById("proj-budget-label").textContent = `${L.project_chars} / ${L.project_max_chars} chars (${pPct}%)`;
    document.getElementById("proj-budget-bar").style.width = pPct + "%";
    document.getElementById("proj-md-box").textContent = L.project_memory || "(Trống)";
  }

  async function approveProposal(id, all) {
    const res = await callBackend("approve", { repo_root: SELECTED_REPO, proposal_id: id, approve_all: !!all });
    if (res && res.project) updateState(res); else await refreshState();
  }

  async function rejectProposal(id) {
    const res = await callBackend("reject", { repo_root: SELECTED_REPO, proposal_id: id });
    if (res && res.project) updateState(res); else await refreshState();
  }

  async function rollbackMemory() {
    const res = await callBackend("rollback", { repo_root: SELECTED_REPO });
    if (res && res.project) updateState(res); else await refreshState();
  }

  async function searchMemory() {
    const q = document.getElementById("fts-input").value.trim();
    if (!q) return;
    const res = await callBackend("search", { repo_root: SELECTED_REPO, query: q });
    const hits = (res && res.hits) || [];
    document.getElementById("fts-results").innerHTML = hits.length === 0
      ? `<span class="muted">Không tìm thấy ký ức nào khớp từ khóa.</span>`
      : `<table><thead><tr><th>ID</th><th>Dự án / Loại</th><th>Tiêu đề & Nội dung</th></tr></thead><tbody>` +
        hits.map((h) => `<tr>
          <td class="mono muted">${esc(h.episode_id)}</td>
          <td class="mono">${esc(h.project_id)} / ${esc(h.category)}</td>
          <td><strong>${esc(h.title)}</strong><div>${esc(h.content)}</div></td>
        </tr>`).join("") + `</tbody></table>`;
  }
</script>
</body>
</html>
"""
