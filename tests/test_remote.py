"""Vzdálený přístup (#50): status from the Tailscale add-on (Supervisor, its web
UI through ingress) and features.report, the QR code and the certificate probe."""

import asyncio
import ssl
import time
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from connector import features, ha_token, remote, settings

TAILSCALE = {
    "name": "Tailscale",
    "id": "tailscale",
    "settings": {"tailnet": "Tail1a2b3c.ts.net", "subnet": ""},
}
ADDON = {
    "state": "started",
    "version": "0.27.1",
    "options": {"userspace_networking": False, "share_homeassistant": "serve"},
}
INFO = f"/addons/{remote.ADDON}/info"


@pytest.fixture
def supervisor(monkeypatch):
    """Fake Supervisor answers by path (missing = not installed); records the
    calls. The certificate cache answers `answers["cert"]`."""
    answers = {"/host/info": {"hostname": "homeassistant"}, "calls": []}
    answers["cert"] = {"valid": True, "expires": time.time() + 80 * 86400}

    async def fake(http, path):
        answers["calls"].append(path)
        return answers.get(path)

    def cached(host, force=False):
        answers["calls"].append(f"cert {host} {force}")
        return answers["cert"], False

    monkeypatch.setattr(remote, "_supervisor", fake)
    monkeypatch.setattr(remote, "cert", cached)
    return answers


def status(force=False):
    return asyncio.run(remote.status(force))


def test_status_without_the_addon_is_off(supervisor):
    features.save({"features": []})
    s = status()
    assert s["enabled"] is False and s["url"] == "" and s["addon"] is None
    assert supervisor["calls"] == [INFO]


def test_the_addon_without_the_feature_is_on(supervisor, monkeypatch):
    """Tailscale installed by anyone: the guide shows; the tailnet from the add-on."""
    supervisor[INFO] = {**ADDON, "ingress_url": "/api/hassio_ingress/tok/"}

    async def node(http, addon, force=False):
        assert addon["ingress_url"] == "/api/hassio_ingress/tok/"
        return {"device": "dum", "tailnet": "tail9.ts.net"}

    monkeypatch.setattr(remote, "_tailscale_node", node)
    features.save({"features": []})
    s = status()
    assert s["enabled"] is True and s["url"] == "https://dum.tail9.ts.net"
    assert s["source"] == "tailscale" and s["hostname"] == "dum"


def test_status_feature_without_the_addon_is_off(supervisor):
    features.save({"features": [TAILSCALE]})
    s = status()
    assert s["enabled"] is False and s["url"] == "" and s["cert"] is None
    assert supervisor["calls"] == [INFO]


def test_status_with_the_addon_and_tailnet(supervisor):
    supervisor[INFO] = ADDON
    supervisor["/host/info"] = {"hostname": "Dum_HA"}
    features.save({"features": [TAILSCALE, {"name": "go2rtc", "id": "go2rtc"}]})
    s = status(force=True)
    assert s["enabled"] is True and s["https"] is True
    assert s["url"] == "https://dum-ha.tail1a2b3c.ts.net"
    assert s["tailnet"] == "tail1a2b3c.ts.net" and s["hostname"] == "dum-ha"
    assert s["addon"] == {"state": "started", "version": "0.27.1"}
    assert s["subnet"] == "" and s["cameras"] is True
    assert s["cert"]["state"] == "ok" and s["cert_pending"] is False
    assert "cert dum-ha.tail1a2b3c.ts.net True" in supervisor["calls"]
    assert "options" not in str(s)


def test_status_without_tailnet_or_go2rtc(supervisor):
    supervisor[INFO] = {"state": "stopped", "version": "0.26.0"}
    supervisor["/host/info"] = None
    features.save({"features": [{**TAILSCALE, "settings": {"subnet": "10.0.0.0/24"}}]})
    s = status()
    assert s["enabled"] is True and s["url"] == "" and s["hostname"] == "homeassistant"
    assert s["subnet"] == "10.0.0.0/24" and s["cameras"] is None
    assert s["cert"] is None  # no address, no probe
    assert not any(c.startswith("cert") for c in supervisor["calls"])


@pytest.mark.parametrize(
    "tailnet",
    [
        "evil.example/x",
        "a b.ts.net",
        "ts.net",
        "tail.example.com",
        "x.ts.net.evil.com",
        "x.ts.net\nfoo",
        "-a.ts.net",
        "x" * 80 + ".ts.net",
    ],
)
def test_status_refuses_a_tailnet_outside_ts_net(supervisor, tailnet):
    supervisor[INFO] = ADDON
    features.save({"features": [{**TAILSCALE, "settings": {"tailnet": tailnet}}]})
    s = status()
    assert s["url"] == "" and s["tailnet"] == ""


