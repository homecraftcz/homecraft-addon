"""Domácnost and Nechci (#63): /api/household (GET, POST),
/api/household/undecline and /api/heating/advice/decline pass on to
Homecraft's household.* and heating.advice_decline, shape and sizes checked
here, audited."""

import pytest
from test_panel_heating import C1, CIRCUITS_1

from connector import audit, features, panel
from connector.client import AskError

USER = {"X-Remote-User-Display-Name": "Karel"}
PROFILE = {
    "occupants": {"elderly": True, "small_children": False, "home_office": True},
    "style": "comfort",
    "notes": "Babička spí v pokoji 2.",
    "rooms": {"climate.bathroom_valve": {"min_temp": 19, "max_temp": 23, "locked": False}},
}
BODIES = {
    "/api/household": {"household": {}},
    "/api/household/undecline": {"declined_id": "d1"},
    "/api/heating/advice/decline": {"instance": C1, "finding_id": "f1"},
}
DECLINED = [
    {"id": "d1", "place": "Koupelna", "proposal": {}, "reason": "", "by": "owner", "at": "x"}
]


def _scenario(monkeypatch, agent, requests, ask, headers=None):
    """Each (method, path, body) with CIRCUITS_1 reported; `ask` replaces Client.ask."""
    features.save({"features": [{"name": "Topení", "id": "heating", "circuits": CIRCUITS_1}]})
    monkeypatch.setattr(agent, "ask", ask)

    async def scenario(http):
        out = []
        for method, path, body in requests:
            h = {"X-Homecraft-Panel": panel.NONCE, **(headers or {})}
            r = await http.request(method, path, json=body, headers=h)
            out.append((r.status, await r.json()))
        return out

    return scenario


def test_household_endpoints(run_panel, agent, monkeypatch):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append((op, payload))
        if op == "heating.advice_decline":
            return {"status": "success", "declined": DECLINED}
        return {"household": {**PROFILE, "declined": DECLINED}, "valves": []}

    requests = [
        ("GET", "/api/household", None),
        ("POST", "/api/household", {"household": {**PROFILE, "declined": DECLINED}}),
        ("POST", "/api/heating/advice/decline", {"instance": C1, "finding_id": "f1"}),
        (
            "POST",
            "/api/heating/advice/decline",
            {"instance": C1, "finding_id": "f2", "reason": " Zima "},
        ),
        ("POST", "/api/household/undecline", {"declined_id": "d1"}),
    ]
    got = run_panel(_scenario(monkeypatch, agent, requests, ask, USER))
    assert [status for status, _ in got] == [200] * 5
    assert got[0][1]["household"]["style"] == "comfort" and got[0][1]["ok"] is True
    assert got[2][1] == {"status": "success", "declined": DECLINED, "ok": True}
    assert asked == [
        ("household.get", {}),
        ("household.save", {"household": PROFILE, "ha_user": "Karel"}),  # declined not sent
        ("heating.advice_decline", {"instance": C1, "finding_id": "f1", "ha_user": "Karel"}),
        (
            "heating.advice_decline",
            {"instance": C1, "finding_id": "f2", "reason": "Zima", "ha_user": "Karel"},
        ),
        ("household.undecline", {"declined_id": "d1", "ha_user": "Karel"}),
    ]
    audit.flush()
    assert [(e["op"], e["target"], e["ok"]) for e in audit.recent()] == [
        ("household.undecline", "household", True),
        ("heating.advice_decline", C1, True),
        ("heating.advice_decline", C1, True),
        ("household.save", "household", True),
    ]


def test_no_ha_user_without_the_header(run_panel, agent, monkeypatch):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append(payload)
        return {}

    requests = [("POST", "/api/household/undecline", {"declined_id": "d1"})]
    run_panel(_scenario(monkeypatch, agent, requests, ask))
    assert asked == [{"declined_id": "d1"}]


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/household", {}),
        ("/api/household", {"household": []}),
        ("/api/household", ["x"]),
        ("/api/household", {"household": {"notes": "x" * 1001}}),
        ("/api/household", {"household": {"notes": 5}}),
        ("/api/household", {"household": {"rooms": []}}),
        ("/api/household", {"household": {"rooms": {f"climate.v{i}": {} for i in range(101)}}}),
        ("/api/household", {"household": {"occupants": {"x": "y" * 33000}}}),
        ("/api/household/undecline", {}),
        ("/api/household/undecline", {"declined_id": ""}),
        ("/api/household/undecline", {"declined_id": "x" * 33}),
        ("/api/household/undecline", {"id": "d1"}),
        ("/api/heating/advice/decline", {"instance": C1}),
        ("/api/heating/advice/decline", {"instance": C1, "finding_id": "x" * 33}),
        ("/api/heating/advice/decline", {"instance": C1, "finding_id": 5}),
        ("/api/heating/advice/decline", {"instance": C1, "finding_id": "f", "reason": "x" * 201}),
        ("/api/heating/advice/decline", {"instance": C1, "finding_id": "f", "reason": 1}),
        ("/api/heating/advice/decline", {"instance": "heating_circuit_9", "finding_id": "f"}),
    ],
)
def test_refused_bodies(run_panel, agent, monkeypatch, path, body):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append(payload)

    [(status, reply)] = run_panel(_scenario(monkeypatch, agent, [("POST", path, body)], ask))
    assert status == 400 and reply["ok"] is False
    assert asked == [] and audit.recent() == []


@pytest.mark.parametrize(
    ("method", "path", "code", "message", "status", "shown", "target"),
    [
        ("GET", "/api/household", "unknown_op", "Unknown operation", 502, "neumí", "household"),
        ("GET", "/api/household", "unknown", "", 502, "neodpověděl včas", "household"),
        ("GET", "/api/household", "offline", "", 409, "teď nejde načíst", "household"),
        (
            "POST",
            "/api/household",
            "unknown",
            "",
            502,
            "nevíme, jestli se změna uložila",
            "household",
        ),
        ("POST", "/api/household", "unknown_op", "", 502, "profil domácnosti neumí", "household"),
        (
            "POST",
            "/api/household",
            "invalid",
            "Některá hodnota je neplatná.",
            400,
            "neplatná",
            "household",
        ),
        ("POST", "/api/household", "offline", "", 409, "není připojený", "household"),
        (
            "POST",
            "/api/household/undecline",
            "stale",
            "Odmítnutí už neexistuje, načtěte profil znovu.",
            409,
            "už neexistuje",
            "household",
        ),
        ("POST", "/api/heating/advice/decline", "stale", "", 409, "Návrh vypršel", C1),
        (
            "POST",
            "/api/heating/advice/decline",
            "invalid",
            "Důvod může mít nejvýš 200 znaků.",
            400,
            "200 znaků",
            C1,
        ),
        ("POST", "/api/heating/advice/decline", "unknown_op", "", 502, "neumí", C1),
    ],
)
def test_errors(run_panel, agent, monkeypatch, method, path, code, message, status, shown, target):
    async def ask(op, payload, timeout=None):
        raise AskError(code, message)

    body = None if method == "GET" else BODIES[path]
    [(got, reply)] = run_panel(_scenario(monkeypatch, agent, [(method, path, body)], ask))
    assert got == status and shown in reply["error"] and reply["code"] == code
    audit.flush()
    [entry] = audit.recent()
    assert (entry["ok"], entry["code"], entry["target"]) == (False, code, target)
