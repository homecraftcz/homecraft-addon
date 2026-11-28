"""The content check (Security, level 2): what Homecraft may write, on top of
where (policy.py). Nothing that runs commands or sends data out gets into HA:
YAML packages, automation/script configs over REST, Node-RED flows and the
go2rtc and Frigate configs through ingress. Conservative on purpose, never widened by the
options. Pure functions, no I/O; each check returns the refused item or None.
The go2rtc and Frigate configs reach Homecraft as an allowlist of what it
manages, and its writes are merged into the live file (#64)."""

import io
import json
import re
from collections import Counter

import yaml
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.error import CommentMark
from ruamel.yaml.error import YAMLError as RuamelError
from ruamel.yaml.tokens import CommentToken
from ruamel.yaml.util import load_yaml_guess_indent

from .policy import OpError, canonical, short

# Top-level integrations that run commands, send data out or serve code.
FORBIDDEN_KEYS = frozenset(
    {
        "shell_command",
        "command_line",
        "python_script",
        "pyscript",
        "rest_command",
        "rest",
        "scrape",
        "panel_custom",
        "panel_iframe",
        "http",  # but TAILSCALE_HTTP
        "frontend",  # extra_module_url: JS into every browser
        "lovelace",  # resources: the same
        "ffmpeg",  # its binary
        "logger",
    }
)
# Not forbidden, the library needs them: `recorder` (observability's
# purge_keep_days) and `influxdb`, but that only as a filter (INFLUXDB_KEYS):
# where the data goes comes from the integration's config flow.
INFLUXDB_KEYS = frozenset({"include", "exclude", "ignore_attributes"})
# homeassistant: customize stays; these widen what HA loads or lets in.
HOMEASSISTANT_KEYS = frozenset(
    {
        "auth_providers",
        "packages",
        "allowlist_external_dirs",
        "allowlist_external_urls",
        "media_dirs",
        "customize_glob",
    }
)
# The Tailscale feature's package (homecraft M55): HA trusts the add-on's proxy
# on localhost. Any other `http:` stays refused.
TAILSCALE_HTTP = canonical({"use_x_forwarded_for": True, "trusted_proxies": ["127.0.0.1"]})
FORBIDDEN_PLATFORMS = frozenset({"command_line", "shell_command", "rest", "scrape"})
# Every service of these domains; `hassio` as a whole: add-on stdin/start/stop,
# host reboot/shutdown, backups (the library calls none of it).
FORBIDDEN_DOMAINS = frozenset(
    {"shell_command", "rest_command", "python_script", "pyscript", "hassio", "downloader", "backup"}
)
# Single services (`*`: a prefix). The library calls homeassistant.update_entity
# and recorder.get_statistics, so those domains stay; `notify` too (mobile_app).
FORBIDDEN_SERVICES = frozenset(
    {
        "update.install",
        "homeassistant.stop",
        "homeassistant.restart",
        "recorder.disable",
        "recorder.purge*",
        "browser_mod.javascript",  # any JS in every browser Browser Mod knows, an admin's too (#24)
    }
)
SERVICE_KEYS = ("action", "service", "service_template", "perform_action")

# Node-RED node types the library deploys (library/heating, node_red_flow),
# plus subflow instances (`subflow:<id>`); tests/test_library_passes.py keeps
# this in step with the library. `http request` is there because the gateway
# watchdog asks Shelly gateways for their components (a known limit, DOCS.md).
NODE_TYPES = frozenset(
    {
        "tab",
        "subflow",
        "comment",
        "inject",
        "catch",
        "function",
        "switch",
        "split",
        "delay",
        "http request",
        "server-state-changed",
        "server-events",
        "ha-get-entities",
        "api-render-template",
        "api-call-service",
        "ha-fire-event",
    }
)
# api-call-service as the library writes it: the service fixed in the node,
# never taken from the message.
CALL_SERVICE_VERSION = 7
# go2rtc.yaml keys the library writes (go2rtc_config components): only
# `webrtc`. `streams` stays the user's, so no stream source (exec:, echo:,
# expr: run commands) ever changes through Homecraft.
GO2RTC_KEYS = frozenset({"webrtc"})

