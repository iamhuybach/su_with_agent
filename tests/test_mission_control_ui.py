"""Tests for Mission Control Hybrid Visualizer (MCP App JSON-RPC + Web Server) and Test-Before-Review Guard."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from agent_kit.cli import main as ak_main
from agent_kit.config.loader import load_config
from agent_kit.engine.task_store import TaskError, create_task, save_task
from agent_kit.ui.mcp_server import APP_URI, handle_jsonrpc_message
from agent_kit.ui.web_server import create_handler
from tests._compat import raises


def test_strict_test_before_review_gate_invariant(tmp_path: Path) -> None:
    cfg = load_config(tmp_path)
    tdir, state, _ = create_task(
        cfg,
        slug="gate-order",
        title="Verify gate ordering",
        files=["a.py", "b.py", "c.py"],
        signals=["idempotency"],
        date_prefix="20261214",
    )
    # Upstream gates pass first, then attempting specialist_review = pass while local_verify is pending MUST fail!
    state["gates"]["evidence"] = "pass"
    state["gates"]["spec"] = "pass"
    state["gates"]["specialist_review"] = "pass"
    with raises(TaskError, match="Test-before-review invariant violated"):
        save_task(tdir, state)

    state["gates"]["specialist_review"] = "pending"
    state["task"]["status"] = "reviewing"
    with raises(TaskError, match="Test-before-review invariant violated"):
        save_task(tdir, state)


def test_mcp_app_jsonrpc_and_live_web_dashboard(tmp_path: Path, monkeypatch) -> None:
    ghome = tmp_path / "ghome"
    monkeypatch.setenv("AK_GLOBAL_HOME", str(ghome))
    proj = tmp_path / "ui_proj"
    proj.mkdir()
    (proj / "app.py").write_text("x = 10\n", encoding="utf-8")

    assert ak_main(["--repo", str(proj), "init", "--id", "ui-demo", "--name", "UI Demo"]) == 0
    assert (
        ak_main(
            [
                "--repo",
                str(proj),
                "task",
                "new",
                "demo-flow",
                "--title",
                "Demo DAG Visualization",
                "--files",
                "app.py",
                "--signals",
                "data_model_change",
            ]
        )
        == 0
    )
    tid = next((proj / ".ai" / "tasks").glob("*-demo-flow")).name
    assert ak_main(["--repo", str(proj), "verify", "--task", tid]) == 0
    assert (
        ak_main(
            [
                "--repo",
                str(proj),
                "learn",
                "stage",
                "--kind",
                "project_memory",
                "--title",
                "UI rule",
                "--content",
                "Keep inline CSP scripts self-contained.",
            ]
        )
        == 0
    )

    # 1. Test Native Antigravity MCP App Server (SEP-1865 tools/list, resources/read, app-only tools)
    init_resp = handle_jsonrpc_message(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
    )
    assert init_resp is not None
    caps = init_resp["result"]["capabilities"]
    assert "resources" in caps
    assert "io.modelcontextprotocol/ui" in caps["extensions"]

    tools_resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools_resp is not None
    tools = tools_resp["result"]["tools"]
    open_tool = next(t for t in tools if t["name"] == "open_mission_control")
    assert open_tool["_meta"]["ui"]["resourceUri"] == APP_URI
    app_only_tools = [t for t in tools if t["_meta"]["ui"].get("visibility") == ["app"]]
    assert len(app_only_tools) == 5

    res_read = handle_jsonrpc_message(
        {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": APP_URI}}
    )
    assert res_read is not None
    contents = res_read["result"]["contents"][0]
    assert contents["mimeType"] == "text/html;profile=mcp-app"
    assert "Agent Kit Mission Control" in contents["text"]

    call_resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "open_mission_control", "arguments": {"repo_root": str(proj)}},
        }
    )
    assert call_resp is not None
    snap = call_resp["result"]["structuredContent"]
    assert snap["project"]["id"] == "ui-demo"
    assert len(snap["dag"]["nodes"]) == 8
    assert len(snap["verify_lanes"]) > 0
    assert len(snap["learning"]["pending_proposals"]) == 1

    # 2. Test Standalone HTTP Web Server (`ak ui`) in-process with CSRF & DNS-rebinding guards
    csrf_tok = "test-csrf-token-123"
    server = ThreadingHTTPServer(("127.0.0.1", 0), create_handler(proj, csrf_token=csrf_tok))
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r_html:
            html = r_html.read().decode("utf-8")
            assert "Agent Kit Mission Control" in html
            assert csrf_tok in html

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=5) as r_state:
            web_snap = json.loads(r_state.read().decode("utf-8"))
            assert web_snap["selected_task"]["id"] == tid

        # Missing CSRF token MUST be rejected with HTTP 403
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/approve",
            data=json.dumps({"approve_all": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with raises(urllib.error.HTTPError, match="403"):
            urllib.request.urlopen(bad_req, timeout=5)

        # Valid X-AK-CSRF header succeeds
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/approve",
            data=json.dumps({"approve_all": True}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-AK-CSRF": csrf_tok},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as r_app:
            after_approve = json.loads(r_app.read().decode("utf-8"))
            assert len(after_approve["learning"]["pending_proposals"]) == 0
            assert "Keep inline CSP scripts self-contained." in after_approve["learning"]["project_memory"]
    finally:
        server.shutdown()
        server.server_close()
