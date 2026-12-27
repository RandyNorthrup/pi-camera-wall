"""Where the setup page is, whatever the Raspberry Pi is connected to. No test needs a network, and none of the addresses is real."""

import json
import socket
import sys
import threading
import time

from conftest import wait
import pytest

from camera_wall import network
from camera_wall.network import Lookout, Now, address, look

HOTSPOT = {"ssid": "TestNet", "password": "example-password", "portal_url": "http://192.168.4.1", "ap_enabled": True}
FACTS = {"ssid": "Pi Home", "password": "EXAMPLE234", "portal_url": "http://192.168.4.1", "ap_enabled": True, "addresses": ["http://192.168.1.20", "http://10.0.0.2"], "wifi": "Home"}


class Computer:
    """The addresses that this computer has, and what the file about the network says."""

    def __init__(self, file):
        self.file, self.has, self.leads, self.off = file, set(), {}, set()  # leads: {target: own address}. off: addresses at a link that is down

    def write(self, facts, **more):
        self.file.write_text(json.dumps(facts | more), encoding="utf-8")


@pytest.fixture()
def computer(monkeypatch):
    """Without any network and without Pi Home."""
    computer = Computer(network.HOTSPOT)
    monkeypatch.setattr(network, "is_here", lambda own: own in computer.has)
    monkeypatch.setattr(network, "_own", lambda target: computer.leads.get(target, ""))
    monkeypatch.setattr(network, "links", lambda: {own: own not in computer.off for own in computer.has})
    return computer


@pytest.fixture()
def managed(computer, monkeypatch, tmp_path):
    """With Pi Home, which has not said anything yet. The file of an old hotspot is still there."""
    computer.write(HOTSPOT, ssid="Old")
    computer.file = tmp_path / "told.json"
    monkeypatch.setenv("PI_HOME_NETWORK", str(computer.file))
    return computer


INTERNET = "192.0.2.1"


# -- what is asked of the system -------------------------------------------------------------------
def test_which_addresses_are_here():
    assert network.is_here("127.0.0.1") and not network.is_here("192.0.2.1")
    assert not network.is_here("") and not network.is_here("not..a name")


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux tells")
def test_linux_tells_whether_a_link_is_up(monkeypatch, tmp_path):
    assert network.links()["127.0.0.1"]
    for _, name in socket.if_nameindex():
        (tmp_path / name).mkdir()
        (tmp_path / name / "operstate").write_text("down\n", encoding="ascii")
    monkeypatch.setattr(network, "LINKS", tmp_path)
    assert not network.links()["127.0.0.1"] and not network.works("127.0.0.1")


# -- without Pi Home -------------------------------------------------------------------------------
def test_without_any_network_there_is_no_address(computer):
    computer.write(HOTSPOT)
    assert look() == Now() and look().ways == []


def test_the_way_to_the_console_comes_first(computer):
    computer.has, computer.leads = {"192.168.1.20", "10.0.0.2"}, {INTERNET: "192.168.1.20", "10.0.0.1": "10.0.0.2"}
    assert look().lan == ("192.168.1.20:8080",) and look("10.0.0.1").lan == ("10.0.0.2:8080", "192.168.1.20:8080")
    assert look("10.0.0.1").ways == ["10.0.0.2:8080"], "one is enough for phones"


def test_a_hotspot_that_is_off_is_not_offered_although_its_file_stays(computer):
    computer.write(HOTSPOT)
    computer.has, computer.leads = {"192.168.1.20"}, {INTERNET: "192.168.1.20"}
    assert look() == Now(("192.168.1.20:8080",))
    computer.has, computer.off = {"192.168.1.20", "192.168.4.1"}, {"192.168.4.1"}
    assert look() == Now(("192.168.1.20:8080",)), "the setup script leaves its address behind"
    computer.off = set()
    assert look() == Now(("192.168.1.20:8080",), "", "192.168.4.1", "TestNet", "example-password")
    computer.leads = {INTERNET: "192.168.4.1"}
    assert look().ways == ["192.168.4.1"], "the hotspot is not another network"


def test_a_cable_that_has_been_pulled_out_leads_nowhere(computer):
    computer.has, computer.leads, computer.off = {"192.168.1.20"}, {INTERNET: "192.168.1.20"}, {"192.168.1.20"}
    assert look() == Now()


# -- with Pi Home ------------------------------------------------------------------------------------
def test_pi_home_tells_about_the_network(managed):
    managed.has = {"192.168.4.1", "192.168.1.20", "10.0.0.2"}
    assert look() == Now(), "Pi Home knows nothing yet, and the old file does not count"
    managed.write(FACTS)
    assert look() == Now(("192.168.1.20", "10.0.0.2"), "Home", "192.168.4.1", "Pi Home", "EXAMPLE234") and look().ways == ["192.168.1.20", "192.168.4.1"]
    managed.write(FACTS, ap_enabled=False)
    assert look() == Now(("192.168.1.20", "10.0.0.2"), "Home")
    managed.write(FACTS, addresses=[], wifi="")
    assert look().ways == ["192.168.4.1"]