# Frigate's config (frigate_config, homecraft#967/#968): only `mqtt` (to
# FRIGATE_MQTT_OFF) and cameras. A camera Homecraft adds or changes is exactly
# library/cameras' shape (FRIGATE_CAMERA, any other key at any depth refused:
# ffmpeg args, hwaccel, genai...) and takes the go2rtc restream on the HA host,
# never a camera's own URL, password or exec:.
FRIGATE_MQTT_OFF = canonical({"enabled": False})
FRIGATE_ROLES = frozenset({"record", "detect"})
FRIGATE_INPUT_RE = re.compile(r"rtsp://172\.30\.32\.1:8554/[A-Za-z0-9_-]+")


def _int(low: int, high: int):
    """An int (not a bool) within low..high."""
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _bool(v: object) -> bool:
    return isinstance(v, bool)


def _inputs_ok(inputs: object) -> bool:
    return (
        isinstance(inputs, list)
        and bool(inputs)
        and all(
            isinstance(i, dict)
            and i.keys() == {"path", "roles"}
            and isinstance(i["path"], str)
            and FRIGATE_INPUT_RE.fullmatch(i["path"])
            and _strings(i["roles"])
            and set(i["roles"]) <= FRIGATE_ROLES
            for i in inputs
        )
    )


_DAYS = {"days": _int(1, 90)}
FRIGATE_CAMERA = {
    "ffmpeg": {"inputs": _inputs_ok},
    "detect": {
        "enabled": _bool,
        "width": _int(1, 3840),
        "height": _int(1, 2160),
        "fps": _int(1, 30),
    },
    "objects": {"track": _strings},
    "record": {
        "enabled": _bool,
        "motion": _DAYS,
        "alerts": {"retain": _DAYS},
        "detections": {"retain": _DAYS},
    },
}


def refused(where: str, what: str) -> OpError:
    return OpError("refused_content", f"{where}: {what} není přes Homecraft Connector povolený")


def _load(text: str) -> tuple[object, str | None]:
    """(data, None) or (None, why). No HA tag is accepted (the library uses
    none): `!include*` would pull in a file this check never saw, `!secret`
    and `!env_var` read values from outside the file."""
    try:
        return yaml.safe_load(text), None
    except yaml.constructor.ConstructorError as e:
        return None, f"tag {e.problem.split()[-1] if e.problem else '?'}"
    except yaml.YAMLError:
        return None, "neplatný YAML"


def service_refused(name: object) -> bool:
    """A forbidden service, or one a template could make forbidden: a templated
    domain, or a template after a domain with forbidden services.
    `script.hfb_notify_{{ channel }}` keeps its domain and passes."""
    if not isinstance(name, str):
        return False
    lowered = name.strip().lower()
    fixed = re.split(r"\{[{%#]", lowered, maxsplit=1)[0]
    templated = fixed != lowered
    if "." not in fixed:
        return templated  # a template before the dot
    domain = fixed.split(".", 1)[0]
    if domain in FORBIDDEN_DOMAINS:
        return True
    for s in FORBIDDEN_SERVICES:
        if templated and s.startswith(domain + "."):
            return True
        if fixed == s or (s.endswith("*") and fixed.startswith(s[:-1])):
            return True
    return False


def _findings(node: object, config: bool, seen: set[int], out: list[str]) -> list[str]:
    """Every forbidden service in the tree, and with `config` (HA
    configuration, not a dashboard) every forbidden key or platform. A key
    counts by its domain: `shell_command 2:` is `shell_command`."""
    if isinstance(node, dict | list):
        if id(node) in seen:  # YAML aliases: each shared node once (no alias bomb)
            return out
        seen.add(id(node))
    if isinstance(node, list):
        for item in node:
            _findings(item, config, seen, out)
    elif isinstance(node, dict):
        for key, value in node.items():
            name = str(key).split(" ", 1)[0].lower()
            if (
                config
                and name in FORBIDDEN_KEYS
                and not (key == "http" and canonical(value) == TAILSCALE_HTTP)
            ):
                out.append(name)
            if config and name == "homeassistant" and isinstance(value, dict):
                bad = HOMEASSISTANT_KEYS & {str(k).lower() for k in value}
                out += [f"homeassistant: {k}" for k in sorted(bad)]
            if config and name == "influxdb":
                keys = {str(k).lower() for k in value} if isinstance(value, dict) else {"?"}
                out += [f"influxdb: {k}" for k in sorted(keys - INFLUXDB_KEYS)]
            if config and name == "platform" and value in FORBIDDEN_PLATFORMS:
                out.append(f"platform: {value}")
            if name in SERVICE_KEYS and service_refused(value):
                out.append(f"{name}: {value}")
            _findings(value, config, seen, out)
    return out


