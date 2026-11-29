"""Live house state for the panel's Domů tab (#47) and Topení tab (#48):
heating from HA's states, read only, plus the five helpers of a circuit the
owner sets (set_helper, #48). The circuits (valves, windows) come from Homecraft's features.report
(homecraftcz/homecraft#945); everything live is read from HA as the add-on:
`GET /api/states` once per request, the entity registry (for the battery
entity on a valve's or window sensor's device) over WS, cached ENTITY_TTL s."""

import logging
import math
import re
import time
from datetime import datetime
from urllib.parse import urlsplit

import aiohttp

from . import network_discovery, policy, selfcheck, settings

logger = logging.getLogger(__name__)

ENTITY_TTL = 60.0
LOW_BATTERY_HELPER = "input_number.heating_low_battery_threshold"
LOW_BATTERY_DEFAULT = 30.0  # heating.jinja's default
# heating.jinja heating_outdoor_temperature(): this helper names the source entity
OUTDOOR_HELPER = "input_text.heating_outdoor_temperature_source"
OUTDOOR_DEFAULT = "weather.forecast_domov"

_registry: dict = {"at": None, "devices": {}}  # entity_id -> device_id


def _num(value) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _items(value) -> list[dict]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _ids(value) -> list[str]:
    return [x for x in value if isinstance(x, str)] if isinstance(value, list) else []


async def _states(http: aiohttp.ClientSession) -> dict[str, dict]:
    try:
        async with http.get(
            f"{settings.CORE_HTTP_URL}/api/states",
            headers={"Authorization": f"Bearer {settings.SUPERVISOR_TOKEN}"},
            timeout=selfcheck.TIMEOUT,
        ) as r:
            if r.status != 200:
                raise policy.OpError("ha_failed", f"/api/states: HTTP {r.status}")
            states = await r.json()
    except (aiohttp.ClientError, TimeoutError, ValueError) as e:
        raise policy.OpError("ha_unreachable", type(e).__name__) from None
    return {s["entity_id"]: s for s in _items(states) if isinstance(s.get("entity_id"), str)}


async def _entity_devices(http: aiohttp.ClientSession) -> dict[str, str]:
    """entity_id -> device_id from the entity registry, cached ENTITY_TTL s."""
    at = _registry["at"]
    if at is not None and time.monotonic() - at < ENTITY_TTL:
        return _registry["devices"]
    [slot] = await network_discovery.collect(
        http, ("config/entity_registry/list",), quiet=0.05, max_wait=10
    )
    if slot["error"]:
        raise policy.OpError("ha_failed", slot["error"])
    devices = {
        e["entity_id"]: e["device_id"]
        for e in _items(slot["result"])
        if isinstance(e.get("entity_id"), str) and isinstance(e.get("device_id"), str)
    }
    _registry.update(at=time.monotonic(), devices=devices)
    return devices


def _batteries(states: dict[str, dict], devices: dict[str, str]) -> dict[str, float]:
    """device_id -> battery % of its battery sensor."""
    out = {}
    for eid, s in states.items():
        attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
        level = _num(s.get("state"))
        if attrs.get("device_class") == "battery" and level is not None and eid in devices:
            device = devices[eid]
            out[device] = min(level, out.get(device, level))  # several sensors: the lowest
    return out


def _name(*values) -> str:
    """The first non-empty text; a non-text (bad report) never shows."""
    return next((v for v in values if isinstance(v, str) and v), "")


def _outdoor(states: dict[str, dict]) -> float | None:
    source = str((states.get(OUTDOOR_HELPER) or {}).get("state") or "").strip()
    s = states.get(source if "." in source else OUTDOOR_DEFAULT) or {}
    if source.startswith("weather.") or "." not in source:
        attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
        return _num(attrs.get("temperature"))
    return _num(s.get("state"))


