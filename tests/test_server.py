"""HTTP API and WebSocket, driven the way the web UI drives them."""

import io
import time
import zipfile

from fastapi.testclient import TestClient
from helpers import SALES_BRD, make_config

from agentcoder.server import create_app

AGENTS = ["supervisor", "code_search", "coder", "tester", "reviewer", "human"]


def wait_for(client, run_id, predicate, timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = client.get(f"/api/runs/{run_id}").json()
        if predicate(state):
            return state
        if state["status"] in ("failed", "cancelled"):
            raise AssertionError(f"run ended early: {state['status']} {state['error']}")
        time.sleep(0.1)
    raise AssertionError("timed out waiting for the run")


def pending(state):
    return [r for r in state["human_requests"] if r["status"] == "pending"]


def test_ui_assets_and_metadata(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as client:
        assert client.get("/api/health").json()["ok"] is True
        page = client.get("/")
        assert page.status_code == 200 and 'type="module"' in page.text
        assert client.get("/assets/js/app.js").status_code == 200
        assert client.get("/assets/css/styles.css").headers["cache-control"] == "no-cache"
        assert [a["name"] for a in client.get("/api/agents").json()] == AGENTS
        samples = client.get("/api/samples").json()
        assert len(samples) >= 2 and all(s["text"] for s in samples)


def test_settings_round_trip_never_leaks_keys(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as client:
        saved = client.put("/api/settings", json={
            "default_model": {"provider": "anthropic", "model": "claude-sonnet-5-5"},
            "providers": {"anthropic": {"api_key": "sk-ant-secret-123456"}},
            "hitl": {"mode": "always"},
        }).json()
        assert saved["default_model"]["provider"] == "anthropic"
        assert saved["providers"]["anthropic"]["has_key"] is True
        assert "sk-ant-secret" not in client.get("/api/settings").text
        assert client.put("/api/settings", json={"hitl": {"mode": "bogus"}}).status_code == 400


def test_model_listing_endpoints(tmp_path):
    config = make_config(tmp_path, providers={"ollama": {"base_url": "http://127.0.0.1:9"}})
    with TestClient(create_app(config)) as client:
        ollama = client.get("/api/ollama/models").json()
        assert ollama["ok"] is False and "Is it running" in ollama["error"]
        assert client.post("/api/ollama/pull", json={"model": "bad name; rm -rf"}).status_code == 400
        fallback = client.post("/api/providers/openai/models", json={}).json()
        assert "gpt-5" in [m["id"] for m in fallback["models"]] and fallback["error"]
        assert client.post("/api/providers/test", json={"provider": "mock", "model": "demo"}).json()["ok"] is True
        assert client.post("/api/providers/nope/models", json={}).status_code == 404


def test_run_with_questions_approval_files_and_download(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as client:
        assert client.post("/api/runs", data={"ui": "none"}).status_code == 400  # no BRD
        created = client.post("/api/runs", data={
            "brd_text": SALES_BRD, "project_name": "Sales summary", "ui": "none", "provider": "mock", "model": "demo",
        }).json()
        run_id = created["id"]
        assert created["name"] == "Sales summary"

        with client.websocket_connect(f"/api/runs/{run_id}/ws") as ws:
            snapshot = ws.receive_json()
            assert snapshot["type"] == "snapshot" and snapshot["state"]["run_id"] == run_id

        # 1. The Supervisor needs a decision: answer it.
        state = wait_for(client, run_id, lambda s: bool(pending(s)))
        question = pending(state)[0]
        assert question["kind"] == "questions" and state["status"] == "waiting_human"
        answers = {q["id"]: q["options"][0] if q["options"] else "CSV" for q in question["questions"]}
        assert client.post(f"/api/runs/{run_id}/respond/{question['id']}", json={"response": {"answers": answers}}).json()["ok"]
        assert client.post(f"/api/runs/{run_id}/respond/{question['id']}", json={"response": {}}).status_code == 409

        # 2. Wait for the merge approval, look at the work, approve it.
        state = wait_for(client, run_id, lambda s: any(r["kind"] == "merge_approval" for r in pending(s)))
        approval = pending(state)[0]
        assert approval["details"]["stats"]["files"] > 0
        files = client.get(f"/api/runs/{run_id}/files").json()
        paths = [f["path"] for f in files["files"]]
        assert "README.md" in paths and files["commits"]
        assert "def " in client.get(f"/api/runs/{run_id}/file", params={"path": next(p for p in paths if p.endswith("core.py"))}).json()["content"]
        assert client.get(f"/api/runs/{run_id}/file", params={"path": "../../etc/passwd"}).status_code == 404
        client.post(f"/api/runs/{run_id}/respond/{approval['id']}", json={"response": {"decision": "approve"}})

        state = wait_for(client, run_id, lambda s: s["status"] == "completed")
        assert state["merged"] and state["output_path"]
        archive = zipfile.ZipFile(io.BytesIO(client.get(f"/api/runs/{run_id}/download").content))
        assert "README.md" in archive.namelist()

        runs = client.get("/api/runs").json()
        assert runs[0]["id"] == run_id and runs[0]["status"] == "completed"
        assert client.delete(f"/api/runs/{run_id}").json()["ok"]
        assert client.get(f"/api/runs/{run_id}").status_code == 404


def test_cancel_a_waiting_run(tmp_path):
    with TestClient(create_app(make_config(tmp_path))) as client:
        run_id = client.post("/api/runs", data={"brd_text": SALES_BRD, "ui": "none"}).json()["id"]
        wait_for(client, run_id, lambda s: bool(pending(s)))
        assert client.post(f"/api/runs/{run_id}/cancel").json()["status"] == "cancelled"