def _new_finding(new: object, live: object = None, config: bool = True) -> str | None:
    """The first finding in `new` that `live` (what HA has now) does not
    already have as often: the user's own content never blocks Homecraft."""
    left = Counter(_findings(live, config, set(), []))
    for found in _findings(new, config, set(), []):
        if left[found]:
            left[found] -= 1
        else:
            return found
    return None


def check_yaml(path: str, text: str) -> str | None:
    """A package file (`path` only names it): the refused item, None when it passes."""
    data, why = _load(text)
    return why or _new_finding(data)


def check_tags(text: str) -> str | None:
    """A theme: no code runs, but HA's loader resolves the tags (`!include`,
    `!secret`, `!env_var`) in themes/ too."""
    return _load(text)[1]


def check_dashboard(config: object, live: object = None) -> str | None:
    """lovelace/config/save: tap/hold actions (`perform_action`, `service`)
    new against `live` (the dashboard's config in HA now). Card options are
    not HA configuration: a card key named `rest` is fine."""
    return _new_finding(config, live, config=False)


def check_automation_body(body: bytes | None, live: object = None) -> str | None:
    """POST /api/config/(automation|script)/config/<id>: the package check,
    against `live` (GET of the same id; None when it is new)."""
    try:
        data = json.loads(body or b"")
    except ValueError:
        return "neplatný JSON"
    return _new_finding(data, live)


def _nodes(data: object) -> list | None:
    """Node-RED's flows, API v1 (a list) or v2 ({"rev", "flows"})."""
    if isinstance(data, dict):
        data = data.get("flows")
    return data if isinstance(data, list) else None


def _call_service_refused(node: dict) -> str | None:
    t = node["type"]
    if node.get("version") != CALL_SERVICE_VERSION or "service_domain" in node:
        return f"uzel {t} verze {node.get('version')}"
    if node.get("blockInputOverrides") is not True:
        return f"uzel {t} bez blockInputOverrides"  # msg.payload could pick the service
    action, domain, service = node.get("action"), node.get("domain"), node.get("service")
    pair = f"{domain}.{service}" if domain and service else None
    if not (action or pair) or (action and pair and action != pair):
        return f"uzel {t} bez jednoznačné služby"
    for name in (action, pair):
        if name and service_refused(name):
            return f"uzel {t} se službou {name}"
    return None


def _node_refused(node: dict) -> str | None:
    t = node["type"]
    if t not in NODE_TYPES and not t.startswith("subflow:"):
        return f"uzel {t}"
    if t == "api-call-service":
        return _call_service_refused(node)
    if t == "function" and node.get("libs"):
        return f"uzel {t} s moduly (libs)"
    return None


def _targets(node: dict) -> list[object]:
    """IDs the node sends to: `wires`, and a subflow's `in`/`out` ports."""
    ids = [w for port in node.get("wires") or [] if isinstance(port, list) for w in port]
    for port in (node.get("in") or []) + (node.get("out") or []):
        if isinstance(port, dict):
            ids += [w.get("id") if isinstance(w, dict) else w for w in port.get("wires") or []]
    return ids


