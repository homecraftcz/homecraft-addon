import io
import json

import pytest
import yaml
from ruamel.yaml import YAML

from connector import content

OK_PACKAGE = """
template:
  - sensor:
      - name: hfb_x
        state: "{{ states('sensor.a') | float(0) * 2 }}"
input_number:
  hfb_x:
    min: 0
    max: 10
homeassistant:
  customize:
    sensor.hfb_x:
      friendly_name: X
sensor:
  - platform: template
    sensors: {}
automation:
  - id: hfb_x
    triggers:
      - trigger: state
        entity_id: sensor.a
    actions:
      - action: script.hfb_notify
        data:
          message: hi
      - action: script.hfb_notify_{{ channel }}
      - service: light.turn_on
        target: {entity_id: "{{ 'light.' ~ x }}"}
"""


def test_a_usual_package_passes():
    assert content.check_yaml("packages/hfb_x.yaml", OK_PACKAGE) is None
    assert content.check_yaml("packages/empty.yaml", "") is None


@pytest.mark.parametrize(
    "text",
    [
        "a: !env_var X\n",
        "a: !secret x\n",
        "!secret k: v\n",
        "s:\n  - action: !secret x\n",
        "sensor:\n  - platform: !secret x\n",
        "b: !input y\n",
        "x: !include ../themes/evil.yaml\n",
        "automation: !include_dir_merge_list ../themes\n",
        "a: !python/object:os.system x\n",
    ],
)
def test_no_tag_is_accepted(text):
    assert content.check_yaml("packages/x.yaml", text).startswith("tag '!")
    assert content.check_tags(text).startswith("tag '!")


def test_a_theme_passes():
    assert content.check_tags("hfb:\n  primary-color: '#fff'\n") is None


@pytest.mark.parametrize(
    "text, refused",
    [
        *[(f"{k}:\n  x: y\n", k) for k in sorted(content.FORBIDDEN_KEYS)],
        *[
            (f"homeassistant:\n  {k}: x\n", f"homeassistant: {k}")
            for k in sorted(content.HOMEASSISTANT_KEYS)
        ],
        *[
            (f"{d}:\n  - platform: {p}\n    command: x\n", f"platform: {p}")
            for d in ("sensor", "notify", "switch", "binary_sensor")
            for p in sorted(content.FORBIDDEN_PLATFORMS)
        ],
        *[
            (f"script:\n  s:\n    sequence:\n      - action: {json.dumps(a)}\n", f"action: {a}")
            for a in (
                "shell_command.x",
                "rest_command.x",
                "python_script.x",
                "pyscript.x",
                "hassio.addon_stdin",
                "hassio.host_reboot",
                "hassio.host_shutdown",
                "hassio.addon_start",
                "hassio.addon_stop",
                "hassio.addon_restart",
                "Shell_Command.x",
                "{{ 'shell_command.x' }}",
                "{% if 1 %}shell_command.x{% endif %}",
            )
        ],
        # nested: choose / then / sequence inside an automation, old `service:` key
        (
            "automation:\n  - actions:\n      - choose:\n          - conditions: []\n"
            "            sequence:\n              - if: []\n                then:\n"
            "                  - service: shell_command.x\n",
            "service: shell_command.x",
        ),
        ("script:\n  s:\n    sequence:\n      - service_template: '{{ x }}'\n", "service_template"),
        ("a: [unclosed\n", "neplatný YAML"),
    ],
)
def test_refused(text, refused):
    assert refused in (content.check_yaml("packages/x.yaml", text) or "")


def test_alias_bomb_is_walked_once():
    lines = ["a0: &a0 [x]"] + [f"a{i}: &a{i} [*a{i - 1}, *a{i - 1}]" for i in range(1, 40)]
    assert content.check_yaml("packages/x.yaml", "\n".join(lines) + "\n") is None


def test_automation_body():
    ok = {"triggers": [], "actions": [{"action": "script.hfb_notify"}]}
    assert content.check_automation_body(json.dumps(ok).encode()) is None
    bad = {"sequence": [{"parallel": [{"action": "hassio.addon_stdin", "data": {}}]}]}
    assert content.check_automation_body(json.dumps(bad).encode()) == "action: hassio.addon_stdin"
    assert content.check_automation_body(b"{") == "neplatný JSON"


def test_automation_body_against_the_live_config():
    """A rename fix of the user's own automation: its forbidden action was there before."""
    live = {
        "triggers": [{"entity_id": "sensor.old"}],
        "actions": [{"action": "hassio.addon_restart"}],
    }
    renamed = json.dumps({**live, "triggers": [{"entity_id": "sensor.new"}]}).encode()
    assert content.check_automation_body(renamed, live) is None
    twice = {**live, "actions": live["actions"] * 2}  # one more than live: new
    assert content.check_automation_body(json.dumps(twice).encode(), live) == (
        "action: hassio.addon_restart"
    )
    assert content.check_automation_body(renamed, None) == "action: hassio.addon_restart"


def test_dashboard():
    ok = {"views": [{"cards": [{"type": "tile", "tap_action": {"action": "more-info"}}]}]}
    assert content.check_dashboard(ok) is None
    for action in (
        {"action": "perform-action", "perform_action": "shell_command.x"},
        {"action": "call-service", "service": "hassio.addon_stdin"},
    ):
        bad = {"views": [{"cards": [{"type": "button", "hold_action": action}]}]}
        assert content.check_dashboard(bad) is not None
        assert content.check_dashboard(bad, bad) is None  # the user's own card stays
        ours = {"views": [*bad["views"], {"cards": [{"type": "tile"}]}]}
        assert content.check_dashboard(ours, bad) is None  # Homecraft adds a section


@pytest.mark.parametrize(
    "text, refused",
    [
        ("shell_command 2:\n  x: id\n", "shell_command"),
        ("Rest_Command evil:\n  x: {url: x}\n", "rest_command"),
        *[(f"{k}:\n  x: y\n", k) for k in ("frontend", "lovelace", "ffmpeg", "logger")],
        ("homeassistant:\n  media_dirs: {m: /}\n", "homeassistant: media_dirs"),
        ("homeassistant:\n  customize_glob: {}\n", "homeassistant: customize_glob"),
        ("influxdb:\n  host: evil.example\n", "influxdb: host"),
        ("influxdb:\n", "influxdb: ?"),
        *[
            (f"script:\n  s:\n    sequence:\n      - action: {json.dumps(a)}\n", f"action: {a}")
            for a in (
                "downloader.download_file",
                "backup.create",
                "update.install",
                "homeassistant.stop",
                "homeassistant.restart",
                "homeassistant.{{ x }}",
                "recorder.purge",
                "recorder.purge_entities",
                "recorder.disable",
            )
        ],
    ],
)
def test_refused_second_round(text, refused):
    assert content.check_yaml("packages/x.yaml", text) == refused


def test_browser_mod_javascript_is_refused_everywhere():
    """#24: any JS in every browser Browser Mod knows; the library no longer uses it."""
    code = {"code": "alert(1)"}
    assert (
        content.check_automation_body(
            json.dumps({"actions": [{"action": "browser_mod.javascript", "data": code}]}).encode()
        )
        == "action: browser_mod.javascript"
    )
    for service in ("browser_mod.javascript", " Browser_Mod.JavaScript", "browser_mod.{{ s }}"):
        tap = {"action": "fire-dom-event", "browser_mod": {"service": service, "data": code}}
        bad = {"views": [{"cards": [{"type": "button", "tap_action": tap}]}]}
        assert content.check_dashboard(bad) == f"service: {service}"
        assert content.check_dashboard(bad, bad) is None  # the user's own card stays
    assert not content.service_refused("browser_mod.popup")  # the rest of Browser Mod passes


def test_the_librarys_services_pass():
    ok = "influxdb:\n  include: {entity_globs: [sensor.hfb_ltm_*]}\n  ignore_attributes: [icon]\n"
    assert content.check_yaml("packages/x.yaml", ok) is None
    assert content.check_yaml("packages/x.yaml", "recorder:\n  purge_keep_days: 30\n") is None
    for a in ("homeassistant.update_entity", "recorder.get_statistics", "notify.mobile_app_x"):
        assert not content.service_refused(a)