def summarize(circuits: list, states: dict[str, dict], devices: dict[str, str]) -> dict:
    """The heating summary and the low batteries (valves and window sensors
    under the heating's threshold, lowest first)."""
    batteries = _batteries(states, devices)
    threshold = _num((states.get(LOW_BATTERY_HELPER) or {}).get("state"))
    threshold = LOW_BATTERY_DEFAULT if threshold is None else threshold
    low: dict[str, dict] = {}

    def battery(eid: str, name: str, kind: str, circuit: str) -> float | None:
        level = batteries.get(devices.get(eid, ""))
        if level is not None and level < threshold:
            low[eid] = dict(entity_id=eid, name=name, kind=kind, circuit=circuit, battery=level)
        return level

    out = []
    for c in _items(circuits):
        instance = c.get("instance")
        if not isinstance(instance, str) or not instance:
            continue
        name = _name(c.get("heading"), c.get("title"), instance)
        valves = []
        for v in _items(c.get("valves")):
            eid = v.get("entity_id")
            if not isinstance(eid, str):
                continue
            s = states.get(eid) or {}
            attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
            vname = _name(v.get("name"), attrs.get("friendly_name"), eid)
            valves.append(
                {
                    "entity_id": eid,
                    "name": vname,
                    "state": s.get("state"),
                    "temperature": _num(attrs.get("current_temperature")),
                    "target": _num(attrs.get("temperature")),
                    "hvac_action": attrs.get("hvac_action"),
                    "battery": battery(eid, vname, "valve", name),
                }
            )
        windows = []
        for w in _items(c.get("windows")):
            sensors = _ids(w.get("sensors"))
            wname = _name(w.get("name"), w.get("key"))
            for eid in sensors:
                battery(eid, wname, "window", name)
            windows.append(
                {
                    "name": wname,
                    "open": any((states.get(e) or {}).get("state") == "on" for e in sensors),
                }
            )
        demand = (states.get(f"binary_sensor.heating_state_{instance}") or {}).get("state")
        heating = any(v["hvac_action"] == "heating" for v in valves)
        out.append(
            {
                "instance": instance,
                "name": name,
                "heating": demand == "on" if demand in ("on", "off") else heating,
                "valves": valves,
                "windows": windows,
            }
        )
    every = [v for c in out for v in c["valves"]]
    return {
        "heating": {
            "circuits": out,
            "circuits_heating": sum(c["heating"] for c in out),
            "valves": len(every),
            "valves_heating": sum(v["hvac_action"] == "heating" for v in every),
            "windows": sum(len(c["windows"]) for c in out),
            "windows_open": sum(w["open"] for c in out for w in c["windows"]),
            "outdoor": _outdoor(states),
            "low_battery_threshold": threshold,
        },
        "low_batteries": sorted(low.values(), key=lambda b: b["battery"]),
    }


async def _live() -> tuple[dict[str, dict], dict[str, str]]:
    """HA's states and the entity registry; policy.OpError when HA does not
    answer. Without the registry only the batteries are missing."""
    async with aiohttp.ClientSession() as http:
        states = await _states(http)
        try:
            devices = await _entity_devices(http)
        except policy.OpError as e:
            logger.warning("Registr entit HA nenačten, baterie chybí: %s %s", e.code, e.message)
            devices = {}
    return states, devices


async def heating_summary(circuits: list) -> dict:
    """summarize() over HA's live states."""
    return summarize(circuits, *await _live())


# The owner's helpers of a circuit (#48): key -> (entity prefix, service, data
# field, check). Ranges and options as the heating library defines the helpers.
TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?")
SLUG = re.compile(r"[a-z0-9_]{1,100}")


def _in_range(low: float, high: float, step: float):
    def check(value: object) -> float:
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        # The range first: it also refuses NaN, inf and a huge int (which
        # math.isfinite or float() would raise OverflowError on).
        if not ok or not low <= value <= high:
            raise ValueError(f"a number {low:g}–{high:g}")
        if abs((value - low) / step - round((value - low) / step)) > 1e-9:
            raise ValueError(f"a step of {step:g}")
        return float(value)

    return check


def _rule(value: object) -> str:
    if value not in ("weather", "time"):
        raise ValueError("weather or time")
    return value


def _time(value: object) -> str:
    if not isinstance(value, str) or not TIME.fullmatch(value):
        raise ValueError("a time HH:MM")
    return value[:5] + ":00"


HELPERS = {
    "window_reminder": (
        "input_number.heating_window_reminder_",
        "input_number/set_value",
        "value",
        _in_range(0, 120, 5),
    ),
    "weather_threshold": (
        "input_number.heating_weather_threshold_",
        "input_number/set_value",
        "value",
        _in_range(5, 25, 0.5),
    ),
    "auto_rule": (
        "input_select.heating_auto_rule_",
        "input_select/select_option",
        "option",
        _rule,
    ),
    "time_from": (
        "input_datetime.heating_time_from_",
        "input_datetime/set_datetime",
        "time",
        _time,
    ),
    "time_to": ("input_datetime.heating_time_to_", "input_datetime/set_datetime", "time", _time),
}
PHASES = ("fast", "run", "overrun", "closed")  # heating.jinja heating_valves(); else normal