def check_nodered_flows(body: bytes | None, current: object) -> str | None:
    """POST /flows sends every flow, the user's too: nodes it adds or changes
    against `current` (GET /flows just before) must pass, and so must every
    node they reach (wires, subflow instances and their insides). Untouched
    user nodes nothing new reaches go through as they are, an exec node too.
    A user's own tab or subflow (not Homecraft's) and everything in it must
    arrive exactly as it is live, and nothing new may go into it."""
    try:
        new = _nodes(json.loads(body or b""))
    except ValueError:
        new = None
    if new is None:
        return "neplatný JSON flows"
    if not all(isinstance(n, dict) and isinstance(n.get("id"), str) for n in new):
        return "uzel bez id"
    if not all(isinstance(n.get("type"), str) for n in new):
        return "uzel bez typu"
    by_id = {n["id"]: n for n in new}
    live = {n.get("id"): n for n in _nodes(current) or [] if isinstance(n, dict)}
    ours = {  # Homecraft's tabs (node_red.py: the `ha-builder:` marker in info)
        i
        for i, n in live.items()
        if n.get("type") == "tab" and str(n.get("info") or "").startswith("ha-builder:")
    }
    users = {  # the user's tabs and subflows
        i
        for i, n in live.items()
        if n.get("type") in ("tab", "subflow")
        and not any(i == t or str(i).startswith(t + "_") for t in ours)
    }
    for i, n in live.items():
        if (i in users or n.get("z") in users) and by_id.get(i) != n:
            return f"změna uživatelova obsahu {i}"
    todo = [n for n in new if live.get(n["id"]) != n]
    for node in todo:
        if node.get("z") in users:
            return f"uzel {node['id']} v uživatelově {live[node['z']].get('type')} {node['z']}"
    seen: set[str] = set()
    while todo:
        node = todo.pop()
        if node["id"] in seen:
            continue
        seen.add(node["id"])
        if found := _node_refused(node):
            return found
        for target in _targets(node):
            if not isinstance(target, str) or target not in by_id:
                return f"drát z {node['id']} do neznámého uzlu"
            todo.append(by_id[target])
        if node["type"].startswith("subflow:"):
            sid = node["type"][len("subflow:") :]
            if by_id.get(sid, {}).get("type") != "subflow":
                return f"uzel {node['type']} bez definice"
            todo += [by_id[sid], *(n for n in new if n.get("z") == sid)]
    return None


_VAR_RE = re.compile(r"\$\{[^}]*\}")


def _webrtc_ok(value: object) -> bool:
    """`webrtc` as library/go2rtc writes it: listen, candidates, ice_servers[].urls."""
    if not isinstance(value, dict) or not value.keys() <= {"listen", "candidates", "ice_servers"}:
        return False
    servers = value.get("ice_servers", [])
    return (
        isinstance(value.get("listen", ""), str)
        and _strings(value.get("candidates", []))
        and isinstance(servers, list)
        and all(
            isinstance(s, dict) and s.keys() == {"urls"} and _strings(s["urls"]) for s in servers
        )
    )


def check_go2rtc_config(body: bytes | None, current: str) -> str | None:
    """POST /api/config rewrites the whole go2rtc.yaml: only GO2RTC_KEYS may
    differ from `current` (GET /api/config just before, "" when there is none);
    any other key the user has stays exactly as it is (not dropped, not nulled)."""
    try:
        new = _load12((body or b"").decode()) or {}
        old = _load12(current) or {}
    except (RuamelError, UnicodeDecodeError):
        return "neplatný YAML"
    if not isinstance(new, dict) or not isinstance(old, dict):
        return "go2rtc.yaml, který není mapa"
    if set(_VAR_RE.findall((body or b"").decode())) - set(_VAR_RE.findall(current)):
        return "proměnná ${…}"  # go2rtc expands ${ENV} from the add-on's environment
    if "webrtc" in new and new["webrtc"] != old.get("webrtc") and not _webrtc_ok(new["webrtc"]):
        return "tvar klíče webrtc"
    for key in [*old, *(k for k in new if k not in old)]:
        if key not in GO2RTC_KEYS and (key not in new or key not in old or new[key] != old[key]):
            return f"klíč {key}"
    return None


def _shape_refused(value: object, shape: object, where: str) -> str | None:
    """`value` against `shape` (a dict of allowed keys, or a check of a leaf):
    the first path that does not fit, None when it does."""
    if callable(shape):
        return None if shape(value) else where
    if not isinstance(value, dict):
        return where
    for key, item in value.items():
        if key not in shape:
            return f"{where}.{short(key)}"
        if found := _shape_refused(item, shape[key], f"{where}.{key}"):
            return found
    return None