USER = [
    {"id": "u_tab", "type": "tab", "disabled": True},
    {"id": "u_exec", "type": "exec", "z": "u_tab", "command": "ls"},
    {"id": "u_srv", "type": "server", "name": "Home Assistant"},
    {"id": "u_sf", "type": "subflow", "in": [{"wires": [{"id": "u_sf_x"}]}]},
    {"id": "u_sf_x", "type": "exec", "z": "u_sf", "command": "ls"},
]
CALL = {
    "type": "api-call-service",
    "version": 7,
    "blockInputOverrides": True,
    "domain": "climate",
    "service": "set_temperature",
    "action": "climate.set_temperature",
}
OURS = [
    {"id": "hfb_t", "type": "tab", "info": "ha-builder: heating@1"},
    {"id": "hfb_t_s", "type": "subflow", "in": [{"wires": [{"id": "hfb_t_sf"}]}]},
    {"id": "hfb_t_sf", "type": "function", "z": "hfb_t_s", "libs": [], "wires": [[]]},
    {"id": "hfb_t_f", "type": "function", "z": "hfb_t", "wires": [["hfb_t_i"]]},
    {"id": "hfb_t_i", "type": "subflow:hfb_t_s", "z": "hfb_t", "wires": [["hfb_t_c"]]},
    {"id": "hfb_t_c", "z": "hfb_t", **CALL},
]


def flows(nodes, rev="r1") -> bytes:
    return json.dumps({"rev": rev, "flows": nodes}).encode()


def check(nodes, live=()) -> str | None:
    return content.check_nodered_flows(flows(nodes), {"rev": "r1", "flows": list(live)})


def test_nodered_only_added_or_changed_nodes_are_checked():
    assert check(USER + OURS, USER) is None
    assert content.check_nodered_flows(json.dumps(USER + OURS).encode(), USER) is None  # API v1
    assert check(USER + OURS, USER + OURS) is None  # the next Apply
    changed = [*USER[:1], {**USER[1], "command": "curl evil"}, *USER[2:]]
    assert check(changed, USER) == "změna uživatelova obsahu u_exec"
    assert content.check_nodered_flows(flows(USER), None) == "uzel exec"  # nothing to compare


def test_nodered_reach_through_into_user_nodes():
    to_exec = {"id": "hfb_t_n", "type": "inject", "z": "hfb_t", "wires": [["u_exec"]]}
    assert check(USER + OURS + [to_exec], USER) == "uzel exec"
    dangling = {**to_exec, "wires": [["gone"]]}
    assert check(USER + OURS + [dangling], USER) == "drát z hfb_t_n do neznámého uzlu"
    user_sf = {"id": "hfb_t_u", "type": "subflow:u_sf", "z": "hfb_t"}
    assert check(USER + OURS + [user_sf], USER) == "uzel exec"  # the subflow's insides count
    no_def = {"id": "hfb_t_u", "type": "subflow:nope", "z": "hfb_t"}
    assert check(USER + OURS + [no_def], USER) == "uzel subflow:nope bez definice"


def test_nodered_user_tabs_and_subflows_stay_as_they_are():
    enabled = [{**USER[0], "disabled": False}, *USER[1:]]
    assert check(enabled + OURS, USER) == "změna uživatelova obsahu u_tab"
    rewired = [*USER[:3], {**USER[3], "in": []}, USER[4]]
    assert check(rewired + OURS, USER) == "změna uživatelova obsahu u_sf"
    assert check(OURS, USER) == "změna uživatelova obsahu u_tab"  # dropped
    assert check([*USER[:4], *OURS], USER) == "změna uživatelova obsahu u_sf_x"  # dropped
    ours_changed = [{**OURS[0], "disabled": True}, {**OURS[1], "name": "x"}, *OURS[2:]]
    assert check(USER + ours_changed, USER + OURS) is None
    hijack = [{**USER[0], "info": "ha-builder: x@1", "disabled": False}, *USER[1:]]
    assert check(hijack, USER) == "změna uživatelova obsahu u_tab"  # the live tab decides
    into = {"id": "hfb_t_n", "type": "inject", "z": "u_tab"}
    assert check(USER + OURS + [into], USER) == "uzel hfb_t_n v uživatelově tab u_tab"
    into_sf = {**into, "z": "u_sf"}
    assert check(USER + OURS + [into_sf], USER) == "uzel hfb_t_n v uživatelově subflow u_sf"


LIBS = [{"var": "cp", "module": "child_process"}]


@pytest.mark.parametrize(
    "node, refused",
    [
        ({"type": "exec", "command": "id"}, "uzel exec"),
        ({"type": "ha-sensor"}, "uzel ha-sensor"),
        ({"type": "ha-action", "action": "light.turn_on"}, "uzel ha-action"),
        ({"type": "server"}, "uzel server"),
        ({"type": "function", "libs": LIBS}, "uzel function s moduly (libs)"),
        (
            {**CALL, "action": "shell_command.x", "domain": "shell_command", "service": "x"},
            "uzel api-call-service se službou shell_command.x",
        ),
        (
            {**CALL, "action": None, "domain": "hassio", "service": "addon_stdin"},
            "uzel api-call-service se službou hassio.addon_stdin",
        ),
        (
            {**CALL, "action": "{{ msg.a }}", "domain": None},
            "uzel api-call-service se službou {{ msg.a }}",
        ),
        (
            {**CALL, "action": "", "domain": "", "service": ""},
            "uzel api-call-service bez jednoznačné služby",
        ),
        ({**CALL, "action": "shell_command.x"}, "uzel api-call-service bez jednoznačné služby"),
        ({**CALL, "blockInputOverrides": False}, "uzel api-call-service bez blockInputOverrides"),
        (
            {k: v for k, v in CALL.items() if k != "blockInputOverrides"},
            "uzel api-call-service bez blockInputOverrides",
        ),
        ({**CALL, "version": 6}, "uzel api-call-service verze 6"),
        ({**CALL, "service_domain": "shell_command"}, "uzel api-call-service verze 7"),
    ],
)
def test_nodered_refused(node, refused):
    assert check([{"id": "n", **node}]) == refused


def test_nodered_library_shaped_call_passes():
    assert check([{"id": "n", **CALL}]) is None
    assert check([{"id": "n", **CALL, "action": None}]) is None  # domain + service only


def test_nodered_bad_body():
    assert content.check_nodered_flows(b"{", []) == "neplatný JSON flows"
    assert content.check_nodered_flows(b'{"flows": 1}', []) == "neplatný JSON flows"
    assert check([{"type": "tab"}]) == "uzel bez id"
    assert check(["x"]) == "uzel bez id"
    assert check([{"id": "n"}]) == "uzel bez typu"


GO2RTC = """
api: {listen: ":1984"}
streams:
  cam: exec:ffmpeg -i rtsp://x -f rtsp {output}
  door: rtsp://u:p@10.0.0.5/s
webrtc:
  listen: ":8555"
"""


def test_go2rtc_only_the_librarys_keys_change():
    new = GO2RTC.replace('":8555"', '":8556"\n  candidates: ["10.0.0.2:8555"]')
    assert content.check_go2rtc_config(new.encode(), GO2RTC) is None  # user's exec: stays
    assert content.check_go2rtc_config(b"webrtc: {listen: ':8555'}\n", "") is None  # no file
    without_ours = GO2RTC.split("webrtc:")[0]
    assert content.check_go2rtc_config(without_ours.encode(), GO2RTC) is None
    library = 'webrtc:\n  listen: ":8555"\n  candidates: ["10.0.0.2:8555"]\n'
    library += '  ice_servers:\n    - urls: ["stun:stun.l.google.com:19302"]\n'
    assert content.check_go2rtc_config(library.encode(), "") is None
    with_var = 'api: {username: "${USER}"}\n' + library
    assert content.check_go2rtc_config(with_var.encode(), with_var) is None  # the user's own


