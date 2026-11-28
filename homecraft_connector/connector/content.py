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
# only those keys from Homecraft's body and splices them into the live text
# by lines: everything else (comments, the user's keys and secrets) stays
# byte for byte. Every decision reads YAML 1.2 (ruamel), as go2rtc and
# Frigate do.
MARKER = "__hfb_redacted__"
_ABSENT = object()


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

    def replace(self, span: list[int], new: list[str]) -> None:
        self.block(span)
        self.edits.append((span[0], span[1] + 1, new))

    def insert(self, at: int, new: list[str]) -> None:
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


def frigate_write(body: bytes | None, current: str) -> tuple[str | None, str | None]:
    """POST /api/config/save: the live config with Homecraft's `mqtt` and
    cameras (a user's camera is never removed), passing check_frigate_config."""

    def plan(sp: _Splice, new: dict, live: dict, expected: dict) -> None:
        spans = _entries(sp.lines, 0, len(sp.lines), 0)
        add = _managed(
            sp, spans, "mqtt", new.get("mqtt", _ABSENT), live, expected, 0,
            lambda v: canonical(v) == FRIGATE_MQTT_OFF, lambda v: False,
        )  # fmt: skip
        cameras(sp, new.get("cameras", _ABSENT), live, expected, spans)
        sp.insert(len(sp.lines), add)  # after any camera added at the end

    def cameras(sp: _Splice, cams: object, live: dict, expected: dict, spans: dict) -> None:
        if cams is _ABSENT:
            return
        if not isinstance(cams, dict):
            raise _Refused("klíč cameras")
        if "cameras" not in live:
            if MARKER in canonical(cams):
                raise _Refused(f"{MARKER} bez původní hodnoty")
            if cams:
                expected["cameras"] = cams
                sp.insert(len(sp.lines), _block("cameras", cams, 0))
            return
        have = live["cameras"] if live["cameras"] is not None else {}
        if not isinstance(have, dict) or "cameras" not in spans:
            raise _Refused(_SHAPE)
        first, last = spans["cameras"]
        _, m = _key(sp.lines[first], 0)
        rest = sp.lines[first][m.end() :].strip()
        comment = m2[0].strip() if (m2 := _COMMENT_RE.search(rest)) else ""
        value = _COMMENT_RE.sub("", rest).strip()
        if value not in _NULLS:
            raise _Refused(_SHAPE)  # cameras as a flow map
        empty = value != ""  # `cameras: {}` or `~`
        inner = [i for i in range(first + 1, last + 1) if not _skip(sp.lines[i])]
        indent = _indent(sp.lines[inner[0]]) if inner else 2
        children = _entries(sp.lines, first + 1, last + 1, indent) if inner else {}
        if inner and empty:
            raise _Refused(_SHAPE)
        exp = expected["cameras"] = dict(have)
        at = max((s[1] for s in children.values()), default=first) + 1
        added: list[str] = []
        for name in [*have, *(n for n in cams if n not in have)]:
            ok = lambda v, n=name: _camera_ok(n, v)  # noqa: E731
            added += _managed(
                sp, children, name, cams.get(name, _ABSENT), have, exp, indent, ok, ok
            )
        sp.insert(at, added)
        if not exp and not children:  # nothing there, nothing added
            expected["cameras"] = live["cameras"]
        elif bool(exp) == empty:  # `cameras: {}` / `~` gains a camera, or it loses its last one
            head = sp.lines[first][: m.end()] + ("" if exp else " {}")
            sp.edits.append((first, first + 1, [head + (f" {comment}" if comment else "") + "\n"]))

    return _write(body, current, frozenset({"mqtt", "cameras"}), plan, check_frigate_config)