def helper_call(instance: str, key: str, value: object) -> tuple[str, dict]:
    """(service path, service data) for one helper; ValueError on a key outside
    HELPERS or a value outside its range."""
    if key not in HELPERS:
        raise ValueError(f"key: one of {', '.join(HELPERS)}")
    # An object ID only: HA reads "a, b" in entity_id as two entities.
    if not SLUG.fullmatch(instance):
        raise ValueError("circuit: not an object ID")
    prefix, service, field, check = HELPERS[key]
    return service, {"entity_id": prefix + instance, field: check(value)}


async def set_helper(instance: str, key: str, value: object) -> dict:
    """Calls the helper's service over HA's REST API as the add-on; returns the
    service data. ValueError on bad input, LookupError when HA has no such
    helper (a service call on a missing entity succeeds doing nothing),
    policy.OpError when HA refuses or does not answer. The caller checks that
    `instance` is a reported circuit."""
    service, data = helper_call(instance, key, value)
    headers = {"Authorization": f"Bearer {settings.SUPERVISOR_TOKEN}"}
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=selfcheck.TIMEOUT) as http:
            async with http.get(f"{settings.CORE_HTTP_URL}/api/states/{data['entity_id']}") as r:
                if r.status == 404:
                    raise LookupError(data["entity_id"])
                if r.status != 200:
                    raise policy.OpError("ha_failed", f"/api/states: HTTP {r.status}")
            async with http.post(
                f"{settings.CORE_HTTP_URL}/api/services/{service}", json=data
            ) as r:
                if r.status != 200:
                    raise policy.OpError("ha_failed", f"{service}: HTTP {r.status}")
    except (aiohttp.ClientError, TimeoutError) as e:
        raise policy.OpError("ha_unreachable", type(e).__name__) from None
    return data


def _local_path(url: object) -> str:
    """A path in HA (the circuit's dashboard view) or "": never another origin.
    Browsers drop tabs and newlines from a URL and read "\\" as "/", so
    "/\\evil.example" or "/\\t/evil.example" would leave the site."""
    if not isinstance(url, str):
        return ""
    url = re.sub(r"[\t\n\r]", "", url)
    if "\\" in url or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        return ""
    parts = urlsplit(url)
    ok = not parts.scheme and not parts.netloc and parts.path.startswith("/")
    return url if ok and not url.startswith("//") else ""


def _since(state: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(state.get("last_changed"))).timestamp()
    except ValueError:
        return None


def _helper_value(key: str, state: dict) -> object:
    value = state.get("state")
    if HELPERS[key][2] == "value":
        return _num(value)
    if key == "auto_rule":
        return value if value in ("weather", "time") else None
    return value[:5] if isinstance(value, str) and TIME.fullmatch(value) else None


