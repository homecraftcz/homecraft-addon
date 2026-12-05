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
from ruamel.yaml.error import YAMLError as RuamelError
from ruamel.yaml.events import AliasEvent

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
# FRIGATE_MQTT_OFF or FRIGATE_MQTT_MOSQUITTO, #73) and, in each camera, the
# leaves library/cameras manages (FRIGATE_CAMERA_LEAVES, #67): zones, masks,
# motion tuning and the rest of a camera stay the user's. Inputs take the
# go2rtc restream on the HA host, never a camera's own URL, password or exec:.
FRIGATE_MQTT_OFF = canonical({"enabled": False})
# the Mosquitto add-on; the login is Frigate's substitution from its own
# secrets.yaml, so no credential ever goes through the Connector
FRIGATE_MQTT_MOSQUITTO = canonical(
    {
        "enabled": True,
        "host": "core-mosquitto",
        "port": 1883,
        "user": "{FRIGATE_MQTT_USER}",
        "password": "{FRIGATE_MQTT_PASSWORD}",
    }
)
FRIGATE_MQTT = frozenset({FRIGATE_MQTT_OFF, FRIGATE_MQTT_MOSQUITTO})
FRIGATE_ROLES = frozenset({"record", "detect"})
FRIGATE_INPUT_RE = re.compile(r"rtsp://172\.30\.32\.1:8554/[A-Za-z0-9_-]+")
FRIGATE_OBJECT_RE = re.compile(r"[a-z][a-z0-9_ ]{0,39}")  # `traffic light`


def _int(low: int, high: int):
    """An int (not a bool) within low..high."""
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _bool(v: object) -> bool:
    return isinstance(v, bool)


def _inputs_ok(inputs: object) -> bool:
    """1-2 restream inputs; each role once over all of them, `detect` required
    (Frigate refuses anything else)."""
    if not (isinstance(inputs, list) and 1 <= len(inputs) <= 2):
        return False
    if not all(
        isinstance(i, dict)
        and i.keys() == {"path", "roles"}
        and isinstance(i["path"], str)
        and FRIGATE_INPUT_RE.fullmatch(i["path"])
        and _strings(i["roles"])
        and i["roles"]
        for i in inputs
    ):
        return False
    roles = [r for i in inputs for r in i["roles"]]
    return set(roles) <= FRIGATE_ROLES and len(roles) == len(set(roles)) and "detect" in roles


def _track_ok(value: object) -> bool:
    return (
        _strings(value)
        and 1 <= len(value) <= 20
        and all(FRIGATE_OBJECT_RE.fullmatch(v) for v in value)
    )


# A camera's leaves Homecraft manages: path -> check. A leaf is any value
# that is not a mapping (a list too).
FRIGATE_CAMERA_LEAVES = {
    ("enabled",): _bool,
    ("ffmpeg", "inputs"): _inputs_ok,
    ("detect", "enabled"): _bool,
    ("detect", "width"): _int(1, 3840),
    ("detect", "height"): _int(1, 2160),
    ("detect", "fps"): _int(1, 30),
    ("objects", "track"): _track_ok,
    ("record", "enabled"): _bool,
    ("record", "continuous", "days"): _int(0, 90),
    ("record", "motion", "days"): _int(0, 90),
    ("record", "alerts", "retain", "days"): _int(1, 90),
    ("record", "detections", "retain", "days"): _int(1, 90),
}
# The mappings on the way to a leaf: ("record",), ("record", "alerts")...
_LEAF_PREFIXES = frozenset(p[:i] for p in FRIGATE_CAMERA_LEAVES for i in range(1, len(p)))
_INPUTS = ("ffmpeg", "inputs")
_ABSENT = object()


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


def _split(cam: object, nulls: bool = True) -> tuple[dict, dict]:
    """A camera as (its managed leaves, everything else), both path -> value.
    A mapping on the way to a managed leaf is walked (with `nulls` a null as
    an empty one: the live file, not Homecraft's body); anything else in its
    place (a list, a scalar, the camera itself not a mapping) is the user's."""
    managed: dict = {}
    rest: dict = {}

    def walk(node: dict, path: tuple) -> None:
        for key, value in node.items():
            p = (*path, key)
            if p in FRIGATE_CAMERA_LEAVES:
                managed[p] = value
            elif p in _LEAF_PREFIXES and (isinstance(value, dict) or (nulls and value is None)):
                walk(value or {}, p)  # `record:` (null) is an empty mapping
            else:
                rest[p] = value

    if isinstance(cam, dict):
        walk(cam, ())
    else:
        rest[()] = cam
    return managed, rest


