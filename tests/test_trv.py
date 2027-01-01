"""trv.sync / trv.status (Shelly BLU TRVs of a circuit) against a fake BLU gateway."""

import asyncio

import pytest
from aiohttp import web

from connector import client, policy, trv

PROFILE = {
    "trv": {"min_valve_position": 5, "flags": {"anticlog": True, "silent_mode": False}},
    "ui": {"lock": True, "brightness": 3},
}


def test_parse_config():
    assert trv.parse_config(PROFILE) == {
        "trv": {"min_valve_position": 5, "flags": {"anticlog": True, "silent_mode": False}},
        "ui": {"lock": True, "brightness": 3},
    }
    for bad in (
        {},
        {"trv": {"enable": False}},  # not a profile field
        {"trv": {"min_valve_position": 100}},
        {"trv": {"flags": {"boost": True}}},
        {"ui": {"brightness": 2.5}},
        {"ui": {"lock": 1}},
        {"sys": {}},
        {"trv": {"min_target_C": 25, "max_target_C": 20}},
    ):
        with pytest.raises(ValueError):
            trv.parse_config(bad)


def test_check_takes_an_empty_profile():
    assert trv.parse_config({}, empty=True) == {}
    assert trv.differences({}, {}) == []


def test_differences_tolerates_rounding():
    remote = {"trv:0": {"max_compensation_C": 1.0}, "sys": {"ui": {"lock": 1}}}
    assert trv.differences({"trv": {"max_compensation_C": 1.02}, "ui": {"lock": True}}, remote) == [
        {"field": "ui.lock", "want": True, "have": 1}
    ]


def test_differences():
    remote = {
        "trv:0": {"min_valve_position": 5, "flags": ["anticlog", "silent_mode"]},
        "sys": {"ui": {"lock": True, "brightness": 7}},
    }
    assert trv.differences(PROFILE, remote) == [
        {"field": "ui.brightness", "want": 3, "have": 7},
        {"field": "flags.silent_mode", "want": False, "have": True},
    ]


def test_behind_compares_build_times():
    assert trv._behind("20241004-125638/main@a", "20250101-000000/main@b")
    assert not trv._behind("20250201-000000/beta@c", "20250101-000000/main@b")  # newer beta
    assert not trv._behind("", "20250101-000000/main@b")


def test_device_url():
    assert policy.device_url("http://192.168.1.20") == "http://192.168.1.20:80"
    for bad in (
        "https://192.168.1.20",
        "http://172.30.32.1:8123",
        "http://8.8.8.8",
        "http://gw.local",
        None,
        "http://[::1]",
    ):
        assert policy.device_url(bad) is None