def detail(circuit: dict, states: dict[str, dict], devices: dict[str, str]) -> dict:
    """One circuit for Topení: summarize()'s circuit plus each valve's room
    (<room> of climate.<room>_valve) and phase, each window's open-since and
    the valves it closes, the owner's helpers, the mode and the boiler."""
    instance = circuit["instance"]
    [c] = summarize([circuit], states, devices)["heating"]["circuits"]
    attrs = (states.get(f"sensor.heating_valves_{instance}") or {}).get("attributes")
    phases = attrs.get("phases") if isinstance(attrs, dict) else None
    phases = phases if isinstance(phases, dict) else {}
    names = {}
    # The names the owner gave (#49), for editing: "" = HA's own name shows
    own = {
        v["entity_id"]: _name(v.get("name"))
        for v in _items(circuit.get("valves"))
        if isinstance(v.get("entity_id"), str)
    }
    for v in c["valves"]:
        eid = v["entity_id"]
        v["own_name"] = own.get(eid, "")
        room = eid.split(".", 1)[-1]
        v["room"] = room.removesuffix("_valve") if room.endswith("_valve") else ""
        phase = phases.get(eid)
        phase = phase[0] if isinstance(phase, list) and phase else None
        v["phase"] = phase if phase in PHASES else "normal"
        names[eid] = v["name"]
    # summarize() keeps every window in order, so they pair with the report's.
    for w, reported in zip(c["windows"], _items(circuit.get("windows")), strict=True):
        sensors = _ids(reported.get("sensors"))
        opened = [_since(states[e]) for e in sensors if (states.get(e) or {}).get("state") == "on"]
        w["open_since"] = min((t for t in opened if t is not None), default=None)
        w["valves"] = [names.get(e, e) for e in _ids(reported.get("valves"))]
        w["key"] = _name(reported.get("key"))
        w["own_name"] = _name(reported.get("name"))
        w["valve_ids"] = _ids(reported.get("valves"))
    # room thermometers (heating 1.21.0-beta.3): the report's groups, live temperature and humidity
    live = (states.get(f"sensor.heating_rooms_{instance}") or {}).get("attributes")
    live = (
        live.get("rooms") if isinstance(live, dict) and isinstance(live.get("rooms"), dict) else {}
    )
    rooms = []
    for r in _items(circuit.get("rooms")):
        valve_ids = _ids(r.get("valves"))
        values = next((live[v] for v in valve_ids if isinstance(live.get(v), dict)), {})
        sensor = next(iter(_ids(r.get("sensors"))), "")
        rooms.append(
            {
                "key": _name(r.get("key")),
                "own_name": _name(r.get("name")),
                "sensor": sensor,
                # per field: the live report may lack a temperature the sensor has
                "temperature": _num(values.get("temperature"))
                if _num(values.get("temperature")) is not None
                else _num((states.get(sensor) or {}).get("state")),
                "humidity": _num(values.get("humidity")),
                "valve_ids": valve_ids,
                "valves": [names.get(e, e) for e in valve_ids],
            }
        )
    attrs = (states.get(f"binary_sensor.heating_state_{instance}") or {}).get("attributes")
    url = _local_path(attrs.get("url") if isinstance(attrs, dict) else None)
    weather_ok = (states.get(f"binary_sensor.heating_weather_ok_{instance}") or {}).get("state")
    return {
        **c,
        "title": _name(circuit.get("title")),
        "heading": _name(circuit.get("heading")),
        "dashboard_url": url or "/lovelace",
        "helpers": {
            key: _helper_value(key, states.get(prefix + instance) or {})
            for key, (prefix, *_) in HELPERS.items()
        },
        # None: an older heating without room thermometers (no "rooms" in the report)
        "rooms": rooms if "rooms" in circuit else None,
        "mode": (states.get(f"input_select.heating_mode_{instance}") or {}).get("state"),
        "weather_ok": {"on": True, "off": False}.get(weather_ok),
        "outdoor": _outdoor(states),
        "boiler": {
            "relay": (states.get(f"switch.boiler_{instance}") or {}).get("state"),
            "overrun": _num(
                (states.get(f"input_number.heating_bypass_overrun_{instance}") or {}).get("state")
            ),
        },
    }


# heating.save's device changes (homecraftcz/homecraft#1011): the owner adds and
# removes valves, windows and room thermometers; Homecraft checks them against
# HA's inventory, this only their shape and the circuit's own keys.
DEVICE_FIELDS = (
    "valves_add",
    "valves_remove",
    "windows_add",
    "windows_remove",
    "rooms_add",
    "rooms_remove",
)
ENTITY = re.compile(r"(climate|binary_sensor|sensor)\.[a-z0-9_]{1,200}")
WINDOW_ID = re.compile(r"binary_sensor\.[a-z0-9_]+?_window_sensor(_\d+)?")
ADD_PREFIX = {"valves_add": "climate.", "windows_add": "binary_sensor.", "rooms_add": "sensor."}


def _entity_list(value: object, what: str, prefix: str = "") -> list[str]:
    if (
        not isinstance(value, list)
        or len(value) > 200
        or not all(
            isinstance(v, str) and ENTITY.fullmatch(v) and v.startswith(prefix) for v in value
        )
    ):
        raise ValueError(f"{what}: a list of {prefix or 'entity'} IDs")
    return list(dict.fromkeys(value))