def _where(name: object, path: tuple = ()) -> str:
    return "kamera " + ".".join(short(k) for k in (name, *path))


def _restream(managed: dict) -> bool:
    """A camera's inputs are the go2rtc restream (Homecraft's, not the user's URL)."""
    return _INPUTS in managed and _inputs_ok(managed[_INPUTS])


def _takeover(name: object, managed: dict, have: dict) -> str | None:
    """Homecraft never replaces a camera's own inputs (the user's URL or
    password, or none): that would take the user's camera over."""
    new = managed.get(_INPUTS, MARKER)  # MARKER: kept as it is
    if new != MARKER and not _restream(have):
        if _INPUTS not in have or canonical(new) != canonical(have[_INPUTS]):
            return f"{_where(name)}: vstupy kamery uživatele Homecraft nepřebírá"
    return None


def _frigate_camera_refused(name: object, cam: object, old: object = _ABSENT) -> str | None:
    """A camera Homecraft adds (`old` _ABSENT) or changes: it needs
    ffmpeg.inputs, every managed leaf it changes passes its check, none is
    dropped, the user's own inputs are not replaced (_takeover), and nothing
    else differs from `old` (a new camera has nothing else)."""
    managed, rest = _split(cam)
    have, kept = _split(old) if old is not _ABSENT else ({}, {})
    if _INPUTS not in managed:
        return f"{_where(name)}: bez ffmpeg.inputs"
    if old is not _ABSENT and (found := _takeover(name, managed, have)):
        return found
    for p in [*kept, *(p for p in rest if p not in kept)]:
        if p not in rest or p not in kept or canonical(rest[p]) != canonical(kept[p]):
            return _where(name, p)
    for p in [*have, *(p for p in managed if p not in have)]:
        if p in managed and p in have and canonical(managed[p]) == canonical(have[p]):
            continue
        if p not in managed or not FRIGATE_CAMERA_LEAVES[p](managed[p]):
            return _where(name, p)
    return None


def check_frigate_config(body: bytes | None, current: str) -> str | None:
    """POST /api/config/save rewrites Frigate's whole config: against `current`
    (GET /api/config/raw just before, "" when there is none) only `mqtt` may
    change, to FRIGATE_MQTT_OFF or FRIGATE_MQTT_MOSQUITTO, and cameras be
    added, changed in their managed leaves (_frigate_camera_refused) or
    removed. Every other key stays as it is."""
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
        if key == "mqtt" and canonical(new.get("mqtt")) in FRIGATE_MQTT:
            continue
        if key == "cameras" and isinstance(cams := new.get("cameras"), dict):
            live = old.get("cameras") if isinstance(old.get("cameras"), dict) else {}
            for name, cam in cams.items():
                if name in live and canonical(cam) == canonical(live[name]):
                    continue  # untouched
                if found := _frigate_camera_refused(name, cam, live.get(name, _ABSENT)):
                    return found
            continue
        return f"klíč {short(key)}"
    return None


# go2rtc and Frigate configs (#64): Homecraft reads only what it manages, as
# a fresh document (no comments, no user keys, so no secrets). A value it
# manages but that is the user's (the user's MQTT broker, an input with a
# password...) is MARKER: Homecraft sees where it is, never the content. A
# write takes only those keys (in a camera: its managed leaves, at any depth)
# from Homecraft's body and splices them into the live text by lines:
# everything else (comments, the user's keys, zones, masks and secrets) stays
# byte for byte. Every decision reads YAML 1.2 (ruamel), as go2rtc and
# Frigate do.
MARKER = "__hfb_redacted__"


def _load12(text: str) -> object:
    """Plain data, YAML 1.2; a ruamel YAMLError when it does not parse."""
    return YAML(typ="safe", pure=True).load(text)


def _live(text: str) -> dict | None:
    """A config as a mapping; {} when it is only comments or `---`."""
    try:
        data = _load12(text)
    except Exception:  # ruamel raises more than YAMLError on odd input
        return None
    data = {} if data is None else data
    return data if isinstance(data, dict) else None


def _fresh(data: dict) -> str:
    """A new document of plain data: no comments, and no anchors or aliases
    (the JSON copy shares no node; a Frigate merge key comes out expanded)."""
    return _dump(json.loads(json.dumps(data, default=str))) if data else ""


