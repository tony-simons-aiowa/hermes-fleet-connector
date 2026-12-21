"""Synthetic live registries and private files; no real gateway or model calls."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace as NS

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from fleet_connector import reporting as R


def report(pid, boot, now=100, **extra):
    return {"schema": 1, "pid": pid, "written_at": now, "sessions": [{
        "id": f"fleet:{boot}:same-runtime", "session_key": "same-durable-key",
        "status": "working", "last_active": now, "subagents": []}], **extra}


def test_legacy_and_combined_schema_one_and_duplicate_preference(tmp_path):
    R.publish(tmp_path, report(1, "old"), "old")
    R.publish(tmp_path, report(1, "new", reporter=R.PLUGIN), "new")
    R.publish(tmp_path, report(2, "other"), "other")
    value = R.aggregate(tmp_path, 101)
    assert value["schema"] == 1 and value["publishers"] == 2
    assert {v["id"] for v in value["sessions"]} == {"fleet:new:same-runtime", "fleet:other:same-runtime"}
    assert (tmp_path / "new.json").stat().st_mode & 0o777 == 0o600


def test_stale_live_report_cannot_be_hidden_by_idle_process(tmp_path, monkeypatch):
    R.publish(tmp_path, report(1, "stale", 90), "stale")
    R.publish(tmp_path, {**report(2, "idle", reporter=R.PLUGIN), "sessions": []}, "idle")
    monkeypatch.setattr(R, "publisher_alive", lambda pid: pid == 1)
    value = R.aggregate(tmp_path, 101)
    assert value["stale_publishers"] == 1 and value["reporting"]["state"] == "stale"
    monkeypatch.setattr(R, "publisher_alive", lambda pid: False)
    value = R.aggregate(tmp_path, 101)
    assert value["publishers"] == 1 and value["sessions"] == []
    assert value["reporting"]["state"] == "healthy"


def test_unknown_zero_and_corrupt_future_or_link_are_not_healthy(tmp_path):
    assert R.aggregate(tmp_path, 100)["reporting"]["state"] == "restart_required"
    (tmp_path / "broken.json").write_text("{")
    (tmp_path / "push.json").write_text('{"enabled":true}')
    R.publish(tmp_path, report(1, "future", 200), "future")
    (tmp_path / "secret.txt").write_text(json.dumps(report(2, "symlink")))
    (tmp_path / "link.json").symlink_to(tmp_path / "secret.txt")
    assert R.aggregate(tmp_path, 100)["publishers"] == 0


def test_problem_report_cannot_be_hidden_by_healthy_legacy_file(tmp_path):
    R.publish(tmp_path, report(1, "old"), "old")
    R.publish(tmp_path, report(1, "new", reporter=R.PLUGIN,
                             reporting=R.diagnostic("unsupported", "runtime_api")), "new")
    R.publish(tmp_path, report(2, "other"), "other")
    value = R.aggregate(tmp_path, 101)
    assert value["publishers"] == 0 and value["sessions"] == []
    assert value["reporting"]["state"] == "unsupported"


def test_snapshot_caps_never_claim_complete_idle(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "MAX_SESSIONS", 1)
    R.publish(tmp_path, report(1, "one"), "one")
    R.publish(tmp_path, report(2, "two"), "two")
    assert R.aggregate(tmp_path, 101)["reporting"]["state"] == "unavailable"


def registry(sessions, child_owner="parent"):
    calls = []
    server = NS(_sessions_lock=threading.RLock(), _sessions=sessions,
                _session_live_item=lambda sid, row: calls.append(sid) or {
                    "session_key": row.get("session_key", "parent"), "status": "idle",
                    "last_active": 100, "transport": "PRIVATE", "cwd": "PRIVATE"})
    children = NS(list_active_subagents=lambda: [{"owner_agent_session_id": child_owner,
        "subagent_id": "child", "goal": "Synthetic work", "agent": "PRIVATE", "owner_transport": "PRIVATE"}])
    return server, children, calls


def test_collector_uses_live_owner_and_strips_private_handles(tmp_path):
    server, children, calls = registry({"runtime": {}, "closed": {"_finalized": True}})
    value = R.collect_process_snapshot(server, children, 100, tmp_path)
    assert calls == ["runtime"]
    assert value["sessions"][0]["subagents"][0]["subagent_id"] == "child"
    assert "PRIVATE" not in json.dumps(value)
    assert "owner_agent_session_id" not in json.dumps(value)


def test_secondary_profile_scope_fails_before_reading_rows(tmp_path):
    server, children, calls = registry({"runtime": {}, "other": {"profile_home": str(tmp_path / "other")}})
    value = R.collect_process_snapshot(server, children, 100, tmp_path)
    assert value["sessions"] == [] and not calls
    assert value["reporting"]["reason"] == "multiplexed_profiles"


def test_ambiguous_durable_ownership_is_unavailable(tmp_path):
    server, children, _ = registry({"one": {}, "two": {}})
    assert R.collect_process_snapshot(server, children, 100, tmp_path)["reporting"]["state"] == "unavailable"


def test_snapshot_router_only_exposes_get_and_has_no_control_route(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "runtime_policy", lambda: ("healthy", None))
    monkeypatch.setattr(R, "launch_home", lambda: tmp_path)
    monkeypatch.setattr(R, "reporting_directory", lambda: tmp_path)
    import hermes_constants
    monkeypatch.setattr(hermes_constants, "get_hermes_home", lambda: tmp_path)
    async def publisher(root):
        R.publish(root, {**R.process_report([], time.time())}, R.BOOT_ID)
        await asyncio.Future()
    monkeypatch.setattr(R, "publisher_loop", publisher)
    app = FastAPI()
    app.include_router(R.router, prefix="/api/plugins/fleet-liveops")
    with TestClient(app) as client:
        value = client.get("/api/plugins/fleet-liveops/snapshot").json()
        assert value["publishers"] == 1 and value["sessions"] == []
        assert client.post("/api/plugins/fleet-liveops/snapshot").status_code == 405
        assert client.post("/api/plugins/fleet-liveops/push/respond").status_code == 404
    assert not (tmp_path / f"{R.BOOT_ID}.json").exists()


def test_duplicate_lifespan_imports_start_only_one_publisher(tmp_path, monkeypatch):
    count = []
    monkeypatch.setattr(R, "reporting_directory", lambda: tmp_path)
    async def publisher(root):
        count.append(1)
        await asyncio.Future()
    monkeypatch.setattr(R, "publisher_loop", publisher)
    async def run():
        async with R.lifespan(None):
            await asyncio.sleep(0)
            async with R.lifespan(None):
                await asyncio.sleep(0)
                assert len(count) == 1
    asyncio.run(run())


def test_dashboard_entry_loads_without_connector_registration():
    path = Path(__file__).parents[1] / "dashboard/plugin_api.py"
    spec = importlib.util.spec_from_file_location("fixture_dashboard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert [(r.path, r.methods) for r in module.router.routes] == [("/snapshot", {"GET"})]


def test_combined_aggregator_signals_old_in_memory_publishers_until_restart(tmp_path):
    R.publish(tmp_path, report(1, "old"), "old")
    value = R.aggregate(tmp_path, 101)
    assert value["publishers"] == 1  # Existing DEV19 can still observe during the transition.
    assert value["reporting"]["state"] == "restart_required"
    assert value["reporting"]["reason"] == "legacy_publishers"


def test_missing_live_api_cannot_be_disguised_by_an_empty_registry(tmp_path):
    server = NS(_sessions={}, _sessions_lock=threading.Lock())
    value = R.collect_process_snapshot(server, NS(list_active_subagents=lambda: []), 100, tmp_path)
    assert value["reporting"]["state"] == "unsupported"


def test_diagnostic_never_relays_arbitrary_file_metadata(tmp_path):
    R.publish(tmp_path, report(1, "bad", reporter=R.PLUGIN,
        reporting={"state": "unsupported", "reason": "PRIVATE-path-or-exception"}), "bad")
    value = R.aggregate(tmp_path, 101)
    assert value["reporting"]["reason"] == "invalid_report"
    assert "PRIVATE" not in json.dumps(value)


def test_real_hermes_runtime_exposes_checked_observation_contract(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text("plugins:\n  enabled: [fleet-liveops]\n")
    from tui_gateway import server
    try:
        from tools import delegate_tool_registry
    except ImportError:
        from agent.subagents import registry as delegate_tool_registry
    from fleet_connector.compat import require_reporting_apis
    require_reporting_apis(server, delegate_tool_registry)
    value = R.collect_process_snapshot(server, delegate_tool_registry, time.time(), tmp_path)
    assert value["reporting"]["state"] == "healthy"
    assert value["sessions"] == []


def test_effective_consent_and_host_policy_are_preserved(monkeypatch):
    import hermes_cli.plugins_cmd as commands
    import hermes_cli.plugin_isolation as isolation
    monkeypatch.setattr(commands, "_get_enabled_set", lambda: {R.CONSENT})
    monkeypatch.setattr(commands, "_get_disabled_set", lambda: set())
    monkeypatch.setattr(isolation, "isolation_mode", lambda: "in_process")
    assert R.runtime_policy() == ("healthy", None)
    monkeypatch.setattr(commands, "_get_disabled_set", lambda: {R.CONSENT})
    assert R.runtime_policy()[0] == "disabled"
    monkeypatch.setattr(commands, "_get_disabled_set", lambda: set())
    monkeypatch.setattr(isolation, "isolation_mode", lambda: "host")
    assert R.runtime_policy() == ("unsupported", "host_isolation")


def _gateway_env(monkeypatch, tmp_path):
    for module in ("gateway.owner_identity", "gateway.session_active_list",
                   "gateway.session_authorities", "gateway.session_live_listing"):
        pytest.importorskip(module)
    import gateway.owner_identity as owner
    import gateway.session_active_list as active
    import gateway.session_authorities as auths
    import gateway.session_live_listing as listing
    enabled = tmp_path / "enabled"; enabled.mkdir()
    (enabled / "config.yaml").write_text("plugins:\n  enabled:\n    - fleet-liveops\n")
    disabled = tmp_path / "disabled"; disabled.mkdir()
    (disabled / "config.yaml").write_text("plugins:\n  enabled: []\n")
    entry = NS(session_id="sess-1", closed=False,
               row={"title": "Live title", "source": "cli", "model": "m",
                    "started_at": 100.0, "ended_at": None, "message_count": 4},
               handle=NS(execution_state="running"), live=NS(), pending=[])
    armed = NS(profile_id=str(enabled), retired=False, retiring=False)
    idle = NS(profile_id=str(disabled), retired=False, retiring=False)
    called = []
    async def live_entries(authority, actor):
        called.append((authority.profile_id, actor.capabilities))
        return [entry] if authority.profile_id == str(enabled) else []
    monkeypatch.setattr(auths, "serving_authorities", lambda runner: [armed, idle])
    monkeypatch.setattr(listing, "live_entries", live_entries)
    monkeypatch.setattr(active, "_statuses", lambda entries: ["working" for _ in entries], raising=False)
    monkeypatch.setattr(owner, "host_owner_subject", lambda: "uid:501")
    child = {"subagent_id": "sub-1", "goal": "G", "owner_agent_session_id": "sess-1",
             "handler": "PRIVATE"}
    registry = NS(list_active_subagents=lambda: [child])
    runner = NS(session_authorities=object())
    return runner, registry, called, enabled


def test_gateway_collector_reads_enabled_authority_and_joins_subagents(monkeypatch, tmp_path):
    runner, registry, called, enabled = _gateway_env(monkeypatch, tmp_path)
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "healthy"
    assert len(value["sessions"]) == 1
    row = value["sessions"][0]
    assert row["id"].startswith("fleet:") and row["session_key"] == "sess-1"
    assert row["title"] == "Live title" and row["status"] == "working"
    assert row["subagents"] == [{"subagent_id": "sub-1", "goal": "G"}]
    assert "PRIVATE" not in json.dumps(value)
    assert [profile for profile, _ in called] == [str(enabled)]
    assert called[0][1] == frozenset({"session:read"})


def test_gateway_collector_fails_closed_when_authority_unreadable(monkeypatch, tmp_path):
    runner, registry, _, enabled = _gateway_env(monkeypatch, tmp_path)
    (enabled / "config.yaml").write_text("plugins: [broken\n")
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "unavailable"
    assert value["reporting"]["reason"] == "reporting_unavailable"
    assert value["sessions"] == []
    (enabled / "config.yaml").write_text("plugins:\n  enabled:\n    - fleet-liveops\n")
    async def boom(authority, actor):
        raise RuntimeError("PRIVATE")
    import gateway.session_live_listing as listing
    monkeypatch.setattr(listing, "live_entries", boom)
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "unavailable"
    assert value["sessions"] == [] and "PRIVATE" not in json.dumps(value)


def _live_entry(sid, *, closed=False, **row_extra):
    row = {"title": sid, "source": "cli", "model": "m", "started_at": 100.0,
           "ended_at": None, "message_count": 1}
    row.update(row_extra)
    return NS(session_id=sid, closed=closed, row=row,
              handle=NS(execution_state="idle"), live=NS(), pending=[])


def test_gateway_collector_filters_closed_internal_hidden_and_archived(monkeypatch, tmp_path):
    runner, registry, _, enabled = _gateway_env(monkeypatch, tmp_path)
    from persistence.conversation.sessions import INTERNAL_LISTING_SOURCES
    internal = sorted(INTERNAL_LISTING_SOURCES)[0] if INTERNAL_LISTING_SOURCES else "kanban"
    entries = [
        _live_entry("visible"),
        _live_entry("closed", closed=True),
        _live_entry("hidden", hidden=True),
        _live_entry("archived", archived=True),
        _live_entry("internal", source=internal),
    ]
    import gateway.session_live_listing as listing
    async def live_entries(authority, actor):
        return entries if str(authority.profile_id) == str(enabled) else []
    monkeypatch.setattr(listing, "live_entries", live_entries)
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "healthy"
    assert [row["session_key"] for row in value["sessions"]] == ["visible"]


def test_gateway_collector_rejects_duplicates_and_session_limit(monkeypatch, tmp_path):
    runner, registry, _, enabled = _gateway_env(monkeypatch, tmp_path)
    import gateway.session_live_listing as listing
    dup = _live_entry("same", handle=NS(execution_state="idle"))
    async def live_entries(authority, actor):
        return [dup, dup] if str(authority.profile_id) == str(enabled) else []
    monkeypatch.setattr(listing, "live_entries", live_entries)
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "unavailable"
    assert value["reporting"]["reason"] == "ambiguous_session_owner"
    monkeypatch.setattr(R, "MAX_SESSIONS", 1)
    async def two(authority, actor):
        return [_live_entry("one"), _live_entry("two")] if str(authority.profile_id) == str(enabled) else []
    monkeypatch.setattr(listing, "live_entries", two)
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "unavailable"
    assert value["reporting"]["reason"] == "session_limit"


def test_gateway_collector_skips_retired_authority(monkeypatch, tmp_path):
    runner, registry, _, enabled = _gateway_env(monkeypatch, tmp_path)
    import gateway.session_authorities as auths
    monkeypatch.setattr(auths, "serving_authorities", lambda runner: [
        NS(profile_id=str(enabled), retired=True, retiring=False)])
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "healthy" and value["sessions"] == []


def test_gateway_collector_rejects_malformed_plugin_list(monkeypatch, tmp_path):
    runner, registry, _, enabled = _gateway_env(monkeypatch, tmp_path)
    (enabled / "config.yaml").write_text("plugins:" + chr(10) + "  enabled: fleet-liveops" + chr(10))
    value = asyncio.run(R.collect_gateway_snapshot(runner, registry, 200.0))
    assert value["reporting"]["state"] == "unavailable"
    assert value["reporting"]["reason"] == "reporting_unavailable"


def test_collect_live_snapshot_selects_gateway_or_fails_closed(monkeypatch, tmp_path):
    called = []
    async def fake_gateway(runner, registry, now):
        called.append("gateway")
        return R.process_report([], now)
    def fake_legacy(server, registry, now, home):
        called.append("legacy")
        return R.process_report([], now)
    monkeypatch.setattr(R, "collect_gateway_snapshot", fake_gateway)
    monkeypatch.setattr(R, "collect_process_snapshot", fake_legacy)
    monkeypatch.setattr(R, "launch_home", lambda: tmp_path)
    monkeypatch.setattr(R, "gateway_runner", lambda: NS(session_authorities=object()))
    monkeypatch.setattr(R, "gateway_collection_available", lambda: True)
    value = asyncio.run(R.collect_live_snapshot(200.0))
    assert called == ["gateway"] and value["reporting"]["state"] == "healthy"
    called.clear()
    monkeypatch.setattr(R, "gateway_collection_available", lambda: False)
    value = asyncio.run(R.collect_live_snapshot(200.0))
    assert called == [] and value["reporting"]["state"] == "unsupported"
    assert value["reporting"]["reason"] == "runtime_api"
    called.clear()
    monkeypatch.setattr(R, "gateway_runner", lambda: None)
    value = asyncio.run(R.collect_live_snapshot(200.0))
    assert called == ["legacy"]
