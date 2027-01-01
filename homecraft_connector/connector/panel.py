"""The add-on panel behind HA ingress (#556): the house name (HA's location_name),
state, verification and pairing code, Access token, pause, consent to error reports (#31)
with HA's system_log (homecraftcz/homecraft#906), the audit, the network devices (#631)
with their LAN scan (#633), the features Homecraft installed (homecraftcz/homecraft#636),
the live heating on Domů (#47, read only) and Topení (#48: read, plus the
five helpers of a circuit the owner sets; #49: names and window valves saved
through Homecraft's heating.save; #58: Doporučení, Homecraft's heating.advise
and heating.advice_apply; #63: Domácnost, Nechci, household.* and
heating.advice_decline), Světla a relé (#94: Shelly bulbs and relays, their
profiles and checks through Homecraft's devices.*) and Vzdálený přístup (#50: a
guide to add a phone, from the Tailscale add-on's state and a QR code of the
house address).

Only the Supervisor's ingress proxy may talk to it (HA add-on docs: allow
172.30.32.2, deny everyone else); CONNECTOR_DEV=1 drops that check for the
dev run without a Supervisor. The Access token and the HA admin token are
write-only: no response carries them, `GET /api/status` says only
`token_set` / `ha_token_set`.

State-changing requests carry a per-start nonce that only the panel page
holds. Limit: a script on the same origin (anything else served through HA)
can fetch the page and read the nonce; HA's own frontend can do far more
anyway, so the nonce is against other origins and blind requests."""

import asyncio
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from pathlib import Path

import aiohttp
from aiohttp import web

from . import (
    access_token,
    audit,
    features,
    fingerprint,
    ha_token,
    house,
    http_proxy,
    network_devices,
    network_discovery,
    network_scan,
    policy,
    remote,
    selfcheck,
    settings,
    state,
    system_log,
)
from .client import ASK_TIMEOUT, AskError, Client

logger = logging.getLogger(__name__)

INGRESS_PROXY = "172.30.32.2"
PORT = 8099
# State-changing requests must carry NONCE in it: a cross-site form cannot set
# a header, a cross-site fetch with one needs a CORS preflight we never answer,
# and nobody but the page knows the value.
CSRF_HEADER = "X-Homecraft-Panel"
NONCE = secrets.token_urlsafe(32)
PAGE = (
    (Path(__file__).parent / "panel.html").read_text(encoding="utf-8").replace("{{NONCE}}", NONCE)
)
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    # Inline script and style only; HA shows the panel in its own iframe.
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
        "connect-src 'self'; img-src 'self'; frame-ancestors 'self'; base-uri 'none'; "
        "form-action 'none'"
    ),
}

CLIENT = web.AppKey("client", Client)
PAIRING_CODE = web.AppKey("pairing_code", str)
VERIFICATION_CODE = web.AppKey("verification_code", str)


@web.middleware
async def _guard(request: web.Request, handler):
    if not settings.DEV and request.remote != INGRESS_PROXY:
        raise web.HTTPForbidden()
    if request.method not in ("GET", "HEAD") and (
        not secrets.compare_digest(request.headers.get(CSRF_HEADER, "").encode(), NONCE.encode())
        or request.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
    ):
        raise web.HTTPForbidden()
    return await handler(request)


async def _security_headers(request: web.Request, response: web.StreamResponse) -> None:
    """On every response, errors (HTTPException) included."""
    response.headers.update(SECURITY_HEADERS)


async def _page(request: web.Request) -> web.Response:
    return web.Response(text=PAGE, content_type="text/html")


# The panel header's house name (HA's location_name): looked up again at most
# every HA_NAME_TTL seconds, so a rename shows without an add-on restart.
HA_NAME_TTL = 600.0
HA_NAME_RETRY = 60.0  # after a failed lookup
_house_cache: dict = {"value": None, "at": None, "task": None}


async def _lookup_house_name() -> None:
    """Records the time once the result is in: a failure is retried after HA_NAME_RETRY."""
    try:
        async with aiohttp.ClientSession(timeout=selfcheck.TIMEOUT) as http:
            name = await asyncio.wait_for(fingerprint._ha_name(http), fingerprint.LOOKUP_TIMEOUT)
        _house_cache["value"] = name or _house_cache["value"]
        _house_cache["at"] = time.monotonic()
    except Exception as e:
        _house_cache["at"] = time.monotonic() - HA_NAME_TTL + HA_NAME_RETRY
        logger.debug("Název domu zatím nezjištěn: %s", type(e).__name__)


def _house_name() -> str | None:
    """The cached name at once (None until the first lookup ends); a stale one is
    refreshed in the background, so the status never waits for HA."""
    at, task = _house_cache["at"], _house_cache["task"]
    stale = at is None or time.monotonic() - at > HA_NAME_TTL
    if stale and (task is None or task.done()):
        _house_cache["task"] = asyncio.create_task(_lookup_house_name())
    return _house_cache["value"]


async def _status(request: web.Request) -> web.Response:
    client = request.app[CLIENT]
    return web.json_response(
        {
            "ha_name": _house_name(),
            "connected": client.connected,
            "server_url": client.server_url,
            "version": client.version,
            "last_error": client.last_error,
            "last_connected": client.last_connected,
            "pairing_code": request.app[PAIRING_CODE],
            "verification_code": request.app[VERIFICATION_CODE],
            "pending_approval": client.pending_approval,
            "token_set": access_token.active() is not None,
            "token_pending": access_token.pending(),  # pushed by Homecraft, not yet through Access
            "token_updated_at": access_token.updated_by_homecraft(),
            "ha_token_set": ha_token.load() is not None,
            "paused": client.paused,
            "error_reports": client.error_reports,
            "system_log": state.load_system_log(),
            "audit_24h": audit.summary(time.time() - 86400),
        }
    )


AUDIT_PAGE = 20  # the panel's page; the add-on keeps audit.MAXLEN entries


