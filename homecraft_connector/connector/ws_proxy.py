"""`ws.open|send|close`: WebSocket sessions to HA core, one per backend socket.

Every HA message of a session goes to Homecraft as `{"op": "ws.msg", "session",
"msg"}`, and `{"op": "ws.closed", "session"}` when HA closes it."""

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable

import aiohttp

from . import audit, content, ha_token, policy, settings

logger = logging.getLogger(__name__)

MAX_SESSIONS = 8
MAX_MSG_SIZE = 16 * 1024 * 1024
AUTH_TIMEOUT = 10
SUPERVISOR_TIMEOUT = 10  # HA core's default for `supervisor/api`
SUPERVISOR_MAX_TIMEOUT = 900  # an add-on install: Homecraft waits 900 s (INSTALL_TIMEOUT)

Push = Callable[[dict], Awaitable[None]]


def ha_error(msg_id: object, code: str, message: str) -> dict:
    """A failed command's result, shaped as HA answers it."""
    return {
        "id": msg_id,
        "type": "result",
        "success": False,
        "error": {"code": code, "message": message},
    }


async def connect(
    http: aiohttp.ClientSession, url: str | None = None, token: str | None = None
) -> aiohttp.ClientWebSocketResponse:
    """An authenticated socket to core as the add-on (through the Supervisor),
    or at `url` with `token`."""
    try:
        ws = await http.ws_connect(
            url or settings.CORE_WS_URL,
            max_msg_size=MAX_MSG_SIZE,
            timeout=aiohttp.ClientWSTimeout(ws_close=AUTH_TIMEOUT),
        )
    except (TimeoutError, aiohttp.ClientError, OSError) as e:
        raise policy.OpError("ha_unreachable", type(e).__name__) from None
    try:
        await ws.receive_json(timeout=AUTH_TIMEOUT)  # auth_required
        await ws.send_json({"type": "auth", "access_token": token or settings.SUPERVISOR_TOKEN})
        auth = await ws.receive_json(timeout=AUTH_TIMEOUT)
        if not isinstance(auth, dict) or auth.get("type") != "auth_ok":
            raise policy.OpError("auth_failed", "HA refused the token")
    except BaseException as e:
        await ws.close()
        if isinstance(e, (TimeoutError, aiohttp.ClientError, OSError, TypeError, ValueError)):
            raise policy.OpError("ha_unreachable", type(e).__name__) from None
        raise
    return ws