def test_sync_updates_sets_and_verifies(monkeypatch):
    """Two valves on one gateway: the old one updates, both get the profile;
    the third (not paired on the gateway) fails without stopping the rest."""
    fw = {200: "20240101-000000/a", 201: "20250101-000000/b"}
    remote = {200: {"trv:0": {}, "sys": {"ui": {}}}, 201: {"trv:0": {}, "sys": {"ui": {}}}}
    calls = []

    async def rpc(request):
        body = await request.json()
        method, p = body["method"], body.get("params") or {}
        calls.append(method)
        result = None
        if method == "Shelly.GetComponents":
            comps = [
                {"key": "blutrv:200", "config": {"id": 200, "addr": "aa:aa:aa:aa:aa:01"}},
                {"key": "blutrv:201", "config": {"id": 201, "addr": "aa:aa:aa:aa:aa:02"}},
                {"key": "bthomesensor:200", "config": {"id": 200}},
            ]
            result = {"components": comps[p["offset"] : p["offset"] + 2], "total": 3}
        elif method == "BluTrv.CheckForUpdates":
            result = {"fw_id": "20250101-000000/b"}
        elif method == "BluTrv.GetRemoteDeviceInfo":
            result = {"device_info": {"fw_id": fw[p["id"]]}}
        elif method == "BluTrv.UpdateFirmware":
            fw[p["id"]] = "20250101-000000/b"
        elif method == "BluTrv.Call" and p["method"] == "TRV.SetConfig":
            cfg = dict(p["params"]["config"])
            flags = cfg.pop("flags")
            remote[p["id"]]["trv:0"].update(cfg, flags=[f for f, on in flags.items() if on])
        elif method == "BluTrv.Call" and p["method"] == "Sys.SetConfig":
            remote[p["id"]]["sys"]["ui"].update(p["params"]["config"]["ui"])
        elif method == "BluTrv.GetRemoteConfig":
            result = {"config": remote[p["id"]]}
        return web.json_response({"id": 1, "result": result})

    async def scenario():
        app = web.Application()
        app.router.add_post("/rpc", rpc)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        valves = {
            "climate.a_valve": "AA:AA:AA:AA:AA:01",
            "climate.b_valve": "AA:AA:AA:AA:AA:02",
            "climate.c_valve": "AA:AA:AA:AA:AA:03",
        }
        states = {
            "sensor.heating_gateways_c1": {
                "attributes": {"gateways": {url: {"name": "Brána", "url": url, "valves": valves}}}
            }
        }

        async def fake_sensor(instance):
            if f"sensor.heating_gateways_{instance}" not in states:
                raise policy.OpError("not_found", instance)
            return states[f"sensor.heating_gateways_{instance}"]

        monkeypatch.setattr(trv, "_gateways_sensor", fake_sensor)
        monkeypatch.setattr(policy, "device_url", lambda u: u)
        monkeypatch.setattr(trv, "POLL", 0)
        conn = client._Conn(None, None, lambda: None, None)
        started = await client._dispatch(
            "trv.sync", {"instance": "c1", "config": PROFILE, "update": True}, conn
        )
        assert started == {"started": True, "gateways": 1}
        with pytest.raises(policy.OpError) as busy:  # one job per circuit
            await trv.start("c1", PROFILE, True)
        assert busy.value.code == "busy"
        with pytest.raises(policy.OpError) as bad:
            await trv.start("c2", {"ui": {"brightness": 9}}, True)
        assert bad.value.code == "bad_request" and "ui.brightness" in bad.value.message
        while trv.status("c1")["running"]:
            await asyncio.sleep(0.01)
        synced = await client._dispatch("trv.status", {"instance": "c1"}, conn)
        # Changed by hand in the gateway's web UI: trv.check shows it, writes nothing.
        remote[201]["sys"]["ui"]["brightness"] = 7
        fw[200] = "20230101-000000/c"
        writes = len(calls)
        await client._dispatch("trv.check", {"instance": "c1", "config": PROFILE}, conn)
        while trv.status("c1")["running"]:
            await asyncio.sleep(0.01)
        checked = await client._dispatch("trv.status", {"instance": "c1"}, conn)
        # a start that fails (HA lost the sensor) keeps that result
        states.clear()
        with pytest.raises(policy.OpError):
            await trv.start("c1", PROFILE, True)
        assert trv.status("c1") == checked
        assert not {"BluTrv.Call", "BluTrv.UpdateFirmware"} & set(calls[writes:])
        await runner.cleanup()
        return synced, checked

    job, checked = asyncio.run(scenario())
    assert checked["mode"] == "check"
    by = {v["entity_id"]: v for v in checked["valves"]}
    assert (
        by["climate.a_valve"]["update"] == "available" and by["climate.a_valve"]["config"] == "ok"
    )
    assert by["climate.b_valve"]["config"] == "mismatch"
    assert by["climate.b_valve"]["diff"] == [{"field": "ui.brightness", "want": 3, "have": 7}]
    by = {v["entity_id"]: v for v in job["valves"]}
    assert (
        by["climate.a_valve"]["update"] == "updated"
        and by["climate.a_valve"]["fw"] == "20250101-000000/b"
    )
    assert by["climate.b_valve"]["update"] == "current"
    assert [by[e]["config"] for e in ("climate.a_valve", "climate.b_valve")] == ["ok", "ok"]
    assert by["climate.c_valve"]["config"] == "failed" and by["climate.c_valve"]["error"]
    assert calls.count("BluTrv.UpdateFirmware") == 1
    assert client._audit_target({"op": "trv.sync", "instance": "c1"}) == "Hlavice c1"


def test_sync_valves_rejects_bad_lists():
    async def scenario():
        for bad in (
            "climate.a",
            [],
            ["sensor.a"],
            ["climate.A"],
            [1],
            ["climate.a", "climate.a"],
            [f"climate.v{i}" for i in range(trv.MAX_VALVES + 1)],
        ):
            with pytest.raises(policy.OpError) as e:
                await trv.start("v0", PROFILE, True, valves=bad)
            assert e.value.code == "bad_request" and "valves" in e.value.message
        conn = client._Conn(None, None, lambda: None, None)
        with pytest.raises(policy.OpError) as e:
            req = {"instance": "v0", "config": PROFILE, "valves": ["climate.a"]}
            await client._dispatch("trv.check", req, conn)
        assert e.value.code == "bad_request"

    asyncio.run(scenario())
    assert trv.status("v0") is None


