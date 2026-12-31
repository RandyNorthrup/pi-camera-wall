"""The setup page, over real HTTP, with everything sealed."""

import json
import os
from pathlib import Path
import shutil
import subprocess

from conftest import Phone, wait
import fake
import pytest

from camera_wall import network, server
from camera_wall.seal import Door
from camera_wall.settings import Camera, Settings, split_host, split_link


def test_the_page_and_its_parts(phone):
    for path in server.FILES:
        code, content, headers = phone.http("GET", path)
        assert code == 200 and len(content) > 300 and headers["X-Content-Type-Options"] == "nosniff" and "default-src 'self'" in headers["Content-Security-Policy"]
    html = phone.http("GET", "/")[1].decode()
    assert "<script>" not in html and " style=" not in html and " onclick=" not in html
    for path in "/../settings.py", "/settings.json", "/api/do", "/wall.py":
        assert phone.http("GET", path)[0] == 404, "Pi Home answers like this as well, and the page follows it"
    assert set(json.loads(phone.http("GET", "/api/hello")[1])) == {"key", "ready", "shown", "picture"}, "nothing about cameras before the code"


def test_the_page_leads_to_the_picture_of_pi_home(phone, monkeypatch):
    monkeypatch.delenv("PI_HOME_WATCH_PAGE", raising=False)
    assert json.loads(phone.http("GET", "/api/hello")[1])["picture"] == ""
    monkeypatch.setenv("PI_HOME_WATCH_PAGE", ":8082/")
    assert json.loads(phone.http("GET", "/api/hello")[1])["picture"] == ":8082/"
    html = phone.http("GET", "/")[1].decode()
    assert html.index('id="picture"') < html.index("<main"), "it is the first thing on the page"


def test_from_nothing_to_the_wall(phone, console, monkeypatch):
    monkeypatch.setenv("CAMERA_WALL_FIND", f"127.0.0.1:{console.find()}")
    monkeypatch.setenv("CAMERA_WALL_FIND_HTTPS", str(console.port))
    assert phone.enter(phone.door.code.lower()) == 200
    assert phone.ask("state")["console"] is None
    assert phone.ask("join", key=fake.KEY) == "Choose the console first."
    found = phone.ask("find")
    assert found == [{"name": "Front Office é", "host": console.host}]
    met = phone.ask("meet", host=found[0]["host"])
    assert met["pin"].replace(":", "").lower() == console.pin
    assert "does not look like a key" in phone.ask("join", key="a b")
    assert "does not accept this key" in phone.ask("join", key="another-key-12345")
    assert phone.kept.console is None, "a wrong key is not kept"
    assert phone.ask("join", key=f"  {fake.KEY}\n") == {"cameras": 3}
    wait(lambda: all(camera["state"] == "live" for camera in phone.ask("state")["cameras"]))
    state = phone.ask("state")
    assert state["console"]["name"] == "Front Office" and state["console"]["version"] == "7.3.70" and state["cameras"][0]["facts"] == "640 × 360, H.264"
    kept = Settings()
    assert kept.console.key == fake.KEY and kept.console.video_pin == console.pin and [camera.on for camera in kept.cameras] == [True] * 3


def test_secrets_never_come_back(phone, console):
    phone.enter(phone.door.code)
    phone.ask("meet", host=console.host)
    answers = [phone.ask("join", key=fake.KEY)]
    console.cameras[0].tokens["low"] = "/token-of-a-link"
    answers.append(phone.ask("link", name="Yard", link=f"rtsps://127.0.0.1:{console.video_port}/token-of-a-link"))
    wait(lambda: any(camera["link"] and camera["state"] == "live" for camera in phone.ask("state")["cameras"]))
    answers += [phone.ask("state"), phone.ask("find"), phone.ask("meet", host=console.host), phone.ask("look", names=False)]
    text = json.dumps(answers)
    assert fake.KEY not in text and "token" not in text and "rtsp" not in text
    if os.name == "posix":
        assert phone.kept.path.stat().st_mode & 0o777 == 0o600
    assert [file.name for file in phone.kept.path.parent.glob("settings*")] == ["settings.json"]