@pytest.mark.parametrize(
    ("options", "https"),
    [
        ({"share_homeassistant": "disabled"}, False),
        ({"share_homeassistant": "funnel"}, True),
        ({"proxy": False}, False),
        ({"proxy": True}, True),
        ({}, True),
    ],
)
def test_status_https_follows_the_addon_proxy(supervisor, options, https):
    supervisor[INFO] = {**ADDON, "options": options}
    features.save({"features": [TAILSCALE]})
    s = status()
    assert s["https"] is https and bool(s["url"]) is https
    assert asyncio.run(remote.url()) == s["url"]


@pytest.mark.parametrize(
    ("name", "label"),
    [
        ("Chata", "chata"),
        ("Dům_HA 2", "dm-ha-2"),
        ("ha.local", "ha"),
        ("--x--", "x"),
        ("___", "homeassistant"),
        ("", "homeassistant"),
        (None, "homeassistant"),
        ("a" * 70, "a" * 63),
    ],
)
def test_machine_name(name, label):
    assert remote.machine_name(name) == label


def test_status_hostname_option_wins(supervisor):
    supervisor[INFO] = {**ADDON, "options": {"hostname": "Chata"}}
    features.save({"features": [TAILSCALE]})
    assert status()["url"] == "https://chata.tail1a2b3c.ts.net"


@pytest.mark.parametrize(
    ("result", "state"),
    [
        (None, None),
        ({"valid": False}, "invalid"),
        ({"valid": True, "expires": time.time() + 3 * 86400}, "soon"),
        ({"valid": True, "expires": time.time() + 30 * 86400}, "ok"),
    ],
)
def test_status_certificate_states(supervisor, result, state):
    supervisor[INFO] = ADDON
    supervisor["cert"] = result
    features.save({"features": [TAILSCALE]})
    c = status()["cert"]
    assert (c and c["state"]) == state


def test_supervisor_not_installed_and_installed(monkeypatch):
    async def go():
        async def info(request):
            if request.match_info["slug"] != remote.ADDON:
                return web.json_response({"result": "error"}, status=400)
            assert request.headers["Authorization"] == "Bearer sv-token"
            return web.json_response({"result": "ok", "data": ADDON})

        app = web.Application()
        app.router.add_get("/addons/{slug}/info", info)
        async with TestServer(app) as server:
            monkeypatch.setattr(settings, "SUPERVISOR_URL", str(server.make_url("")).rstrip("/"))
            monkeypatch.setattr(settings, "SUPERVISOR_TOKEN", "sv-token")
            async with aiohttp.ClientSession() as http:
                ok = await remote._supervisor(http, INFO)
                missing = await remote._supervisor(http, "/addons/other/info")
        return ok, missing

    ok, missing = asyncio.run(go())
    assert ok == ADDON and missing is None


def test_qr_is_svg():
    svg = remote.qr_svg("https://homeassistant.tail1a2b3c.ts.net")
    assert svg.lstrip().startswith("<svg") and svg.rstrip().endswith("</svg>")
    assert "viewBox" in svg and "<script" not in svg


def test_qr_endpoint_needs_no_certificate(run_panel, supervisor):
    supervisor[INFO] = ADDON
    features.save({"features": [TAILSCALE]})

    async def scenario(http):
        r = await http.get("/api/remote/qr.svg")
        body = await r.text()
        features.save({"features": []})
        missing = await http.get("/api/remote/qr.svg")
        return r.status, r.content_type, r.headers["Content-Security-Policy"], body, missing.status

    status_, ctype, csp, body, missing = run_panel(scenario)
    assert (status_, ctype, missing) == (200, "image/svg+xml", 404)
    assert "default-src 'none'" in csp and body.lstrip().startswith("<svg")
    assert not any(c.startswith("cert") for c in supervisor["calls"])


def test_remote_endpoint_force(run_panel, supervisor):
    supervisor[INFO] = ADDON
    features.save({"features": [TAILSCALE]})

    async def scenario(http):
        r = await http.get("/api/remote")
        forced = await http.get("/api/remote?force=1")
        return r.status, await r.json(), forced.status

    code, body, forced = run_panel(scenario)
    assert code == forced == 200 and body["url"] == "https://homeassistant.tail1a2b3c.ts.net"
    host = "homeassistant.tail1a2b3c.ts.net"
    assert [c for c in supervisor["calls"] if c.startswith("cert")] == [
        f"cert {host} False",
        f"cert {host} True",
    ]


class FakeWriter:
    def __init__(self, cert):
        self.cert, self.closed = cert, False

    def get_extra_info(self, name):
        assert name == "peercert"
        return self.cert

    def close(self):
        self.closed = True


def test_cert_expiry_reads_not_after(monkeypatch):
    writer = FakeWriter({"notAfter": "Feb 24 12:00:00 2027 GMT"})

    async def connect(host, port, ssl):
        assert (host, port) == ("ha.tail1a2b3c.ts.net", 443) and ssl.verify_mode
        return None, writer

    monkeypatch.setattr(asyncio, "open_connection", connect)
    result = asyncio.run(remote.cert_expiry("ha.tail1a2b3c.ts.net"))
    assert result == {"valid": True, "expires": 1803470400.0} and writer.closed