def _dump(data: dict) -> str:
    """Block style, the library's indentation."""
    y = YAML(typ="safe", pure=True)
    y.default_flow_style = False
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    y.representer.sort_base_mapping_type_on_output = False
    out = io.StringIO()
    y.dump(data, out)
    return out.getvalue()


def _block(key: object, value: object, indent: int) -> list[str]:
    """`key: value` as lines at `indent`."""
    return [" " * indent + ln for ln in _dump({key: value}).splitlines(True)]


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


def _projection(cam: object) -> dict:
    """A camera for Homecraft: its managed leaves only, MARKER for one that
    fails its check (a password in an input...); {} when it has none."""
    out: dict = {}
    for path, value in _split(cam)[0].items():
        node = out
        for key in path[:-1]:
            node = node.setdefault(key, {})
        node[path[-1]] = value if FRIGATE_CAMERA_LEAVES[path](value) else MARKER
    return out


# a noun phrase: refused() appends "není přes Homecraft Connector povolený"
_NAMES = "jméno kamery, které není text"


def frigate_read(text: str) -> str | None:
    """GET /api/config/raw for Homecraft: `mqtt` and the cameras' managed
    leaves only. A camera name that is not a string is refused (OpError):
    the JSON round trip would rename it, and an echo would change the file."""
    data = _live(text)
    if data is None:
        return None
    out: dict = {}
    if "mqtt" in data:
        out["mqtt"] = data["mqtt"] if canonical(data["mqtt"]) in FRIGATE_MQTT else MARKER
    if isinstance(cams := data.get("cameras"), dict):
        if not all(isinstance(n, str) for n in cams):
            raise OpError(
                "refused_content", "Frigate: jméno kamery musí být text"
            )  # `1:` (an int) would come back `'1':`
        out["cameras"] = {n: _projection(c) for n, c in cams.items()}
    try:
        return _fresh(out)
    except (TypeError, ValueError):  # a key JSON cannot take (a complex key)
        return None


class _Refused(Exception):
    """A write refused: args[0] says why."""


def _written(body: bytes | None, keys: frozenset[str]) -> dict:
    """Homecraft's body: a mapping of `keys` only, no anchor, alias or tag."""
    text = (body or b"").decode()
    for e in YAML(typ="safe", pure=True).parse(text):
        if isinstance(e, AliasEvent) or getattr(e, "anchor", None):
            raise _Refused("kotva nebo alias")
        if getattr(e, "tag", None):
            raise _Refused("tag")
    data = _live(text)
    if data is None:
        raise _Refused("konfigurace, která není mapa")
    if extra := [k for k in data if k not in keys]:
        raise _Refused(f"klíč {short(extra[0])}")
    return data


_KEY_RE = re.compile(
    r"""( *)("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s"'#{}\[\],&*!|>%@`?-][^\n]*?)[ \t]*:(?=[ \t]|$)"""
)
_BLOCK_SCALAR_RE = re.compile(r"(?:^|[ \t:-])[|>][-+0-9]*$")
_COMMENT_RE = re.compile(r"(?:^|[ \t]+)#.*$")
_NULLS = frozenset({"", "{}", "~", "null", "Null", "NULL"})
_SHAPE = "tvar souboru, který Connector neumí bezpečně upravit"


def _skip(line: str, top: bool = False) -> bool:
    """A blank or comment line (at the top also `---`, `...` and `%` directives)."""
    s = line.strip()
    return (
        not s
        or s.startswith("#")
        or (top and (s.startswith("%") or _COMMENT_RE.sub("", s) in ("---", "...")))
    )


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _key(line: str, indent: int) -> tuple[object, re.Match]:
    """The key a `key:` line at `indent` starts, as YAML 1.2 reads it."""
    m = _KEY_RE.match(line.rstrip("\r\n"))
    if not m or len(m[1]) != indent:
        raise _Refused(_SHAPE)
    data = _load12(m[2] + ": 0")
    if not isinstance(data, dict) or len(data) != 1:
        raise _Refused(_SHAPE)
    return next(iter(data)), m


