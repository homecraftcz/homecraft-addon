"""The ONVIF config flow (homecraft#1140): host and login from go2rtc.yaml,
never from Homecraft and never back to it."""

import asyncio
import base64
import json

import aiohttp
import pytest
from aiohttp import web

from connector import http_proxy, onvif, policy, settings
from connector.policy import OpError

FLOW = "/api/config/config_entries/flow"
GO2RTC = """streams:
  cam_bedroom:
    - ffmpeg:cam_bedroom#audio=opus
    - rtsp://me%40x:p%3Ass@10.0.0.6:554/stream1
  cam_cloud: tapo://cloudpass@10.0.0.7
  cam_env: rtsp://${USER}:${PASS}@10.0.0.8/s
"""


@pytest.fixture
def go2rtc(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CONFIG_ROOT", tmp_path)
    (tmp_path / "go2rtc.yaml").write_text(GO2RTC)
    return tmp_path


def b64(obj) -> str:
    return base64.b64encode(json.dumps(obj).encode()).decode()


def test_configure_body_takes_host_and_login_from_go2rtc(go2rtc):
    assert onvif.configure_body({"auto": False}) == {"auto": False}
    assert onvif.configure_body({"name": "Ložnice", "stream": "cam_bedroom"}) == {
        "name": "Ložnice",
        "host": "10.0.0.6",
        "port": 2020,
        "username": "me@x",
        "password": "p:ss",
    }
    assert onvif.configure_body({"stream": "cam_bedroom", "port": 80})["port"] == 80
    # HA 2026.12 has no `name` in the form (400 on an extra key); older HA requires it
    step = {"name": "x", "stream": "cam_bedroom"}
    assert "name" not in onvif.configure_body(step, {"host", "port", "username", "password"})
    assert onvif.configure_body(step, {"name", "host", "port"})["name"] == "x"
    for stream in ("cam_cloud", "cam_env", "missing"):
        with pytest.raises(OpError) as e:
            onvif.configure_body({"stream": stream})
        assert e.value.code == "refused_content"
    (go2rtc / "go2rtc.yaml").unlink()
    with pytest.raises(OpError):
        onvif.configure_body({"stream": "cam_bedroom"})


def test_policy_onvif_fields():
    ok = lambda d: policy.flow_step_allowed("onvif", json.dumps(d).encode())  # noqa: E731
    assert ok({"auto": False})
    assert ok({"name": "x", "stream": "cam", "port": 2020})
    for bad in (
        {"auto": True},
        {"host": "1.2.3.4"},
        {"password": "x"},
        {"port": True},
        {"port": 0},
    ):
        assert not ok(bad)


def test_scrub_drops_the_form():
    reply = {
        "type": "form",
        "step_id": "configure",
        "errors": {"base": "cannot_connect"},
        "data_schema": [{"name": "password", "default": "p:ss"}],
        "description_placeholders": {"x": "y"},
    }
    out = onvif.scrub({"status": 200, "body_b64": b64(reply)})
    assert json.loads(base64.b64decode(out["body_b64"])) == {
        "type": "form",
        "step_id": "configure",
        "errors": {"base": "cannot_connect"},
    }
    assert (
        onvif.scrub({"status": 500, "body_b64": base64.b64encode(b"oops").decode()})["body_b64"]
        == ""
    )


def test_proxy_onvif_flow(go2rtc, monkeypatch):
    got: list = []

    async def start(request):
        return web.json_response(
            {
                "flow_id": "f1",
                "type": "form",
                "step_id": "user",
                "data_schema": [{"name": "auto", "default": True}],
            }
        )

    async def step(request):
        data = await request.json()
        got.append(data)
        if "auto" in data:
            return web.json_response(
                {
                    "flow_id": "f1",
                    "type": "form",
                    "step_id": "configure",
                    "data_schema": [{"name": "password", "default": ""}],
                }
            )
        return web.json_response(
            {"flow_id": "f1", "type": "create_entry", "result": {"entry_id": "e1"}}
        )

    async def scenario():
        app = web.Application()
        app.router.add_post(FLOW, start)
        app.router.add_post(FLOW + "/{id}", step)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(settings, "CORE_HTTP_URL", url)
        monkeypatch.setattr(settings, "SUPERVISOR_TOKEN", "t")
        try:
            async with aiohttp.ClientSession() as http:
                proxy = http_proxy.HttpProxy(http)
                started = await proxy.handle(
                    {"method": "POST", "path": FLOW, "body_b64": b64({"handler": "onvif"})}
                )
                assert started["status"] == 200

                def post(d):
                    req = {"method": "POST", "path": f"{FLOW}/f1", "body_b64": b64(d)}
                    return proxy.handle(req)

                with pytest.raises(OpError):  # Homecraft never names the host
                    await post({"host": "203.0.113.9", "username": "u", "password": "p"})
                form = await post({"auto": False})
                assert "data_schema" not in json.loads(base64.b64decode(form["body_b64"]))
                done = await post({"name": "Ložnice", "stream": "cam_bedroom"})
                assert json.loads(base64.b64decode(done["body_b64"]))["result"] == {
                    "entry_id": "e1"
                }
        finally:
            await runner.cleanup()

    asyncio.run(scenario())
    assert got == [  # the configure form has no `name` (HA 2026.12): none sent
        {"auto": False},
        {
            "host": "10.0.0.6",
            "port": 2020,
            "username": "me@x",
            "password": "p:ss",
        },
    ]
