"""Automatizace (homecraft#1164): the owner's device lists of rules Homecraft reported.
The add-on only checks the shape and forwards feature.candidates / feature.save."""

import json

import pytest

from connector import audit, features, panel
from connector.client import AskError

RULE = {
    "instance": "hall",
    "title": "Chodba – světlo",
    "lists": [
        {
            "param": "motion_sensors",
            "label": "Pohybová čidla",
            "required": False,
            "items": [{"id": "binary_sensor.hall_motion", "name": "Chodba pohyb"}],
        },
        {
            "param": "lights",
            "label": "Světla",
            "required": True,
            "items": [{"id": "light.hall", "name": "Strop"}, {"id": "light.hall_led", "name": ""}],
        },
    ],
    "settings": [{"label": "Kdy", "value": "Za tmy"}],
}
REPORT = {
    "features": [
        {"name": "Automatizace", "id": "automations", "assignment": "automations", "rules": [RULE]}
    ]
}


def _scenario(monkeypatch, agent, path, bodies, ask):
    features.save(REPORT)
    monkeypatch.setattr(agent, "ask", ask)

    async def scenario(http):
        out = []
        for body in bodies:
            r = await http.post(path, json=body, headers={"X-Homecraft-Panel": panel.NONCE})
            out.append((r.status, json.loads(await r.text())))
        return out

    return scenario


def test_the_report_keeps_the_rules_deep_enough():
    features.save(REPORT)
    [f] = features.load()["features"]
    assert f["rules"][0]["lists"][1]["items"][1] == {"id": "light.hall_led", "name": ""}


def test_candidates_are_homecrafts(run_panel, agent, monkeypatch):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append((op, payload))
        return {
            "items": [{"id": "binary_sensor.stairs_motion", "name": "Schodiště", "used_in": []}]
        }

    body = {"assignment": "automations", "instance": "hall", "param": "motion_sensors"}
    [(status, reply)] = run_panel(
        _scenario(monkeypatch, agent, "/api/features/candidates", [body], ask)
    )
    assert status == 200 and reply["items"][0]["id"] == "binary_sensor.stairs_motion"
    assert asked == [("feature.candidates", body)]


def test_save_forwards_the_owners_changes(run_panel, agent, monkeypatch):
    asked = []

    async def ask(op, payload, timeout=None):
        asked.append((op, payload, timeout))
        return {"status": "success"}

    body = {
        "assignment": "automations",
        "instance": "hall",
        "add": {"motion_sensors": ["binary_sensor.stairs_motion"]},
        "remove": {"lights": ["light.hall_led"]},
    }
    [(status, reply)] = run_panel(_scenario(monkeypatch, agent, "/api/features/save", [body], ask))
    assert (status, reply) == (200, {"ok": True, "status": "success"})
    assert asked == [("feature.save", body, panel.SAVE_TIMEOUT)]
    audit.flush()
    assert audit.recent()[0]["target"] == "automations/hall"


@pytest.mark.parametrize(
    "body",
    [
        {
            "assignment": "automations",
            "instance": "kitchen",
            "add": {"lights": ["light.x"]},
        },  # not reported
        {"assignment": "automations", "instance": "hall", "add": {"active": ["x.y"]}},  # not a list
        {
            "assignment": "automations",
            "instance": "hall",
            "add": {"lights": ["Light X"]},
        },  # not an entity ID
        {"assignment": "automations", "instance": "hall", "add": {"lights": "light.x"}},
        {"assignment": "automations", "instance": "hall"},  # nothing to save
        {"assignment": "automations", "instance": "hall", "add": {}, "title": "X"},
    ],
)
def test_save_refuses_bodies(run_panel, agent, monkeypatch, body):
    async def ask(op, payload, timeout=None):
        raise AssertionError("must not be sent")

    [(status, reply)] = run_panel(_scenario(monkeypatch, agent, "/api/features/save", [body], ask))
    assert status == 400 and reply["ok"] is False


def test_homecrafts_refusal_is_shown_as_it_is(run_panel, agent, monkeypatch):
    async def ask(op, payload, timeout=None):
        raise AskError("invalid", "Světla: aspoň jedno musí zůstat, celé pravidlo zruší technik")

    body = {
        "assignment": "automations",
        "instance": "hall",
        "remove": {"lights": ["light.hall", "light.hall_led"]},
    }
    [(status, reply)] = run_panel(_scenario(monkeypatch, agent, "/api/features/save", [body], ask))
    assert status == 400 and "aspoň jedno musí zůstat" in reply["error"]