def test_cert_expiry_refused_certificate_is_invalid(monkeypatch):
    async def connect(*args, **kwargs):
        e = ssl.SSLCertVerificationError("certificate verify failed")
        e.verify_message = "certificate has expired"
        raise e

    monkeypatch.setattr(asyncio, "open_connection", connect)
    assert asyncio.run(remote.cert_expiry("ha.tail1a2b3c.ts.net")) == {"valid": False}


def test_cert_expiry_connection_failure_is_none(monkeypatch):
    async def connect(*args, **kwargs):
        raise OSError("no route")

    monkeypatch.setattr(asyncio, "open_connection", connect)
    assert asyncio.run(remote.cert_expiry("ha.tail1a2b3c.ts.net")) is None


def test_cert_expiry_timeout_is_none(monkeypatch):
    async def slow(*args, **kwargs):
        await asyncio.sleep(10)

    monkeypatch.setattr(remote, "CERT_TIMEOUT", 0.05)
    monkeypatch.setattr(asyncio, "open_connection", slow)
    started = time.monotonic()
    assert asyncio.run(remote.cert_expiry("ha.tail1a2b3c.ts.net")) is None
    assert time.monotonic() - started < 1


def test_cert_cache_probes_in_the_background_once(monkeypatch):
    """cert() answers at once; one probe per host at a time; failures are
    retried after CERT_RETRY, a valid result kept CERT_TTL; force probes again."""
    monkeypatch.setattr(remote, "_certs", {})
    monkeypatch.setattr(remote, "_cert_tasks", {})
    probes = []
    answer = {"value": None}

    async def probe(host):
        probes.append(host)
        await asyncio.sleep(0.05)
        return answer["value"]

    monkeypatch.setattr(remote, "cert_expiry", probe)
    clock = {"now": 1000.0}
    # remote's clock only: the event loop keeps the real one
    monkeypatch.setattr(
        remote, "time", SimpleNamespace(monotonic=lambda: clock["now"], time=time.time)
    )

    async def go():
        h = "ha.tail1a2b3c.ts.net"
        assert remote.cert(h) == (None, True)
        assert remote.cert(h) == (None, True)  # in flight: not started twice
        await asyncio.sleep(0.1)
        assert remote.cert(h) == (None, False) and len(probes) == 1
        clock["now"] += remote.CERT_RETRY + 1  # a failure is retried after 5 min
        answer["value"] = {"valid": True, "expires": 2e9}
        assert remote.cert(h)[1] is True
        await asyncio.sleep(0.1)
        assert remote.cert(h) == ({"valid": True, "expires": 2e9}, False)
        clock["now"] += remote.CERT_RETRY + 1  # a valid one is kept an hour
        assert remote.cert(h)[1] is False and len(probes) == 2
        assert remote.cert(h, force=True)[1] is True  # Zkontrolovat
        await asyncio.sleep(0.1)
        return len(probes)

    assert asyncio.run(go()) == 3


def test_tailscale_node_reads_its_web_ui(monkeypatch):
    """GET /api/data of `tailscale web --readonly` through ingress, with the admin token."""
    seen = {}

    async def session(http, token):
        seen["token"] = token
        return "sess1"

    async def data(request):
        seen["cookie"] = request.cookies.get("ingress_session")
        seen["path"] = request.path
        return web.json_response(
            {"DeviceName": "dum", "TailnetName": "Tail9.ts.net.", "DomainName": "karel@x"}
        )

    async def scenario():
        app = web.Application()
        app.router.add_get("/api/hassio_ingress/tok/api/data", data)
        server = TestServer(app)
        await server.start_server()
        monkeypatch.setattr(settings, "HA_URL", str(server.make_url("")).rstrip("/"))
        async with aiohttp.ClientSession() as http:
            addon = {"ingress_url": "/api/hassio_ingress/tok/"}
            first = await remote._tailscale_node(http, addon)
            again = await remote._tailscale_node(http, addon)  # cached
        await server.close()
        return first, again

    monkeypatch.setattr(remote, "_ingress_session", session)
    monkeypatch.setattr(remote, "_node", {"at": None, "key": None, "data": None})
    ha_token.save("admin-token")
    first, again = asyncio.run(scenario())
    assert first == again == {"device": "dum", "tailnet": "tail9.ts.net"}
    assert seen == {
        "token": "admin-token",
        "cookie": "sess1",
        "path": "/api/hassio_ingress/tok/api/data",
    }
    # a token saved meanwhile (another key) reads again at once, not after NODE_TTL
    ha_token.save("other-token")
    asyncio.run(scenario())
    assert seen["token"] == "other-token"
    # no admin token: nobody asked, the report's tailnet stands
    ha_token.clear()
    monkeypatch.setattr(remote, "_node", {"at": None, "key": None, "data": None})
    assert (
        asyncio.run(remote._tailscale_node(None, {"ingress_url": "/api/hassio_ingress/t/"})) is None
    )
