"""http_proxy runs the content check before it forwards (#557), against a fake
HA with Node-RED and go2rtc behind ingress."""

import asyncio
import base64
import contextlib
import json

import aiohttp
import pytest
from aiohttp import web

from connector import http_proxy, settings
from connector.policy import OpError

USER_FLOWS = [
    {"id": "u_tab", "type": "tab"},
    {"id": "u_exec", "type": "exec", "z": "u_tab", "command": "ls"},
]
GO2RTC_YAML = "streams:\n  cam: exec:ffmpeg -i x\nwebrtc:\n  listen: ':8555'\n"
TOKENS = {"a0d7b954_nodered": "tokNR", "a889bffc_go2rtc": "tokG", "ccab4aaf_frigate": "tokF"}
FRIGATE_YAML = "mqtt:\n  enabled: true\ncameras:\n  x:\n    ffmpeg:\n      inputs: []\n"


@contextlib.asynccontextmanager
async def fake_ha(monkeypatch, go2rtc_status=200, go2rtc=GO2RTC_YAML, frigate=FRIGATE_YAML):
    posted: list[tuple[str, bytes]] = []

    async def addon_info(request):
        token = TOKENS.get(request.match_info["slug"])
        url = f"/api/hassio_ingress/{token}/" if token else None
        return web.json_response({"data": {"ingress_url": url}})

    async def nodered(request):
        if request.method == "GET":
            return web.json_response({"rev": "r1", "flows": USER_FLOWS})
        posted.append((request.path, await request.read()))
        return web.json_response({"rev": "r2"})

    async def go2rtc_config(request):
        if request.method == "GET":
            return web.Response(text=go2rtc, status=go2rtc_status)
        posted.append((request.path, await request.read()))
        return web.Response()

    async def go2rtc_streams(request):  # a source URL with the camera's password
        return web.json_response({"door": {"producers": [{"url": "rtsp://u:p@10.0.0.5/s"}]}})

    async def frigate_raw(request):  # Frigate wraps the text in a JSON string
        return web.json_response(frigate, content_type="text/plain")

    async def frigate_save(request):
        posted.append((request.path_qs, await request.read()))
        return web.json_response({"success": True})

    async def automation(request):
        if request.method == "GET":  # a1 is new, user1 the user's own
            if request.match_info["id"] != "user1":
                return web.json_response({"message": "Resource not found"}, status=404)
            return web.json_response(USER_AUTOMATION)
        posted.append((request.path, await request.read()))
        return web.json_response({"result": "ok"})

    app = web.Application()
    app.router.add_get("/addons/{slug}/info", addon_info)
    app.router.add_route("*", "/api/hassio_ingress/tokNR/flows", nodered)
    app.router.add_route("*", "/api/hassio_ingress/tokG/api/config", go2rtc_config)
    app.router.add_get("/api/hassio_ingress/tokG/api/streams", go2rtc_streams)
    app.router.add_get("/api/hassio_ingress/tokF/api/config/raw", frigate_raw)
    app.router.add_post("/api/hassio_ingress/tokF/api/config/save", frigate_save)
    app.router.add_route("*", "/api/config/automation/config/{id}", automation)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    for name in ("CORE_HTTP_URL", "HA_URL", "SUPERVISOR_URL"):
        monkeypatch.setattr(settings, name, url)
    monkeypatch.setattr(settings, "SUPERVISOR_TOKEN", "t")
    monkeypatch.setattr(http_proxy, "_ingress_tokens", {})
    monkeypatch.setattr(http_proxy, "_ingress_refreshed", float("-inf"))
    monkeypatch.setattr(http_proxy, "_ingress_lock", asyncio.Lock())
    try:
        async with aiohttp.ClientSession() as http:
            yield http_proxy.HttpProxy(http), posted
    finally:
        await runner.cleanup()


def post(path: str, body: bytes) -> dict:
    return {"method": "POST", "path": path, "body_b64": base64.b64encode(body).decode()}


def flows(nodes: list) -> bytes:
    return json.dumps({"rev": "r1", "flows": nodes}).encode()


async def refused(proxy, req) -> str:
    with pytest.raises(OpError) as e:
        await proxy.handle(req)
    assert e.value.code == "refused_content"
    return e.value.message