class Sessions:
    """The HA sessions of one Homecraft connection; `close_all` when it drops."""

    def __init__(
        self,
        http: aiohttp.ClientSession,
        push: Push,
        paused: Callable[[], bool] = lambda: False,
        on_end: Callable[[], None] = lambda: None,
    ) -> None:
        self._http, self._push, self._paused = http, push, paused
        self._on_end = on_end  # a session ended (the client may reconnect once idle)
        self._open: dict[str, tuple[aiohttp.ClientWebSocketResponse, asyncio.Task]] = {}
        self._opening = 0
        self._calls: set[asyncio.Task] = set()  # `supervisor/api` in flight

    @property
    def idle(self) -> bool:
        return not self._open and not self._opening

    async def open(self) -> dict:
        if len(self._open) + self._opening >= MAX_SESSIONS:
            raise policy.OpError("too_many_sessions", f"at most {MAX_SESSIONS}")
        self._opening += 1
        try:
            ws = await self._connect()
        finally:
            self._opening -= 1
        sid = uuid.uuid4().hex
        self._open[sid] = (ws, asyncio.create_task(self._pump(sid, ws)))
        return {"session": sid}

    async def _connect(
        self, url: str | None = None, token: str | None = None
    ) -> aiohttp.ClientWebSocketResponse:
        return await connect(self._http, url, token)

    async def _pump(self, sid: str, ws: aiohttp.ClientWebSocketResponse) -> None:
        try:
            async for m in ws:
                if m.type != aiohttp.WSMsgType.TEXT:
                    continue
                if self._paused():  # set_paused closes the sessions; this covers the gap
                    continue
                try:
                    msg = json.loads(m.data)
                except ValueError:
                    continue
                await self._push({"op": "ws.msg", "session": sid, "msg": msg})
            if self._open.pop(sid, None) is not None:  # HA closed it, not us
                await self._push({"op": "ws.closed", "session": sid})
        except (ConnectionError, aiohttp.ClientError, RuntimeError):
            # Homecraft is gone; its own drop closes every session
            self._open.pop(sid, None)
            await ws.close()
        finally:
            self._on_end()

    async def send(self, sid: str, msg: object) -> str | None:
        """Forward an allowed command (None); refuse any other as HA would
        answer it and return the refusal's code."""
        entry = self._open.get(sid)
        if entry is None:
            raise policy.OpError("unknown_session", "")
        if not policy.ws_allowed(msg):
            kind = msg.get("type") if isinstance(msg, dict) else None
            return await self._refuse(
                sid, msg, "not_allowed", f"{kind} is not allowed by Homecraft Connector"
            )
        if msg["type"] == "supervisor/api":
            # In a task: ws.send runs inline in the read loop, and an install takes minutes.
            task = asyncio.create_task(self._supervisor_reply(sid, msg))
            self._calls.add(task)
            task.add_done_callback(self._calls.discard)
            return None
        if msg["type"] == "lovelace/config/save" and (what := await self._dashboard_refused(msg)):
            e = content.refused(f"lovelace/config/save {msg.get('url_path')}", what)
            return await self._refuse(sid, msg, e.code, e.message)
        if msg["type"] == "lovelace/resources/update" and not await self._own_resource(msg):
            what = "lovelace/resources/update of a resource not Homecraft's own card"
            return await self._refuse(sid, msg, "not_allowed", f"{what} is not allowed")
        await entry[0].send_json(msg)
        return None

    async def _refuse(self, sid: str, msg: object, code: str, message: str) -> str:
        """Answer a refused command as HA would; its code for the audit."""
        logger.info("Odmítnuto: %s", message)
        msg_id = msg.get("id") if isinstance(msg, dict) else None
        await self._push({"op": "ws.msg", "session": sid, "msg": ha_error(msg_id, code, message)})
        return code

    async def _supervisor_reply(self, sid: str, msg: dict) -> None:
        """Off the read loop, so an options write's live read blocks nothing.
        send() has already returned (audited ok as forwarded), so a refusal
        here gets an audit entry of its own."""
        refused = await self._addon_options_refused(msg)
        if refused:
            target = f"supervisor/api {msg.get('method', 'get')} {msg['endpoint']}"
            audit.record("ws.send", target, False, refused.code)
        else:
            reply = await self._supervisor(msg)
        if sid in self._open and not self._paused():
            try:
                if refused:
                    await self._refuse(sid, msg, refused.code, refused.message)
                else:
                    if "result" in reply:
                        reply["result"] = policy.supervisor_reply(msg["endpoint"], reply["result"])
                    await self._push({"op": "ws.msg", "session": sid, "msg": reply})
            except (ConnectionError, aiohttp.ClientError, RuntimeError):
                pass  # Homecraft is gone; its own drop closes every session

    async def _supervisor(self, msg: dict) -> dict:
        """`supervisor/api` straight to the Supervisor, answered as HA core
        answers it: the Supervisor's proxy to core refuses `supervisor/*`
        from add-ons (`unauthorized`). `/ingress/session` the Supervisor
        creates for core only: that one goes to core as the panel's admin."""
        if not settings.SUPERVISOR_URL:
            return ha_error(msg.get("id"), "unsupported", "no Supervisor")
        if msg["endpoint"] == "/ingress/session":
            return await self._ingress_session(msg)
        timeout = msg.get("timeout", SUPERVISOR_TIMEOUT)
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
            timeout = SUPERVISOR_MAX_TIMEOUT  # None = no limit in HA; not here
        timeout = min(max(float(timeout), 1.0), SUPERVISOR_MAX_TIMEOUT)
        try:
            async with self._http.request(
                str(msg.get("method") or "get").upper(),
                settings.SUPERVISOR_URL + msg["endpoint"],
                json=msg.get("data"),
                headers={"Authorization": f"Bearer {settings.SUPERVISOR_TOKEN}"},
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as r:
                try:
                    body = await r.json(content_type=None)
                except ValueError:
                    return ha_error(msg.get("id"), "unknown_error", f"Supervisor HTTP {r.status}")
        except (TimeoutError, aiohttp.ClientError, OSError) as e:
            return ha_error(msg.get("id"), "unknown_error", type(e).__name__)
        if not isinstance(body, dict) or body.get("result") != "ok":
            message = body.get("message") if isinstance(body, dict) else None
            return ha_error(msg.get("id"), "unknown_error", str(message or "error")[:500])
        return {
            "id": msg.get("id"),
            "type": "result",
            "success": True,
            "result": body.get("data", {}),
        }

    async def _ingress_session(self, msg: dict) -> dict:
        """Core directly (not the Supervisor's proxy, which refuses it), with
        the admin token from the panel: core binds the session to that user."""
        token = ha_token.load()
        if token is None:
            return ha_error(
                msg.get("id"),
                "no_ha_token",
                "Ingress needs an HA admin token in the Homecraft Connector panel",
            )
        url = settings.HA_URL.replace("http", "ws", 1) + "/api/websocket"
        try:
            async with asyncio.timeout(3 * AUTH_TIMEOUT):
                ws = await self._connect(url, token)
                try:
                    await ws.send_json(
                        {
                            "id": 1,
                            "type": "supervisor/api",
                            "endpoint": "/ingress/session",
                            "method": "post",
                        }
                    )
                    while not (
                        isinstance(reply := await ws.receive_json(), dict) and reply.get("id") == 1
                    ):
                        pass
                finally:
                    await ws.close()
        except policy.OpError as e:
            code = "ha_token_invalid" if e.code == "auth_failed" else e.code
            return ha_error(msg.get("id"), code, e.message)
        except (TimeoutError, aiohttp.ClientError, OSError, TypeError, ValueError) as e:
            return ha_error(msg.get("id"), "unknown_error", type(e).__name__)
        return {**reply, "id": msg.get("id")}

    async def _dashboard_refused(self, msg: dict) -> str | None:
        """Forbidden actions the saved config brings in that the dashboard in
        HA lacks: the user's own cards never block Homecraft. The live config
        comes over a session of its own, only when the new one has any."""
        config = msg.get("config")
        if not await asyncio.to_thread(content.check_dashboard, config):
            return None
        reply = await self._query({"type": "lovelace/config", "url_path": msg.get("url_path")})
        live = reply.get("result") if reply.get("success") else None  # none yet: whole
        return await asyncio.to_thread(content.check_dashboard, config, live)

    async def _addon_options_refused(self, msg: dict) -> policy.OpError | None:
        """An add-on options write against the add-on's live options (or port
        map), read from the Supervisor just before; a failed read refuses it."""
        found = policy.addon_options_check(msg["endpoint"])
        if found is None:
            return None
        slug, field, check = found
        info = await self._supervisor({"id": None, "endpoint": f"/addons/{slug}/info"})
        result = info.get("result") if info.get("success") else None
        if not isinstance(result, dict) or not isinstance(result.get(field), dict):
            what = "volby bez čtení aktuálních"
        else:
            what = check(msg.get("data"), result[field])
        return content.refused(f"supervisor/api {msg['endpoint']}", what) if what else None

    async def _own_resource(self, msg: dict) -> bool:
        """An update may only touch a resource that already points at one of
        Homecraft's own cards (#731); deleting any stays allowed (#733)."""
        reply = await self._query({"type": "lovelace/resources"})
        resources = reply.get("result") if reply.get("success") else None
        for r in resources if isinstance(resources, list) else ():
            if isinstance(r, dict) and r.get("id") == msg.get("resource_id"):
                url = r.get("url")
                return isinstance(url, str) and bool(policy.OWN_CARD_URL_RE.fullmatch(url))
        return False

    async def _query(self, cmd: dict) -> dict:
        """One command over a session of its own, its result message."""
        ws = await self._connect()
        try:
            await ws.send_json({"id": 1, **cmd})
            while True:
                reply = await ws.receive_json(timeout=AUTH_TIMEOUT)
                if isinstance(reply, dict) and reply.get("id") == 1:
                    return reply
        except (TimeoutError, aiohttp.ClientError, TypeError, ValueError) as e:
            raise policy.OpError("ha_unreachable", type(e).__name__) from None
        finally:
            await ws.close()

    async def close(self, sid: str) -> None:
        entry = self._open.pop(sid, None)
        if entry is not None:
            entry[1].cancel()
            await entry[0].close()

    async def close_all(self, notify: bool = False) -> None:
        """`notify`: tell Homecraft (ws.closed), when its connection stays up."""
        for task in list(self._calls):
            task.cancel()
        sids = list(self._open)
        for sid in sids:
            await self.close(sid)
        for sid in sids if notify else ():
            await self._push({"op": "ws.closed", "session": sid})