async def _audit(request: web.Request) -> web.Response:
    """A page of the audit: `?offset=` (0), `?limit=` (AUDIT_PAGE, at most
    audit.MAXLEN), `?refused=1` only the refused ones."""
    try:
        offset = max(0, int(request.query.get("offset", 0)))
        limit = min(max(1, int(request.query.get("limit", AUDIT_PAGE))), audit.MAXLEN)
    except ValueError:
        raise web.HTTPBadRequest(text="offset, limit: numbers") from None
    return web.json_response(audit.page(offset, limit, request.query.get("refused") == "1"))


async def _json_field(request: web.Request, name: str, kind: type) -> object:
    try:
        value = (await request.json())[name]
    except (ValueError, KeyError, TypeError):
        raise web.HTTPBadRequest(text=f"expected JSON with {name}") from None
    if not isinstance(value, kind):
        raise web.HTTPBadRequest(text=f"{name} must be {kind.__name__}")
    return value


async def _save_token(request: web.Request) -> web.Response:
    token = await _json_field(request, "token", str)
    try:
        access_token.save(token)
    except ValueError:
        # Never echo the input: it is (part of) the secret.
        return web.json_response(
            {"ok": False, "error": "Token má tvar <client_id>:<client_secret>"}, status=400
        )
    logger.info("Přístupový token uložen v panelu")
    request.app[CLIENT].reconnect_now()
    return web.json_response({"ok": True})


async def _clear_token(request: web.Request) -> web.Response:
    access_token.clear()
    logger.info("Přístupový token smazán v panelu")
    request.app[CLIENT].reconnect_now()  # drop the connection made with it
    return web.json_response({"ok": True})


async def _save_ha_token(request: web.Request) -> web.Response:
    token = await _json_field(request, "token", str)
    try:
        ha_token.save(token)
    except ValueError:
        return web.json_response({"ok": False, "error": "Tohle není token HA"}, status=400)
    logger.info("Token správce HA uložen v panelu")
    return web.json_response({"ok": True})


async def _clear_ha_token(request: web.Request) -> web.Response:
    ha_token.clear()
    logger.info("Token správce HA smazán v panelu")
    return web.json_response({"ok": True})


async def _pause(request: web.Request) -> web.Response:
    paused = await _json_field(request, "paused", bool)
    state.save_paused(paused)
    await request.app[CLIENT].set_paused(paused)
    logger.info("Spojení s Homecraftem %s v panelu", "vypnuto" if paused else "zapnuto")
    return web.json_response({"ok": True, "paused": paused})


async def _error_reports(request: web.Request) -> web.Response:
    """Consent to send error reports; errors.Forwarder follows it within FLUSH_EVERY."""
    enabled = await _json_field(request, "enabled", bool)
    state.save_error_reports(enabled)
    request.app[CLIENT].error_reports = enabled
    logger.info("Chybová hlášení Homecraftu %s v panelu", "zapnuta" if enabled else "vypnuta")
    status = await system_log.switch(enabled)
    return web.json_response({"ok": True, "error_reports": enabled, "system_log": status})


# The restart and the wait for HA after it; one at a time.
_RESTART_LOCK = asyncio.Lock()
_restart_tasks: set[asyncio.Task] = set()
RESTART_DOWN_WAIT = 120.0  # seconds HA may take to go down after the restart call
RESTART_MAX_WAIT = 600.0
RESTART_POLL = 1.0  # short: the down phase of a restart lasts seconds
RESTART_ERRORS = {
    "conflict": "Kontrola konfigurace HA neprošla (konflikt se system_log)",
    "ha_config_invalid": (
        "Konfigurace Home Assistantu má chybu, která nesouvisí s doplňkem; "
        "Home Assistant by restart odmítl"
    ),
    "restart_failed": "Restart Home Assistantu selhal",
}


async def _ha_up(http: http_proxy.HttpProxy) -> bool:
    try:
        reply = await asyncio.wait_for(http.core("GET", "/api/"), 10)
    except (policy.OpError, TimeoutError):
        return False
    return reply["status"] == 200


async def _wait(http: http_proxy.HttpProxy, up: bool, seconds: float) -> bool:
    """Until HA's API is up (or down); False after `seconds`."""
    loop = asyncio.get_running_loop()
    end = loop.time() + seconds
    while await _ha_up(http) != up:
        if loop.time() > end:
            return False
        await asyncio.sleep(RESTART_POLL)
    return True


async def _after_restart(client: Client) -> None:
    """Waits for HA to go down and come back, then rechecks (the consent read
    again under system_log.lock). HA never down: the restart did not happen."""
    try:
        async with aiohttp.ClientSession() as session:
            http = http_proxy.HttpProxy(session)
            if not await _wait(http, False, RESTART_DOWN_WAIT):
                logger.warning("Home Assistant se po restartu nevypnul")
                await system_log.note("restart_not_done")
                return
            if not await _wait(http, True, RESTART_MAX_WAIT):
                logger.warning("Home Assistant po restartu neodpovídá")
                return
            await system_log.recheck(session, lambda: client.error_reports)
    except Exception:
        logger.exception("Kontrola po restartu HA selhala")
    finally:
        _RESTART_LOCK.release()


async def _system_log_restart(request: web.Request) -> web.Response:
    """Restarts HA (only after a clean check_config) and probes once it is back."""
    if _RESTART_LOCK.locked():
        return web.json_response({"ok": False, "error": "Restart už běží"}, status=409)
    await _RESTART_LOCK.acquire()
    try:
        async with aiohttp.ClientSession() as session:
            problem = await system_log.restart(http_proxy.HttpProxy(session))
    except BaseException as e:
        _RESTART_LOCK.release()
        if isinstance(e, policy.OpError):
            return web.json_response(
                {"ok": False, "error": f"Home Assistant neodpověděl ({e.code})"}, status=502
            )
        raise
    if problem:
        _RESTART_LOCK.release()
        reason, detail = problem
        return web.json_response(
            {"ok": False, "error": f"{RESTART_ERRORS[reason]}: {detail}"}, status=409
        )
    logger.info("Restart Home Assistantu z panelu")
    task = asyncio.create_task(_after_restart(request.app[CLIENT]))
    _restart_tasks.add(task)
    task.add_done_callback(_restart_tasks.discard)
    return web.json_response({"ok": True})


