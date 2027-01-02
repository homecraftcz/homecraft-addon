"""The allowlist (Security, level 1): what Homecraft may ask of this HA.

It lives only here, in the add-on code: never in the options, never sent by
the server, so a compromised Homecraft cannot widen it. Least privilege: only
what the Homecraft backend and the library features send. Pure functions, no I/O."""

import base64
import ipaddress
import json
import re
import urllib.parse
from pathlib import PurePosixPath

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


class OpError(Exception):
    """An operation answered `{"ok": false, "error": {"code", "message"}}`."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(f"{code}: {message}")
        self.code, self.message = code, message


def not_allowed(what: str) -> OpError:
    return OpError("not_allowed", f"{what} is not allowed by Homecraft Connector")


# --- WebSocket -------------------------------------------------------------

WS_TYPES = frozenset(
    {
        "get_states",
        "get_services",
        "get_config",
        "lovelace/config",
        "lovelace/config/save",
        "lovelace/dashboards/list",
        # dashboard_applicator.save: the app's own dashboard once it is empty
        "lovelace/dashboards/delete",
        "lovelace/resources",
        # card applicator: resource_mode "yaml" means Homecraft cannot add its
        # cards' resources (homecraft#732)
        "lovelace/info",
        "config_entries/get",
        "scheduler",
        "search/related",
        "history/history_during_period",
        "recorder/statistics_during_period",
        "dhcp/subscribe_discovery",
        "ssdp/subscribe_discovery",
        "zeroconf/subscribe_discovery",
        "unsubscribe_events",
        "hacs/repositories/list",
        # HA 2026.11+ Marketplace (built-in HACS successor, #25)
        "marketplace/repositories/list",
        # Tailscale feature: the subnet to advertise, from HA's adapters (homecraft M55)
        "network",
        # homecraft#1188: HA users and sidebar panels for the per-user layout (read only)
        "config/auth/list",
        "get_panels",
    }
)
# HACS / Marketplace integrations features require (homecraft#786, #25): HACS or
# HA's Marketplace downloads them from GitHub, never Homecraft's server. Key = the
# GitHub repository ID (`repository` in both APIs, stable across renames), value =
# the only version allowed.
# A new version = a new add-on release (and the same pin in the library).
HACS_PINNED = {
    "286186485": "v3.3.9",  # nielsfaber/scheduler-component
    "194140521": "v3.4.2",  # thomasloven/hass-browser_mod
    "311536795": "v5.15.7",  # blakeblackshear/frigate-hass-integration (homecraft#968)
    "1518740817": "v0.1.0",  # eMalinos/ha-user-layout (homecraft#1188)
}
# Per registry, the verbs ha_registry_applicators (incl. FloorApplicator, for
# homecraft M90), config_file_applicator and the inventory send.
REGISTRY_VERBS = {
    "floor": {"list", "create", "update", "delete"},
    "area": {"list", "create", "update", "delete"},
    "label": {"list", "create", "update", "delete"},
    "device": {"list", "update"},
    "entity": {"list", "update", "remove"},
}
# StorageHelperApplicator (domain.ha_inventory.HELPER_DOMAINS)
HELPER_DOMAINS = frozenset(
    {
        "input_boolean",
        "input_button",
        "input_datetime",
        "input_number",
        "input_select",
        "input_text",
        "schedule",
        "timer",
        "counter",
    }
)
HELPER_VERBS = frozenset({"list", "create", "update", "delete"})
# dashboard_applicator creates only the app's own dashboard.
OWN_DASHBOARD = "hfb-features"
# config_file_applicator reloads what a written file configures.
RELOAD_SERVICES = frozenset(
    {"reload", "reload_themes", "reload_core_config", "reload_custom_templates"}
)
# scheduler.edit (schedules.swap_schedule) rewrites a valve's schedules; the
# heating-schedule-card writes only this service into their actions.
SCHEDULE_SERVICES = frozenset({"climate.set_temperature"})
# #746 card update notices: only Homecraft's own notifications, only these fields.
NOTIFICATION_ID_RE = re.compile(r"homecraft_[a-z0-9_-]+")
# user_layout (homecraft#1188): an HA user id and sidebar panel url_paths
USER_ID_RE = re.compile(r"[0-9a-f]{32}")
PANEL_RE = re.compile(r"[a-z0-9_-]+")
NOTIFICATION_FIELDS = {
    "create": {"notification_id", "message", "title"},
    "dismiss": {"notification_id"},
}

NODE_RED = "a0d7b954_nodered"
GO2RTC = "a889bffc_go2rtc"

# Tailscale (homecraft M55): addon_options writes its options and restarts it.
TAILSCALE_ADDON = "a0d7b954_tailscale"
TAILSCALE = frozenset({TAILSCALE_ADDON})
# The only Tailscale options Homecraft may change, and their allowed values:
# private IPv4 subnets (no `local_subnets`, IPv6 or public ranges), never `funnel`.
TAILSCALE_ROUTE_NETS = tuple(
    ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
TAILSCALE_SHARE = frozenset({"serve", "disabled"})

HASSIO_NET = ipaddress.ip_network("172.30.32.0/23")


def device_url(url: object) -> str | None:
    """http://<private IPv4>[:port] of a LAN device (Shelly BLU gateway, Shelly
    Wi-Fi device), or None. Homecraft or a state attribute names it, so nothing
    else: no names, no public hosts, not the hassio network."""
    if not isinstance(url, str):
        return None
    try:
        parts = urllib.parse.urlsplit(url)
        ip = ipaddress.IPv4Address(parts.hostname or "")
        port = parts.port or 80
    except ValueError:
        return None
    if parts.scheme != "http" or not any(ip in n for n in TAILSCALE_ROUTE_NETS):
        return None
    if ip in HASSIO_NET:  # the Supervisor and add-ons, never a device
        return None
    return f"http://{ip}:{port}"


def canonical(value: object) -> str:
    """Type-strict equality: `1` and `True` differ. Anything JSON cannot sort
    (mixed key types from YAML) falls back to repr, never equal to a JSON dump."""
    try:
        return json.dumps(value, sort_keys=True, default=repr)
    except (TypeError, ValueError):
        return repr(value)


def short(value: object) -> str:
    """An untrusted value in a message or log: its repr (a plain name bare),
    at most 40 chars."""
    if isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,40}", value):
        return value  # an option name or a plain word as it is
    r = repr(value)
    return r if len(r) <= 40 else r[:39] + "…"


def _private_route(route: object) -> bool:
    """Canonical only: `192.168.1.0/24`, not a host, a netmask or `/08`."""
    if not isinstance(route, str):
        return False
    try:
        net = ipaddress.ip_network(route, strict=True)
    except ValueError:
        return False
    return (
        str(net) == route
        and net.version == 4
        and any(net.subnet_of(p) for p in TAILSCALE_ROUTE_NETS)
    )


TAILSCALE_KEYS = {
    "advertise_routes": lambda v: isinstance(v, list) and all(map(_private_route, v)),
    "share_homeassistant": lambda v: isinstance(v, str) and v in TAILSCALE_SHARE,
}


def tailscale_options_refused(new: object, current: object) -> str | None:
    """`POST /addons/a0d7b954_tailscale/options` data (`{"options": {...}}`, the
    full options) against `current` (`options` of its info just before): only
    TAILSCALE_KEYS may differ, each to an allowed value. The refused item or None."""
    if not _options_data(new):
        return "tvar dat"
    if not isinstance(current, dict):
        return "neznámé aktuální volby"
    options = new["options"]
    for key in [*current, *(k for k in options if k not in current)]:
        if key in options and key in current and canonical(options[key]) == canonical(current[key]):
            continue  # unchanged: the user's own value never blocks Homecraft
        if key not in options or key not in TAILSCALE_KEYS:
            return f"klíč {short(key)}"
        if not TAILSCALE_KEYS[key](options[key]):
            return f"{key}: {short(options[key])}"
    return None


def _options_data(data: object, field: str = "options") -> bool:
    return isinstance(data, dict) and set(data) == {field} and isinstance(data[field], dict)


# Frigate (homecraft#968): installed from its own add-on repository, with the
# WebRTC port 8555 unmapped (go2rtc has it). Mosquitto for the integration's MQTT.
FRIGATE = "ccab4aaf_frigate"
MOSQUITTO = "core_mosquitto"
ADDON_REPOSITORIES = frozenset({"https://github.com/blakeblackshear/frigate-hass-addons"})
FRIGATE_CLEARED_PORTS = frozenset({"8555/tcp", "8555/udp"})
FRIGATE_URL = "http://ccab4aaf-frigate:5000"


def frigate_network_refused(new: object, current: object) -> str | None:
    """`POST /addons/ccab4aaf_frigate/options` data (`{"network": {...}}`, the
    full port map) against `current` (`network` of its info just before): the
    same ports, FRIGATE_CLEARED_PORTS unmapped (None), every other one as it is."""
    if not _options_data(new, "network"):
        return "tvar dat"
    if not isinstance(current, dict):
        return "neznámé aktuální porty"
    network = new["network"]
    for port in [*current, *(p for p in network if p not in current)]:
        if port not in network or port not in current:
            return f"port {short(port)}"
        wanted = None if port in FRIGATE_CLEARED_PORTS else current[port]
        if canonical(network[port]) != canonical(wanted):
            return f"port {short(port)}: {short(network[port])}"
    return None


# Add-ons whose options Homecraft may write -> (the field of its info and of
# the written data, the check of a write against the live value; ws_proxy
# reads it from the Supervisor just before).
ADDON_OPTIONS_CHECKS = {
    TAILSCALE_ADDON: ("options", tailscale_options_refused),
    FRIGATE: ("network", frigate_network_refused),
}
_OPTIONS_RE = re.compile(r"/addons/([a-z0-9_]+)/options")


def addon_options_check(endpoint: object):
    """(slug, field, check) for an add-on options endpoint, else None."""
    m = _OPTIONS_RE.fullmatch(endpoint) if isinstance(endpoint, str) else None
    slug = m.group(1) if m else None
    return (slug, *ADDON_OPTIONS_CHECKS[slug]) if slug in ADDON_OPTIONS_CHECKS else None


# Add-ons features reach (library `"type": "addon"`); the ones with
# `install: true` may also be installed and started (addon_install).
ADDONS = frozenset(
    {
        NODE_RED,
        GO2RTC,
        "a0d7b954_influxdb",
        "a0d7b954_grafana",
        *TAILSCALE,
        FRIGATE,
        MOSQUITTO,
    }
)
INSTALLABLE = frozenset({"a0d7b954_influxdb", "a0d7b954_grafana", *TAILSCALE, FRIGATE, MOSQUITTO})
_INFO_RE = re.compile(r"/addons/([a-z0-9_]+)/info")
# Add-ons whose info reaches Homecraft with `options` (addon_options compares them).
OPTIONS_READ = TAILSCALE
_SUPERVISOR = [
    (_INFO_RE, "get", ADDONS),
    (re.compile(r"/store/addons/([a-z0-9_]+)"), "get", ADDONS),  # file_channels.addon_info
    (re.compile(r"/store/addons/([a-z0-9_]+)/install"), "post", INSTALLABLE),
    (re.compile(r"/addons/([a-z0-9_]+)/start"), "post", INSTALLABLE),
    (re.compile(r"/addons/([a-z0-9_]+)/restart"), "post", TAILSCALE),
    (_OPTIONS_RE, "post", frozenset(ADDON_OPTIONS_CHECKS)),
    (re.compile(r"/ingress/session()"), "post", frozenset({""})),
    (re.compile(r"/host/info()"), "get", frozenset({""})),  # the inventory: HA's hostname
    (re.compile(r"/store/repositories()"), "get", frozenset({""})),  # POST: ws_allowed
]


def supervisor_reply(endpoint: object, result: object) -> object:
    """What of a Supervisor answer goes back to Homecraft: an add-on's info
    without its `options` (Mosquitto's logins and passwords...), except for an
    add-on whose options Homecraft writes (it compares them first)."""
    m = _INFO_RE.fullmatch(endpoint) if isinstance(endpoint, str) else None
    if not m or not isinstance(result, dict):
        return result
    if m.group(1) in OPTIONS_READ:
        return result
    return {k: v for k, v in result.items() if k != "options"}


def _supervisor_allowed(endpoint: object, method: object) -> bool:
    if not isinstance(endpoint, str):
        return False
    method = method if method is not None else "get"  # HA's default
    for pattern, wanted, slugs in _SUPERVISOR:
        m = pattern.fullmatch(endpoint)
        if m and method == wanted:
            return m.group(1) in slugs
    return False


def _schedule_edit_allowed(data: object) -> bool:
    """`{"entity_id", "timeslots", "tags"}` as swap_schedule builds it, every
    action a SCHEDULE_SERVICES call on a climate entity."""
    if not isinstance(data, dict) or not set(data) <= {"entity_id", "timeslots", "tags"}:
        return False
    if not isinstance(data.get("entity_id"), str) or not data["entity_id"].startswith("switch."):
        return False
    if not isinstance(tags := data.get("tags", []), list) or not all(
        isinstance(t, str) for t in tags
    ):
        return False
    slots = data.get("timeslots")
    if not isinstance(slots, list):
        return False
    for slot in slots:
        if not isinstance(slot, dict) or not isinstance(slot.get("actions"), list):
            return False
        for action in slot["actions"]:
            if not isinstance(action, dict):
                return False
            service = action.get("service") or action.get("action")
            entity = action.get("entity_id")
            if service not in SCHEDULE_SERVICES:
                return False
            if not (isinstance(entity, str) and entity.startswith("climate.")):
                return False
    return True


def _notification_allowed(service: str, msg: dict) -> bool:
    fields, data = NOTIFICATION_FIELDS.get(service), msg.get("service_data")
    if fields is None or not set(msg) <= {"id", "type", "domain", "service", "service_data"}:
        return False
    if not isinstance(data, dict) or not set(data) <= fields:
        return False
    if not all(isinstance(v, str) for v in data.values()):
        return False
    nid = data.get("notification_id")
    return bool(nid and NOTIFICATION_ID_RE.fullmatch(nid)) and (
        service == "dismiss" or "message" in data
    )


def _panels(v: object) -> bool:
    return (
        isinstance(v, list)
        and len(v) <= 100
        and all(isinstance(p, str) and PANEL_RE.fullmatch(p) for p in v)
    )


def _user_layout_allowed(service: str, msg: dict) -> bool:
    """`user_layout.get` (response only) and `.set`: one user's default panel and
    sidebar, never anything else."""
    data = msg.get("service_data")
    base = {"id", "type", "domain", "service", "service_data"}
    if not isinstance(data, dict) or not isinstance(uid := data.get("user_id"), str):
        return False
    if not USER_ID_RE.fullmatch(uid):
        return False
    if service == "get":
        return (
            set(msg) <= base | {"return_response"}
            and msg.get("return_response") is True
            and set(data) == {"user_id"}
        )
    if service != "set" or not set(msg) <= base:
        return False
    if not set(data) <= {"user_id", "default_panel", "panel_order", "hidden_panels"}:
        return False
    panel = data.get("default_panel")  # None or "" clears the user's choice
    if panel not in (None, "") and not (isinstance(panel, str) and PANEL_RE.fullmatch(panel)):
        return False
    return all(_panels(data[k]) for k in ("panel_order", "hidden_panels") if k in data)


def _card_resource_allowed(msg: dict, keys: set[str]) -> bool:
    """A Lovelace resource of Homecraft's own cards: a module at CARD_URL_RE."""
    if not set(msg) <= {"id", "type", *keys} or msg.get("res_type") != "module":
        return False
    if not (isinstance(url := msg.get("url"), str) and CARD_URL_RE.fullmatch(url)):
        return False
    return "resource_id" not in keys or isinstance(msg.get("resource_id"), str)


def ws_allowed(msg: object) -> bool:
    if not isinstance(msg, dict) or not isinstance(t := msg.get("type"), str):
        return False
    if t in WS_TYPES:
        return True
    if m := re.fullmatch(r"config/([a-z]+)_registry/([a-z_]+)", t):
        return m.group(2) in REGISTRY_VERBS.get(m.group(1), ())
    if m := re.fullmatch(r"([a-z_]+)/([a-z_]+)", t):
        if m.group(1) in HELPER_DOMAINS and m.group(2) in HELPER_VERBS:
            return True
    if t == "config_entries/update":  # ha_integration_applicator: polling off, a title
        changes = set(msg) - {"id", "type", "entry_id"}
        return (
            bool(changes)
            and changes <= {"pref_disable_polling", "title"}
            and isinstance(msg.get("entry_id"), str)
            and msg.get("pref_disable_polling", True) is True
            and _text(msg.get("title", "x"))
        )
    if t == "marketplace/warning/accept":  # the add-on user accepts Marketplace's notice
        return set(msg) == {"id", "type"}
    # `repository` is a string in both; never `confirm_replace_built_in`
    if t in ("hacs/repository/download", "marketplace/repository/install"):
        repo, version = msg.get("repository"), msg.get("version")
        if not (isinstance(repo, str) and isinstance(version, str)):
            return False
        return set(msg) == {"id", "type", "repository", "version"} and (
            HACS_PINNED.get(repo) == version
        )
    if t == "lovelace/dashboards/create":
        return msg.get("url_path") == OWN_DASHBOARD
    if t == "lovelace/resources/create":
        return _card_resource_allowed(msg, {"res_type", "url"})
    if t == "lovelace/resources/update":
        return _card_resource_allowed(msg, {"resource_id", "res_type", "url"})
    if t == "lovelace/resources/delete":  # #733: also a HACS or hand-copied resource
        return set(msg) <= {"id", "type", "resource_id"} and isinstance(msg.get("resource_id"), str)
    if t == "call_service":
        domain, service = msg.get("domain"), msg.get("service")
        if not (isinstance(domain, str) and re.fullmatch(r"[a-z0-9_]+", domain)):
            return False
        if not isinstance(service, str):
            return False
        if domain == "persistent_notification":
            return _notification_allowed(service, msg)
        if domain == "user_layout":
            return _user_layout_allowed(service, msg)
        if (domain, service) == ("scheduler", "edit"):
            return _schedule_edit_allowed(msg.get("service_data"))
        return service in RELOAD_SERVICES and "service_data" not in msg and "target" not in msg
    if t == "supervisor/api":
        endpoint, data = msg.get("endpoint"), msg.get("data")
        if endpoint == "/store/repositories" and msg.get("method") == "post":
            if not (isinstance(data, dict) and set(data) == {"repository"}):
                return False
            return isinstance(data["repository"], str) and data["repository"] in ADDON_REPOSITORIES
        if (found := addon_options_check(endpoint)) and not _options_data(data, found[1]):
            return False  # the full value only; ws_proxy compares it with the live one
        return _supervisor_allowed(endpoint, msg.get("method"))
    return False


# --- HTTP ------------------------------------------------------------------

_ID = r"[A-Za-z0-9_-]+"
_SEG = r"[A-Za-z0-9_.~%-]+"  # one URL-quoted path segment ("." and ".." refused earlier)
FLOW = "/api/config/config_entries/flow"
_FLOW_STEP_RE = re.compile(rf"{FLOW}/({_ID})")


# Config flows Homecraft may start: influxdb_admin (steps: flow_step_host), and
# the library's ha_integration entries -> per field, the values its steps may
# send (tests/test_library_passes.py checks them against the library).
def _text(v: object) -> bool:
    return isinstance(v, str)


SQL_QUERIES = frozenset(  # observability: the recorder's own database size
    {
        "SELECT ROUND(page_count * page_size / 1048576.0, 0) AS size "
        "FROM pragma_page_count(), pragma_page_size();"
    }
)
SQL_OPTIONS = frozenset({"unit_of_measurement", "device_class", "state_class"})
FLOW_FIELDS = {
    "speedtestdotnet": {},
    # no form: observability (homecraft#782), heating (homecraft#786)
    "systemmonitor": {},
    "scheduler": {},
    "browser_mod": {},
    "ping": {"host": _text},  # 1.1.1.1 or a listed LAN device: flow_step_allowed
    "holiday": {"country": _text},
    # cameras (homecraft#968): the Frigate add-on only, no credentials or auth_mode
    "frigate": {
        "url": lambda v: v == FRIGATE_URL,
        "validate_ssl": lambda v: isinstance(v, bool),
    },
    # cameras (homecraft#1140): manual setup of a go2rtc stream's camera; the
    # Connector puts in host and login from go2rtc.yaml (onvif.configure_body)
    "onvif": {
        "auto": lambda v: v is False,
        "name": _text,
        "stream": _text,
        "port": lambda v: type(v) is int and 0 < v < 65536,
    },
    # no db_url: the recorder's database only
    "sql": {
        "name": _text,
        "query": lambda v: isinstance(v, str) and v in SQL_QUERIES,
        "column": _text,
        "additional_options": lambda v: (
            isinstance(v, dict) and set(v) <= SQL_OPTIONS and all(map(_text, v.values()))
        ),
    },
}
FLOW_HANDLERS = frozenset({"influxdb", *FLOW_FIELDS})
INFLUXDB_ADDON_HOST = "a0d7b954-influxdb"
# references.py: where an entity is used, and fixing it on a rename
CONFIG_RE = re.compile(rf"/api/config/(automation|script)/config/{_ID}")
_CORE = [
    (re.compile(r"/api/"), {"GET"}),  # connection test
    (re.compile(r"/api/config/core/check_config"), {"POST"}),
    (re.compile(rf"/api/config/config_entries/entry/{_ID}/reload"), {"POST"}),
    (CONFIG_RE, {"GET", "POST"}),
]
INGRESS_RE = re.compile(r"/api/hassio_ingress/([A-Za-z0-9_-]+)(/.*)?")
# What the backend's add-on clients send through ingress, per add-on.
INGRESS_ROUTES = {
    NODE_RED: [  # node_red.py
        ("GET", "/flows"),
        ("POST", "/flows"),
        ("GET", "/nodes"),
    ],
    GO2RTC: [  # go2rtc.py
        ("GET", "/api"),
        ("GET", "/api/streams"),
        ("GET", "/api/config"),
        ("POST", "/api/config"),
        ("POST", "/api/restart"),
    ],
    "a0d7b954_grafana": [  # grafana.py
        ("GET", "/api/health"),
        ("GET", rf"/api/datasources/(name|uid)/{_SEG}"),
        ("GET", rf"/api/datasources/uid/{_SEG}/health"),
        ("POST", "/api/datasources"),
        ("PUT", rf"/api/datasources/uid/{_SEG}"),
        ("GET", rf"/api/dashboards/uid/{_SEG}"),
        ("POST", "/api/dashboards/db"),
    ],
    "a0d7b954_influxdb": [  # influxdb_admin.IngressInfluxAdmin (Chronograf)
        ("GET", "/chronograf/v1/sources"),
        ("POST", rf"/chronograf/v1/sources/{_SEG}/proxy"),
    ],
    FRIGATE: [  # frigate.py (homecraft#967); ?save_option= is not checked
        ("GET", "/api/version"),
        ("GET", "/api/config/raw"),
        ("POST", "/api/config/save"),
        ("POST", "/api/restart"),
    ],
}


def _json(body: bytes | None) -> object:
    try:
        return json.loads(body or b"")
    except ValueError:
        return None


def http_target(method: str, path: str, body: bytes | None = None) -> tuple[str, str, str] | None:
    """Where an `http` request may go, None when refused:
    ("core", path, "") · ("flow", flow_id, "") for a step of a config flow
    (the caller checks the id and `flow_step_host`) · ("ingress", token, subpath)
    (the caller checks `ingress_allowed` for the token's add-on) · ("local", path, "")
    for a HEAD of Homecraft's own card resource, `?v=X.Y.Z` included (#16).
    `path` is `/api/...` or the card's `/local/homecraft/...`, query included; the
    query is not checked (except for "local")."""
    if not isinstance(path, str) or not isinstance(method, str):
        return None
    route = path.split("?", 1)[0]
    lowered = route.lower()
    if "\\" in route or "%2e" in lowered or "%2f" in lowered or "%5c" in lowered:
        return None
    if any(part in (".", "..") for part in route.split("/")):
        return None
    if CARD_URL_RE.fullmatch(path):  # does HA serve the card it just got? (#16)
        return ("local", path, "") if method == "HEAD" and body is None else None
    if m := INGRESS_RE.fullmatch(route):
        return ("ingress", m.group(1), m.group(2) or "/")
    if route == FLOW:
        data = _json(body)
        # only {"handler"} (config_flow.run_flow): never `entry_id` / `source`,
        # which reconfigure or reauth the user's own entry
        ok = (
            method == "POST"
            and isinstance(data, dict)
            and set(data) == {"handler"}
            and data["handler"] in FLOW_HANDLERS
        )
        return ("core", path, "") if ok else None
    if m := _FLOW_STEP_RE.fullmatch(route):
        return ("flow", m.group(1), "") if method in ("POST", "DELETE") else None
    for pattern, methods in _CORE:
        if pattern.fullmatch(route) and method in methods:
            return ("core", path, "")
    return None


def ingress_allowed(slug: str, method: str, subpath: str) -> bool:
    return any(method == m and re.fullmatch(p, subpath) for m, p in INGRESS_ROUTES.get(slug, ()))


def flow_step_allowed(
    handler: str, body: bytes | None, lan_hosts: frozenset[str] = frozenset()
) -> bool:
    """A step body of a FLOW_FIELDS flow: only that handler's fields and values.
    Ping only 1.1.1.1 (observability) or `lan_hosts`, the addresses and names the
    user listed on the Síť tab (lan, homecraft#938): Homecraft never picks a LAN host."""
    data = _json(body)
    fields = FLOW_FIELDS.get(handler)
    if fields is None or not isinstance(data, dict):
        return False
    if handler == "ping" and "host" in data:
        host = data["host"]
        if not isinstance(host, str) or (host != "1.1.1.1" and host.lower() not in lan_hosts):
            return False
    return all(k in fields and fields[k](v) for k, v in data.items())


def flow_step_host(body: bytes | None) -> str | None | bool:
    """A step body of the InfluxDB config flow (influxdb_admin._create_entry):
    the menu choice -> None (nothing to check); the credentials -> the host of
    their `url` (and `host`, which must agree) for the caller to check; else False."""
    data = _json(body)
    if not isinstance(data, dict):
        return False
    if data == {"next_step_id": "configure_v1"}:
        return None
    url = data.get("url")
    if not isinstance(url, str):
        return False
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        return False
    host = data.get("host", parts.hostname)
    return parts.hostname if host == parts.hostname else False


# --- files -----------------------------------------------------------------

FILE_DIRS = ("packages", "custom_templates", "themes")  # config_file_applicator._DIRS
READ_ONLY_FILES = frozenset({"configuration.yaml"})
# Homecraft's own cards (#731): written as www/homecraft/<id>.js, loaded as the
# Lovelace resource /local/homecraft/<id>.js?v=<version> (the version busts the cache).
CARD_DIR = "www/homecraft"
_CARD_ID = r"[a-z0-9]+(?:-[a-z0-9]+)*"
CARD_FILE_RE = re.compile(rf"www/homecraft/{_CARD_ID}\.js")
# Ed25519 public keys (base64, raw 32 bytes) whose signature a card's JS needs
# (#760). The card repos' release workflows sign with the private key; Homecraft's
# server never has it. More than one = key rotation.
CARD_SIGNING_KEYS = ("gm6vehBY3j+qyExoOmjleIOrqg/9ZRfEuSVFSmU3jmI=",)
# Loaded at import: a bad pinned key stops the add-on at startup.
CARD_PUBLIC_KEYS = tuple(
    Ed25519PublicKey.from_public_bytes(base64.b64decode(k, validate=True))
    for k in CARD_SIGNING_KEYS
)
_CARD_VERSION = r"\?v=[0-9]+\.[0-9]+\.[0-9]+"
CARD_URL_RE = re.compile(rf"/local/homecraft/{_CARD_ID}\.js{_CARD_VERSION}")
# What a resource may point at for Homecraft to update it (ws_proxy checks the live one).
OWN_CARD_URL_RE = re.compile(rf"/local/homecraft/{_CARD_ID}\.js(?:{_CARD_VERSION})?")


def card_signature_valid(data: bytes, signature: object) -> bool:
    """`signature`: base64 of a 64-byte Ed25519 signature over `data` by any
    of CARD_PUBLIC_KEYS."""
    if not isinstance(signature, str):
        return False
    try:
        sig = base64.b64decode(signature.strip(), validate=True)
    except ValueError:  # binascii.Error, non-ASCII
        return False
    if len(sig) != 64:
        return False
    for key in CARD_PUBLIC_KEYS:
        try:
            key.verify(sig, data)
        except InvalidSignature:
            continue
        return True
    return False


def file_allowed(op: str, path: object) -> bool:
    """`path` relative to HA's config directory, '/'-separated."""
    if not isinstance(path, str) or not path or "\\" in path or path.startswith("/"):
        return False
    parts = PurePosixPath(path).parts
    if any(p in ("", ".", "..") for p in path.split("/")):
        return False
    if path == CARD_DIR:
        return op == "list"
    if CARD_FILE_RE.fullmatch(path):
        return op in ("write", "delete")
    if op == "read" and path in READ_ONLY_FILES:
        return True
    if op not in ("read", "write", "delete", "list") or parts[0] not in FILE_DIRS:
        return False
    return len(parts) > 1 or op == "list"  # the directory itself: only list it