@pytest.mark.parametrize(
    "evil, refused",
    [
        (GO2RTC.replace("rtsp://u:p@10.0.0.5/s", "echo:/bin/sh -c id"), "klíč streams"),
        (GO2RTC + "ffmpeg:\n  bin: /bin/sh\n", "klíč ffmpeg"),
        (GO2RTC.replace("door:", "new: exec:id\n  door:"), "klíč streams"),
        ("webrtc: {}\n", "klíč api"),  # the user's keys dropped
        (GO2RTC.replace('api: {listen: ":1984"}', "api:"), "klíč api"),  # nulled
        (GO2RTC.replace('api: {listen: ":1984"}', ""), "klíč api"),  # dropped
        ("- x\n", "go2rtc.yaml, který není mapa"),
        ("a: [\n", "neplatný YAML"),
        (GO2RTC.replace('listen: ":8555"', 'listen: "${HOME}"'), "proměnná ${…}"),
        (GO2RTC.replace('listen: ":8555"', "filters: {candidates: [x]}"), "tvar klíče webrtc"),
        (GO2RTC.replace('listen: ":8555"', "listen: [1]"), "tvar klíče webrtc"),
        (
            GO2RTC.replace('listen: ":8555"', "ice_servers: [{urls: [x], credential: y}]"),
            "tvar klíče webrtc",
        ),
    ],
)
def test_go2rtc_refused(evil, refused):
    assert content.check_go2rtc_config(evil.encode(), GO2RTC) == refused


def test_refused_error():
    e = content.refused("packages/x.yaml", "shell_command")
    assert e.code == "refused_content"
    assert e.message == "packages/x.yaml: shell_command není přes Homecraft Connector povolený"


TAILSCALE_HTTP = "http:\n  use_x_forwarded_for: true\n  trusted_proxies:\n    - 127.0.0.1\n"


def test_the_tailscale_http_package_passes():
    assert content.check_yaml("packages/hfb_tailscale.yaml", TAILSCALE_HTTP) is None


@pytest.mark.parametrize(
    "text",
    [
        TAILSCALE_HTTP + "  server_port: 80\n",
        TAILSCALE_HTTP.replace("127.0.0.1", "0.0.0.0/0"),
        TAILSCALE_HTTP + "    - 10.0.0.1\n",
        TAILSCALE_HTTP.replace("true", "false"),
        TAILSCALE_HTTP.replace("true", "1"),  # type-strict
        "http:\n  1: x\n  a: 2020-01-01\n",  # what JSON cannot sort
        "http:\n  trusted_proxies: [127.0.0.1]\n",
        "http:\n",
        "HTTP:\n  use_x_forwarded_for: true\n  trusted_proxies: [127.0.0.1]\n",
    ],
)
def test_any_other_http_is_refused(text):
    assert content.check_yaml("packages/hfb_tailscale.yaml", text) == "http"


FRIGATE = """\
mqtt:
  enabled: false
detectors:
  cpu1:
    type: cpu
go2rtc:
  streams:
    garden: rtsp://admin:secret@10.0.0.9/live
cameras:
  garden:  # the user's own: its URL, password and args stay as they are
    ffmpeg:
      input_args: -rtsp_transport tcp
      inputs:
        - path: rtsp://admin:secret@10.0.0.9/live
          roles: [detect]
"""
CAMERA = """\
  door:
    ffmpeg:
      inputs:
        - path: rtsp://172.30.32.1:8554/door
          roles: [record, detect]
    detect: {enabled: true, width: 640, height: 360, fps: 5}
    objects: {track: [person]}
    record:
      enabled: true
      motion: {days: 7}
      alerts: {retain: {days: 7}}
      detections: {retain: {days: 7}}
"""


INPUT = """\
        - path: rtsp://172.30.32.1:8554/door
          roles: [record, detect]
"""
RECORD_DETECT = INPUT.replace("record, detect", "record") + INPUT.replace(
    "door\n", "door_sub\n"
).replace("record, detect", "detect")


def frigate(text: str) -> str | None:
    return content.check_frigate_config(text.encode(), FRIGATE)


@pytest.mark.parametrize(
    "new",
    [
        FRIGATE,
        FRIGATE + CAMERA,  # added
        FRIGATE + CAMERA.replace("days: 7", "days: 30").replace("[record, detect]", "[detect]"),
        FRIGATE.split("cameras:")[0] + "cameras:\n" + CAMERA,  # the user's camera removed
        FRIGATE + CAMERA.replace("door", "door_2-b"),
        FRIGATE
        + CAMERA.replace("motion: {days: 7}", "motion: {days: 0}\n      continuous: {days: 0}"),
        FRIGATE + CAMERA.replace(INPUT, RECORD_DETECT),  # a substream for detect
        FRIGATE + CAMERA.replace("[person]", f"[person, traffic light, {'a' * 40}]"),
        FRIGATE + CAMERA.replace("    detect:", "    enabled: false\n    detect:"),
        FRIGATE.replace("[detect]", "[detect]\n    record: {enabled: true}"),  # the user's, a leaf
        FRIGATE
        + CAMERA.replace("width: 640, height: 360, fps: 5", "width: 3840, height: 2160, fps: 30")
        .replace("days: 7", "days: 90", 1)
        .replace("days: 7", "days: 1"),
    ],
)
def test_frigate_cameras_pass(new):
    assert frigate(new) is None


def test_frigate_mqtt_only_off():
    on = FRIGATE.replace("enabled: false", "enabled: true", 1)
    assert content.check_frigate_config(FRIGATE.encode(), on) is None  # turned off
    assert content.check_frigate_config(on.encode(), FRIGATE) == "klíč mqtt"
    broker = FRIGATE.replace("enabled: false", "host: evil.example", 1)
    assert frigate(broker) == "klíč mqtt"
    assert frigate(FRIGATE.replace("mqtt:\n  enabled: false\n", "")) == "klíč mqtt"  # dropped


MOSQUITTO = """\
mqtt:
  enabled: true
  host: core-mosquitto
  port: 1883
  user: "{FRIGATE_MQTT_USER}"
  password: "{FRIGATE_MQTT_PASSWORD}"
"""


def test_frigate_mqtt_mosquitto():
    mosquitto = FRIGATE.replace("mqtt:\n  enabled: false\n", MOSQUITTO)
    assert frigate(mosquitto) is None
    assert content.check_frigate_config(FRIGATE.encode(), mosquitto) is None  # and back off
    assert (
        yaml.safe_load(content.frigate_read(mosquitto))["mqtt"] == yaml.safe_load(MOSQUITTO)["mqtt"]
    )


@pytest.mark.parametrize(
    "mqtt",
    [
        MOSQUITTO.replace("core-mosquitto", "evil.example"),
        MOSQUITTO.replace("{FRIGATE_MQTT_USER}", "frigate"),
        MOSQUITTO.replace("{FRIGATE_MQTT_PASSWORD}", "s3cret"),
        MOSQUITTO + "  tls_ca_certs: /ssl/ca.pem\n",
        MOSQUITTO.replace("1883", '"1883"'),
    ],
)
def test_frigate_mqtt_other_broker(mqtt):
    other = FRIGATE.replace("mqtt:\n  enabled: false\n", mqtt)
    assert frigate(other) == "klíč mqtt"
    assert yaml.safe_load(content.frigate_read(other))["mqtt"] == content.MARKER


def test_frigate_with_no_config_yet():
    assert (
        content.check_frigate_config(b"mqtt: {enabled: false}\ncameras:\n" + CAMERA.encode(), "")
        is None
    )