def test_only_who_sees_the_tv(phone):
    door = phone.door
    first = door.code
    for _ in range(5):
        assert phone.enter("AAAAAA") == 403
    assert door.code != first, "after some wrong ones there is a new code"
    assert phone.enter(first) == 403 and phone.http("POST", "/api/do", {"session": "x", "sealed": "eA=="})[0] == 403
    door.always = False
    assert phone.enter(door.code) == 403, "a code that the TV does not show is worth nothing"
    assert phone.http("POST", "/api/code", {})[0] == 200 and door.visible
    shown = door.code
    assert phone.enter(shown) == 200 and not door.visible, "it disappears from the TV"
    assert Phone(phone.page).enter(shown) == 403, "and is good for one page"
    phone.http("POST", "/api/code", {})
    assert not door.visible, "nobody can fill the TV with codes"


def test_messages_cannot_be_repeated_or_read(phone):
    phone.enter(phone.door.code)
    phone.count = 1
    message = phone.seal("state", 1)
    assert phone.http("POST", "/api/do", message)[0] == 200
    assert phone.http("POST", "/api/do", message)[0] == 403
    changed = {**phone.seal("forget", 9), "sealed": phone.seal("forget", 9)["sealed"][:-8] + "AAAAAAA="}
    assert phone.http("POST", "/api/do", changed)[0] == 403
    other = Phone(phone.page)
    other.enter(phone.door.code)
    other.session = phone.session
    assert phone.http("POST", "/api/do", other.seal("state", 10))[0] == 403, "the secret of another page"


@pytest.mark.parametrize("body", [b"", b"{", b"[]", b"5", b'{"key": 5, "sealed": null}', b'{"key": "AAAA", "sealed": "AAAA"}', b'{"session": [], "sealed": ""}', b'{"session": {}, "sealed": 1}'])
def test_nonsense(phone, body):
    for path in "/api/enter", "/api/do", "/api/other":
        assert phone.http("POST", path, body)[0] in (400, 403, 404)
    assert phone.http("GET", "/api/hello")[0] == 200


def test_other_websites_cannot_ask(phone):
    assert phone.http("POST", "/api/code", {}, [("Content-Type", "text/plain")])[0] == 403
    assert phone.http("POST", "/api/code", b"x" * 30000)[0] == 413


def test_nonsense_with_the_code(phone, console):
    phone.enter(phone.door.code)
    for what in "act", "settings", "__class__", "", 5, None:
        assert phone.ask(what) == "That is not possible."
    for what, data in (("cameras", {"cameras": 5}), ("cameras", {"cameras": [5]}), ("cameras", {"cameras": [{"id": []}]}), ("point", {"id": ["x"]}), ("point", {})):
        assert isinstance(phone.ask(what, **data), str)
    for host in "", "a b", "http://", "x:y", "192.168.1.1:99999", "$(ls)":
        assert "not an address" in phone.ask("meet", host=host)
    assert "Nobody answers" in phone.ask("meet", host="127.0.0.1:9")
    assert "no local interface" in (phone.ask("meet", host=f"127.0.0.1:{console.port}") and setattr(console, "version", None) or _old(phone, console))
    phone.ask("look", layout="round", names="yes", turn=True, stay=10 ** 9)
    assert phone.kept.look == Settings().look
    for link in "", "http://a/b", "rtsp://", "rtsps://a b/c", "file:///etc/passwd", "rtsp://a:b:c/d":
        assert "not a link" in phone.ask("link", name="x", link=link)
    assert "name" in phone.ask("link", name="", link="rtsp://127.0.0.1/x")
    assert phone.ask("unlink", id=None) == {} and phone.ask("home") == "There is no home screen."