async def _system_log_check(request: web.Request) -> web.Response:
    """**Zkontrolovat znovu**: system_log.recheck (HA restarted another way, the
    customer fixed the config, a failed switch)."""
    client = request.app[CLIENT]
    async with aiohttp.ClientSession() as session:
        status = await system_log.recheck(session, lambda: client.error_reports)
    return web.json_response({"ok": True, "system_log": status})


async def _reconnect(request: web.Request) -> web.Response:
    request.app[CLIENT].reconnect_now()
    return web.json_response({"ok": True})


async def _updates(request: web.Request) -> web.Response:
    client = request.app[CLIENT]
    return web.json_response(
        {"connected": client.connected, "paused": client.paused, "items": client.updates}
    )


UPDATE_ERRORS = {
    "offline": "Connector není připojený",
    "paused": "Spojení s Homecraftem je vypnuté",
}


async def _run_update(request: web.Request) -> web.Response:
    kind = await _json_field(request, "kind", str)
    item = await _json_field(request, "item", str)
    try:
        await request.app[CLIENT].run_update(kind, item)
    except RuntimeError as e:
        return web.json_response(
            {"ok": False, "error": UPDATE_ERRORS.get(str(e), UPDATE_ERRORS["offline"])}, status=409
        )
    except ValueError:
        return web.json_response({"ok": False, "error": "Položka není v seznamu"}, status=400)
    return web.json_response({"ok": True})


async def _features(request: web.Request) -> web.Response:
    """Read on each request: a new summary shows without a restart."""
    return web.json_response(features.load())


def _circuits() -> list | None:
    """The heating circuits Homecraft reported; None without heating (or from
    an older Homecraft)."""
    heating = [f for f in features.load()["features"] if isinstance(f.get("circuits"), list)]
    return [c for f in heating for c in f["circuits"]] if heating else None


def _circuit(instance: object) -> dict | None:
    return next(
        (
            c
            for c in _circuits() or []
            if isinstance(c, dict)
            and isinstance(instance, str)
            and instance
            and c.get("instance") == instance
        ),
        None,
    )


async def _house(request: web.Request) -> web.Response:
    """Live heating for Domů (#47). Without circuits in the features report
    (an older Homecraft, no heating) HA is not asked: `heating` is None."""
    circuits = _circuits()
    if circuits is None:
        return web.json_response({"heating": None, "low_batteries": []})
    try:
        return web.json_response(await house.heating_summary(circuits))
    except policy.OpError as e:
        logger.warning("Stav domu z HA nenačten: %s %s", e.code, e.message)
        return web.json_response(
            {
                "heating": None,
                "low_batteries": [],
                "error": f"Home Assistant neodpověděl ({e.code})",
            }
        )


async def _heating(request: web.Request) -> web.Response:
    """One circuit for Topení (#48), live from HA."""
    circuit = _circuit(request.query.get("circuit"))
    if circuit is None:
        return web.json_response({"ok": False, "error": "Okruh není v souhrnu"}, status=404)
    try:
        return web.json_response(await house.heating_detail(circuit))
    except policy.OpError as e:
        logger.warning("Okruh topení z HA nenačten: %s %s", e.code, e.message)
        return web.json_response(
            {"ok": False, "error": f"Home Assistant neodpověděl ({e.code})"}, status=502
        )


NAME_MAX = 100  # Homecraft's limit for a circuit name
SAVE_FIELDS = {
    "instance",
    "title",
    "heading",
    "valve_names",
    "windows",
    "rooms",
    "valves_add",
    "valves_remove",
    "windows_add",
    "windows_remove",
    "rooms_add",
    "rooms_remove",
}
# heating.save's shape only: what may change (the circuit's valves, windows and
# rooms, devices in HA) Homecraft checks and explains (homecraftcz/homecraft-addon#76)
SAVE_TEXT_MAX = 255  # an entity ID, a group key or a name
SAVE_ITEMS_MAX = 200
SAVE_DEPTH_MAX = 4


def _bounded(value: object, what: str, depth: int = 0) -> object:
    """`value` if it is texts, lists and objects within the SAVE_* limits; ValueError."""
    if isinstance(value, str):
        if len(value) > SAVE_TEXT_MAX:
            raise ValueError(f"{what}: text of at most {SAVE_TEXT_MAX} characters")
        return value
    if depth < SAVE_DEPTH_MAX and isinstance(value, list) and len(value) <= SAVE_ITEMS_MAX:
        return [_bounded(v, what, depth + 1) for v in value]
    if depth < SAVE_DEPTH_MAX and isinstance(value, dict) and len(value) <= SAVE_ITEMS_MAX:
        return {
            _bounded(k, what, depth + 1): _bounded(v, what, depth + 1) for k, v in value.items()
        }
    raise ValueError(f"{what}: texts, lists and objects, at most {SAVE_ITEMS_MAX} items")


def _heating_payload(body: object) -> dict:
    """The panel's heating.save body: SAVE_FIELDS of a reported circuit, within
    the size limits; the circuit's name as non-empty text. ValueError."""
    if not isinstance(body, dict) or not set(body) <= SAVE_FIELDS:
        raise ValueError(f"an object with {', '.join(sorted(SAVE_FIELDS))}")
    circuit = _circuit(body.get("instance"))
    if circuit is None:
        raise ValueError("instance: not a reported circuit")
    out: dict = {"instance": circuit["instance"]}
    # The circuit's name cannot be cleared (Homecraft would store it empty); the
    # panel sends `heading` only as the new name too, never to clear it.
    for key in ("title", "heading"):
        if key in body:
            name = body[key]
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > NAME_MAX:
                raise ValueError(f"{key}: text of 1 to {NAME_MAX} characters")
            out[key] = name.strip()
    for key in SAVE_FIELDS - {"instance", "title", "heading"}:
        if body.get(key) not in (None, {}, []):  # an empty change saves nothing
            out[key] = _bounded(body[key], key)
    if len(out) == 1:
        raise ValueError("nothing to save")
    return out


