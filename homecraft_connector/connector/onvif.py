"""The ONVIF config flow (homecraft#1140): Homecraft names a go2rtc stream, the
camera's address and login come from that stream's RTSP source in go2rtc.yaml.
Homecraft never picks the host the password goes to, and never sees it: the
flow's answers reach it without their form (whose defaults hold the login)."""

import base64
import json
import urllib.parse

import yaml

from . import policy, settings

FILE = "go2rtc.yaml"  # the go2rtc add-on's config, in HA's config folder


def _refused(what: str) -> policy.OpError:
    return policy.OpError("refused_content", f"ONVIF: {what}")


def _sources(stream: object) -> list:
    return stream if isinstance(stream, list) else [stream]


def configure_body(data: dict, fields: set[str] | None = None) -> dict:
    """A step `{name, stream[, port]}` -> the `configure` step of HA's ONVIF
    flow, with host, username and password of the stream's first `rtsp://`
    source that has a login. Other steps (`{auto: false}`) stay as they are.
    `fields`: the configure form's fields, when known; HA 2026.12 dropped
    `name` from it (the device's model instead) and refuses it with a 400."""
    if "stream" not in data:
        return data
    try:
        text = (settings.CONFIG_ROOT / FILE).read_text()
        streams = (yaml.safe_load(text) or {}).get("streams") or {}
    except (OSError, yaml.YAMLError, AttributeError):
        raise _refused(f"{FILE} nejde přečíst") from None
    name = data["stream"]
    for source in _sources(streams.get(name) if isinstance(streams, dict) else None):
        url = urllib.parse.urlsplit(source) if isinstance(source, str) else None
        if url and url.scheme in ("rtsp", "rtsps") and url.hostname and url.password:
            login = urllib.parse.unquote(url.username or ""), urllib.parse.unquote(url.password)
            if any("${" in v for v in login):
                raise _refused(f"stream {name}: přihlášení je proměnná prostředí")
            body = {
                "name": data.get("name", name),
                "host": url.hostname,
                "port": data.get("port", 2020),  # Tapo
                "username": login[0],
                "password": login[1],
            }
            if fields is not None and "name" not in fields:
                del body["name"]
            return body
    raise _refused(f"stream {name} nemá v {FILE} zdroj rtsp:// s přihlášením")


def fields(result: dict) -> set[str] | None:
    """The field names of the form in a flow answer; None if it has none."""
    try:
        schema = json.loads(base64.b64decode(result["body_b64"])).get("data_schema")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(schema, list):
        return None
    return {f["name"] for f in schema if isinstance(f, dict) and isinstance(f.get("name"), str)}


def scrub(result: dict) -> dict:
    """A flow answer for Homecraft: without `data_schema` (the configure form's
    defaults are the login) and `description_placeholders`."""
    try:
        reply = json.loads(base64.b64decode(result["body_b64"]))
    except (ValueError, KeyError, TypeError):
        return {**result, "body_b64": ""}
    if isinstance(reply, dict):
        reply.pop("data_schema", None)
        reply.pop("description_placeholders", None)
    else:
        reply = None
    return {**result, "body_b64": base64.b64encode(json.dumps(reply).encode()).decode()}