def _old(phone, console):
    """A console without the interface answers everything with its web page."""
    from camera_wall import protect
    base, protect.BASE = protect.BASE, "/elsewhere"
    try:
        return phone.ask("join", key=fake.KEY)
    finally:
        protect.BASE = base


def test_order_look_and_pointing(phone, console):
    phone.enter(phone.door.code)
    phone.ask("meet", host=console.host)
    phone.ask("join", key=fake.KEY)
    one, two, three = (camera.id for camera in console.cameras)
    phone.ask("cameras", cameras=[{"id": three, "on": True}, {"id": "gone", "on": True}, {"id": one, "on": False}])
    assert [(camera["id"], camera["on"]) for camera in phone.ask("state")["cameras"]] == [(three, True), (one, False), (two, True)]
    phone.ask("look", layout="large", names=False, attention="person", stay=60)
    assert Settings().look == {"layout": "large", "names": False, "turn": 15, "attention": "person", "stay": 60}
    phone.kept.fit, phone.kept.fine = 4, False
    phone.ask("look", turn=30)
    assert phone.ask("state")["page"] == 4, "what has been measured stays"
    assert phone.ask("more") == {} and phone.ask("state")["page"] == 0 and phone.kept.fine
    assert phone.ask("point", id=one) == {}
    wait(lambda: phone.keeper.guest and phone.keeper.guest.stream and phone.keeper.guest.stream.live)
    assert phone.keeper.pointed == one, "also one that does not belong to the wall"


def test_a_new_certificate_has_to_be_confirmed(phone, console):
    phone.enter(phone.door.code)
    phone.ask("meet", host=console.host)
    phone.ask("join", key=fake.KEY)
    assert phone.ask("trust") == "There is nothing to confirm."
    wait(lambda: all(camera["state"] == "live" for camera in phone.ask("state")["cameras"]))
    console.restart(new_certificate=True)
    wait(lambda: phone.ask("state")["trouble"] == "changed")
    assert phone.ask("state")["found"].replace(":", "").lower() == console.pin
    assert phone.ask("trust") == {}
    wait(lambda: all(camera["state"] == "live" for camera in phone.ask("state")["cameras"]), 25)
    assert phone.kept.console.pin == phone.kept.console.video_pin == console.pin


def test_forgetting(phone, console):
    phone.enter(phone.door.code)
    phone.ask("meet", host=console.host)
    phone.ask("join", key=fake.KEY)
    phone.ask("link", name="Yard", link="rtsp://127.0.0.1:9/x")
    phone.ask("forget")
    text = phone.kept.path.read_text(encoding="utf-8")
    assert fake.KEY not in text and [camera.name for camera in Settings().cameras] == ["Yard"]


def test_a_phone_that_joins_the_wifi_gets_the_page(phone, monkeypatch):
    monkeypatch.setattr(network, "is_here", lambda own: own == "192.168.4.1")
    network.HOTSPOT.write_text('{"ap_enabled": true, "ssid": "TestNet", "portal_url": "http://192.168.4.1"}', encoding="utf-8")
    code, _, headers = phone.http("GET", "/generate_204")
    assert (code, headers["Location"]) == (302, "http://192.168.4.1/")
    assert phone.http("GET", "/hotspot-detect.html")[0] == 302
    phone.http("GET", "/")
    assert b"Success" in phone.http("GET", "/hotspot-detect.html")[1]


def test_the_page_only_uses_the_address_that_it_has_come_from(phone):
    for path in "/", "/wall.js", "/wall.css":
        text = phone.http("GET", path)[1].decode()
        assert "http://" not in text.replace("http://www.w3.org", ""), path


