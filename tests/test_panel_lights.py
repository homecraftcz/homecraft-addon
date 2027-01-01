"""Světla a relé (#94): /api/lights (GET), /api/lights/check, /api/lights/save
and /api/lights/sync pass on to Homecraft's devices.*, shape and sizes checked
here, audited."""

import pytest

from connector import audit, panel
from connector.client import AskError

USER = {"X-Remote-User-Display-Name": "Karel"}
PROFILES = {
    "profiles": {"bulb_fast": {"kind": "bulb", "name": "Žárovka", "values": {"transition": 0}}},
    "defaults": {"bulb": "bulb_fast"},
    "devices": {"d1": {"profile": None, "values": {"min_brightness": 5}}},
}
BODIES = {
    "/api/lights/check": {},
    "/api/lights/save": {"device_profiles": PROFILES},
    "/api/lights/sync": {"device_ids": ["d1"]},
}


def _scenario(monkeypatch, agent, requests, ask, headers=None, nonce=True):
    monkeypatch.setattr(agent, "ask", ask)

    async def scenario(http):
        out = []
        for method, path, body in requests:
            h = {**({"X-Homecraft-Panel": panel.NONCE} if nonce else {}), **(headers or {})}
            r = await http.request(method, path, json=body, headers=h)
            out.append((r.status, await r.json() if r.status != 403 else None))
        return out

    return scenario


def test_lights_endpoints(run_panel, agent, monkeypatch):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append((op, payload, timeout))
        return {"devices": [{"device_id": "d1", "status": "ok"}]}

    requests = [
        ("GET", "/api/lights", None),
        ("POST", "/api/lights/check", {}),
        ("POST", "/api/lights/save", BODIES["/api/lights/save"]),
        ("POST", "/api/lights/sync", BODIES["/api/lights/sync"]),
    ]
    got = run_panel(_scenario(monkeypatch, agent, requests, ask, USER))
    assert [status for status, _ in got] == [200] * 4
    assert got[1][1] == {"devices": [{"device_id": "d1", "status": "ok"}], "ok": True}
    assert asked == [
        ("devices.get", {}, None),
        ("devices.check", {}, panel.LIGHTS_TIMEOUT),
        ("devices.save", {"device_profiles": PROFILES, "ha_user": "Karel"}, panel.LIGHTS_TIMEOUT),
        ("devices.sync", {"device_ids": ["d1"], "ha_user": "Karel"}, panel.LIGHTS_TIMEOUT),
    ]
    audit.flush()
    assert [(e["op"], e["target"], e["ok"]) for e in audit.recent()] == [
        ("devices.sync", "Světla a relé", True),
        ("devices.save", "Světla a relé", True),
        ("devices.check", "Světla a relé", True),
    ]


def test_no_ha_user_without_the_header(run_panel, agent, monkeypatch):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append(payload)
        return {}

    requests = [("POST", "/api/lights/sync", {"device_ids": ["d1"]})]
    run_panel(_scenario(monkeypatch, agent, requests, ask))
    assert asked == [{"device_ids": ["d1"]}]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/lights/save", {}),
        ("/api/lights/save", {"device_profiles": []}),
        ("/api/lights/save", ["x"]),
        ("/api/lights/save", {"device_profiles": {"profiles": {"p": "x" * 66000}}}),
        ("/api/lights/sync", {}),
        ("/api/lights/sync", {"device_ids": []}),
        ("/api/lights/sync", {"device_ids": "d1"}),
        ("/api/lights/sync", {"device_ids": [""]}),
        ("/api/lights/sync", {"device_ids": [5]}),
        ("/api/lights/sync", {"device_ids": ["x" * 65]}),
        ("/api/lights/sync", {"device_ids": [f"d{i}" for i in range(101)]}),
    ],
)
def test_refused_bodies(run_panel, agent, monkeypatch, path, body):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append(payload)

    [(status, reply)] = run_panel(_scenario(monkeypatch, agent, [("POST", path, body)], ask))
    assert status == 400 and reply["ok"] is False
    assert asked == [] and audit.recent() == []


@pytest.mark.parametrize("path", ["/api/lights/check", "/api/lights/save", "/api/lights/sync"])
def test_no_nonce(run_panel, agent, monkeypatch, path):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append(payload)

    requests = [("POST", path, BODIES[path])]
    [(status, _)] = run_panel(_scenario(monkeypatch, agent, requests, ask, nonce=False))
    assert status == 403 and asked == []


@pytest.mark.parametrize(
    ("method", "path", "code", "status", "shown"),
    [
        ("GET", "/api/lights", "unknown_op", 502, "nastavení zařízení neumí"),
        ("GET", "/api/lights", "offline", 409, "teď nejde načíst"),
        ("POST", "/api/lights/check", "offline", 409, "teď nejde zkontrolovat"),
        ("POST", "/api/lights/check", "unknown_op", 502, "nastavení zařízení neumí"),
        ("POST", "/api/lights/save", "offline", 409, "teď nejde uložit"),
        ("POST", "/api/lights/save", "unknown", 502, "nevíme, jestli se nastavení uložilo"),
        ("POST", "/api/lights/sync", "unknown_op", 502, "nastavení zařízení neumí"),
        ("POST", "/api/lights/sync", "paused", 409, "vypnuté"),
    ],
)
def test_errors(run_panel, agent, monkeypatch, method, path, code, status, shown):
    async def ask(op, payload, timeout=None):
        raise AskError(code, "")

    body = None if method == "GET" else BODIES[path]
    [(got, reply)] = run_panel(_scenario(monkeypatch, agent, [(method, path, body)], ask))
    assert got == status and shown in reply["error"] and reply["code"] == code
    audit.flush()
    [entry] = audit.recent()
    assert (entry["ok"], entry["code"], entry["target"]) == (False, code, "Světla a relé")


def test_invalid_shows_homecrafts_message(run_panel, agent, monkeypatch):
    async def ask(op, payload, timeout=None):
        raise AskError("invalid", "Profil musí mít název.")

    requests = [("POST", "/api/lights/save", BODIES["/api/lights/save"])]
    [(status, reply)] = run_panel(_scenario(monkeypatch, agent, requests, ask))
    assert status == 400 and reply["error"] == "Profil musí mít název."