def _frigate_camera_refused(name: object, cam: object) -> str | None:
    where = f"kamera {short(name)}"
    ffmpeg = cam.get("ffmpeg") if isinstance(cam, dict) else None
    if not isinstance(ffmpeg, dict) or "inputs" not in ffmpeg:  # _inputs_ok: a non-empty list
        return f"{where}: bez ffmpeg.inputs"
    return _shape_refused(cam, FRIGATE_CAMERA, where)


def check_frigate_config(body: bytes | None, current: str) -> str | None:
    """POST /api/config/save rewrites Frigate's whole config: against `current`
    (GET /api/config/raw just before, "" when there is none) only `mqtt` may
    change, to `{enabled: false}`, and cameras be added, changed (each passing
    _frigate_camera_refused) or removed. Every other key stays as it is."""
    try:
        new = _load12((body or b"").decode()) or {}
        old = _load12(current) or {}
    except (RuamelError, UnicodeDecodeError):
        return "neplatný YAML"
    if not isinstance(new, dict) or not isinstance(old, dict):
        return "konfigurace Frigate, která není mapa"
    for key in [*old, *(k for k in new if k not in old)]:
        if key in new and key in old and canonical(new[key]) == canonical(old[key]):
            continue
        if key == "mqtt" and canonical(new.get("mqtt")) == FRIGATE_MQTT_OFF:
            continue
        if key == "cameras" and isinstance(cams := new.get("cameras"), dict):
            live = old.get("cameras") if isinstance(old.get("cameras"), dict) else {}
            for name, cam in cams.items():
                if name in live and canonical(cam) == canonical(live[name]):
                    continue  # the user's own camera, untouched
                if found := _frigate_camera_refused(name, cam):
                    return found
            continue
        return f"klíč {short(key)}"
    return None


# go2rtc and Frigate configs (#64): Homecraft reads only what it manages, as
# a fresh document (no comments, no user keys, so no secrets). A value it
# manages but that is the user's (a camera not in library/cameras' shape...)
# is MARKER: Homecraft still sees the name, never the content. A write takes
# only those keys from Homecraft's body and sets them in the live file.
# Every decision reads YAML 1.2 (ruamel), as go2rtc and Frigate do.
MARKER = "__hfb_redacted__"
_ABSENT = object()


def _rt() -> YAML:
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    return y


def _load12(text: str) -> object:
    """Plain data, YAML 1.2; a ruamel YAMLError when it does not parse."""
    return YAML(typ="safe", pure=True).load(text)


def _live(text: str) -> dict | None:
    """The live config, round trip; {} when it is only comments or `---`."""
    try:
        data = _rt().load(text)
    except Exception:  # ruamel raises more than YAMLError on odd input
        return None
    data = CommentedMap() if data is None else data
    return data if isinstance(data, dict) else None


def _fresh(data: dict) -> str:
    """A new document of plain data: no comments, anchors or aliases (a
    Frigate merge key `<<: *cam` comes out expanded)."""
    if not data:
        return ""
    y = YAML(typ="safe", pure=True)
    y.default_flow_style = False
    y.representer.ignore_aliases = lambda _: True
    y.representer.sort_base_mapping_type_on_output = False
    out = io.StringIO()
    y.dump(json.loads(json.dumps(data, default=str)), out)
    return out.getvalue()


def _camera_ok(name: object, cam: object) -> bool:
    return _frigate_camera_refused(name, cam) is None


def go2rtc_read(text: str) -> str | None:
    """GET /api/config for Homecraft: `webrtc` only, None when the config
    does not parse."""
    data = _live(text)
    if data is None:
        return None
    if "webrtc" not in data:
        return ""
    webrtc = data["webrtc"]
    return _fresh({"webrtc": webrtc if _webrtc_ok(webrtc) else MARKER})