async def _heating_candidates(request: web.Request) -> web.Response:
    """Topení › přidat (homecraftcz/homecraft#1011): HA's valves, window sensors
    and thermometers the circuit could take; read only. Homecraft checks the pick again."""
    circuit = _circuit(request.query.get("circuit"))
    if circuit is None:
        return web.json_response({"ok": False, "error": "Okruh není v souhrnu"}, status=404)
    try:
        return web.json_response(await house.candidates(circuit, _circuits() or []))
    except policy.OpError as e:
        logger.warning("Kandidáti topení z HA nenačteni: %s %s", e.code, e.message)
        return web.json_response(
            {"ok": False, "error": f"Home Assistant neodpověděl ({e.code})"}, status=502
        )


# heating.save errors (homecraftcz/homecraft#946): these carry a Czech message for
# the owner, shown as is; the rest are ours or the hub's (English) and get a text here.
OWNER_MESSAGES = ("invalid", "blocked", "failed", "stale")
# `busy` from a handler is Czech (shown as is); the hub's own (too many requests) is not.
HUB_BUSY = "Too many requests in flight"
BUSY = "Homecraft je teď zaneprázdněný, zkuste to za chvíli."
SAVE_ERRORS = {
    "offline": "Homecraft není připojený, změny teď nejde uložit.",
    "paused": "Spojení s Homecraftem je vypnuté, změny teď nejde uložit.",
    "unknown": ("Spojení se přerušilo, nevíme, jestli se změna uložila – zkontrolujte za chvíli."),
    "unknown_op": "Tahle verze Homecraftu ukládání z panelu neumí.",
    "busy": BUSY,
    "not_paired": "Doplněk není spárovaný s Homecraftem.",
    "too_large": "Změn je najednou moc, uložte je po částech.",
    "blocked": "Technik musí nejdřív vyřešit změny v Home Assistantu.",
}
SAVE_TIMEOUT = 300.0  # Plan + Apply on a slow HA can take minutes
ASK_STATUS = {
    "offline": 409,
    "paused": 409,
    "busy": 409,
    "blocked": 409,
    "stale": 409,
    "invalid": 400,
}


def _ask_error(e: AskError, op: str, target: str, texts: dict, fallback: str) -> web.Response:
    """A failed client.ask from the panel: audited, logged, answered in Czech
    (the handler's own message for OWNER_MESSAGES codes and a handler's busy,
    else `texts`)."""
    audit.record(op, target, False, e.code)
    logger.warning("%s %s z panelu selhalo: %s", op, target, e.code)
    owner = e.code in OWNER_MESSAGES or (e.code == "busy" and e.message != HUB_BUSY)
    message = (owner and e.message) or texts.get(e.code)
    return web.json_response(
        {"ok": False, "code": e.code, "error": message or f"{fallback} ({e.code})."},
        status=ASK_STATUS.get(e.code, 502),
    )


async def _ask_homecraft(
    request: web.Request,
    op: str,
    check: Callable[[web.Request, object], tuple[dict, str]],
    timeout: float,
    texts: dict,
    fallback: str,
) -> tuple[str, dict] | web.Response:
    """A panel request Homecraft carries out: the JSON body checked by `check`
    into (payload, audit target) (ValueError: 400), asked as `op`, audited
    under the target. (target, result) or the error response."""
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="expected JSON") from None
    try:
        payload, target = check(request, body)
    except ValueError as e:
        return web.json_response({"ok": False, "error": f"Neplatný požadavek: {e}"}, status=400)
    try:
        result = await request.app[CLIENT].ask(op, payload, timeout)
    except AskError as e:
        return _ask_error(e, op, target, texts, fallback)
    audit.record(op, target, True)
    return target, result if isinstance(result, dict) else {}


def _by_instance(check: Callable[[web.Request, object], dict]) -> Callable:
    """A circuit's check for _ask_homecraft: audited under its instance."""

    def checked(request: web.Request, body: object) -> tuple[dict, str]:
        payload = check(request, body)
        return payload, payload["instance"]

    return checked


# Automatizace (homecraft#1164): the owner's device lists of a feature instance, as
# Homecraft reported them (features.report `rules`). Homecraft offers the devices
# (feature.candidates) and checks, saves and applies (feature.save); the add-on
# only checks the shape and that the lists are reported ones.
ENTITY_ID = re.compile(r"[a-z_]+\.[a-z0-9_]{1,200}")
FEATURE_CHANGES_MAX = 50


def _rule(body: object) -> tuple[dict, dict]:
    """(the reported feature, its instance's rule) of a body's assignment and instance."""
    if not isinstance(body, dict):
        raise ValueError("an object")
    for f in features.load()["features"]:
        if f.get("assignment") == body.get("assignment") and isinstance(f.get("rules"), list):
            for rule in f["rules"]:
                if isinstance(rule, dict) and rule.get("instance") == body.get("instance"):
                    return f, rule
    raise ValueError("assignment / instance: not a reported rule")


def _lists(rule: dict) -> set[str]:
    return {x.get("param") for x in rule.get("lists") or [] if isinstance(x, dict)}


def _candidates_payload(request: web.Request, body: object) -> tuple[dict, str]:
    f, rule = _rule(body)
    if body.get("param") not in _lists(rule):
        raise ValueError("param: a list of this rule")
    payload = {k: body[k] for k in ("assignment", "instance", "param")}
    return payload, f"{body['assignment']}/{body['instance']}"


