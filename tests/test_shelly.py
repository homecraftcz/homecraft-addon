"""shelly.read / shelly.write (Shelly Wi-Fi device profiles) against fake Shelly devices."""

import asyncio

import pytest
from aiohttp import web

from connector import client, policy, shelly

CCT = {
    "id": 0,
    "name": "Hallway",
    "transition_duration": 3.0,
    "initial_state": "restore_last",
    "min_brightness_on_toggle": 20,
    "night_mode": {"enable": False, "brightness": 10, "active_between": []},
    "default": {"brightness": 100},
}


def _fake(config: dict, calls: list, status: int = 200):
    """A Shelly device on /rpc; SetConfig merges into `config` and bumps cfg_rev."""
    rev = [7]

    async def rpc(request):
        body = await request.json()
        method, p = body["method"], body.get("params") or {}
        calls.append(method)
        if status != 200:
            return web.json_response({"code": status, "message": "no"}, status=status)
        if method == "Shelly.GetDeviceInfo":
            result = {"model": "SHCB-1", "gen": 2, "ver": "1.4.4", "fw_id": "x", "mac": "AA"}
        elif method == "Sys.GetStatus":
            result = {"cfg_rev": rev[0], "uptime": 5}
        elif method == "Shelly.GetConfig":
            result = config
        elif method.endswith(".SetConfig"):
            comp = config[f"{method.split('.')[0].lower()}:{p['id']}"]
            for k, v in p["config"].items():
                comp[k] = {**comp[k], **v} if isinstance(v, dict) else v
            rev[0] += 1
            result = {"restart_required": False}
        else:
            return web.json_response({"id": 1, "error": {"code": -114, "message": "?"}})
        return web.json_response({"id": 1, "result": result})

    app = web.Application()
    app.router.add_post("/rpc", rpc)
    return app


async def _serve(app) -> tuple[web.AppRunner, str]:
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"


def _conn():
    return client._Conn(None, None, lambda: None, None)


def test_read_and_write(monkeypatch):
    monkeypatch.setattr(policy, "device_url", lambda u: u)
    bulb = {"sys": {"device": {"name": "x"}}, "cct:0": dict(CCT)}
    relay = {
        "switch:0": {"id": 0, "initial_state": "off", "in_mode": "flip", "auto_off": False},
        "switch:1": {"id": 1, "initial_state": "on"},
        "input:0": {"id": 0, "type": "switch", "factory_reset": True},
    }
    calls: list = []
    locked_calls: list = []

    async def scenario():
        runners = []
        urls = {}
        for name, app in (
            ("bulb", _fake(bulb, calls)),
            ("relay", _fake(relay, calls)),
            ("locked", _fake({}, locked_calls, status=401)),
        ):
            runner, urls[name] = await _serve(app)
            runners.append(runner)
        closed, urls["offline"] = await _serve(web.Application())
        await closed.cleanup()  # nothing listens there any more
        devices = [{"id": n, "url": u} for n, u in urls.items()]
        read = await client._dispatch("shelly.read", {"devices": devices}, _conn())
        write_req = [
            {"id": "bulb", "url": urls["bulb"], "config": {"cct:0": {"transition_duration": 0}}},
            {
                "id": "relay",
                "url": urls["relay"],
                "config": {
                    "switch:0": {"in_mode": "detached"},
                    "input:0": {"factory_reset": False},
                },
            },
            {"id": "offline", "url": urls["offline"], "config": {"switch:0": {"in_mode": "flip"}}},
        ]
        written = await client._dispatch("shelly.write", {"devices": write_req}, _conn())
        night = [
            {
                "id": "bulb",
                "url": urls["bulb"],
                "config": {"cct:0": {"night_mode": {"enable": True}}},
            }
        ]
        night_on = await client._dispatch("shelly.write", {"devices": night}, _conn())
        for runner in runners:
            await runner.cleanup()
        return read, written, night_on

    read, written, night_on = asyncio.run(scenario())
    got = read["devices"]
    assert got["bulb"] == {
        "ok": True,
        "model": "SHCB-1",
        "gen": 2,
        "fw": "1.4.4",
        "cfg_rev": 7,
        "components": {
            "cct:0": {
                "transition_duration": 3.0,
                "initial_state": "restore_last",
                "min_brightness_on_toggle": 20,
                "night_mode": {"enable": False},
            }
        },
    }
    assert got["relay"]["components"] == {
        "switch:0": {"initial_state": "off", "in_mode": "flip"},
        "input:0": {"factory_reset": True},
    }
    assert got["locked"] == {"ok": False, "error": "auth_required"}
    assert got["offline"] == {"ok": False, "error": "offline"}

    w = written["devices"]
    assert w["bulb"]["components"]["cct:0"]["transition_duration"] == 0
    assert w["bulb"]["cfg_rev"] == 8 and w["bulb"]["restart_required"] is False
    assert w["relay"]["components"] == {
        "switch:0": {"initial_state": "off", "in_mode": "detached"},
        "input:0": {"factory_reset": False},
    }
    assert w["offline"] == {"ok": False, "error": "offline"}
    assert bulb["cct:0"]["name"] == "Hallway"  # only the sent field changed
    assert "CCT.SetConfig" in calls and "Switch.SetConfig" in calls and "Input.SetConfig" in calls
    assert night_on["devices"]["bulb"]["components"]["cct:0"]["night_mode"] == {"enable": True}
    assert bulb["cct:0"]["night_mode"]["brightness"] == 10