def _entries(lines: list[str], lo: int, hi: int, indent: int) -> dict[object, list[int]]:
    """The mapping entries at `indent` in lines[lo:hi]: key -> [first, last],
    the key's line through its last line that is no blank or comment (the
    comments after it belong to nobody)."""
    found: dict[object, list[int]] = {}
    last = None
    for i in range(lo, hi):
        if _skip(lines[i], top=indent == 0):
            continue
        dash = lines[i].lstrip(" ").startswith(("- ", "-\n")) or lines[i].strip() == "-"
        if _indent(lines[i]) == indent and dash and last:  # an indentless list: the key's
            last[1] = i
        elif _indent(lines[i]) == indent:
            key, _ = _key(lines[i], indent)
            if key in found:
                raise _Refused(_SHAPE)
            found[key] = last = [i, i]
        elif _indent(lines[i]) > indent and last:
            last[1] = i
        else:
            raise _Refused(_SHAPE)
    return found


class _Splice:
    """The edits of one write: line ranges of the live text and what replaces
    them; `expected` is the live data with the same changes."""

    def __init__(self, current: str) -> None:
        self.lines = current.splitlines(True)
        self.edits: list[tuple[int, int, list[str]]] = []

    def block(self, span: list[int]) -> None:
        lines = self.lines[span[0] : span[1] + 1]
        if any(_BLOCK_SCALAR_RE.search(_COMMENT_RE.sub("", ln.rstrip())) for ln in lines):
            raise _Refused(_SHAPE)  # where a block scalar ends is not for lines to say

    def under(self, span: list[int], indent: int) -> tuple[dict, int, str]:
        """The block mapping that is the value of the key at `span` (a key at
        `indent`): its entries, their indent, and what its key line says
        (`""`, or for no entries also `{}`, `~`, `null`). Anything else on the
        key line (a flow map, a scalar, an anchor) is refused."""
        first, last = span
        _, m = _key(self.lines[first], indent)
        value = _COMMENT_RE.sub("", self.lines[first][m.end() :].strip()).strip()
        if value not in _NULLS:
            raise _Refused(_SHAPE)
        inner = [i for i in range(first + 1, last + 1) if not _skip(self.lines[i])]
        if inner and value:
            raise _Refused(_SHAPE)
        if not inner:
            return {}, indent + 2, value
        child = _indent(self.lines[inner[0]])
        return _entries(self.lines, first + 1, last + 1, child), child, value

    def head(self, at: int, indent: int, value: str) -> None:
        """The key line at `at` saying `value` (" {}" or ""), its comment kept."""
        _, m = _key(self.lines[at], indent)
        rest = self.lines[at][m.end() :].strip()
        comment = f" {m2[0].strip()}" if (m2 := _COMMENT_RE.search(rest)) else ""
        self.edits.append((at, at + 1, [self.lines[at][: m.end()] + value + comment + "\n"]))

    def replace(self, span: list[int], new: list[str]) -> None:
        self.block(span)
        self.edits.append((span[0], span[1] + 1, new))

    def scalar_at(self, at: int, new: list[str]) -> None:
        """Refused when `new` put at `at` would become part of a block scalar:
        inside its body, or right after it at least as indented as its content
        or after one that keeps its trailing lines (`|+`, an indentation
        indicator: refused too). Anywhere else the final parse check covers it."""
        for i, line in enumerate(self.lines[:at]):
            head = _COMMENT_RE.sub("", line.rstrip())
            if _skip(line) or not (m := _BLOCK_SCALAR_RE.search(head)):
                continue
            end, content = i, None
            for j in range(i + 1, len(self.lines)):
                if not self.lines[j].strip():
                    continue
                if _indent(self.lines[j]) <= _indent(line):
                    break
                end, content = j, content or _indent(self.lines[j])
            if not i < at <= end + 1:
                continue
            odd = "+" in m[0] or any(c.isdigit() for c in m[0])
            if at <= end or odd or _indent(new[0]) >= (content or _indent(line) + 1):
                raise _Refused(_SHAPE)

    def insert(self, at: int, new: list[str]) -> None:
        if new:
            self.scalar_at(at, new)
        if new and at == len(self.lines) and self.lines and not self.lines[-1].endswith("\n"):
            self.lines[-1] += "\n"
        self.edits.append((at, at, new))

    def text(self) -> str:
        lines = list(self.lines)
        # from the end; at one line a replace before the inserts (they go
        # before its result), inserts at one place in the order they were made
        for _, (start, end, new) in sorted(
            enumerate(self.edits), key=lambda e: (e[1][0], e[1][1] > e[1][0], e[0]), reverse=True
        ):
            lines[start:end] = new
        return "".join(lines)