def _feature_save_payload(request: web.Request, body: object) -> tuple[dict, str]:
    f, rule = _rule(body)
    if not set(body) <= {"assignment", "instance", "add", "remove"}:
        raise ValueError("assignment, instance, add, remove")
    payload: dict = {"assignment": body["assignment"], "instance": body["instance"]}
    for key in ("add", "remove"):
        changes = body.get(key, {})
        if not isinstance(changes, dict) or not set(changes) <= _lists(rule):
            raise ValueError(f"{key}: lists of this rule")
        for param, ids in changes.items():
            if (
                not isinstance(ids, list)
                or len(ids) > FEATURE_CHANGES_MAX
                or not all(isinstance(i, str) and ENTITY_ID.fullmatch(i) for i in ids)
            ):
                raise ValueError(f"{key}.{param}: entity IDs")
        if changes:
            payload[key] = changes
    if not payload.get("add") and not payload.get("remove"):
        raise ValueError("nothing to save")
    return _with_user(request, payload), f"{body['assignment']}/{body['instance']}"


async def _feature_candidates(request: web.Request) -> web.Response:
    """Automatizace › + Přidat: Homecraft's devices for the list (feature.candidates)."""
    done = await _ask_homecraft(
        request, "feature.candidates", _candidates_payload, ASK_TIMEOUT, SAVE_ERRORS,
        "Zařízení se nepodařilo načíst",
    )  # fmt: skip
    if isinstance(done, web.Response):
        return done
    items = done[1].get("items")
    return web.json_response({"ok": True, "items": items if isinstance(items, list) else []})


async def _feature_save(request: web.Request) -> web.Response:
    """Automatizace › Uložit: the owner's device changes go to Homecraft as
    feature.save, which checks, saves and applies that feature (or refuses)."""
    done = await _ask_homecraft(
        request, "feature.save", _feature_save_payload, SAVE_TIMEOUT, SAVE_ERRORS,
        "Uložení se nepovedlo",
    )  # fmt: skip
    if isinstance(done, web.Response):
        return done
    target, result = done
    logger.info("Zařízení %s uložena z panelu (%s)", target, result.get("status"))
    return web.json_response({"ok": True, "status": result.get("status")})


async def _heating_save(request: web.Request) -> web.Response:
    """Topení › Uložit (#49): the owner's names and window valves go to Homecraft
    as heating.save, which saves the circuit and applies heating (or refuses).
    One of the Homecraft requests the panel makes (with the heating advice and
    the household); nothing is changed here."""
    done = await _ask_homecraft(
        request,
        "heating.save",
        _by_instance(lambda _, body: _heating_payload(body)),
        SAVE_TIMEOUT,
        SAVE_ERRORS,
        "Uložení se nepovedlo",
    )
    if isinstance(done, web.Response):
        return done
    instance, result = done
    status = result.get("status")
    logger.info("Topení %s uloženo z panelu (%s)", instance, status)
    return web.json_response({"ok": True, "status": status})


# Topení › Doporučení (#58): heating.advise / heating.advice_apply
# (homecraftcz/homecraft#337). Homecraft analyses the circuit (its default
# 14 days) and keeps the proposed changes (10 min); the panel shows them and
# sends back a change_id.
ADVISE_TIMEOUT = 150.0  # HA history through the Connector + AI; Homecraft stops at ~100 s
CHANGE_ID_MAX = 32
HA_USER_MAX = 64
ADVISE_ERRORS = {
    "offline": "Homecraft není připojený, analýzu teď nejde spustit.",
    "paused": "Spojení s Homecraftem je vypnuté, analýzu teď nejde spustit.",
    "unknown": "Homecraft neodpověděl včas, zkuste analýzu za chvíli znovu.",
    "unknown_op": "Tahle verze Homecraftu doporučení neumí.",
    "not_paired": "Doplněk není spárovaný s Homecraftem.",
    "busy": BUSY,
}
APPLY_ERRORS = {
    **ADVISE_ERRORS,
    "offline": "Homecraft není připojený, návrh teď nejde použít.",
    "paused": "Spojení s Homecraftem je vypnuté, návrh teď nejde použít.",
    "unknown": "Spojení se přerušilo, nevíme, jestli se návrh použil – spusťte analýzu znovu.",
    "stale": "Návrh vypršel, spusťte analýzu znovu.",
}


def _ha_user(request: web.Request) -> str | None:
    """The HA user in the panel, from the ingress headers (only the Supervisor's
    proxy reaches us, _guard), printable and at most HA_USER_MAX characters;
    for Homecraft's history, never for permissions."""
    h = request.headers
    name = h.get("X-Remote-User-Display-Name") or h.get("X-Remote-User-Name") or ""
    return "".join(c for c in name if c.isprintable()).strip()[:HA_USER_MAX] or None


def _with_user(request: web.Request, payload: dict) -> dict:
    if ha_user := _ha_user(request):
        payload["ha_user"] = ha_user
    return payload


def _short_text(value: object, name: str, limit: int) -> str:
    if not isinstance(value, str) or not 0 < len(value) <= limit:
        raise ValueError(f"{name}: text of at most {limit} characters")
    return value


def _advise_payload(request: web.Request, body: object) -> dict:
    """`{"instance"}` of a reported circuit. ValueError."""
    if not isinstance(body, dict) or _circuit(body.get("instance")) is None:
        raise ValueError("instance: not a reported circuit")
    return {"instance": body["instance"]}


def _apply_payload(request: web.Request, body: object) -> dict:
    """`{"instance", "change_id", "ha_user"?}`: a reported circuit, a
    change_id of at most CHANGE_ID_MAX characters. ValueError."""
    payload = _advise_payload(request, body)
    payload["change_id"] = _short_text(body.get("change_id"), "change_id", CHANGE_ID_MAX)
    return _with_user(request, payload)


async def _heating_advise(request: web.Request) -> web.Response:
    """Doporučení › Analyzovat: Homecraft reads the circuit's history, schedules
    and boiler profile and answers with the summary and findings, passed on as is."""
    done = await _ask_homecraft(
        request,
        "heating.advise",
        _by_instance(_advise_payload),
        ADVISE_TIMEOUT,
        ADVISE_ERRORS,
        "Analýza se nepovedla",
    )
    if isinstance(done, web.Response):
        return done
    return web.json_response({**done[1], "ok": True})