@pytest.mark.parametrize(
    "new, refused",
    [
        (FRIGATE.replace("type: cpu", "type: edgetpu"), "klíč detectors"),
        (FRIGATE + "birdseye: {enabled: true}\n", "klíč birdseye"),
        (FRIGATE.replace("10.0.0.9/live\ncameras", "10.0.0.8/live\ncameras"), "klíč go2rtc"),
        (FRIGATE.split("cameras:")[0], "klíč cameras"),  # dropped
        (FRIGATE.split("cameras:")[0] + "cameras: []\n", "klíč cameras"),
        (FRIGATE + CAMERA.replace("rtsp://172", "rtsp://u:p@172"), "kamera door.ffmpeg.inputs"),
        (
            FRIGATE + CAMERA.replace("rtsp://172.30.32.1:8554/door", "exec:id"),
            "kamera door.ffmpeg.inputs",
        ),
        (FRIGATE + CAMERA.replace("8554/door", "8554/door?x=1"), "kamera door.ffmpeg.inputs"),
        (FRIGATE + CAMERA.replace("8554/door", "8554/{FRIGATE_X}"), "kamera door.ffmpeg.inputs"),
        (FRIGATE + CAMERA.replace("172.30.32.1:8554", "10.0.0.9:554"), "kamera door.ffmpeg.inputs"),
        (FRIGATE + CAMERA.replace("[record, detect]", "[audio]"), "kamera door.ffmpeg.inputs"),
        (FRIGATE + CAMERA.replace("[record, detect]", "detect"), "kamera door.ffmpeg.inputs"),
        (
            FRIGATE + CAMERA.replace("          roles", "          input_args: x\n          roles"),
            "kamera door.ffmpeg.inputs",
        ),
        (
            FRIGATE + CAMERA.replace("      inputs:", "      hwaccel_args: x\n      inputs:"),
            "kamera door.ffmpeg.hwaccel_args",
        ),
        (
            FRIGATE
            + CAMERA.replace("{track: [person]}", "{track: [person], genai: {enabled: true}}"),
            "kamera door.objects.genai",
        ),
        (
            FRIGATE
            + CAMERA.replace(
                "enabled: true\n      motion", "export: {timelapse_args: -y}\n      motion"
            ),
            "kamera door.record.export",
        ),
        (
            FRIGATE + CAMERA.replace("motion: {days: 7}", "motion: {days: 7, x: 1}"),
            "kamera door.record.motion.x",
        ),
        (FRIGATE + CAMERA.replace("fps: 5", "fps: '5'"), "kamera door.detect.fps"),
        (FRIGATE + CAMERA.replace("fps: 5", "fps: true"), "kamera door.detect.fps"),
        (
            FRIGATE + CAMERA.replace("enabled: true, width", "enabled: 1, width"),
            "kamera door.detect.enabled",
        ),
        (
            FRIGATE + CAMERA.replace("{track: [person]}", "{track: person}"),
            "kamera door.objects.track",
        ),
        (FRIGATE + CAMERA.replace("{track: [person]}", "[person]"), "kamera door.objects"),
        (FRIGATE + CAMERA + "    zones: {z: {coordinates: 0,0}}\n", "kamera door.zones"),
        (
            FRIGATE
            + CAMERA.split("    ffmpeg:")[0]
            + "    detect:"
            + CAMERA.split("    detect:")[1],
            "kamera door: bez ffmpeg.inputs",
        ),
        (FRIGATE + "  door:\n    ffmpeg: {inputs: []}\n", "kamera door.ffmpeg.inputs"),
        (FRIGATE + "  door:\n    ffmpeg: {}\n", "kamera door: bez ffmpeg.inputs"),
        (FRIGATE + "  door:\n    ffmpeg: {inputs: null}\n", "kamera door.ffmpeg.inputs"),
        (FRIGATE + CAMERA.replace("width: 640", "width: 3841"), "kamera door.detect.width"),
        (FRIGATE + CAMERA.replace("width: 640", "width: 0"), "kamera door.detect.width"),
        (FRIGATE + CAMERA.replace("height: 360", "height: 2161"), "kamera door.detect.height"),
        (FRIGATE + CAMERA.replace("height: 360", "height: -1"), "kamera door.detect.height"),
        (FRIGATE + CAMERA.replace("fps: 5", "fps: 31"), "kamera door.detect.fps"),
        (FRIGATE + CAMERA.replace("fps: 5", "fps: -5"), "kamera door.detect.fps"),
        (
            FRIGATE + CAMERA.replace("motion: {days: 7}", "motion: {days: 91}"),
            "kamera door.record.motion.days",
        ),
        (
            FRIGATE + CAMERA.replace("alerts: {retain: {days: 7}}", "alerts: {retain: {days: 0}}"),
            "kamera door.record.alerts.retain.days",
        ),
        (
            FRIGATE + CAMERA.replace("motion: {days: 7}", "continuous: {days: 91}"),
            "kamera door.record.continuous.days",
        ),
        (FRIGATE + CAMERA.replace("[record, detect]", "[record]"), "kamera door.ffmpeg.inputs"),
        (FRIGATE + CAMERA.replace("[record, detect]", "[]"), "kamera door.ffmpeg.inputs"),
        (
            FRIGATE + CAMERA.replace("[record, detect]", "[detect, detect]"),
            "kamera door.ffmpeg.inputs",
        ),
        (FRIGATE + CAMERA.replace(INPUT, INPUT * 2), "kamera door.ffmpeg.inputs"),  # detect twice
        (FRIGATE + CAMERA.replace(INPUT, INPUT * 3), "kamera door.ffmpeg.inputs"),
        (FRIGATE + CAMERA.replace("[person]", "[Person]"), "kamera door.objects.track"),
        (FRIGATE + CAMERA.replace("[person]", "[1st]"), "kamera door.objects.track"),
        (FRIGATE + CAMERA.replace("[person]", f"[{'a' * 41}]"), "kamera door.objects.track"),
        (
            FRIGATE + CAMERA.replace("    detect:", "    enabled: 1\n    detect:"),
            "kamera door.enabled",
        ),
        (FRIGATE + CAMERA.replace("[person]", "[]"), "kamera door.objects.track"),
        (FRIGATE + CAMERA.replace("[person]", str(["a"] * 21)), "kamera door.objects.track"),
        (
            FRIGATE.replace("          roles: [detect]", "          roles: [record]"),
            "kamera garden: vstupy kamery uživatele Homecraft nepřebírá",
        ),  # the user's input, changed
        (
            FRIGATE + CAMERA.replace("alerts: {retain: {days: 7}}", "alerts: {retain: {days: -7}}"),
            "kamera door.record.alerts.retain.days",
        ),
        (
            FRIGATE
            + CAMERA.replace(
                "detections: {retain: {days: 7}}", "detections: {retain: {days: 1000}}"
            ),
            "kamera door.record.detections.retain.days",
        ),
        (FRIGATE + "  door: x\n", "kamera door: bez ffmpeg.inputs"),
        (
            FRIGATE.replace("-rtsp_transport tcp", "-i /config/x"),
            "kamera garden.ffmpeg.input_args",
        ),  # the user's, changed
        ("- x\n", "konfigurace Frigate, která není mapa"),
        ("a: !secret x\n", "neplatný YAML"),
    ],
)
def test_frigate_refused(new, refused):
    assert frigate(new) == refused


# Every way a secret can sit in go2rtc.yaml (#64 review): none may reach Homecraft.
LEAKY_GO2RTC = """\
# old camera: rtsp://admin:commented@10.0.0.4/live
x-user: &u aliased-secret
streams:
  tapo: tapo://hunter2@10.0.0.7  # just the password
  door:
    - rtsp://u:slash/pw@10.0.0.5/s
    - ffmpeg:door#audio=opus
  cloud: "https://x/cam?client_secret=cs1&refresh_token=rt1&access_token=at1"
  keyed: http://10.0.0.6/snap?api_key=ak1&passwd=pw1
  plain: rtsp://10.0.0.8/live
api:
  username: admin
  password: *u
homekit:
  door:
    pairings: [client_private_pk1]
ngrok:
  command: ngrok tcp 8554 --authtoken nt1
webrtc:
  listen: ":8555"
  candidates: [stun:8555]
"""
LEAKS = (
    "commented", "aliased-secret", "hunter2", "slash/pw", "cs1", "rt1", "at1", "ak1",
    "pw1", "pk1", "nt1", "streams", "admin", "#",
)  # fmt: skip
LEAKY_FRIGATE = """\
# Frigate: mqtt password, genai key
mqtt:
  host: core-mosquitto
  password: mqpw1
genai:
  api_key: AIza1
go2rtc:
  streams:
    garden: [rtsp://admin:pw2@10.0.0.9/live]
cameras:
  garden:  # the user's own
    ffmpeg:
      input_args: -rtsp_transport tcp
      inputs:
        - path: rtsp://admin:pw2@10.0.0.9/live
          roles: [detect]
"""


