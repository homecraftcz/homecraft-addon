"""ws_proxy and http_proxy against a fake HA (aiohttp test server)."""

import asyncio
import base64
import contextlib
import json

import aiohttp
import pytest
from aiohttp import web

from connector import audit, ha_token, http_proxy, policy, settings, ws_proxy
from connector.policy import OpError

DASHBOARDS: dict[str, dict] = {}  # url_path -> live config (lovelace/config)
RESOURCES = [  # lovelace/resources
    {"id": "own", "type": "module", "url": "/local/homecraft/heating-card.js?v=0.2.0"},
    {"id": "own2", "type": "module", "url": "/local/homecraft/energy-card.js"},
    {"id": "hacs", "type": "module", "url": "/hacsfiles/heating-card/heating-card.js?hacstag=1"},
]
TAILSCALE_OPTIONS = {"advertise_routes": [], "share_homeassistant": "disabled", "exit_node": False}
FRIGATE_NETWORK = {"5000/tcp": None, "8555/tcp": 8555, "8555/udp": 8555}


@contextlib.asynccontextmanager
async def fake_ha(monkeypatch, token="t0k"):
    seen: list[dict] = []
    sockets: list[web.WebSocketResponse] = []

    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        sockets.append(ws)
        await ws.send_json({"type": "auth_required"})
        auth = await ws.receive_json()
        if auth.get("access_token") != token:
            await ws.send_json({"type": "auth_invalid"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok"})
        async for msg in ws:
            cmd = msg.json()
            seen.append(cmd)
            if cmd["type"] == "close_me":  # never sent: refused by the allowlist
                break
            result = (
                DASHBOARDS.get(cmd.get("url_path"), 1) if cmd["type"] == "lovelace/config" else 1
            )
            if cmd["type"] == "lovelace/resources":
                result = RESOURCES
            await ws.send_json(
                {"id": cmd["id"], "type": "result", "success": True, "result": result}
            )
        await ws.close()
        return ws

    async def check_config(request):
        seen.append({"auth": request.headers.get("Authorization"), "x": request.headers.get("X")})
        return web.json_response({"result": "valid"})

    async def redirect(request):
        raise web.HTTPFound("/elsewhere")

    async def flow_start(request):
        return web.json_response({"flow_id": "f1", "type": "menu"})

    async def flow_step(request):
        seen.append({"flow": request.method, "id": request.match_info["id"]})
        body = await request.json() if request.can_read_body else {}
        return web.json_response({"type": "create_entry" if "column" in body else "form"})

    async def addon_info(request):  # the Supervisor
        seen.append({"supervisor": request.match_info["slug"]})
        slug = request.match_info["slug"]
        url = "/api/hassio_ingress/tokNR/" if slug == "a0d7b954_nodered" else None
        data = {"ingress_url": url}
        if slug == "a0d7b954_tailscale":
            data["options"] = TAILSCALE_OPTIONS
        if slug == "ccab4aaf_frigate":
            data["network"] = FRIGATE_NETWORK
        if slug == "core_mosquitto":
            data["options"] = {"logins": [{"username": "u", "password": "secret"}]}
        return web.json_response({"result": "ok", "data": data})

    async def addon_options(request):  # the Supervisor
        seen.append({"options": request.match_info["slug"], "data": await request.json()})
        return web.json_response({"result": "ok", "data": {}})

    async def store_install(request):  # the Supervisor refuses
        seen.append(
            {"install": request.match_info["slug"], "auth": request.headers.get("Authorization")}
        )
        return web.json_response({"result": "error", "message": "already installed"}, status=400)

    async def ingress(request):
        seen.append(
            {"ingress": request.match_info["rest"], "auth": request.headers.get("Authorization")}
        )
        return web.json_response([])

    app = web.Application()
    app.router.add_get("/api/websocket", websocket)
    app.router.add_post("/api/config/core/check_config", check_config)
    app.router.add_post("/api/config/config_entries/entry/{id}/reload", redirect)
    app.router.add_post("/api/config/config_entries/flow", flow_start)
    app.router.add_route("*", "/api/config/config_entries/flow/{id}", flow_step)
    app.router.add_get("/addons/{slug}/info", addon_info)
    app.router.add_post("/addons/{slug}/options", addon_options)
    app.router.add_post("/store/addons/{slug}/install", store_install)
    app.router.add_route("*", "/api/hassio_ingress/tokNR/{rest:.*}", ingress)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(settings, "CORE_WS_URL", f"ws://127.0.0.1:{port}/api/websocket")
    monkeypatch.setattr(settings, "CORE_HTTP_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(settings, "HA_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(http_proxy, "_ingress_tokens", {})
    monkeypatch.setattr(http_proxy, "_ingress_refreshed", float("-inf"))
    monkeypatch.setattr(http_proxy, "_ingress_lock", asyncio.Lock())
    monkeypatch.setattr(settings, "SUPERVISOR_TOKEN", token)
    monkeypatch.setattr(settings, "SUPERVISOR_URL", "")
    try:
        yield seen, sockets
    finally:
        await runner.cleanup()


async def _until(pushed, n):
    for _ in range(200):
        if len(pushed) >= n:
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"expected {n} pushes, got {pushed}")


def test_session_forwards_refuses_and_reports_close(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (seen, sockets), aiohttp.ClientSession() as http:
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            sessions = ws_proxy.Sessions(http, push)
            sid = (await sessions.open())["session"]
            await sessions.send(sid, {"id": 1, "type": "get_states"})
            await sessions.send(
                sid, {"id": 2, "type": "call_service", "domain": "shell_command", "service": "x"}
            )
            await _until(pushed, 2)
            replies = {p["msg"]["id"]: p["msg"] for p in pushed}
            assert replies[1]["success"] is True
            assert replies[2]["error"]["code"] == "not_allowed"
            assert [c["type"] for c in seen] == ["get_states"]  # HA never saw the refused one

            await sockets[0].close()  # HA restarts
            await _until(pushed, 3)
            assert pushed[-1] == {"op": "ws.closed", "session": sid}
            with pytest.raises(OpError):
                await sessions.send(sid, {"id": 3, "type": "get_states"})

            sid2 = (await sessions.open())["session"]
            await sessions.close_all()
            with pytest.raises(OpError):
                await sessions.send(sid2, {"id": 1, "type": "get_states"})

    asyncio.run(scenario())


def test_session_limit_and_bad_token(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as _, aiohttp.ClientSession() as http:

            async def push(data):
                pass

            sessions = ws_proxy.Sessions(http, push)
            for _ in range(ws_proxy.MAX_SESSIONS):
                await sessions.open()
            with pytest.raises(OpError) as e:
                await sessions.open()
            assert e.value.code == "too_many_sessions"
            await sessions.close_all()

            monkeypatch.setattr(settings, "SUPERVISOR_TOKEN", "wrong")
            with pytest.raises(OpError) as e:
                await sessions.open()
            assert e.value.code == "auth_failed"

    asyncio.run(scenario())


def b64(data: dict) -> str:
    return base64.b64encode(json.dumps(data).encode()).decode()


def test_http_core_token_redirect_and_refusal(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            proxy = http_proxy.HttpProxy(http)
            ok = await proxy.handle(
                {
                    "method": "POST",
                    "path": "/api/config/core/check_config",
                    "headers": {"Authorization": "Bearer homecraft", "X": "y"},
                    "body_b64": None,
                },
            )
            assert ok["status"] == 200
            assert base64.b64decode(ok["body_b64"]) == b'{"result": "valid"}'
            assert seen == [{"auth": "Bearer t0k", "x": None}]  # own token, nothing else

            moved = await proxy.handle(
                {"method": "POST", "path": "/api/config/config_entries/entry/e1/reload"},
            )
            assert moved["status"] == 302  # returned, not followed
            assert moved["headers"]["Location"] == "/elsewhere"

            with pytest.raises(OpError) as e:
                await proxy.handle({"method": "GET", "path": "/api/states"})
            assert e.value.code == "not_allowed"
            with pytest.raises(OpError) as e:  # no Supervisor
                await proxy.handle({"method": "GET", "path": "/api/hassio_ingress/tok/flows"})
            assert e.value.code == "unsupported"
            with pytest.raises(OpError) as e:
                await proxy.handle(
                    {"method": "POST", "path": "/api/x", "body_b64": "A" * (13 << 20)}
                )
            assert e.value.code == "too_large"

    asyncio.run(scenario())


def test_http_influxdb_flow_only_own_and_private(monkeypatch):
    flow = "/api/config/config_entries/flow"

    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            proxy = http_proxy.HttpProxy(http)

            async def step(method, body=None, flow_id="f1"):
                req = {"method": method, "path": f"{flow}/{flow_id}"}
                return await proxy.handle({**req, "body_b64": b64(body) if body else None})

            with pytest.raises(OpError):  # a flow this connection did not start
                await step("POST", {"next_step_id": "configure_v1"})
            started = await proxy.handle(
                {"method": "POST", "path": flow, "body_b64": b64({"handler": "influxdb"})}
            )
            assert started["status"] == 200
            assert (await step("POST", {"next_step_id": "configure_v1"}))["status"] == 200
            for url in ("http://a0d7b954-influxdb:8086", "http://10.0.0.5:8086"):
                assert (await step("POST", {"url": url, "database": "h"}))["status"] == 200
            for url in ("http://8.8.8.8:8086", "http://127.0.0.1:8086", "http://no.such.invalid"):
                with pytest.raises(OpError) as e:
                    await step("POST", {"url": url, "database": "h"})
                assert e.value.code == "not_allowed"
            with pytest.raises(OpError):
                await step("POST", {"next_step_id": "configure_v1"}, flow_id="other")
            assert (await step("DELETE"))["status"] == 200
            with pytest.raises(OpError):  # gone after the DELETE
                await step("DELETE")
            assert [s for s in seen if "flow" in s] == [{"flow": "POST", "id": "f1"}] * 3 + [
                {"flow": "DELETE", "id": "f1"}
            ]

    asyncio.run(scenario())


def test_http_library_flow_only_its_fields(monkeypatch):
    flow = "/api/config/config_entries/flow"

    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            proxy = http_proxy.HttpProxy(http)
            started = await proxy.handle(
                {"method": "POST", "path": flow, "body_b64": b64({"handler": "sql"})}
            )
            assert started["status"] == 200

            async def step(body):
                return await proxy.handle(
                    {"method": "POST", "path": f"{flow}/f1", "body_b64": b64(body)}
                )

            assert (await step({"name": "HFB recorder database size"}))["status"] == 200
            for body in (
                {"name": "x", "db_url": "sqlite:////config/secrets.db"},
                {"url": "http://a0d7b954-influxdb:8086"},
            ):
                with pytest.raises(OpError) as e:
                    await step(body)
                assert e.value.code == "not_allowed"
            last = {"query": next(iter(policy.SQL_QUERIES)), "column": "size"}
            assert (await step(last))["status"] == 200  # create_entry: the flow is gone
            with pytest.raises(OpError):
                await step({"name": "again"})
            assert [s for s in seen if "flow" in s] == [{"flow": "POST", "id": "f1"}] * 2

    asyncio.run(scenario())


def test_http_ingress_per_addon_routes(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            monkeypatch.setattr(settings, "SUPERVISOR_URL", settings.HA_URL)
            proxy = http_proxy.HttpProxy(http)
            ok = await proxy.handle(
                {
                    "method": "GET",
                    "path": "/api/hassio_ingress/tokNR/flows",
                    "headers": {"Cookie": "ingress_session=s", "Authorization": "Bearer x"},
                }
            )
            assert ok["status"] == 200
            assert {"ingress": "flows", "auth": None} in seen  # no token to an add-on
            for method, path in [
                ("POST", "/api/hassio_ingress/tokNR/nodes"),  # Node-RED: no module installs
                ("GET", "/api/hassio_ingress/tokNR/settings"),
                ("GET", "/api/hassio_ingress/unknown/flows"),
                ("GET", "/api/hassio_ingress/unknown2/flows"),
            ]:
                with pytest.raises(OpError) as e:
                    await proxy.handle({"method": method, "path": path})
                assert e.value.code == "not_allowed"
            # the unknown tokens asked the Supervisor once (rate limit), not per request
            asked = [s for s in seen if "supervisor" in s]
            assert len(asked) == len(http_proxy.policy.INGRESS_ROUTES)

    asyncio.run(scenario())


def test_paused_sessions_push_nothing_and_close_all_notifies(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            pushed: list[dict] = []
            paused = [False]

            async def push(data):
                pushed.append(data)

            sessions = ws_proxy.Sessions(http, push, lambda: paused[0])
            sid = (await sessions.open())["session"]
            paused[0] = True
            await sessions.send(sid, {"id": 1, "type": "get_states"})
            for _ in range(100):
                if seen:
                    break
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)  # HA has answered by now
            assert seen and pushed == []
            await sessions.close_all(notify=True)
            assert pushed == [{"op": "ws.closed", "session": sid}]

    asyncio.run(scenario())


def test_dashboard_save_with_a_forbidden_action_is_refused(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            sessions = ws_proxy.Sessions(http, push)
            sid = (await sessions.open())["session"]
            tap = {"action": "perform-action", "perform_action": "shell_command.x"}
            bad = {"views": [{"cards": [{"type": "button", "tap_action": tap}]}]}
            ok = {"views": [{"cards": [{"type": "tile", "entity": "light.a"}]}]}
            for i, config in ((1, bad), (2, ok)):
                msg = {"id": i, "type": "lovelace/config/save", "url_path": "d", "config": config}
                await sessions.send(sid, msg)
            await _until(pushed, 2)
            replies = {p["msg"]["id"]: p["msg"] for p in pushed}
            assert replies[1]["error"] == {
                "code": "refused_content",
                "message": "lovelace/config/save d: perform_action: shell_command.x "
                "není přes Homecraft Connector povolený",
            }
            assert replies[2]["success"] is True
            saved = [c["id"] for c in seen if c["type"] == "lovelace/config/save"]
            assert saved == [2]
            # the user's own card with that action, Homecraft adds a section: passes
            monkeypatch.setitem(DASHBOARDS, "mine", bad)
            ours = {"views": [*bad["views"], {"cards": [{"type": "tile"}]}]}
            msg = {"id": 3, "type": "lovelace/config/save", "url_path": "mine", "config": ours}
            await sessions.send(sid, msg)
            await _until(pushed, 3)
            assert pushed[-1]["msg"] == {"id": 3, "type": "result", "success": True, "result": 1}
            await sessions.close_all()

    asyncio.run(scenario())


def test_resource_update_only_of_own_cards(monkeypatch):
    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            sessions = ws_proxy.Sessions(http, push)
            sid = (await sessions.open())["session"]
            url = "/local/homecraft/heating-card.js?v=0.3.0"
            for i, rid in enumerate(("own", "own2", "hacs", "missing"), 1):
                msg = {"id": i, "type": "lovelace/resources/update", "resource_id": rid}
                await sessions.send(sid, {**msg, "res_type": "module", "url": url})
            await sessions.send(
                sid, {"id": 5, "type": "lovelace/resources/delete", "resource_id": "hacs"}
            )
            await _until(pushed, 5)
            replies = {p["msg"]["id"]: p["msg"] for p in pushed}
            assert replies[1]["success"] is True and replies[2]["success"] is True
            assert replies[3]["error"]["code"] == "not_allowed"
            assert replies[4]["error"]["code"] == "not_allowed"
            assert replies[5]["success"] is True
            updated = [c["resource_id"] for c in seen if c["type"] == "lovelace/resources/update"]
            assert updated == ["own", "own2"]
            await sessions.close_all()

    asyncio.run(scenario())


def test_supervisor_api_goes_to_the_supervisor(monkeypatch):
    """HA core runs `supervisor/api` for admins only; the add-on asks the
    Supervisor itself and answers as core would."""

    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            monkeypatch.setattr(settings, "SUPERVISOR_URL", settings.HA_URL)
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            sessions = ws_proxy.Sessions(http, push)
            sid = (await sessions.open())["session"]
            info = {"type": "supervisor/api", "endpoint": "/addons/a0d7b954_nodered/info"}
            await sessions.send(sid, {"id": 1, **info, "method": "get"})
            await sessions.send(
                sid,
                {
                    "id": 2,
                    "type": "supervisor/api",
                    "endpoint": "/store/addons/a0d7b954_influxdb/install",
                    "method": "post",
                    "timeout": None,
                },
            )
            await _until(pushed, 2)
            replies = {p["msg"]["id"]: p["msg"] for p in pushed}
            assert replies[1] == {
                "id": 1,
                "type": "result",
                "success": True,
                "result": {"ingress_url": "/api/hassio_ingress/tokNR/"},
            }
            assert replies[2]["success"] is False
            assert replies[2]["error"] == {"code": "unknown_error", "message": "already installed"}
            assert {"install": "a0d7b954_influxdb", "auth": "Bearer t0k"} in seen
            assert not [c for c in seen if c.get("type") == "supervisor/api"]  # core never asked

    asyncio.run(scenario())


def test_ingress_session_goes_to_core_as_the_admin(monkeypatch):
    """The Supervisor creates ingress sessions for core only, and its proxy
    refuses `supervisor/*` from add-ons: the panel's admin token asks core."""

    async def scenario():
        async with (
            fake_ha(monkeypatch, token="admin") as (seen, _),
            aiohttp.ClientSession() as http,
        ):
            monkeypatch.setattr(settings, "SUPERVISOR_URL", settings.HA_URL)
            monkeypatch.setattr(settings, "SUPERVISOR_TOKEN", "not-admin")
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            sessions = ws_proxy.Sessions(http, push)
            msg = {"type": "supervisor/api", "endpoint": "/ingress/session", "method": "post"}
            no_token = await sessions._supervisor({"id": 7, **msg})
            ha_token.save("wrong")
            wrong = await sessions._supervisor({"id": 8, **msg})
            ha_token.save("admin")
            ok = await sessions._supervisor({"id": 9, **msg})
            assert no_token["error"]["code"] == "no_ha_token"
            assert wrong["error"]["code"] == "ha_token_invalid"
            assert ok == {"id": 9, "type": "result", "success": True, "result": 1}
            assert [c for c in seen if c.get("type") == "supervisor/api"] == [{"id": 1, **msg}]

    asyncio.run(scenario())


def test_tailscale_options_only_the_allowed_keys_change(monkeypatch):
    """Checked against the add-on's live options; a failed read refuses."""

    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            sessions = ws_proxy.Sessions(http, push)
            sid = (await sessions.open())["session"]
            ok = {**TAILSCALE_OPTIONS, "advertise_routes": ["192.168.1.0/24"]}
            bad = {**TAILSCALE_OPTIONS, "exit_node": True}
            post = {"type": "supervisor/api", "method": "post"}
            post["endpoint"] = "/addons/a0d7b954_tailscale/options"
            # checked in the call's task: send() itself forwards (None)
            assert await sessions.send(sid, {"id": 1, **post, "data": {"options": ok}}) is None
            await _until(pushed, 1)  # no Supervisor: the read fails
            monkeypatch.setattr(settings, "SUPERVISOR_URL", settings.HA_URL)
            assert await sessions.send(sid, {"id": 2, **post, "data": {"options": bad}}) is None
            assert await sessions.send(sid, {"id": 3, **post, "data": {"options": ok}}) is None
            await _until(pushed, 3)
            replies = {p["msg"]["id"]: p["msg"] for p in pushed}
            assert replies[1]["error"]["code"] == "refused_content"
            assert replies[2]["error"] == {
                "code": "refused_content",
                "message": "supervisor/api /addons/a0d7b954_tailscale/options: klíč exit_node "
                "není přes Homecraft Connector povolený",
            }
            assert replies[3]["success"] is True
            written = [c for c in seen if "options" in c]
            assert written == [{"options": "a0d7b954_tailscale", "data": {"options": ok}}]
            target = "supervisor/api post /addons/a0d7b954_tailscale/options"
            refusals = [(r["target"], r["code"]) for r in audit.recent() if not r["ok"]]
            assert refusals == [(target, "refused_content")] * 2
            await sessions.close_all()

    asyncio.run(scenario())


def test_frigate_network_checked_against_the_live_port_map(monkeypatch):
    """homecraft#966: the full map from the add-on's info, only 8555 unmapped."""

    async def scenario():
        async with fake_ha(monkeypatch) as (seen, _), aiohttp.ClientSession() as http:
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            monkeypatch.setattr(settings, "SUPERVISOR_URL", settings.HA_URL)
            sessions = ws_proxy.Sessions(http, push)
            sid = (await sessions.open())["session"]
            ok = {**FRIGATE_NETWORK, "8555/tcp": None, "8555/udp": None}
            post = {"type": "supervisor/api", "method": "post"}
            post["endpoint"] = "/addons/ccab4aaf_frigate/options"
            bad = {**ok, "5000/tcp": 5000}
            assert await sessions.send(sid, {"id": 1, **post, "data": {"network": bad}}) is None
            assert await sessions.send(sid, {"id": 2, **post, "data": {"network": ok}}) is None
            await _until(pushed, 2)
            replies = {p["msg"]["id"]: p["msg"] for p in pushed}
            assert replies[1]["error"]["code"] == "refused_content"
            assert "port '5000/tcp': 5000" in replies[1]["error"]["message"]
            assert replies[2]["success"] is True
            written = [c for c in seen if "options" in c]
            assert written == [{"options": "ccab4aaf_frigate", "data": {"network": ok}}]
            await sessions.close_all()

    asyncio.run(scenario())


def test_addon_info_options_are_not_passed_on(monkeypatch):
    """Mosquitto's info carries its logins' passwords: Homecraft gets no options."""

    async def scenario():
        async with fake_ha(monkeypatch) as _, aiohttp.ClientSession() as http:
            pushed: list[dict] = []

            async def push(data):
                pushed.append(data)

            monkeypatch.setattr(settings, "SUPERVISOR_URL", settings.HA_URL)
            sessions = ws_proxy.Sessions(http, push)
            sid = (await sessions.open())["session"]
            for i, slug in enumerate(("core_mosquitto", "a0d7b954_tailscale"), 1):
                info = {"id": i, "type": "supervisor/api", "endpoint": f"/addons/{slug}/info"}
                assert await sessions.send(sid, info) is None
            await _until(pushed, 2)
            replies = {p["msg"]["id"]: p["msg"]["result"] for p in pushed}
            assert "options" not in replies[1] and "ingress_url" in replies[1]
            assert replies[2]["options"] == TAILSCALE_OPTIONS
            await sessions.close_all()

    asyncio.run(scenario())