async def _heating_advice_apply(request: web.Request) -> web.Response:
    """Doporučení › Použít: Homecraft writes the change it proposed (change_id)
    to the circuit's schedules; nothing is written to HA here."""
    done = await _ask_homecraft(
        request,
        "heating.advice_apply",
        _by_instance(_apply_payload),
        SAVE_TIMEOUT,
        APPLY_ERRORS,
        "Použití se nepovedlo",
    )
    if isinstance(done, web.Response):
        return done
    logger.info("Doporučení pro topení %s použito z panelu", done[0])
    return web.json_response({"ok": True})


# Domácnost and Nechci (#63): household.get / household.save /
# household.undecline and heating.advice_decline (homecraftcz/homecraft#984).
# Homecraft validates the profile; the panel checks only shape and sizes.
HOUSEHOLD = "household"  # the audit target of the profile requests
HOUSEHOLD_MAX = 32 * 1024  # bytes of the profile's JSON
ROOMS_MAX = 100
FINDING_ID_MAX = 32
REASON_MAX = 200
HOUSEHOLD_GET_ERRORS = {
    "offline": "Homecraft není připojený, profil domácnosti teď nejde načíst.",
    "paused": "Spojení s Homecraftem je vypnuté, profil domácnosti teď nejde načíst.",
    "unknown": "Homecraft neodpověděl včas, zkuste to za chvíli znovu.",
    "unknown_op": "Tahle verze Homecraftu profil domácnosti neumí.",
    "not_paired": "Doplněk není spárovaný s Homecraftem.",
    "busy": BUSY,
}
HOUSEHOLD_ERRORS = {
    **HOUSEHOLD_GET_ERRORS,
    "offline": "Homecraft není připojený, profil domácnosti teď nejde uložit.",
    "paused": "Spojení s Homecraftem je vypnuté, profil domácnosti teď nejde uložit.",
    "unknown": "Spojení se přerušilo, nevíme, jestli se změna uložila – načtěte profil znovu.",
}
DECLINE_ERRORS = {
    **HOUSEHOLD_ERRORS,
    "offline": "Homecraft není připojený, návrh teď nejde odmítnout.",
    "paused": "Spojení s Homecraftem je vypnuté, návrh teď nejde odmítnout.",
    "unknown": "Spojení se přerušilo, nevíme, jestli se návrh odmítl – spusťte analýzu znovu.",
    "stale": "Návrh vypršel, spusťte analýzu znovu.",
}


def _household_payload(request: web.Request, body: object) -> tuple[dict, str]:
    """`{"household": {...}}`: an object of at most HOUSEHOLD_MAX bytes, rooms
    within their limit; the answers are Homecraft's questionnaire's, which
    Homecraft checks. `declined` is not sent (Homecraft ignores it). ValueError."""
    profile = body.get("household") if isinstance(body, dict) else None
    if not isinstance(profile, dict):
        raise ValueError("household: an object")
    profile = {k: v for k, v in profile.items() if k != "declined"}
    if len(json.dumps(profile, ensure_ascii=False).encode()) > HOUSEHOLD_MAX:
        raise ValueError(f"household: at most {HOUSEHOLD_MAX // 1024} KiB")
    rooms = profile.get("rooms", {})
    if not isinstance(rooms, dict) or len(rooms) > ROOMS_MAX:
        raise ValueError(f"rooms: at most {ROOMS_MAX} valves")
    return _with_user(request, {"household": profile}), HOUSEHOLD


def _undecline_payload(request: web.Request, body: object) -> tuple[dict, str]:
    """`{"declined_id"}` of at most FINDING_ID_MAX characters. ValueError."""
    if not isinstance(body, dict):
        raise ValueError("declined_id: missing")
    declined_id = _short_text(body.get("declined_id"), "declined_id", FINDING_ID_MAX)
    return _with_user(request, {"declined_id": declined_id}), HOUSEHOLD


def _decline_payload(request: web.Request, body: object) -> dict:
    """`{"instance", "finding_id", "reason"?}`: a reported circuit, a finding_id
    and a reason within their limits. ValueError."""
    payload = _advise_payload(request, body)
    payload["finding_id"] = _short_text(body.get("finding_id"), "finding_id", FINDING_ID_MAX)
    reason = body.get("reason", "")
    if not isinstance(reason, str) or len(reason) > REASON_MAX:
        raise ValueError(f"reason: text of at most {REASON_MAX} characters")
    if reason.strip():
        payload["reason"] = reason.strip()
    return _with_user(request, payload)


async def _household(request: web.Request) -> web.Response:
    """Domácnost: the household profile and the valves, from Homecraft as is."""
    try:
        result = await request.app[CLIENT].ask("household.get", {})
    except AskError as e:
        return _ask_error(
            e, "household.get", HOUSEHOLD, HOUSEHOLD_GET_ERRORS, "Načtení se nepovedlo"
        )
    return web.json_response({**(result if isinstance(result, dict) else {}), "ok": True})


async def _household_save(request: web.Request) -> web.Response:
    """Domácnost › Uložit: Homecraft validates and stores the profile."""
    done = await _ask_homecraft(
        request,
        "household.save",
        _household_payload,
        ASK_TIMEOUT,
        HOUSEHOLD_ERRORS,
        "Uložení se nepovedlo",
    )
    if isinstance(done, web.Response):
        return done
    logger.info("Profil domácnosti uložen z panelu")
    return web.json_response({**done[1], "ok": True})