@pytest.mark.skipif(not shutil.which("node"), reason="no JavaScript here")
def test_the_browser_speaks_the_same_language(tmp_path):
    """The library in the page and the one of Python have to understand each other."""
    door = Door()
    door.always = True
    page = Path(server.__file__).parent / "web"
    code = (page / "wall.js").read_text(encoding="utf-8")
    parts = code[code.index("const toText"):code.index("let line")] + code[code.index("function seal"):code.index("const remember")]
    script = tmp_path / "try.js"
    script.write_text(f"""const nacl = require({json.dumps(str(page / 'nacl.js'))}); {parts}
const own = nacl.box.keyPair(), shared = nacl.box.before(toBytes({json.dumps(door.public)}), own.secretKey);
console.log(JSON.stringify({{ key: toText(own.publicKey), secret: toText(shared), sealed: seal(shared, {{ code: {json.dumps(door.code)} }}) }}));
if (process.argv[2]) console.log(JSON.stringify(unseal(toBytes(process.argv[3]), process.argv[2])));""", encoding="utf-8")
    data = json.loads(subprocess.run(["node", script], capture_output=True, text=True, check=True).stdout)
    answer = door.enter(data)
    back = subprocess.run(["node", script, answer["sealed"], data["secret"]], capture_output=True, text=True, check=True).stdout.splitlines()[1]
    assert json.loads(back) == {"ok": True}


# -- the settings -------------------------------------------------------------------------------------
def test_damaged_settings_leave_the_rest_alone(tmp_path):
    path = tmp_path / "settings.json"
    good = Settings(path)
    good.cameras = [Camera("a", "Yard")]
    good.save()
    data = json.loads(path.read_text(encoding="utf-8"))
    for console in 5, {}, {"host": 1}, {"host": "a", "port": "x", "pin": "0" * 64, "key": "k"}, {"host": "a", "port": 1, "pin": "", "key": "k"}:
        path.write_text(json.dumps({**data, "console": console, "cameras": [*data["cameras"], 5, {"id": 1}], "look": [5], "fit": "x"}), encoding="utf-8")
        again = Settings(path)
        assert again.console is None and [camera.name for camera in again.cameras] == ["Yard"] and again.look == good.look and again.fit == 0
    for text in "", "[]", "\x00", "{":
        path.write_text(text, encoding="utf-8")
        assert not Settings(path).ready


def test_a_power_cut_never_leaves_a_copy_of_the_key_for_long(tmp_path):
    path = tmp_path / "settings.json"
    for name in "settings.json.0a1b2c3d", "settings.json.new", "settings.json.mine", "other.json.0a1b2c3d":
        (tmp_path / name).write_text(fake.KEY, encoding="utf-8")
    again = Settings(path)
    assert not (tmp_path / "settings.json.0a1b2c3d").exists(), "from an earlier version"
    again.save()
    assert sorted(file.name for file in tmp_path.iterdir()) == ["other.json.0a1b2c3d", "settings.json", "settings.json.mine"]


@pytest.mark.parametrize("text, host", [("192.168.1.1", ("192.168.1.1", 443)), (" https://Unifi.local/ ", ("unifi.local", 443)), ("10.0.0.1:8443", ("10.0.0.1", 8443)), ("[fe80::1]", ("fe80::1", 443))])
def test_addresses_as_people_type_them(text, host):
    assert split_host(text) == host


def test_links():
    assert split_link("rtsps://192.168.1.1:7441/abc?enableSrtp") == ("rtsps", "192.168.1.1", 7441, "/abc")
    assert split_link(" rtsp://me:pass@10.0.0.9/live?channel=1&enableSrtp ") == ("rtsp", "10.0.0.9", 554, "/live?channel=1")


def test_the_clock(monkeypatch, tmp_path):
    monkeypatch.setattr(network, "_ahead", None)
    monkeypatch.setattr(network.sys, "platform", "linux")
    monkeypatch.setattr(network, "SYNCED", tmp_path)
    assert network.clock()
    monkeypatch.setattr(network, "SYNCED", tmp_path / "missing")
    assert network.clock() == "", "a wrong time is worse than none"
    network.set_clock(1_800_000_000_000)
    assert network.clock() == "8:00" and network.clock(600) == "7:50"