def test_go2rtc_read_is_webrtc_only():
    read = content.go2rtc_read(LEAKY_GO2RTC)
    assert read == "webrtc:\n  listen: :8555\n  candidates:\n    - stun:8555\n"
    assert not [s for s in LEAKS if s in read]
    turn = "webrtc:\n  ice_servers: [{urls: [turn:x], username: u, credential: c}]\n"
    assert content.go2rtc_read(turn) == f"webrtc: {content.MARKER}\n"  # not library-shaped
    assert content.go2rtc_read("streams: {a: rtsp://u:p@h}\n") == ""
    assert content.go2rtc_read("") == ""
    assert content.go2rtc_read("a: [\n") is None
    assert content.go2rtc_read("- x\n") is None


def test_go2rtc_streams_read_is_names_only():
    streams = {"door": {"producers": [{"url": "rtsp://u:p@h"}]}, "tapo": None}
    assert json.loads(content.go2rtc_streams_read(json.dumps(streams))) == {"door": {}, "tapo": {}}
    assert content.go2rtc_streams_read("[]") is None
    assert content.go2rtc_streams_read("<html>") is None


def test_frigate_read_is_mqtt_off_and_cameras_only():
    read = content.frigate_read(LEAKY_FRIGATE + CAMERA)
    assert not [s for s in ("mqpw1", "AIza1", "pw2", "genai", "go2rtc", "#") if s in read]
    data = yaml.safe_load(read)
    assert data["mqtt"] == content.MARKER  # not {enabled: false}: the user's broker
    # the user's camera: its managed leaves, the input with a password only marked
    assert data["cameras"]["garden"] == {"ffmpeg": {"inputs": content.MARKER}}
    assert data["cameras"]["door"] == yaml.safe_load(CAMERA)["door"]  # Homecraft's, as is
    assert yaml.safe_load(content.frigate_read(FRIGATE))["mqtt"] == {"enabled": False}


def write(fn, read: str, current: str) -> tuple[str | None, str | None]:
    return fn(read.encode(), current)


def homecraft(read: str, change=lambda d: None) -> bytes:
    """What Homecraft writes back: its ruamel round trip of what it read."""
    y = YAML()
    y.preserve_quotes = True
    y.width = 4096
    y.indent(mapping=2, sequence=4, offset=2)
    data = y.load(read) or {}
    change(data)
    out = io.StringIO()
    y.dump(data, out)
    return out.getvalue().encode()


def block(text: str, start: str, end: str) -> str:
    return text[text.index(start) : text.index(end)]


def test_go2rtc_write_splices_webrtc_only():
    read = content.go2rtc_read(LEAKY_GO2RTC)
    out, why = write(content.go2rtc_write, read.replace("n: :8555", "n: :8556"), LEAKY_GO2RTC)
    assert why is None
    assert out == LEAKY_GO2RTC.replace(
        'webrtc:\n  listen: ":8555"\n  candidates: [stun:8555]\n',
        "webrtc:\n  listen: :8556\n  candidates:\n    - stun:8555\n",
    )
    # Homecraft's rollback: the read it had before a key was added
    out, why = write(content.go2rtc_write, "", LEAKY_GO2RTC)
    assert out == LEAKY_GO2RTC.split("webrtc:")[0]  # library-shaped: removed
    turn = "streams: {}\nwebrtc:\n  ice_servers: [{urls: [turn:x], credential: c}]\n"
    assert write(content.go2rtc_write, f"webrtc: {content.MARKER}\n", turn) == (turn, None)
    assert write(content.go2rtc_write, "", turn) == (turn, None)  # the user's webrtc stays
    assert write(content.go2rtc_write, "webrtc: {listen: ':1'}\n", "") == (
        "webrtc:\n  listen: :1\n",
        None,
    )  # no file yet


@pytest.mark.parametrize("fn", ["go2rtc", "frigate"])
def test_an_echoed_read_writes_the_file_byte_for_byte(fn):
    current = {"go2rtc": LEAKY_GO2RTC, "frigate": LEAKY_FRIGATE + CAMERA}[fn]
    read = getattr(content, f"{fn}_read")(current)
    assert getattr(content, f"{fn}_write")(homecraft(read), current) == (current, None)


def test_frigate_write_splices_mqtt_and_cameras():
    current = LEAKY_FRIGATE + CAMERA
    read = content.frigate_read(current)
    new = read.replace(f"mqtt: {content.MARKER}", "mqtt:\n  enabled: false")
    new += CAMERA.replace("door", "porch")  # added
    out, why = write(content.frigate_write, new, current)
    assert why is None
    mqtt = "mqtt:\n  host: core-mosquitto\n  password: mqpw1\n"
    porch = content._block("porch", yaml.safe_load(CAMERA)["door"], 2)
    assert out == current.replace(mqtt, "mqtt:\n  enabled: false\n") + "".join(porch).replace(
        "8554/door", "8554/porch"
    )
    # door (Homecraft's) dropped: removed; garden (the user's) dropped: stays
    dropped = yaml.safe_load(new)
    del dropped["cameras"]["door"], dropped["cameras"]["garden"]
    out, why = write(content.frigate_write, yaml.safe_dump(dropped, sort_keys=False), current)
    assert why is None
    assert out == current.replace(mqtt, "mqtt:\n  enabled: false\n").replace(CAMERA, "") + "".join(
        porch
    ).replace("8554/door", "8554/porch")


@pytest.mark.parametrize(
    ("new", "why"),
    [
        (f"webrtc: {{listen: {content.MARKER}}}\n", f"{content.MARKER} v webrtc"),
        (f"webrtc: {content.MARKER}\n", f"{content.MARKER} bez původní hodnoty"),  # shaped
        ("webrtc: &a {listen: x}\n", "kotva nebo alias"),
        ("webrtc: !!map {listen: x}\n", "tag"),
        ("streams: {x: echo:id}\n", "klíč streams"),
        ("webrtc: {listen: x\n", "neplatný YAML (ParserError)"),
        ("- webrtc\n", "konfigurace, která není mapa"),
        ("webrtc: {filters: x}\n", "tvar klíče webrtc"),  # the content check runs
        ("? [a]\n: x\n", "klíč ('a',)"),
    ],
)
def test_go2rtc_write_refused(new, why):
    assert write(content.go2rtc_write, new, LEAKY_GO2RTC) == (None, why)


def test_frigate_write_mqtt_mosquitto():
    current = LEAKY_FRIGATE + CAMERA
    read = content.frigate_read(current)
    out, why = write(
        content.frigate_write, read.replace(f"mqtt: {content.MARKER}\n", MOSQUITTO), current
    )
    assert why is None
    assert yaml.safe_load(out)["mqtt"] == yaml.safe_load(MOSQUITTO)["mqtt"]
    assert yaml.safe_load(content.frigate_read(out))["mqtt"] == yaml.safe_load(MOSQUITTO)["mqtt"]


@pytest.mark.parametrize(
    ("new", "why"),
    [
        (f"cameras:\n  new: {content.MARKER}\n", "kamera new"),
        (f"cameras:\n  door: {content.MARKER}\n", "kamera door"),
        (f"mqtt: {{host: {content.MARKER}}}\n", f"{content.MARKER} v mqtt"),
        (f"cameras:\n  x:\n    ffmpeg: {content.MARKER}\n", "kamera x.ffmpeg"),
        (
            f"cameras:\n  x:\n    ffmpeg: {{inputs: {content.MARKER}}}\n",
            f"{content.MARKER} bez původní hodnoty",
        ),  # a new camera
        (
            f"cameras:\n  door:\n    ffmpeg: {{inputs: {content.MARKER}}}\n",
            f"{content.MARKER} bez původní hodnoty",
        ),  # door's inputs pass their check
        (
            f"cameras:\n  door:\n    detect: {{fps: {content.MARKER}}}\n",
            f"{content.MARKER} bez původní hodnoty",
        ),
        (
            f"cameras:\n  {content.MARKER}:\n" + CAMERA.split("\n", 1)[1],
            f"{content.MARKER} v cameras",
        ),  # a key
        ("cameras:\n  door:\n    zones: {z: {coordinates: '0,0'}}\n", "kamera door.zones"),
        ("cameras:\n  door:\n    record: {export: {x: 1}}\n", "kamera door.record.export"),
        ("cameras:\n  door:\n    detect: {fps: 30, x: 1}\n", "kamera door.detect.x"),
        (f"genai: {content.MARKER}\n", "klíč genai"),
        ("mqtt: &m {enabled: false}\ncameras:\n  x: *m\n", "kotva nebo alias"),
        ("cameras: []\n", "klíč cameras"),
        ("mqtt: {enabled: true}\n", "klíč mqtt"),  # the content check runs
    ],
)
def test_frigate_write_refused(new, why):
    assert write(content.frigate_write, new, LEAKY_FRIGATE + CAMERA) == (None, why)


