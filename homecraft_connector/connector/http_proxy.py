"""The `http` operation: core REST with the agent's token, add-on ingress and
HEAD of Homecraft's own card under /local without one."""

import asyncio
import base64
import ipaddress
import json
import logging
import socket
import time

import aiohttp
from yarl import URL

from . import content, network_devices, onvif, policy, settings

logger = logging.getLogger(__name__)

# Base64 makes 12 MiB of 9 MiB: with headers and the envelope well under the
# 16 MiB frame (client.send refuses anything bigger anyway).
MAX_BODY = 9 * 1024 * 1024
TIMEOUT = aiohttp.ClientTimeout(total=300)
CORE_HEADERS = frozenset({"content-type", "accept"})
INGRESS_HEADERS = CORE_HEADERS | {
    "cookie",
    "node-red-api-version",
    "node-red-deployment-type",
    "x-requested-with",  # Chronograf's CSRF check (influxdb_admin)
}
# aiohttp has already decoded and de-chunked the body it hands back.
DROPPED_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding"})
INGRESS_REFRESH_EVERY = 30.0  # seconds; an unknown token asks the Supervisor at most this often

# slug -> ingress token, from the Supervisor's /addons/<slug>/info
_ingress_tokens: dict[str, str] = {}
_ingress_refreshed = float("-inf")
_ingress_lock = asyncio.Lock()