def go2rtc_streams_read(text: str) -> str | None:
    """GET /api/streams for Homecraft: the names only (the sources hold
    camera URLs with passwords)."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return json.dumps({name: {} for name in data}) if isinstance(data, dict) else None


def frigate_read(text: str) -> str | None:
    """GET /api/config/raw for Homecraft: `mqtt` and `cameras` only."""
    data = _live(text)
    if data is None:
        return None
    out: dict = {}
    if "mqtt" in data:
        out["mqtt"] = data["mqtt"] if canonical(data["mqtt"]) == FRIGATE_MQTT_OFF else MARKER
    if isinstance(cams := data.get("cameras"), dict):
        out["cameras"] = {n: c if _camera_ok(n, c) else MARKER for n, c in cams.items()}
    try:
        return _fresh(out)
    except (TypeError, ValueError):  # a key JSON cannot take (a complex key)
        return None


def _written(body: bytes | None, keys: frozenset[str]) -> tuple[dict | None, str | None]:
    """Homecraft's body, round trip: a mapping of `keys` only, no anchor,
    alias or tag."""
    text = (body or b"").decode()
    for e in YAML(typ="safe", pure=True).parse(text):
        if type(e).__name__ == "AliasEvent" or getattr(e, "anchor", None):
            return None, "kotva nebo alias"
        if getattr(e, "tag", None):
            return None, "tag"
    data = _live(text)
    if data is None:
        return None, "konfigurace, která není mapa"
    if extra := [k for k in data if k not in keys]:
        return None, f"klíč {short(extra[0])}"
    return data, None


def _block(value: object) -> object:
    """Homecraft's value, new nodes without its text's styles or comments:
    block style, so comment lines can follow it."""
    if isinstance(value, dict):
        return CommentedMap((k, _block(v)) for k, v in value.items())
    if isinstance(value, list):
        return CommentedSeq(_block(v) for v in value)
    return value


def _chain(node: object):
    """The comment slots after the last entry of `node`, outermost first:
    where ruamel keeps the comment lines that follow it."""
    while isinstance(node, CommentedMap | CommentedSeq) and len(node):
        last = next(reversed(node)) if isinstance(node, CommentedMap) else len(node) - 1
        yield (
            node.ca.items.setdefault(last, [None, None, None, None]),
            (2 if isinstance(node, CommentedMap) else 0),
        )
        node = node[last]


def _take_tail(node: object) -> str:
    """Cut the full comment lines after `node` (not its end-of-line comment)."""
    taken = ""
    for slot, i in _chain(node):
        if isinstance(token := slot[i], CommentToken) and "\n" in token.value:
            head, rest = token.value.split("\n", 1)
            token.value, taken = head + "\n", taken + rest
    return taken


def _put_tail(parent: dict, key: object, text: str) -> None:
    """Put comment lines after parent[key]."""
    *_, (slot, i) = [
        (parent.ca.items.setdefault(key, [None, None, None, None]), 2),
        *_chain(parent[key]),
    ]
    token = slot[i]
    if isinstance(token, CommentToken):
        token.value = token.value.rstrip("\n") + "\n" + text
    else:
        slot[i] = CommentToken("\n" + text, CommentMark(0), None)


def _put(live: CommentedMap, key: object, value: object, shaped) -> str | None:
    """live[key] from Homecraft's `value`: MARKER keeps the user's value,
    _ABSENT removes it only when it is `shaped` (Homecraft's, never the
    user's); an unchanged value stays as it is written. The comment lines
    after the old value move along."""
    if value is _ABSENT:
        if key not in live or not shaped(key, live[key]):
            return None
        keys = list(live)
        at = keys.index(key)
        text = _take_tail(live[key])
        before = live.ca.items.get(key, [None, None])[1] or []
        del live[key]
        if text and at:  # after the entry before it
            _put_tail(live, keys[at - 1], text)
            text = ""
        before += [CommentToken(text, CommentMark(0), None)] if text else []
        if before and at + 1 < len(keys):  # before the entry after it
            slot = live.ca.items.setdefault(keys[at + 1], [None, None, None, None])
            slot[1] = [*before, *(slot[1] or [])]
        elif before:  # it was the only one: the end of the file (_merge)
            live.ca.end = [*(live.ca.end or []), *before]
    elif value == MARKER:
        if key not in live or shaped(key, live[key]):
            return f"{MARKER} bez původní hodnoty"
    elif key not in live or canonical(value) != canonical(live[key]):
        text = _take_tail(live[key]) if key in live else ""
        live[key] = _block(value)
        if text:
            _put_tail(live, key, text)
    return None


def _merge(current: str, change) -> tuple[str | None, str | None]:
    """The live text, round trip, with change(live) -> why applied. The
    comment lines at its end, a leading `---` and a missing last newline stay
    as they are; ruamel keeps the rest (comments, quotes, order) and the
    indentation load_yaml_guess_indent finds."""
    lines = current.splitlines(keepends=True)
    n = len(lines)
    while n and (not lines[n - 1].strip() or lines[n - 1].lstrip().startswith("#")):
        n -= 1
    content, tail = "".join(lines[:n]), "".join(lines[n:])
    yaml_rt = _rt()
    if tail and canonical(_live(content)) != canonical(_live(current)):
        content, tail = current, ""  # a block scalar's `#` lines: not comments
    try:
        live, seq, offset = load_yaml_guess_indent(content, yaml=yaml_rt)
    except Exception:
        return None, "neplatný YAML"
    live = CommentedMap() if live is None else live
    if not isinstance(live, dict):
        return None, "konfigurace, která není mapa"
    mapping = (seq - (offset or 0)) if seq else 2
    yaml_rt.indent(mapping=mapping, sequence=seq or mapping, offset=offset or 0)
    yaml_rt.explicit_start = current.lstrip().startswith("---")
    if why := change(live):
        return None, why
    if live.ca.end:  # comment lines of a removed last key
        tail = "".join(t.value for t in live.ca.end if isinstance(t, CommentToken)) + tail
        live.ca.end = []
    out = io.StringIO()
    if live:
        yaml_rt.dump(live, out)
    else:  # nothing left to dump: its head comments as they were
        head = (live.ca.comment or [None, None])[1] or []
        out.write(("---\n" if yaml_rt.explicit_start else "") + "".join(t.value for t in head))
    text = out.getvalue()
    if tail:
        text = (text if text.endswith("\n") or not text else text + "\n") + tail
    elif text and current and not current.endswith("\n"):
        text = text.rstrip("\n")
    if MARKER in text:
        return None, f"{MARKER} v zapisovaném souboru"
    return text, None


def _write(body: bytes | None, current: str, keys: frozenset[str], change):
    """Never an exception out of a write: anything odd is refused."""
    try:
        new, why = _written(body, keys)
        return (None, why) if why else _merge(current, lambda live: change(live, new))
    except Exception as e:
        return None, f"neplatný YAML ({type(e).__name__})"


def go2rtc_write(body: bytes | None, current: str) -> tuple[str | None, str | None]:
    """POST /api/config: the live go2rtc.yaml with Homecraft's `webrtc`;
    check_go2rtc_config checks the result."""

    def change(live: dict, new: dict) -> str | None:
        return _put(live, "webrtc", new.get("webrtc", _ABSENT), lambda k, v: _webrtc_ok(v))

    return _write(body, current, GO2RTC_KEYS, change)


def frigate_write(body: bytes | None, current: str) -> tuple[str | None, str | None]:
    """POST /api/config/save: the live config with Homecraft's `mqtt` and
    cameras (a user's camera is never removed); check_frigate_config checks
    the result."""

    def change(live: dict, new: dict) -> str | None:
        if why := _put(live, "mqtt", new.get("mqtt", _ABSENT), lambda k, v: False):
            return why
        if "cameras" not in new:
            return None
        cams = new["cameras"]
        if "cameras" not in live and isinstance(cams, dict) and cams:
            live["cameras"] = CommentedMap()
        have = live.get("cameras", CommentedMap())
        if not isinstance(cams, dict) or not isinstance(have, CommentedMap):
            return "klíč cameras"
        for name in [*have, *(n for n in cams if n not in have)]:
            if why := _put(have, name, cams.get(name, _ABSENT), _camera_ok):
                return why
        return None

    return _write(body, current, frozenset({"mqtt", "cameras"}), change)