async def _household_undecline(request: web.Request) -> web.Response:
    """Odmítnuté návrhy › Zrušit: the advisor may propose it again."""
    done = await _ask_homecraft(
        request,
        "household.undecline",
        _undecline_payload,
        ASK_TIMEOUT,
        HOUSEHOLD_ERRORS,
        "Zrušení se nepovedlo",
    )
    if isinstance(done, web.Response):
        return done
    logger.info("Odmítnutí návrhu zrušeno z panelu")
    return web.json_response({**done[1], "ok": True})


async def _heating_advice_decline(request: web.Request) -> web.Response:
    """Doporučení › Nechci: Homecraft stores the decline in the household
    profile; nothing is written to HA."""
    done = await _ask_homecraft(
        request,
        "heating.advice_decline",
        _by_instance(_decline_payload),
        ASK_TIMEOUT,
        DECLINE_ERRORS,
        "Odmítnutí se nepovedlo",
    )
    if isinstance(done, web.Response):
        return done
    logger.info("Doporučení pro topení %s odmítnuto z panelu", done[0])
    return web.json_response({**done[1], "ok": True})


# Světla a relé (#94): devices.get / devices.check / devices.save / devices.sync
# (homecraftcz/homecraft#1239). Homecraft reads and writes the Shelly devices
# (through this add-on's shelly.read / shelly.write) and validates the profiles;
# the panel checks only shape and sizes.
LIGHTS = "Světla a relé"  # the audit target
LIGHTS_TIMEOUT = 90.0  # Homecraft waits up to 30 s per Shelly; save and sync read and write
PROFILES_MAX = 64 * 1024  # bytes of device_profiles' JSON
DEVICE_ID_MAX = 64
DEVICE_IDS_MAX = 100
LIGHTS_GET_ERRORS = {
    "offline": "Homecraft není připojený, nastavení zařízení teď nejde načíst.",
    "paused": "Spojení s Homecraftem je vypnuté, nastavení zařízení teď nejde načíst.",
    "unknown": "Homecraft neodpověděl včas, zkuste to za chvíli znovu.",
    "unknown_op": "Tahle verze Homecraftu nastavení zařízení neumí.",
    "not_paired": "Doplněk není spárovaný s Homecraftem.",
    "busy": BUSY,
}
LIGHTS_CHECK_ERRORS = {
    **LIGHTS_GET_ERRORS,
    "offline": "Homecraft není připojený, zařízení teď nejde zkontrolovat.",
    "paused": "Spojení s Homecraftem je vypnuté, zařízení teď nejde zkontrolovat.",
}
LIGHTS_SAVE_ERRORS = {
    **LIGHTS_GET_ERRORS,
    "offline": "Homecraft není připojený, nastavení teď nejde uložit.",
    "paused": "Spojení s Homecraftem je vypnuté, nastavení teď nejde uložit.",
    "unknown": "Spojení se přerušilo, nevíme, jestli se nastavení uložilo – zkontrolujte zařízení.",
}


def _lights_check_payload(request: web.Request, body: object) -> tuple[dict, str]:
    return {}, LIGHTS


def _lights_save_payload(request: web.Request, body: object) -> tuple[dict, str]:
    """`{"device_profiles": {...}}`: an object of at most PROFILES_MAX bytes;
    Homecraft checks its content. ValueError."""
    profiles = body.get("device_profiles") if isinstance(body, dict) else None
    if not isinstance(profiles, dict):
        raise ValueError("device_profiles: an object")
    if len(json.dumps(profiles, ensure_ascii=False).encode()) > PROFILES_MAX:
        raise ValueError(f"device_profiles: at most {PROFILES_MAX // 1024} KiB")
    return _with_user(request, {"device_profiles": profiles}), LIGHTS


def _lights_sync_payload(request: web.Request, body: object) -> tuple[dict, str]:
    """`{"device_ids": [...]}`: 1 to DEVICE_IDS_MAX texts of at most
    DEVICE_ID_MAX characters. ValueError."""
    ids = body.get("device_ids") if isinstance(body, dict) else None
    if not isinstance(ids, list) or not 0 < len(ids) <= DEVICE_IDS_MAX:
        raise ValueError(f"device_ids: a list of 1 to {DEVICE_IDS_MAX} IDs")
    for i in ids:
        _short_text(i, "device_ids", DEVICE_ID_MAX)
    return _with_user(request, {"device_ids": ids}), LIGHTS


async def _lights(request: web.Request) -> web.Response:
    """Světla a relé: the profiles and the devices with their effective values, from Homecraft."""
    try:
        result = await request.app[CLIENT].ask("devices.get", {})
    except AskError as e:
        return _ask_error(e, "devices.get", LIGHTS, LIGHTS_GET_ERRORS, "Načtení se nepovedlo")
    return web.json_response({**(result if isinstance(result, dict) else {}), "ok": True})


def _lights_route(op: str, check: Callable, texts: dict, fallback: str) -> Callable:
    """A Světla a relé request Homecraft carries out, its result passed on as is."""

    async def handler(request: web.Request) -> web.Response:
        done = await _ask_homecraft(request, op, check, LIGHTS_TIMEOUT, texts, fallback)
        if isinstance(done, web.Response):
            return done
        if op != "devices.check":
            logger.info("%s z panelu", op)
        return web.json_response({**done[1], "ok": True})

    return handler


_lights_check = _lights_route(
    "devices.check", _lights_check_payload, LIGHTS_CHECK_ERRORS, "Kontrola se nepovedla"
)
_lights_save = _lights_route(
    "devices.save", _lights_save_payload, LIGHTS_SAVE_ERRORS, "Uložení se nepovedlo"
)
_lights_sync = _lights_route(
    "devices.sync", _lights_sync_payload, LIGHTS_SAVE_ERRORS, "Zápis do zařízení se nepovedl"
)


async def _remote(request: web.Request) -> web.Response:
    """Vzdálený přístup (#50): Tailscale's state; read only. `?force=1`
    (Zkontrolovat) probes the certificate again, in the background."""
    return web.json_response(await remote.status(request.query.get("force") == "1"))