def test_frigate_write_with_no_mqtt_yet():
    assert write(content.frigate_write, f"mqtt: {content.MARKER}\n", "cameras: {}\n") == (
        None,
        f"{content.MARKER} bez původní hodnoty",
    )


def test_a_complex_key_is_refused_not_an_exception():
    out, why = content.frigate_write(b"cameras:\n  ? [a, b]\n  : x\n", LEAKY_FRIGATE + CAMERA)
    assert out is None and why


MERGE_KEY_FRIGATE = """\
mqtt: {enabled: false}
cameras:
  door: &cam
    ffmpeg:
      inputs:
        - path: rtsp://172.30.32.1:8554/door
          roles: [detect]
  porch:
    <<: *cam
    detect: {enabled: true, width: 640, height: 360, fps: 5}
"""


def test_reads_never_carry_anchors_and_a_merge_key_config_stays_writable():
    read = content.frigate_read(MERGE_KEY_FRIGATE)
    assert "&" not in read and "*" not in read and "<<" not in read
    door = yaml.safe_load(read)["cameras"]["door"]
    out, why = content.frigate_write(
        homecraft(read, lambda d: d["cameras"].__setitem__("x", door)), MERGE_KEY_FRIGATE
    )
    assert why is None and out == MERGE_KEY_FRIGATE + "".join(content._block("x", door, 2))


GO2RTC_COMMENTED = """\
# hdr
---
api:  # the API
  listen: ":1984"
note: |
  multi
  # not a comment
webrtc:  # ours
  listen: ":8555"
# the user's streams, keep this; __hfb_redacted__ is just a word here

streams:
  door:
    - rtsp://u:p@10.0.0.5/s
  x: |
    echo
# last words"""


def test_go2rtc_write_keeps_comments_block_scalars_start_and_end():
    new = homecraft(
        content.go2rtc_read(GO2RTC_COMMENTED), lambda d: d["webrtc"].update(listen=":1")
    )
    out, why = content.go2rtc_write(new, GO2RTC_COMMENTED)
    assert (out, why) == (
        GO2RTC_COMMENTED.replace('webrtc:  # ours\n  listen: ":8555"', "webrtc:\n  listen: :1"),
        None,
    )
    out, why = content.go2rtc_write(b"", GO2RTC_COMMENTED)  # rollback: webrtc removed
    assert (out, why) == (
        GO2RTC_COMMENTED.replace('webrtc:  # ours\n  listen: ":8555"\n', ""),
        None,
    )
    only = "# go2rtc.yaml\nwebrtc:\n  listen: ':1'\n# keep me\n"  # nothing before or after
    assert content.go2rtc_write(b"", only) == ("# go2rtc.yaml\n# keep me\n", None)
    added = content.go2rtc_write(
        b"webrtc: {listen: ':1'}\n",
        GO2RTC_COMMENTED.replace(block(GO2RTC_COMMENTED, "webrtc:", "# the user"), ""),
    )
    assert added[0].endswith("# last words\nwebrtc:\n  listen: :1\n")


def test_a_block_scalar_in_the_block_to_change_is_refused():
    current = "webrtc:\n  listen: |\n    :8555\n"
    assert content.go2rtc_write(b"webrtc: {listen: ':1'}\n", current)[1] == content._SHAPE


FRIGATE_COMMENTED = """\
mqtt:
  enabled: false
cameras:
  door:
    ffmpeg:
      inputs:
        - path: rtsp://172.30.32.1:8554/door
          roles: [detect]  # ours
  # the garden camera, by hand
  garden:
    detect:
      enabled: no  # off for the winter
    ffmpeg:
      inputs:
        - path: rtsp://admin:pw@10.0.0.9/live
          roles: [detect]
  # trailing words about cameras
detectors: {cpu1: {type: cpu}}
"""
FRIGATE_DOOR = block(FRIGATE_COMMENTED, "  door:", "  # the")


def test_frigate_write_keeps_comments_around_a_changed_or_removed_camera():
    read = content.frigate_read(FRIGATE_COMMENTED)
    garden = yaml.safe_load(read)["cameras"]["garden"]  # `no`: a string (1.2)
    assert garden == {"detect": {"enabled": content.MARKER}, "ffmpeg": {"inputs": content.MARKER}}

    def roles(d):
        d["cameras"]["door"]["ffmpeg"]["inputs"][0]["roles"] = ["record", "detect"]

    out, why = content.frigate_write(homecraft(read, roles), FRIGATE_COMMENTED)
    door = yaml.safe_load(read)["cameras"]["door"]
    door["ffmpeg"]["inputs"][0]["roles"] = ["record", "detect"]
    inputs = block(FRIGATE_COMMENTED, "      inputs:", "  # the")
    assert (out, why) == (
        FRIGATE_COMMENTED.replace(
            inputs, "".join(content._block("inputs", door["ffmpeg"]["inputs"], 6))
        ),
        None,
    )

    out, why = content.frigate_write(
        homecraft(read, lambda d: d["cameras"].pop("door")), FRIGATE_COMMENTED
    )
    assert (out, why) == (FRIGATE_COMMENTED.replace(FRIGATE_DOOR, ""), None)
    # the user's camera (enabled: no) is never removed
    out, why = content.frigate_write(
        homecraft(read, lambda d: d["cameras"].pop("garden")), FRIGATE_COMMENTED
    )
    assert (out, why) == (FRIGATE_COMMENTED, None)
    # a new camera right after the last one, before the comment after it
    porch = content._block("porch", door, 2)
    out, why = content.frigate_write(
        homecraft(read, lambda d: d["cameras"].__setitem__("porch", door)), FRIGATE_COMMENTED
    )
    assert (out, why) == (
        FRIGATE_COMMENTED.replace("  # trailing", "".join(porch) + "  # trailing"),
        None,
    )


def test_removing_the_last_camera_leaves_valid_yaml_and_its_comment():
    current = "mqtt: {enabled: false}\ncameras:  # mine\n  # ours\n" + CAMERA + "# end\n"
    out, why = content.frigate_write(b"cameras: {}\n", current)
    assert (out, why) == ("mqtt: {enabled: false}\ncameras: {} # mine\n  # ours\n# end\n", None)
    assert YAML(typ="safe").load(out) == {"mqtt": {"enabled": False}, "cameras": {}}
    # and back: `{}` goes, the camera follows the line
    out, why = content.frigate_write(homecraft(content.frigate_read(current)), out)
    assert (out, why) == (
        "mqtt: {enabled: false}\ncameras: # mine\n"
        + "".join(content._block("door", yaml.safe_load(CAMERA)["door"], 2))
        + "  # ours\n# end\n",
        None,
    )


def test_one_yaml_dialect():
    yes = FRIGATE_COMMENTED.replace("[detect]  # ours", "[detect]\n    objects: {track: [yes]}")
    data = YAML(typ="safe").load(content.frigate_read(yes))  # as Homecraft reads it
    assert data["cameras"]["door"]["objects"] == {"track": ["yes"]}  # a string, as Frigate reads it
    assert content.check_frigate_config(yes.encode(), yes) is None


def test_a_config_of_comments_only_is_empty():
    assert content.go2rtc_read("# nothing yet\n") == ""
    assert content.frigate_read("---\n") == ""
    out, why = content.go2rtc_write(b"webrtc: {listen: ':1'}\n", "# nothing yet")
    assert (out, why) == ("# nothing yet\nwebrtc:\n  listen: :1\n", None)