async def _refresh_ingress(session: aiohttp.ClientSession) -> None:
    for slug in policy.INGRESS_ROUTES:
        try:
            async with session.get(
                f"{settings.SUPERVISOR_URL}/addons/{slug}/info",
                headers={"Authorization": f"Bearer {settings.SUPERVISOR_TOKEN}"},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                info = (await resp.json()).get("data") or {}
        except (TimeoutError, aiohttp.ClientError, OSError, ValueError, AttributeError):
            continue  # not installed, or the Supervisor is busy: not ours to reach
        url = info.get("ingress_url") if isinstance(info, dict) else None
        if isinstance(url, str) and (m := policy.INGRESS_RE.fullmatch(url)):
            _ingress_tokens[slug] = m.group(1)


async def _ingress_slug(session: aiohttp.ClientSession, token: str) -> str | None:
    global _ingress_refreshed
    if not settings.SUPERVISOR_URL:
        raise policy.OpError("unsupported", "no Supervisor, no ingress")
    async with _ingress_lock:
        known = {t: s for s, t in _ingress_tokens.items()}
        if token not in known and time.monotonic() - _ingress_refreshed >= INGRESS_REFRESH_EVERY:
            _ingress_refreshed = time.monotonic()
            await _refresh_ingress(session)  # a restarted add-on gets a new token
            known = {t: s for s, t in _ingress_tokens.items()}
    return known.get(token)


async def _host_allowed(host: str) -> bool:
    """The InfluxDB add-on, or a host that resolves to private addresses only
    (the project's InfluxDB without a Supervisor), like influxdb_admin._integration_url."""
    if host == policy.INFLUXDB_ADDON_HOST:
        return True
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    addrs = {ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos}
    return bool(addrs) and all(a.is_private and not a.is_loopback for a in addrs)


def _flow_done(result: dict) -> bool:
    """HA created the entry or aborted: the flow is gone."""
    try:
        reply = json.loads(base64.b64decode(result["body_b64"]))
    except (ValueError, KeyError, TypeError):
        return False
    return isinstance(reply, dict) and reply.get("type") in ("create_entry", "abort")


# A whole-config write (ingress slug, subpath) -> (the subpath that reads it
# live, whether a 404 there means no config yet: checked as empty).
LIVE_READS = {
    (policy.NODE_RED, "/flows"): ("/flows", False),
    (policy.GO2RTC, "/api/config"): ("/api/config", True),
    (policy.FRIGATE, "/api/config/save"): ("/api/config/raw", True),
}
# Reads that reach Homecraft as only what it manages (#64): never a user's
# key, comment, stream source or password.
FILTERED_READS = {
    (policy.GO2RTC, "/api/config"): content.go2rtc_read,
    (policy.GO2RTC, "/api/streams"): content.go2rtc_streams_read,
    (policy.FRIGATE, "/api/config/raw"): content.frigate_read,
}


def _unwrap(text: str) -> str:
    """Frigate's /api/config/raw: the config text as a JSON string."""
    try:
        data = json.loads(text)
    except ValueError:
        return text
    return data if isinstance(data, str) else text


def _filtered(slug: str, subpath: str, result: dict) -> str:
    """FILTERED_READS: the body_b64 for Homecraft. An error answer goes as it
    is; a body that does not parse not at all."""
    if result["status"] != 200:
        return result["body_b64"]
    text = base64.b64decode(result["body_b64"]).decode(errors="replace")
    inner = _unwrap(text) if slug == policy.FRIGATE else text
    out = FILTERED_READS[(slug, subpath)](inner)
    if out is None:
        raise policy.OpError("refused_content", f"{slug}{subpath}: neplatná odpověď")
    if inner != text:  # Frigate's JSON string
        out = json.dumps(out)
    return base64.b64encode(out.encode()).decode()


class HttpProxy:
    """The `http` operation for one Homecraft connection."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        self._session = session
        self._flows: dict[str, str] = {}  # config flows this connection started -> handler
        self._onvif_fields: dict[str, set[str] | None] = {}  # ONVIF flow -> its form's fields

    async def core(self, method: str, path: str) -> dict:
        """A core REST call the agent makes itself (config.packages_include), not
        one Homecraft asked for: no allowlist."""
        return await self._forward("core", method, path, {}, None)

    async def handle(self, req: dict) -> dict:
        method, path = req["method"], req["path"]
        if not isinstance(method, str):
            raise TypeError("method must be a string")
        method = method.upper()
        body = base64.b64decode(req["body_b64"]) if req.get("body_b64") is not None else None
        if body is not None and len(body) > MAX_BODY:
            raise policy.OpError("too_large", "request body is too large")
        refused = policy.not_allowed(f"{method} {str(path).split('?', 1)[0]}")
        target = policy.http_target(method, path, body)
        if target is None:
            raise refused
        kind, ref, subpath = target
        if kind == "ingress":
            slug = await _ingress_slug(self._session, ref)
            if slug is None or not policy.ingress_allowed(slug, method, subpath):
                raise refused
            if method == "POST":
                body = await self._check_ingress(slug, subpath, path, req.get("headers"), body)
        elif kind == "flow":
            handler = self._flows.get(ref)
            if handler is None:
                raise refused
            if method == "POST" and handler != "influxdb":
                lan_hosts = network_devices.hosts() if handler == "ping" else frozenset()
                if not policy.flow_step_allowed(handler, body, lan_hosts):
                    raise refused
                if handler == "onvif":
                    data = await asyncio.to_thread(
                        onvif.configure_body, json.loads(body or b"{}"), self._onvif_fields.get(ref)
                    )
                    body = json.dumps(data).encode()
            elif method == "POST":
                host = policy.flow_step_host(body)
                if host is False or (host is not None and not await _host_allowed(host)):
                    raise refused
        elif kind == "core" and method == "POST":
            route = path.split("?", 1)[0]
            if policy.CONFIG_RE.fullmatch(route):
                await self._check_config(route, body)
        result = await self._forward(kind, method, path, req.get("headers"), body)
        if kind == "ingress" and method == "GET" and (slug, subpath) in FILTERED_READS:
            result["body_b64"] = await asyncio.to_thread(_filtered, slug, subpath, result)
        if kind == "core" and path.split("?", 1)[0] == policy.FLOW and result["status"] == 200:
            self._track_flow(result, json.loads(body or b"{}")["handler"])
        elif kind == "flow" and (method == "DELETE" or _flow_done(result)):
            self._flows.pop(ref, None)
            self._onvif_fields.pop(ref, None)
        if kind == "flow" and handler == "onvif":
            if ref in self._flows:
                self._onvif_fields[ref] = onvif.fields(result)
            result = onvif.scrub(result)
        return result

    async def _check_config(self, route: str, body: bytes | None) -> None:
        """An automation/script config: only forbidden services it brings in
        that the live config of the same id lacks (a rename fix of the user's
        own automation passes). The GET only when the body has some at all."""
        if not await asyncio.to_thread(content.check_automation_body, body):
            return
        live = await self._forward("core", "GET", route, None, None)
        if live["status"] == 200:
            try:
                current = json.loads(base64.b64decode(live["body_b64"]))
            except ValueError:
                current = None
        elif live["status"] == 404:  # a new automation: checked whole
            current = None
        else:
            raise policy.OpError("ha_unreachable", f"GET {route}: HTTP {live['status']}")
        if what := await asyncio.to_thread(content.check_automation_body, body, current):
            raise content.refused(route, what)

    async def _check_ingress(
        self, slug: str, subpath: str, path: str, headers: object, body: bytes | None
    ) -> bytes | None:
        """Node-RED flows and the go2rtc and Frigate configs are written whole:
        the content check compares the body with what is live right now (a GET
        of LIVE_READS first). The body to forward: for go2rtc and Frigate,
        Homecraft's keys spliced into the live text by content.*_write, which
        also runs the content check (once, on the result)."""
        if (slug, subpath) not in LIVE_READS:
            return body
        read, missing_ok = LIVE_READS[(slug, subpath)]
        route = path.split("?", 1)[0]
        live = await self._forward("ingress", "GET", route[: -len(subpath)] + read, headers, None)
        status, text = live["status"], base64.b64decode(live["body_b64"]).decode(errors="replace")
        if status != 200 and not (missing_ok and status == 404):
            raise policy.OpError("ha_unreachable", f"GET {read}: HTTP {status}")
        if slug == policy.NODE_RED:
            try:
                current = json.loads(text)
            except ValueError:
                current = None  # nothing to compare with: every node is checked
            what = await asyncio.to_thread(content.check_nodered_flows, body, current)
        else:
            current = (_unwrap(text) if slug == policy.FRIGATE else text) if status == 200 else ""
            merge = content.frigate_write if slug == policy.FRIGATE else content.go2rtc_write
            merged, what = await asyncio.to_thread(merge, body, current)  # checks it too
            if not what:
                body = merged.encode()
        if what:
            raise content.refused(f"{slug}{subpath}", what)
        return body

    def _track_flow(self, result: dict, handler: str) -> None:
        try:
            flow_id = json.loads(base64.b64decode(result["body_b64"])).get("flow_id")
        except (ValueError, AttributeError):
            return
        if isinstance(flow_id, str):
            self._flows[flow_id] = handler

    async def _forward(
        self, kind: str, method: str, path: str, in_headers: object, body: bytes | None
    ) -> dict:
        allowed = INGRESS_HEADERS if kind == "ingress" else CORE_HEADERS
        headers = {
            k: v
            for k, v in (in_headers if isinstance(in_headers, dict) else {}).items()
            if isinstance(k, str) and isinstance(v, str) and k.lower() in allowed
        }
        if kind in ("ingress", "local"):  # never the Supervisor's token on HA_URL
            url = settings.HA_URL + path
        else:
            url = settings.CORE_HTTP_URL + path
            headers["Authorization"] = f"Bearer {settings.SUPERVISOR_TOKEN}"
        try:
            async with self._session.request(
                method,
                URL(url, encoded=True),
                headers=headers,
                data=body,
                allow_redirects=False,
                timeout=TIMEOUT,
            ) as resp:
                data = bytearray()
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    data += chunk
                    if len(data) > MAX_BODY:
                        raise policy.OpError("too_large", "response body is too large")
                # HEAD has no body to de-chunk: the card check compares
                # Content-Length with the bytes it wrote (#16).
                dropped = (
                    DROPPED_HEADERS - {"content-length"} if kind == "local" else DROPPED_HEADERS
                )
                return {
                    "status": resp.status,
                    "headers": {k: v for k, v in resp.headers.items() if k.lower() not in dropped},
                    "body_b64": base64.b64encode(data).decode(),
                }
        except (TimeoutError, aiohttp.ClientError, OSError) as e:
            raise policy.OpError("ha_unreachable", type(e).__name__) from None