def test_sync_valves_waits_and_sets_only_those(monkeypatch):
    """Only the listed valves get RPCs: `late` shows in the sensor on a later
    read (the sensor is missing at first, then HA is unreachable), `ghost`
    never does."""
    calls = []  # (gateway, method, BluTrv id)
    remote: dict = {}

    async def rpc(request):
        gw = request.match_info["gw"]
        body = await request.json()
        method, p = body["method"], body.get("params") or {}
        calls.append((gw, method, p.get("id")))
        result = None
        if method == "Shelly.GetComponents":
            comps = [
                {"key": f"blutrv:{i}", "config": {"id": i, "addr": f"aa:aa:aa:aa:aa:0{i}"}}
                for i in (1, 2, 3, 4)
            ]
            result = {"components": comps[p["offset"] :], "total": 4}
        elif method == "BluTrv.Call":
            r = remote.setdefault(p["id"], {"trv:0": {}, "sys": {"ui": {}}})
            cfg = p["params"]["config"]
            if p["method"] == "TRV.SetConfig":
                cfg = dict(cfg)
                flags = cfg.pop("flags")
                r["trv:0"].update(cfg, flags=[f for f, on in flags.items() if on])
            else:
                r["sys"]["ui"].update(cfg["ui"])
        elif method == "BluTrv.GetRemoteConfig":
            result = {"config": remote.get(p["id"], {})}
        return web.json_response({"id": 1, "result": result})

    async def fake_sensor_missing(instance):
        raise policy.OpError("not_found", instance)

    async def scenario():
        app = web.Application()
        app.router.add_post("/{gw}/rpc", rpc)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        gw1 = {"name": "Brána 1", "url": f"{base}/gw1"}
        gw2 = {"name": "Brána 2", "url": f"{base}/gw2"}
        reads = []

        async def fake_sensor(instance):
            reads.append(instance)
            if len(reads) < 3:
                raise policy.OpError("not_found" if len(reads) == 1 else "ha_unreachable", "")
            first = {"climate.a_valve": "AA:AA:AA:AA:AA:01", "climate.b_valve": "aa:aa:aa:aa:aa:02"}
            if len(reads) > 3:
                first["climate.late_valve"] = "aa:aa:aa:aa:aa:03"
            gateways = {
                gw1["url"]: {**gw1, "valves": first},
                gw2["url"]: {**gw2, "valves": {"climate.c_valve": "aa:aa:aa:aa:aa:04"}},
            }
            return {"attributes": {"gateways": gateways}}

        monkeypatch.setattr(trv, "_gateways_sensor", fake_sensor)
        monkeypatch.setattr(policy, "device_url", lambda u: u)
        monkeypatch.setattr(trv, "POLL", 0.01)
        monkeypatch.setattr(trv, "WAIT_VALVES", 0.2)
        conn = client._Conn(None, None, lambda: None, None)
        wanted = ["climate.b_valve", "climate.late_valve", "climate.ghost_valve"]
        req = {"instance": "v1", "config": PROFILE, "update": False, "valves": wanted}
        assert await client._dispatch("trv.sync", req, conn) == {"started": True, "gateways": 0}
        with pytest.raises(policy.OpError) as busy:  # waiting is running
            await trv.start("v1", PROFILE, False, valves=["climate.b_valve"])
        assert busy.value.code == "busy"
        while trv.status("v1")["running"]:
            await asyncio.sleep(0.01)
        # without `valves` a missing sensor is still not_found
        monkeypatch.setattr(trv, "_gateways_sensor", fake_sensor_missing)
        with pytest.raises(policy.OpError) as missing:
            await trv.start("v1", PROFILE, False)
        assert missing.value.code == "not_found"
        await runner.cleanup()
        return trv.status("v1"), len(reads)

    job, reads = asyncio.run(scenario())
    assert reads > 3 and not job["error"]
    by = {v["entity_id"]: v for v in job["valves"]}
    assert set(by) == {"climate.b_valve", "climate.late_valve", "climate.ghost_valve"}
    assert by["climate.b_valve"]["config"] == by["climate.late_valve"]["config"] == "ok"
    assert by["climate.b_valve"]["gateway"] == "Brána 1"
    ghost = by["climate.ghost_valve"]
    assert ghost["config"] == "failed" and ghost["gateway"] == "" and "Shelly BLU" in ghost["error"]
    assert not [c for c in calls if c[0] == "gw2"]  # a gateway without listed valves
    assert {c[2] for c in calls if c[1] == "BluTrv.Call"} == {2, 3}  # not a_valve (1)


def test_sync_valves_ends_with_a_row_per_valve(monkeypatch):
    """HA failing until WAIT_VALVES, or the wait cancelled: the job ends and
    each listed valve has its failed row."""

    async def ha_failed(instance):
        raise policy.OpError("ha_failed", "HTTP 502")

    async def scenario():
        monkeypatch.setattr(trv, "_gateways_sensor", ha_failed)
        monkeypatch.setattr(trv, "POLL", 0.01)
        monkeypatch.setattr(trv, "WAIT_VALVES", 0.05)
        await trv.start("v2", PROFILE, False, valves=["climate.a", "climate.b"])
        while trv.status("v2")["running"]:
            await asyncio.sleep(0.01)
        failed = trv.status("v2")
        monkeypatch.setattr(trv, "WAIT_VALVES", 60.0)
        await trv.start("v3", PROFILE, False, valves=["climate.a"])
        await asyncio.sleep(0.03)
        for task in list(trv._tasks):
            task.cancel()
        await asyncio.sleep(0.01)
        return failed, trv.status("v3")

    failed, cancelled = asyncio.run(scenario())
    assert failed["error"] == "ha_failed" and not failed["running"]
    assert [(v["entity_id"], v["config"]) for v in failed["valves"]] == [
        ("climate.a", "failed"),
        ("climate.b", "failed"),
    ]
    assert not cancelled["running"] and cancelled["finished_at"]
    assert [v["config"] for v in cancelled["valves"]] == ["failed"]