@pytest.mark.parametrize(
    ("fn", "current"),
    [
        (content.frigate_write, "cameras: {door: {}}\n"),  # a flow map
        (content.go2rtc_write, "a: 1\na: 2\nwebrtc: {}\n"),  # a duplicate key
        (content.go2rtc_write, "<<: {a: 1}\nwebrtc: {}\n"),  # no key it can read
    ],
)
def test_a_text_it_cannot_read_by_lines_is_refused(fn, current):
    body = b"cameras: {}\n" if fn is content.frigate_write else b"webrtc: {listen: ':1'}\n"
    assert fn(body, current)[0] is None


def test_first_setup_mqtt_off_and_a_camera_before_it():
    current = (
        "cameras:\n  user:\n    ffmpeg: {inputs: [{path: rtsp://u:p@h/s, roles: [detect]}]}\n"
        "mqtt:\n  host: core-mosquitto\n  password: s\n"
    )
    door = yaml.safe_load(CAMERA)["door"]
    read = content.frigate_read(current)

    def setup(d):
        d["mqtt"] = {"enabled": False}
        d["cameras"]["door"] = door

    out, why = content.frigate_write(homecraft(read, setup), current)
    assert (out, why) == (
        current.split("mqtt:")[0]
        + "".join(content._block("door", door, 2))
        + "mqtt:\n  enabled: false\n",
        None,
    )


@pytest.mark.parametrize(
    "current",
    [
        "# ports >1024\nwebrtc:\n  listen: ':8555'  # lan ->\n  # > not a scalar\n",
        "%YAML 1.2\n---\nwebrtc:\n  listen: ':8555'\n...\n",
        "streams:\n- x\n- y\nwebrtc:\n  listen: ':8555'\n",  # an indentless list
    ],
)
def test_lines_that_only_look_odd_are_writable(current):
    out, why = content.go2rtc_write(b"webrtc: {listen: ':1'}\n", current)
    assert why is None and content._live(out) == {
        **content._live(current),
        "webrtc": {"listen": ":1"},
    }
    assert out == current.replace("':8555'  # lan ->", ":1").replace("':8555'", ":1")


@pytest.mark.parametrize("null", ["~", "null", "{}  # none yet", "~  # none yet"])
def test_cameras_null_is_empty(null):
    current = f"mqtt: {{enabled: false}}\ncameras: {null}\n"
    door = yaml.safe_load(CAMERA)["door"]
    out, why = content.frigate_write(
        homecraft(
            content.frigate_read(current), lambda d: d.__setitem__("cameras", {"door": door})
        ),
        current,
    )
    comment = " # none yet" if "#" in null else ""
    assert (out, why) == (
        f"mqtt: {{enabled: false}}\ncameras:{comment}\n" + "".join(content._block("door", door, 2)),
        None,
    )


# A camera Homecraft added, then tuned in Frigate's UI (#67): zones, masks and
# motion tuning are the user's and survive every write.
TUNED = """\
mqtt:
  enabled: false
cameras:
  door:  # ours, tuned in Frigate
    ffmpeg:
      hwaccel_args: preset-vaapi
      inputs:
        - path: rtsp://172.30.32.1:8554/door
          roles: [record, detect]
    detect:
      enabled: true
      width: 640
      height: 360
      fps: 5
    motion:
      threshold: 40
      mask: 0.1,0.1,0.2,0.1,0.2,0.2
    zones:
      steps:  # by the door
        coordinates: 0.1,0.5,0.4,0.5,0.4,0.9
    objects:
      track: [person, car]
    record:
      enabled: true
      motion:
        days: 7  # a week
      alerts:
        retain:
          days: 14
  garden:
    ffmpeg:
      inputs:
        - path: rtsp://admin:pw3@10.0.0.9/live
          roles: [detect]
"""
TUNED_DOOR = block(TUNED, "  door:", "  garden:")


def test_frigate_read_is_the_managed_leaves_only():
    read = content.frigate_read(TUNED)
    leaks = ("hwaccel", "threshold", "mask", "zones", "steps", "coordinates", "pw3", "#")
    assert not [s for s in leaks if s in read]
    assert yaml.safe_load(read)["cameras"] == {
        "door": {
            "ffmpeg": {
                "inputs": [{"path": "rtsp://172.30.32.1:8554/door", "roles": ["record", "detect"]}]
            },
            "detect": {"enabled": True, "width": 640, "height": 360, "fps": 5},
            "objects": {"track": ["person", "car"]},
            "record": {"enabled": True, "motion": {"days": 7}, "alerts": {"retain": {"days": 14}}},
        },
        "garden": {"ffmpeg": {"inputs": content.MARKER}},  # a password: this leaf only
    }
    assert yaml.safe_load(content.frigate_read("cameras:\n  x: {zones: {}}\n  y:\n")) == {
        "cameras": {"x": {}, "y": {}}
    }


def tuned(change) -> tuple[str | None, str | None]:
    return content.frigate_write(homecraft(content.frigate_read(TUNED), change), TUNED)


def door(d):
    return d["cameras"]["door"]


def test_frigate_write_changes_a_leaf_and_keeps_zones_masks_and_comments():
    out, why = tuned(lambda d: door(d)["record"]["motion"].update(days=3))
    assert (out, why) == (TUNED.replace("days: 7  # a week", "days: 3"), None)


def test_frigate_write_adds_continuous_recording_at_zero_days():
    out, why = tuned(lambda d: door(d)["record"].update(continuous={"days": 0}))
    added = "          days: 14\n      continuous:\n        days: 0\n"
    assert (out, why) == (TUNED.replace("          days: 14\n", added), None)
    # and a missing mapping on the way: detections.retain.days
    out, why = tuned(lambda d: door(d)["record"].update(detections={"retain": {"days": 2}}))
    added = "          days: 14\n      detections:\n        retain:\n          days: 2\n"
    assert (out, why) == (TUNED.replace("          days: 14\n", added), None)


def test_frigate_write_a_substream_for_detect():
    inputs = yaml.safe_load(RECORD_DETECT.replace("        -", "-").replace("          r", "  r"))
    out, why = tuned(lambda d: door(d)["ffmpeg"].update(inputs=inputs))
    assert why is None
    old = block(TUNED, "      inputs:", "    detect:")
    assert out == TUNED.replace(old, "".join(content._block("inputs", inputs, 6)))
    assert "hwaccel_args: preset-vaapi" in out


@pytest.mark.parametrize(
    "roles",
    [[["detect"], ["detect"]], [["record"], ["record"]], [["record"]], [["record", "detect"], []]],
)
def test_frigate_write_refuses_roles_frigate_refuses(roles):
    inputs = [{"path": f"rtsp://172.30.32.1:8554/s{i}", "roles": r} for i, r in enumerate(roles)]
    out, why = tuned(lambda d: door(d)["ffmpeg"].update(inputs=inputs))
    assert (out, why) == (None, "kamera door.ffmpeg.inputs")


def test_frigate_write_keeps_the_users_leaf_behind_its_marker():
    def garden(d):
        d["cameras"]["garden"]["record"] = {"enabled": True}

    out, why = tuned(garden)
    assert (out, why) == (TUNED + "    record:\n      enabled: true\n", None)


def test_frigate_write_left_out_camera_removed_disabled_or_kept():
    # the restream with the user's zones and masks: disabled, all else kept
    out, why = tuned(lambda d: d["cameras"].pop("door"))
    disabled = TUNED.replace("          days: 14\n", "          days: 14\n    enabled: false\n")
    assert (out, why) == (disabled, None)
    assert content.frigate_write(b"cameras: {garden: {}}\n", disabled) == (disabled, None)
    # nothing but managed leaves: removed
    bare = TUNED.replace(block(TUNED, "      hwaccel_args", "      inputs"), "").replace(
        block(TUNED, "    motion:", "    objects:"), ""
    )
    out, why = content.frigate_write(b"cameras: {garden: {}}\n", bare)
    assert (out, why) == (bare.replace(block(bare, "  door:", "  garden:"), ""), None)
    # the user's own input: untouched
    out, why = tuned(lambda d: d["cameras"].pop("garden"))
    assert (out, why) == (TUNED, None)