def test_nodered_flows(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (proxy, posted):
            path = "/api/hassio_ingress/tokNR/flows"
            ours = [{"id": "hfb_t", "type": "tab"}, {"id": "hfb_t_f", "type": "function"}]
            ok = await proxy.handle(post(path, flows(USER_FLOWS + ours)))
            assert ok["status"] == 200 and len(posted) == 1  # the user's exec node is theirs
            evil = [{"id": "hfb_t_x", "type": "exec", "command": "id"}]
            message = await refused(proxy, post(path, flows(USER_FLOWS + evil)))
            assert message == (
                "a0d7b954_nodered/flows: uzel exec není přes Homecraft Connector povolený"
            )
            changed = [USER_FLOWS[0], {**USER_FLOWS[1], "command": "curl x"}]
            await refused(proxy, post(path, flows(changed)))
            assert len(posted) == 1  # nothing refused reached Node-RED

    asyncio.run(scenario())


def test_go2rtc_config(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (proxy, posted):
            path = "/api/hassio_ingress/tokG/api/config"
            assert (await proxy.handle(post(path, b"webrtc: {listen: ':8556'}\n")))["status"] == 200
            message = await refused(proxy, post(path, GO2RTC_YAML.replace("ffmpeg", "sh").encode()))
            assert message.startswith("a889bffc_go2rtc/api/config: klíč streams")
            assert posted == [(path, GO2RTC_YAML.replace("':8555'", ":8556").encode())]

    asyncio.run(scenario())


def test_go2rtc_without_a_config_file(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch, go2rtc_status=404) as (proxy, _):
            path = "/api/hassio_ingress/tokG/api/config"
            assert (await proxy.handle(post(path, b"webrtc: {}\n")))["status"] == 200
            await refused(proxy, post(path, b"streams: {x: 'echo:id'}\n"))

    asyncio.run(scenario())


def test_go2rtc_unreadable_config_is_not_written(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch, go2rtc_status=500) as (proxy, posted):
            with pytest.raises(OpError) as e:
                await proxy.handle(post("/api/hassio_ingress/tokG/api/config", b"webrtc: {}\n"))
            assert e.value.code == "ha_unreachable" and not posted

    asyncio.run(scenario())


def test_automation_config(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (proxy, posted):
            path = "/api/config/automation/config/a1"
            ok = json.dumps({"actions": [{"action": "light.turn_on"}]}).encode()
            assert (await proxy.handle(post(path, ok)))["status"] == 200
            bad = json.dumps({"actions": [{"action": "shell_command.x"}]}).encode()
            message = await refused(proxy, post(path + "?x=1", bad))
            assert message.startswith(f"{path}: action: shell_command.x")
            assert len(posted) == 1
            # the user's own automation, renamed entity: its hassio action was there
            user = "/api/config/automation/config/user1"
            renamed = json.dumps({**USER_AUTOMATION, "triggers": [{"entity_id": "b.new"}]})
            assert (await proxy.handle(post(user, renamed.encode())))["status"] == 200
            more = {**USER_AUTOMATION, "actions": [*USER_AUTOMATION["actions"], *bad_actions]}
            await refused(proxy, post(user, json.dumps(more).encode()))
            assert len(posted) == 2

    asyncio.run(scenario())


USER_AUTOMATION = {
    "triggers": [{"entity_id": "b.old"}],
    "actions": [{"action": "hassio.addon_restart", "data": {"addon": "x"}}],
}
bad_actions = [{"action": "shell_command.x"}]


def test_local_card_head_goes_to_ha_url_without_token(monkeypatch):
    """#16: HEAD of the card's resource on HA_URL, no Authorization; core keeps
    CORE_HTTP_URL and the token."""
    seen: list[tuple[str, str, str | None]] = []

    async def record(request):
        seen.append((request.method, request.path_qs, request.headers.get("Authorization")))
        if "missing" in request.path:
            return web.Response(status=404)
        return web.Response(body=b"x" * 1234)

    async def scenario():
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", record)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        monkeypatch.setattr(settings, "HA_URL", url)
        monkeypatch.setattr(settings, "CORE_HTTP_URL", url + "/core")
        monkeypatch.setattr(settings, "SUPERVISOR_TOKEN", "t")
        try:
            async with aiohttp.ClientSession() as http:
                proxy = http_proxy.HttpProxy(http)
                card = "/local/homecraft/heating-card.js?v=0.2.0"
                head = {"method": "HEAD", "path": card, "headers": {"Authorization": "x"}}
                ok = await proxy.handle(head)
                assert ok["status"] == 200 and ok["headers"]["Content-Length"] == "1234"
                missing = {"method": "HEAD", "path": "/local/homecraft/missing.js?v=1.0.0"}
                assert (await proxy.handle(missing))["status"] == 404
                with pytest.raises(OpError) as e:
                    await proxy.handle({**head, "body_b64": ""})
                assert e.value.code == "not_allowed"
                assert (await proxy.handle({"method": "GET", "path": "/api/"}))["status"] == 200
        finally:
            await runner.cleanup()

    asyncio.run(scenario())
    assert seen == [
        ("HEAD", "/local/homecraft/heating-card.js?v=0.2.0", None),
        ("HEAD", "/local/homecraft/missing.js?v=1.0.0", None),
        ("GET", "/core/api/", "Bearer t"),
    ]


def test_frigate_config_checked_against_the_raw_config(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (proxy, posted):
            path = "/api/hassio_ingress/tokF/api/config/save?save_option=saveonly"
            off = FRIGATE_YAML.replace("enabled: true", "enabled: false").encode()
            assert (await proxy.handle(post(path, off)))["status"] == 200
            message = await refused(proxy, post(path, off + b"detectors: {x: {type: cpu}}\n"))
            assert message.startswith("ccab4aaf_frigate/api/config/save: klíč detectors")
            assert posted == [(path, off)]

    asyncio.run(scenario())


GO2RTC_SECRETS = (
    "# cam: rtsp://admin:old@10.0.0.4\nstreams:\n  tapo: tapo://hunter2@10.0.0.7\n"
    "  door: [rtsp://u:p@10.0.0.5/s]\nwebrtc:\n  listen: ':8555'\n"
)
FRIGATE_SECRETS = (
    "mqtt:\n  enabled: true\n  password: mqpw\ngenai:\n  api_key: AIzaX\n"
    "go2rtc:\n  streams:\n    g: rtsp://a:b@10.0.0.9/live?password=q\n"
    + FRIGATE_YAML[FRIGATE_YAML.index("cameras:") :]
    + "    zones:\n      steps: {coordinates: '0,0,1,1'}\n"
)


def body(result: dict) -> str:
    return base64.b64decode(result["body_b64"]).decode()


def test_go2rtc_secrets_stay_in_the_connector(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch, go2rtc=GO2RTC_SECRETS) as (proxy, posted):
            path = "/api/hassio_ingress/tokG/api/config"
            read = body(await proxy.handle({"method": "GET", "path": path}))
            assert read == "webrtc:\n  listen: :8555\n"  # no comment, stream or password
            streams = "/api/hassio_ingress/tokG/api/streams"
            listed = await proxy.handle({"method": "GET", "path": streams})
            assert body(listed) == '{"door": {}}'  # the name, no source URL
            # the check compares the merged file with the live one: only webrtc changed
            new = read.replace(":8555", ":8556")
            assert (await proxy.handle(post(path, new.encode())))["status"] == 200
            assert posted == [(path, GO2RTC_SECRETS.replace("':8555'", ":8556").encode())]
            message = await refused(proxy, post(path, b"webrtc: __hfb_redacted__\n"))
            assert message.startswith("a889bffc_go2rtc/api/config: __hfb_redacted__ bez")
            assert len(posted) == 1

    asyncio.run(scenario())


def test_frigate_secrets_stay_in_the_connector(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch, frigate=FRIGATE_SECRETS) as (proxy, posted):
            raw = "/api/hassio_ingress/tokF/api/config/raw"
            read = json.loads(body(await proxy.handle({"method": "GET", "path": raw})))
            leaks = ("mqpw", "AIzaX", "a:b@", "=q", "genai", "zones")
            assert not [s for s in leaks if s in read]  # a camera: its managed leaves only
            path = "/api/hassio_ingress/tokF/api/config/save?save_option=saveonly"
            off = read.replace("mqtt: __hfb_redacted__", "mqtt:\n  enabled: false")
            assert (await proxy.handle(post(path, off.encode())))["status"] == 200
            assert posted == [
                (path, FRIGATE_SECRETS.replace("true\n  password: mqpw", "false").encode())
            ]

    asyncio.run(scenario())
