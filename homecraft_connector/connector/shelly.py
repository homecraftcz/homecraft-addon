"""Settings of Shelly Wi-Fi devices (bulbs, relays) for Homecraft's device
profiles (shelly.read / shelly.write, homecraft#1229).

Homecraft sends the devices ({id, url}); the add-on does not look for them.
Only a private IPv4 over plain http (policy.device_url), only devices without
a password, only the fields of FIELDS on components with id 0. Devices are
independent: one offline device never fails the others."""

import asyncio

import aiohttp

from . import policy
from .trv import _bool, _number

RPC_TIMEOUT = 10.0  # one call
DEVICE_TIMEOUT = 20.0  # all calls of one device: a hanging device never holds the rest
MAX_DEVICES = 100


def _one_of(*values: str):
    def check(v):
        if v not in values:
            raise ValueError(f"one of {', '.join(values)}")
        return v

    return check


_LIGHT = {
    "transition_duration": _number(0, 60),
    "initial_state": _one_of("off", "on", "restore_last"),
    "min_brightness_on_toggle": _number(0, 100, integer=True),
    "night_mode": {"enable": _bool},
}
# What Homecraft may read and set: {component type: {key: validator or nested keys}}.
FIELDS = {
    "switch": {
        "initial_state": _one_of("off", "on", "restore_last", "match_input"),
        "in_mode": _one_of("momentary", "follow", "flip", "detached", "cycle", "activate"),
    },
    "input": {"factory_reset": _bool},
    "cct": _LIGHT,
    "light": _LIGHT,
}
METHOD = {"switch": "Switch", "input": "Input", "cct": "CCT", "light": "Light"}


class DeviceError(Exception):
    """One device's failure: offline, auth_required or rpc_<code>."""


def _check(given: object, fields: dict, path: str) -> dict:
    if not isinstance(given, dict) or not given or not set(given) <= set(fields):
        raise ValueError(f"{path}: some of {', '.join(fields)}")
    out = {}
    for key, value in given.items():
        spec = fields[key]
        if isinstance(spec, dict):
            out[key] = _check(value, spec, f"{path}.{key}")
        else:
            try:
                out[key] = spec(value)
            except ValueError as e:
                raise ValueError(f"{path}.{key}: {e}") from None
    return out


def _pick(config: dict, fields: dict) -> dict:
    """Only the whitelisted keys of a component's config."""
    out = {}
    for key, spec in fields.items():
        if key not in config:
            continue
        if isinstance(spec, dict):
            if isinstance(config[key], dict):
                out[key] = _pick(config[key], spec)
        else:
            out[key] = config[key]
    return out


def parse_devices(devices: object, *, write: bool) -> list[dict]:
    """The request's devices checked before any network call: ValueError otherwise."""
    if not isinstance(devices, list) or len(devices) > MAX_DEVICES:
        raise ValueError(f"devices: a list of at most {MAX_DEVICES}")
    out, seen = [], set()
    for i, d in enumerate(devices):
        if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not d["id"]:
            raise ValueError(f"devices[{i}]: id")
        if d["id"] in seen:
            raise ValueError(f"devices[{i}]: duplicate id")
        seen.add(d["id"])
        url = policy.device_url(d.get("url"))
        if url is None:
            raise ValueError(f"devices[{i}].url: http:// and a private IPv4")
        item = {"id": d["id"], "url": url}
        if write:
            config = d.get("config")
            if not isinstance(config, dict) or not config:
                raise ValueError(f"devices[{i}].config")
            item["config"] = {}
            for comp, fields in config.items():
                kind, _, cid = str(comp).partition(":")
                if kind not in FIELDS or cid != "0":
                    raise ValueError(f"devices[{i}].config: {policy.short(comp)}")
                item["config"][comp] = _check(fields, FIELDS[kind], f"devices[{i}].{comp}")
        out.append(item)
    return out


async def rpc(http: aiohttp.ClientSession, url: str, method: str, params: dict | None = None):
    """One JSON-RPC call to a device; its result (an object) or DeviceError."""
    body = {"id": 1, "method": method, **({"params": params} if params is not None else {})}
    try:
        async with http.post(
            f"{url}/rpc",
            json=body,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=RPC_TIMEOUT),
        ) as r:
            if r.status == 401:
                raise DeviceError("auth_required")
            data = await r.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError):
        raise DeviceError("offline") from None
    except ValueError:
        raise DeviceError("rpc_invalid") from None
    if not isinstance(data, dict):
        raise DeviceError("rpc_invalid")
    if "error" in data:
        err = data["error"] if isinstance(data["error"], dict) else {}
        code = err.get("code")
        if code == 401:
            raise DeviceError("auth_required")
        # the code only: the device's message is its own text, not ours to pass on
        raise DeviceError(f"rpc_{code}" if isinstance(code, int) else "rpc_invalid")
    if not isinstance(data.get("result"), dict):
        raise DeviceError("rpc_invalid")
    return data["result"]


async def _state(http: aiohttp.ClientSession, url: str) -> dict:
    info = await rpc(http, url, "Shelly.GetDeviceInfo")
    status = await rpc(http, url, "Sys.GetStatus")
    config = await rpc(http, url, "Shelly.GetConfig")
    components = {
        f"{kind}:0": _pick(config[f"{kind}:0"], fields)
        for kind, fields in FIELDS.items()
        if isinstance(config.get(f"{kind}:0"), dict)
    }
    return {
        "ok": True,
        "model": info.get("model"),
        "gen": info.get("gen"),
        "fw": info.get("ver"),
        "cfg_rev": status.get("cfg_rev"),
        "components": components,
    }


async def _device(http: aiohttp.ClientSession, device: dict) -> dict:
    try:
        restart = False
        for comp, config in device.get("config", {}).items():
            kind = comp.split(":")[0]
            params = {"id": 0, "config": config}
            result = await rpc(http, device["url"], f"{METHOD[kind]}.SetConfig", params)
            restart = restart or result.get("restart_required") is True
        state = await _state(http, device["url"])
        if "config" in device:
            state["restart_required"] = restart
        return state
    except DeviceError as e:
        return {"ok": False, "error": str(e)}


async def _budgeted(http: aiohttp.ClientSession, device: dict) -> dict:
    try:
        return await asyncio.wait_for(_device(http, device), DEVICE_TIMEOUT)
    except TimeoutError:
        return {"ok": False, "error": "offline"}


async def _all(devices: list[dict]) -> dict:
    async with aiohttp.ClientSession() as http:
        results = await asyncio.gather(*(_budgeted(http, d) for d in devices))
    return {"devices": {d["id"]: r for d, r in zip(devices, results, strict=True)}}


async def read(devices: object) -> dict:
    try:
        checked = parse_devices(devices, write=False)
    except ValueError as e:
        raise policy.OpError("bad_request", str(e)) from None
    return await _all(checked)


async def write(devices: object) -> dict:
    """SetConfig per component, then the device read back (and restart_required)."""
    try:
        checked = parse_devices(devices, write=True)
    except ValueError as e:
        raise policy.OpError("bad_request", str(e)) from None
    return await _all(checked)