def _managed(
    sp: _Splice,
    spans: dict,
    key: object,
    value: object,
    live: dict,
    expected: dict,
    indent: int,
    shaped,
    removable,
) -> list[str]:
    """One managed entry (a top-level key, a camera): Homecraft's `value`
    against the live one. MARKER keeps the user's text, _ABSENT removes the
    entry only when `removable`, an unchanged value stays byte for byte. A
    new entry's lines are returned for the caller to place."""
    if (key in spans) != (key in live):
        raise _Refused(_SHAPE)
    if value is _ABSENT:
        if key in live and removable(live[key]):
            sp.replace(spans[key], [])
            del expected[key]
    elif value == MARKER:
        if key not in live or shaped(live[key]):
            raise _Refused(f"{MARKER} bez původní hodnoty")
    elif key not in live or canonical(value) != canonical(live[key]):
        if MARKER in canonical({key: value}):
            raise _Refused(f"{MARKER} v {short(key)}")
        new = _block(key, value, indent)
        expected[key] = value
        if key not in live:
            return new
        sp.replace(spans[key], new)
    return []


def _write(body: bytes | None, current: str, keys: frozenset[str], plan, check):
    """Homecraft's `keys` spliced into the live text; then the result must
    parse to exactly the live data with those changes, and pass `check`.
    Never an exception: anything odd is refused."""
    try:
        new = _written(body, keys)
        live = _live(current)
        if live is None:
            raise _Refused("neplatný YAML")
        sp, expected = _Splice(current), dict(live)
        plan(sp, new, live, expected)
        text = sp.text()
        if canonical(_live(text)) != canonical(expected):
            raise _Refused(_SHAPE)  # the splice changed something else: never written
        if why := check(text.encode(), current):
            raise _Refused(why)
        return text, None
    except _Refused as e:
        return None, e.args[0]
    except Exception as e:
        return None, f"neplatný YAML ({type(e).__name__})"


def go2rtc_write(body: bytes | None, current: str) -> tuple[str | None, str | None]:
    """POST /api/config: the live go2rtc.yaml with Homecraft's `webrtc`,
    passing check_go2rtc_config."""

    def plan(sp: _Splice, new: dict, live: dict, expected: dict) -> None:
        spans = _entries(sp.lines, 0, len(sp.lines), 0)
        add = _managed(
            sp, spans, "webrtc", new.get("webrtc", _ABSENT), live, expected, 0,
            _webrtc_ok, _webrtc_ok,
        )  # fmt: skip
        sp.insert(len(sp.lines), add)

    return _write(body, current, GO2RTC_KEYS, plan, check_go2rtc_config)


def _same(new: object, live: object) -> bool:
    """Homecraft's leaves `new` change nothing in `live` (MARKER keeps a leaf)."""
    if isinstance(new, dict):
        return all(
            _same(v, live.get(k, _ABSENT) if isinstance(live, dict) else _ABSENT)
            for k, v in new.items()
        )
    return new == MARKER or (live is not _ABSENT and canonical(new) == canonical(live))


def _leaves_into(
    sp: _Splice, span: list[int], indent: int, new: dict, live: object, expected: dict
) -> None:
    """Homecraft's leaves `new` (nested mappings) into the block mapping under
    the key at `span`: a changed leaf's lines replaced, a missing key (with
    the mappings on its way) added after the last entry at the entries'
    indent. `live` is that mapping's data (None: empty), `expected` its copy
    taking the same changes."""
    entries, child, empty = sp.under(span, indent)
    live = live if isinstance(live, dict) else {}
    added: list[str] = []
    for key, value in new.items():
        if _same(value, live.get(key, _ABSENT)):
            continue
        if (key in entries) != (key in live):
            raise _Refused(_SHAPE)  # a merge key: not for lines to change
        if key not in live:
            added += _block(key, value, child)
            expected[key] = value
        elif isinstance(value, dict):
            if not (live[key] is None or isinstance(live[key], dict)):
                raise _Refused(_SHAPE)
            expected[key] = dict(live[key] or {})
            _leaves_into(sp, entries[key], child, value, live[key], expected[key])
        else:
            sp.replace(entries[key], _block(key, value, child))
            expected[key] = value
    _append(sp, span, indent, entries, empty, added)


def _append(
    sp: _Splice, span: list[int], indent: int, entries: dict, empty: str, added: list[str]
) -> None:
    """`added` after the last of `entries` in the mapping under the key at
    `span` (Splice.under); `key: {}` / `~` gaining its first entry loses that."""
    if added:
        sp.insert(max((s[1] for s in entries.values()), default=span[0]) + 1, added)
        if empty:
            sp.head(span[0], indent, "")