async def _remote_qr(request: web.Request) -> web.Response:
    """The house address as a QR code for `<img>` (the CSP's img-src 'self')."""
    url = await remote.url()
    if not url:
        raise web.HTTPNotFound()
    return web.Response(text=remote.qr_svg(url), content_type="image/svg+xml")


async def _network_devices(request: web.Request) -> web.Response:
    return web.json_response(network_devices.load())


async def _save_network_devices(request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="expected JSON") from None
    try:
        stored = network_devices.save(body)
    except ValueError as e:
        return web.json_response({"ok": False, "error": str(e)}, status=400)
    logger.info("Síťová zařízení uložena v panelu (%d)", len(stored))
    return web.json_response(stored)


async def _network_devices_seen(request: web.Request) -> web.Response:
    """Confirm new scan finds (the banner's "Vše v pořádku")."""
    addresses = await _json_field(request, "addresses", object)
    if addresses != "all" and not (
        isinstance(addresses, list) and all(isinstance(a, str) for a in addresses)
    ):
        raise web.HTTPBadRequest(text='addresses: a list of addresses or "all"')
    return web.json_response(network_devices.mark_seen(addresses))


async def _ha_candidates(request: web.Request) -> web.Response:
    """Network device candidates from HA (#632); read-only, saves nothing."""
    try:
        async with aiohttp.ClientSession() as http:
            r = await network_discovery.collect(http)
        return web.json_response(network_discovery.from_ha(r, network_devices.load()))
    except policy.OpError as e:
        logger.warning("Načtení zařízení z HA selhalo: %s %s", e.code, e.message)
        return web.json_response(
            {"ok": False, "error": f"Home Assistant neodpověděl ({e.code})"}, status=502
        )


_SCAN_LOCK = asyncio.Lock()


async def _scan(request: web.Request) -> web.Response:
    """The recommended LAN scan (#633): only a person in the panel starts it
    (POST, so the nonce guard applies); Homecraft has no operation for it.
    Saves only hostnames missing on saved devices; new ones go through PUT."""
    profiles = await _json_field(request, "profiles", list)
    if not profiles or not all(isinstance(p, str) and p in network_scan.PROFILES for p in profiles):
        raise web.HTTPBadRequest(text=f"profiles: some of {', '.join(network_scan.PROFILES)}")
    if _SCAN_LOCK.locked():
        return web.json_response({"ok": False, "error": "Sken už běží"}, status=409)
    async with _SCAN_LOCK:
        try:
            async with aiohttp.ClientSession() as http:
                result = await network_scan.scan(http, set(profiles))
        except network_scan.ScanError as e:
            logger.warning("Sken sítě odmítnut: %s", e)
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        found, saved = network_scan.mark(result.pop("found"), network_devices.load())
        if any(d["filled"] for d in found):
            network_devices.save(saved)
    logger.info(
        "Sken sítě %s: %d adres, nalezeno %d, %.1f s",
        ", ".join(result["subnets"]),
        result["addresses"],
        len(found),
        result["seconds"],
    )
    return web.json_response({**result, "devices": found})


def make_app(client: Client, pairing_code: str, verification_code: str) -> web.Application:
    # The network device list is the largest body (200 devices with URLs and notes).
    app = web.Application(middlewares=[_guard], client_max_size=1024 * 1024)
    app.on_response_prepare.append(_security_headers)
    app[CLIENT] = client
    app[PAIRING_CODE] = pairing_code
    app[VERIFICATION_CODE] = verification_code
    app.router.add_get("/", _page)
    app.router.add_get("/api/status", _status)
    app.router.add_get("/api/audit", _audit)
    app.router.add_post("/api/access-token", _save_token)
    app.router.add_delete("/api/access-token", _clear_token)
    app.router.add_post("/api/ha-token", _save_ha_token)
    app.router.add_delete("/api/ha-token", _clear_ha_token)
    app.router.add_post("/api/pause", _pause)
    app.router.add_post("/api/error-reports", _error_reports)
    app.router.add_post("/api/system-log/restart", _system_log_restart)
    app.router.add_post("/api/system-log/check", _system_log_check)
    app.router.add_post("/api/reconnect", _reconnect)
    app.router.add_get("/api/updates", _updates)
    app.router.add_post("/api/updates/run", _run_update)
    app.router.add_get("/api/features", _features)
    app.router.add_get("/api/house", _house)
    app.router.add_get("/api/heating", _heating)
    app.router.add_post("/api/heating/save", _heating_save)
    app.router.add_post("/api/features/candidates", _feature_candidates)
    app.router.add_post("/api/features/save", _feature_save)
    app.router.add_get("/api/heating/candidates", _heating_candidates)
    app.router.add_post("/api/heating/advise", _heating_advise)
    app.router.add_post("/api/heating/advice/apply", _heating_advice_apply)
    app.router.add_post("/api/heating/advice/decline", _heating_advice_decline)
    app.router.add_get("/api/household", _household)
    app.router.add_post("/api/household", _household_save)
    app.router.add_post("/api/household/undecline", _household_undecline)
    app.router.add_get("/api/lights", _lights)
    app.router.add_post("/api/lights/check", _lights_check)
    app.router.add_post("/api/lights/save", _lights_save)
    app.router.add_post("/api/lights/sync", _lights_sync)
    app.router.add_get("/api/remote", _remote)
    app.router.add_get("/api/remote/qr.svg", _remote_qr)
    app.router.add_get("/api/network-devices", _network_devices)
    app.router.add_put("/api/network-devices", _save_network_devices)
    app.router.add_post("/api/network-devices/seen", _network_devices_seen)
    app.router.add_get("/api/network-devices/ha", _ha_candidates)
    app.router.add_post("/api/network-devices/scan", _scan)
    return app


async def start(client: Client, pairing_code: str, verification_code: str) -> web.AppRunner:
    # All interfaces: the ingress proxy reaches the add-on on the hassio network
    # (no host port is published); _guard turns away anyone but the proxy.
    runner = web.AppRunner(make_app(client, pairing_code, verification_code), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    return runner