@pytest.mark.parametrize(
    "op, device",
    [
        ("shelly.write", {"config": {"switch:1": {"in_mode": "flip"}}}),
        ("shelly.write", {"config": {"switch:0": {"name": "x"}}}),
        ("shelly.write", {"config": {"switch:0": {"in_mode": "toggle"}}}),
        ("shelly.write", {"config": {"cct:0": {"transition_duration": 61}}}),
        ("shelly.write", {"config": {"light:0": {"night_mode": {"brightness": 5}}}}),
        ("shelly.write", {"config": {"sys": {"device": {}}}}),
        ("shelly.write", {"config": {}}),
        ("shelly.write", {}),
        ("shelly.read", {"id": ""}),
    ],
)
def test_bad_input_is_refused_before_any_call(monkeypatch, op, device):
    monkeypatch.setattr(policy, "device_url", lambda u: u)
    calls: list = []
    c = client.Client.__new__(client.Client)  # _handle needs only `paused`
    c.paused = False
    reply = asyncio.run(_handle(c, op, device, calls))
    assert reply["ok"] is False and reply["error"]["code"] == "bad_request"
    assert calls == []


async def _handle(c, op, device, calls):
    runner, url = await _serve(_fake({"switch:0": {}}, calls))
    ok = {"id": "ok", "url": url, "config": {"switch:0": {"in_mode": "flip"}}}
    bad = {"id": "bad", "url": url, **device}
    reply = await c._handle({"id": 1, "op": op, "devices": [ok, bad]}, _conn())
    await runner.cleanup()
    return reply


@pytest.mark.parametrize(
    "url", ["http://8.8.8.8", "http://shelly.local", "https://192.168.1.5", "http://172.30.32.2"]
)
def test_public_or_named_url_refused(url):
    async def scenario():
        return await client._dispatch(
            "shelly.read", {"devices": [{"id": "x", "url": url}]}, _conn()
        )

    with pytest.raises(policy.OpError) as e:
        asyncio.run(scenario())
    assert e.value.code == "bad_request"


def test_audit_target():
    assert client._audit_target({"op": "shelly.write"}) == "Zařízení Shelly"


def test_slow_device_is_offline_and_others_answer(monkeypatch):
    monkeypatch.setattr(policy, "device_url", lambda u: u)
    monkeypatch.setattr(shelly, "RPC_TIMEOUT", 0.3)  # each call fits, all three do not
    monkeypatch.setattr(shelly, "DEVICE_TIMEOUT", 0.5)
    calls: list = []

    async def slow(request):
        await asyncio.sleep(0.2)
        return web.json_response({"id": 1, "result": {}})

    async def scenario():
        slow_app = web.Application()
        slow_app.router.add_post("/rpc", slow)
        slow_runner, slow_url = await _serve(slow_app)
        fast_runner, fast_url = await _serve(_fake({"switch:0": {"in_mode": "flip"}}, calls))
        devices = [{"id": "slow", "url": slow_url}, {"id": "fast", "url": fast_url}]
        got = await client._dispatch("shelly.read", {"devices": devices}, _conn())
        await slow_runner.cleanup()
        await fast_runner.cleanup()
        return got["devices"]

    got = asyncio.run(scenario())
    assert got["slow"] == {"ok": False, "error": "offline"}
    assert got["fast"]["ok"] is True