def test_an_address_that_is_gone_is_never_offered_even_before_pi_home_has_noticed(managed):
    managed.write(FACTS)
    managed.has = {"192.168.4.1", "10.0.0.2"}
    assert look().lan == ("10.0.0.2",) and not look().wifi, "the name of the Wi-Fi has left with its address"
    managed.has, managed.leads = {"192.168.1.33"}, {INTERNET: "192.168.1.33"}
    assert look() == Now(("192.168.1.33:8080",)), "a new address is found"
    managed.has, managed.leads = set(), {}
    assert look() == Now()


@pytest.mark.parametrize("text", ["", "[]", "{", '{"ap_enabled": true, "ssid": "", "portal_url": "http://192.168.4.1"}', '{"ap_enabled": 1, "ssid": 5, "portal_url": null, "addresses": 5}',
                                  '{"addresses": [5, null, {}]}'])
def test_a_damaged_file_leaves_what_can_be_found(managed, text):
    managed.file.write_text(text, encoding="utf-8")
    managed.has, managed.leads = {"192.168.1.20", "192.168.4.1"}, {INTERNET: "192.168.1.20"}
    assert look() == Now(("192.168.1.20:8080",))


# -- which address for whom -------------------------------------------------------------------------
def test_a_phone_stays_at_the_address_that_it_has_used():
    now = Now(("192.168.1.20", "10.0.0.2:8080"), "Home", "192.168.4.1", "TestNet")
    for own, where in {"192.168.4.1": "192.168.4.1", "192.168.1.20": "192.168.1.20", "10.0.0.2": "10.0.0.2:8080", "192.0.2.5": "192.0.2.5:8080", "127.0.0.1": "192.168.4.1"}.items():
        assert address(now, own) == where
    assert address(Now(), "127.0.0.1") == "127.0.0.1:8080"


def test_the_code_that_joins_the_hotspot():
    assert network.join(Now(ssid="Test;Net", password='a:"b')) == r'WIFI:T:WPA;S:Test\;Net;P:a\:\"b;;' and network.join(Now(ssid="Open")) == "WIFI:T:nopass;S:Open;;"


# -- looking again ------------------------------------------------------------------------------------
@pytest.fixture()
def lookout(monkeypatch):
    """Runs, and is in a hurry."""
    monkeypatch.setattr(network, "LOOK", 0.05)
    made = []

    def start(console=lambda: ""):
        made.append(Lookout(console))
        made[-1].start()
        return made[-1]

    yield start
    for each in made:
        each.close()
        each.join(5)


def test_a_change_is_seen_without_a_restart(computer, lookout):
    lookout = lookout()
    for own in "192.168.1.20", "10.0.0.2":
        computer.has, computer.leads = {own}, {INTERNET: own}
        wait(lambda own=own: lookout.now == Now((f"{own}:8080",)))
    computer.has, computer.leads = set(), {}
    wait(lambda: lookout.now == Now())


def test_a_code_is_only_made_again_when_its_text_has_changed_and_never_by_who_asks(computer, lookout, monkeypatch):
    makers, qr = [], network.qr
    monkeypatch.setattr(network, "qr", lambda text: (makers.append((text, threading.current_thread().name)), qr(text))[1])
    lookout = lookout()
    assert lookout.codes(("a", "b")) == {}, "nobody waits for it"
    wait(lambda: tuple(lookout.made) == ("a", "b"))
    kept = lookout.made["b"]
    for _ in range(10):
        lookout.codes(("a", "b"))
        time.sleep(0.02)
    lookout.codes(("b", "c"))
    wait(lambda: tuple(lookout.made) == ("b", "c"))
    assert lookout.made["b"] is kept and makers == [("a", "network"), ("b", "network"), ("c", "network")]


def test_a_name_that_nobody_knows_holds_nothing_up(computer, lookout, monkeypatch):
    """Without a network, the question for a name takes many seconds."""
    known, asked = threading.Event(), []

    def slow(name):
        asked.append(name)
        assert known.wait(20)
        return "10.0.0.1"

    monkeypatch.setattr(network.socket, "gethostbyname", slow)
    lookout = lookout(lambda: "console.example")
    computer.has, computer.leads = {"192.168.1.20"}, {INTERNET: "192.168.1.20"}
    wait(lambda: lookout.now.lan == ("192.168.1.20:8080",))
    computer.has, computer.leads = set(), {}
    wait(lambda: lookout.now == Now())
    assert not known.is_set() and asked == ["console.example"]
    computer.has, computer.leads = {"10.0.0.2"}, {"10.0.0.1": "10.0.0.2"}
    known.set()
    wait(lambda: lookout.now.lan == ("10.0.0.2:8080",))


def test_no_code_is_better_than_a_wrong_one(computer, lookout, monkeypatch):
    computer.has, computer.leads = {"192.168.1.20"}, {INTERNET: "192.168.1.20"}
    lookout = lookout()
    wait(lambda: lookout.now.ways)

    def broken(_console):
        raise RuntimeError

    monkeypatch.setattr(network, "look", broken)
    wait(lambda: lookout.now == Now())
    assert lookout.is_alive()


def test_the_network_is_looked_at_every_few_seconds():
    assert 2 <= network.LOOK <= 3