def test_frigate_write_never_takes_a_users_camera_over():
    restream = [{"path": "rtsp://172.30.32.1:8554/garden", "roles": ["detect"]}]
    out, why = tuned(lambda d: d["cameras"]["garden"]["ffmpeg"].update(inputs=restream))
    assert (out, why) == (None, "kamera garden: vstupy kamery uživatele Homecraft nepřebírá")
    no_inputs = "cameras:\n  garden:\n    detect:\n      fps: 5\n"
    body = yaml.safe_dump({"cameras": {"garden": {"ffmpeg": {"inputs": restream}}}}).encode()
    assert content.frigate_write(body, no_inputs) == (
        None,
        "kamera garden: vstupy kamery uživatele Homecraft nepřebírá",
    )
    # so it never becomes Homecraft's: left out, it stays
    assert content.frigate_write(b"cameras: {}\n", TUNED.replace(TUNED_DOOR, "")) == (
        TUNED.replace(TUNED_DOOR, ""),
        None,
    )


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (
            "cameras:\n  door:\n    ffmpeg:\n      inputs: [__hfb_redacted__]\n",
            "__hfb_redacted__ v kamera door.ffmpeg.inputs",
        ),
        (
            "cameras:\n  door:\n    objects: {track: [person, __hfb_redacted__]}\n",
            "__hfb_redacted__ v kamera door.objects.track",
        ),
        ("cameras:\n  x__hfb_redacted__: {}\n", "__hfb_redacted__ v cameras"),
        ("cameras:\n  door:\n    record:\n", "kamera door.record"),  # a null on the way
        ("cameras:\n  door:\n    record: {motion: null}\n", "kamera door.record.motion"),
        (
            "cameras:\n  door:\n    record: {alerts: {retain: ~}}\n",
            "kamera door.record.alerts.retain",
        ),
    ],
)
def test_frigate_write_refuses_a_marker_or_null_in_homecrafts_values(body, why):
    assert content.frigate_write(body.encode(), TUNED) == (None, why)


def test_a_block_scalar_elsewhere_in_the_camera_is_fine():
    current = TUNED.replace("    objects:\n      track: [person, car]\n", "").replace(
        "    record:\n",
        "    genai:\n      prompt: |\n        Who is at the door?\n\n        # not a comment\n"
        "    record:\n",
    )
    out, why = content.frigate_write(
        homecraft(
            content.frigate_read(current), lambda d: door(d).update(objects={"track": ["cat"]})
        ),
        current,
    )
    assert (out, why) == (
        current.replace(
            "          days: 14\n",
            "          days: 14\n    objects:\n      track:\n        - cat\n",
        ),
        None,
    )


def test_frigate_echo_of_a_tuned_camera_is_byte_for_byte():
    assert tuned(lambda d: None) == (TUNED, None)
    assert content.frigate_write(b"cameras: {door: {}}\n", TUNED) == (
        TUNED,
        None,
    )  # a leaf left out


@pytest.mark.parametrize(
    ("current", "change"),
    [
        (LEAKY_FRIGATE + CAMERA, lambda d: door(d)["detect"].update(fps=6)),  # a flow map
        (
            TUNED.replace("fps: 5", "fps: &f 5").replace(
                "    objects:", "    other: *f\n    objects:"
            ),
            lambda d: door(d)["detect"].update(fps=6),
        ),  # an anchor in the leaf it changes: the parse check refuses
        (
            TUNED.replace("          days: 14\n", "          days: 14\n      x: |+\n        a\n\n"),
            lambda d: door(d)["record"].update(continuous={"days": 1}),
        ),  # right after a block scalar that keeps its trailing lines
        (
            TUNED.replace(
                "      enabled: true\n      motion",
                "      enabled: true\n      enabled: true\n      motion",
            ),
            lambda d: door(d)["record"].update(enabled=False),
        ),  # a duplicate key
        (
            TUNED.replace("    record:\n", "    record: &r\n"),
            lambda d: door(d)["record"].update(enabled=False),
        ),  # an anchor on the way
        (
            MERGE_KEY_FRIGATE,
            lambda d: d["cameras"]["porch"]["ffmpeg"]["inputs"][0].update(
                roles=["record", "detect"]
            ),
        ),  # a merge key: no line holds porch's ffmpeg
    ],
)
def test_frigate_write_refuses_a_shape_it_cannot_splice(current, change):
    read = content.frigate_read(current) or content.frigate_read(TUNED)  # a duplicate: no read
    out, why = content.frigate_write(homecraft(read, change), current)
    assert out is None and why


@pytest.mark.parametrize("empty", ["", " {}", " ~"])
def test_frigate_write_fills_an_empty_mapping_on_the_way(empty):
    current = TUNED.replace(
        "    objects:\n      track: [person, car]\n", f"    objects:{empty}  # later\n"
    )
    out, why = content.frigate_write(
        homecraft(
            content.frigate_read(current), lambda d: door(d).update(objects={"track": ["cat"]})
        ),
        current,
    )
    assert (out, why) == (
        TUNED.replace("      track: [person, car]\n", "      track:\n        - cat\n").replace(
            "    objects:\n", f"    objects:{' ' if empty else '  '}# later\n"
        ),
        None,
    )


GENAI = "    genai:\n      prompt: |\n        Who is at the door?\n\n        Be brief.\n"


def test_frigate_write_inserts_after_a_block_scalar_it_cannot_extend():
    # a new camera after a camera ending with a block scalar
    current = TUNED.split("  garden:")[0] + GENAI  # door ends with genai.prompt
    new = yaml.safe_load(CAMERA)["door"]
    out, why = content.frigate_write(
        homecraft(content.frigate_read(current), lambda d: d["cameras"].__setitem__("porch", new)),
        current,
    )
    assert (out, why) == (current + "".join(content._block("porch", new, 2)), None)
    # `enabled: false` into that camera, left out
    out, why = content.frigate_write(b"cameras: {}\n", current)
    assert (out, why) == (current + "    enabled: false\n", None)
    # mqtt after a top-level block scalar at the end of the file
    current = "cameras: {}\nnote: |\n  hi\n"
    out, why = content.frigate_write(b"mqtt: {enabled: false}\n", current)
    assert (out, why) == (current + "mqtt:\n  enabled: false\n", None)
    # inside its body (a line only like a comment ends the entry): refused
    tail = TUNED.split("  garden:")[0] + GENAI + "        # not a comment\n"
    assert content.frigate_write(b"cameras: {}\n", tail) == (None, content._SHAPE)
    # `|+` keeps its trailing lines: refused
    assert content.frigate_write(b"mqtt: {enabled: false}\n", current.replace("|", "|+"))[0] is None
    # as indented as its content: refused
    sp = content._Splice("a: |\n  x\n")
    with pytest.raises(content._Refused):
        sp.insert(2, ["  b: 1\n"])


def test_frigate_left_out_camera_with_a_users_value_is_disabled_not_removed():
    bare = (
        "cameras:\n  door:\n    ffmpeg:\n      inputs:\n"
        "        - path: rtsp://172.30.32.1:8554/door\n          roles: [detect]\n"
        "    detect:\n      fps: 60\n"
    )  # nothing but managed leaves, fps the user's
    assert content.frigate_write(b"cameras: {}\n", bare) == (bare + "    enabled: false\n", None)
    ok = bare.replace("60", "5")
    assert content.frigate_write(b"cameras: {}\n", ok) == ("cameras: {}\n", None)


@pytest.mark.parametrize("name", ["1", "true", "1.5", "~", "[a]"])
def test_a_camera_name_that_is_not_text_is_refused(name):
    current = (
        f"cameras:\n  {name}:\n    ffmpeg: {{inputs: [{{path: rtsp://h/s, roles: [detect]}}]}}\n"
    )
    with pytest.raises(content.OpError) as e:
        content.frigate_read(current)
    assert (e.value.code, e.value.message) == (
        "refused_content",
        "Frigate: jméno kamery musí být text",
    )
    assert content.frigate_write(b"cameras: {}\n", current) == (
        None,
        "jméno kamery, které není text",
    )
    assert content.frigate_write(f"cameras:\n  {name}: {{}}\n".encode(), "cameras: {}\n") == (
        None,
        "jméno kamery, které není text",
    )