def device_changes(body: dict, circuit: dict) -> dict:
    """The device keys of a heating.save body, checked; ValueError."""
    valves = {v.get("entity_id") for v in _items(circuit.get("valves"))}
    groups = {
        "windows_remove": {w.get("key") for w in _items(circuit.get("windows"))},
        "rooms_remove": {r.get("key") for r in _items(circuit.get("rooms"))},
    }
    out: dict = {}
    if "valves_remove" in body:
        out["valves_remove"] = _entity_list(body["valves_remove"], "valves_remove", "climate.")
        if not set(out["valves_remove"]) <= valves:
            raise ValueError("valves_remove: valves of this circuit")
    if "valves_add" in body:
        out["valves_add"] = _entity_list(body["valves_add"], "valves_add", "climate.")
    after = (valves - set(out.get("valves_remove", []))) | set(out.get("valves_add", []))
    for key in ("windows_remove", "rooms_remove"):
        if key in body:
            picked = body[key]
            if not isinstance(picked, list) or not all(isinstance(k, str) for k in picked):
                raise ValueError(f"{key}: a list of keys")
            if not set(picked) <= groups[key]:
                raise ValueError(f"{key}: of this circuit")
            out[key] = list(dict.fromkeys(picked))
    for key in ("windows_add", "rooms_add"):
        if key not in body:
            continue
        adds = body[key]
        if not isinstance(adds, list) or len(adds) > 50:
            raise ValueError(f"{key}: a list")
        out[key] = []
        for a in adds:
            if not isinstance(a, dict) or not set(a) <= {"sensor", "name", "valves"}:
                raise ValueError(f"{key}: sensor, name and valves")
            [sensor] = _entity_list([a.get("sensor")], f"{key}.sensor", ADD_PREFIX[key])
            if key == "windows_add" and not WINDOW_ID.fullmatch(sensor):
                raise ValueError(f"{key}.sensor: binary_sensor.<room>_window_sensor")
            item = {
                "sensor": sensor,
                "valves": _entity_list(a.get("valves", []), f"{key}.valves", "climate."),
            }
            if not set(item["valves"]) <= after:
                raise ValueError(f"{key}.valves: valves of this circuit")
            name = a.get("name", "")
            if not isinstance(name, str) or len(name.strip()) > 100:
                raise ValueError(f"{key}.name: text of at most 100 characters")
            if name.strip():
                item["name"] = name.strip()
            out[key].append(item)
    if "rooms" in body:
        changes = body["rooms"]
        rooms = groups["rooms_remove"]
        if not isinstance(changes, dict) or not changes or not set(changes) <= rooms:
            raise ValueError("rooms: rooms of this circuit")
        out["rooms"] = {}
        for key, change in changes.items():
            if not isinstance(change, dict) or not change or not set(change) <= {"name", "valves"}:
                raise ValueError(f"rooms.{key}: name and/or valves")
            r = {}
            if "name" in change:
                if not isinstance(change["name"], str) or len(change["name"].strip()) > 100:
                    raise ValueError(f"rooms.{key}.name: text of at most 100 characters")
                r["name"] = change["name"].strip()
            if "valves" in change:
                r["valves"] = _entity_list(change["valves"], f"rooms.{key}.valves", "climate.")
                if not set(r["valves"]) <= after:
                    raise ValueError(f"rooms.{key}.valves: valves of this circuit")
            out["rooms"][key] = r
    return out


async def candidates(circuit: dict, circuits: list) -> dict:
    """HA's entities the circuit could add: valves of no circuit, window / door
    sensors and temperature sensors it does not have. A window sensor carries
    `ok`: named binary_sensor.<room>_window_sensor, else heating never sees it."""
    async with aiohttp.ClientSession() as http:
        states = await _states(http)  # no registry: only states are read
    used = {v.get("entity_id") for c in _items(circuits) for v in _items(c.get("valves"))}
    own = {
        s
        for group in ("windows", "rooms")
        for g in _items(circuit.get(group))
        for s in _ids(g.get("sensors"))
    }

    def entry(eid: str, s: dict) -> dict:
        attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
        return {"entity_id": eid, "name": _name(attrs.get("friendly_name"), eid)}

    out: dict = {"valves": [], "windows": [], "rooms": []}
    for eid, s in sorted(states.items()):
        attrs = s.get("attributes") if isinstance(s.get("attributes"), dict) else {}
        kind = attrs.get("device_class")
        if eid.startswith("climate.") and eid not in used:
            out["valves"].append(entry(eid, s))
        elif eid.startswith("binary_sensor.") and kind in ("window", "door") and eid not in own:
            out["windows"].append({**entry(eid, s), "ok": bool(WINDOW_ID.fullmatch(eid))})
        elif eid.startswith("sensor.") and kind == "temperature" and eid not in own:
            if not eid.startswith("sensor.heating_"):  # heating's own (outdoor) sensors
                out["rooms"].append(entry(eid, s))
    return out


async def heating_detail(circuit: dict) -> dict:
    """detail() over HA's live states; policy.OpError when HA does not answer."""
    return detail(circuit, *await _live())