def _camera_written(name: object, cam: object, live: object) -> None:
    """Homecraft's camera in its body: managed leaves only, each on mappings
    (no null on the way). MARKER only as a whole leaf the live camera (`live`,
    _ABSENT when new) has and that fails its check; nowhere else (a name, a
    list item...). The user's own inputs are never replaced (_takeover)."""
    if MARKER in canonical(name):
        raise _Refused(f"{MARKER} v cameras")
    managed, rest = _split(cam, nulls=False)
    if rest:
        raise _Refused(_where(name, next(iter(rest))))
    have = _split(live)[0] if live is not _ABSENT else {}
    for p, v in managed.items():
        if v == MARKER:
            if p not in have or FRIGATE_CAMERA_LEAVES[p](have[p]):
                raise _Refused(f"{MARKER} bez původní hodnoty")
        elif MARKER in canonical(v):
            raise _Refused(f"{MARKER} v {_where(name, p)}")
    if live is not _ABSENT and (found := _takeover(name, managed, have)):
        raise _Refused(found)


def frigate_write(body: bytes | None, current: str) -> tuple[str | None, str | None]:
    """POST /api/config/save: the live config with Homecraft's `mqtt` and its
    cameras' managed leaves (#67): a camera it has is changed leaf by leaf, a
    new one added whole. One it leaves out: on the go2rtc restream and nothing
    but managed leaves, removed; on the restream with the user's zones, masks...,
    `enabled: false`; on the user's own inputs, untouched. Passing
    check_frigate_config."""

    def plan(sp: _Splice, new: dict, live: dict, expected: dict) -> None:
        spans = _entries(sp.lines, 0, len(sp.lines), 0)
        add = _managed(
            sp, spans, "mqtt", new.get("mqtt", _ABSENT), live, expected, 0,
            lambda v: canonical(v) in FRIGATE_MQTT, lambda v: False,
        )  # fmt: skip
        cameras(sp, new.get("cameras", _ABSENT), live, expected, spans)
        sp.insert(len(sp.lines), add)  # after any camera added at the end

    def cameras(sp: _Splice, cams: object, live: dict, expected: dict, spans: dict) -> None:
        if cams is _ABSENT:
            return
        if not isinstance(cams, dict):
            raise _Refused("klíč cameras")
        have = live.get("cameras", {})
        have = {} if have is None else have
        if not isinstance(have, dict):
            raise _Refused(_SHAPE)
        if not all(isinstance(n, str) for n in [*cams, *have]):
            raise _Refused(_NAMES)
        for name, cam in cams.items():
            _camera_written(name, cam, have.get(name, _ABSENT))
        if "cameras" not in live:
            if cams:
                expected["cameras"] = cams
                sp.insert(len(sp.lines), _block("cameras", cams, 0))
            return
        if "cameras" not in spans:
            raise _Refused(_SHAPE)
        children, indent, value = sp.under(spans["cameras"], 0)
        exp = expected["cameras"] = dict(have)
        added: list[str] = []
        for name in [*have, *(n for n in cams if n not in have)]:
            cam = cams.get(name, _ABSENT)
            if (name in children) != (name in have):
                raise _Refused(_SHAPE)
            if cam is _ABSENT:
                managed, rest = _split(have[name])
                if not _restream(managed):
                    continue  # the user's camera
                if not rest and all(FRIGATE_CAMERA_LEAVES[p](v) for p, v in managed.items()):
                    sp.replace(children[name], [])
                    del exp[name]
                    continue
                cam = {"enabled": False}  # the user's zones, masks, values... stay
            if name not in have:
                added += _block(name, cam, indent)
                exp[name] = cam
            elif not _same(cam, have[name]):
                if not (have[name] is None or isinstance(have[name], dict)):
                    raise _Refused(_SHAPE)
                exp[name] = dict(have[name] or {})
                _leaves_into(sp, children[name], indent, cam, have[name], exp[name])
        _append(sp, spans["cameras"], 0, children, value, added)
        if not exp and children:  # it lost its last camera
            sp.head(spans["cameras"][0], 0, " {}")
        elif not exp:  # nothing there, nothing added
            expected["cameras"] = live["cameras"]

    return _write(body, current, frozenset({"mqtt", "cameras"}), plan, check_frigate_config)
