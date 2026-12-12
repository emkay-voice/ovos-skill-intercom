"""The control panel page (controlpanel.json) and what answers it."""
import json
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from ovos_bus_client.message import Message

import ovos_skill_intercom

ROOT = Path(__file__).resolve().parents[1]
PAGE = json.loads((ROOT / "controlpanel.json").read_text(encoding="utf-8"))
LANGS = sorted(p.parent.name for p in (ROOT / "locale").glob("*/send_message.intent"))


def _labels(node):
    """Every label key the page names, and the ones its templates point at."""
    keys = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("title", "heading", "text", "label", "hint", "meta", "empty", "done", "confirm") \
                    and isinstance(v, str) and v.startswith("intercom."):
                keys.add(v)
            elif k == "steps":
                keys.update(v)
            else:
                keys |= _labels(v)
    elif isinstance(node, list):
        for v in node:
            keys |= _labels(v)
    return keys


def test_the_page():
    assert PAGE["id"] == "intercom" and PAGE["bus"] == "ovos.intercom." and PAGE["group"] == "home"
    assert "order" not in PAGE                       # a row reads A to Z
    svg = (ROOT / "controlpanel.svg").read_text()
    assert 'viewBox="0 0 24 24"' in svg and 'stroke="#000"' in svg and 'fill="none"' in svg
    toml = (ROOT / "pyproject.toml").read_text()
    assert '"controlpanel.json"' in toml and '"controlpanel.svg"' in toml
    assert not (ROOT / "settingsmeta.json").exists()  # the page has the settings


@pytest.mark.parametrize("lang", LANGS)
def test_every_word_of_the_page_in_every_language(lang):
    words = json.loads((ROOT / "locale" / lang / "controlpanel.json").read_text(encoding="utf-8"))
    english = json.loads((ROOT / "locale" / "en-us" / "controlpanel.json").read_text(encoding="utf-8"))
    assert set(words) == set(english), lang
    needed = _labels(PAGE) | {"intercom.err.test"}
    for page_text in [PAGE["blocks"][1]["rows"][0]["value"], PAGE["blocks"][1]["rows"][1]["value"],
                      english["intercom.devices.meta"]]:
        for field, prefix in re.findall(r"\{(\w+)@([\w.]+)\}", page_text):
            needed |= {k for k in english if k.startswith(prefix + ".")}
    assert needed <= set(words), sorted(needed - set(words))
    for key, text in words.items():
        assert set(re.findall(r"\{[^}]+\}", text)) == set(re.findall(r"\{[^}]+\}", english[key])), (lang, key)


# -- what answers the page -----------------------------------------------------

@pytest.fixture
def page(skill):
    skill._peer_devices = MagicMock(return_value=[
        {"id": "b-bed", "name": "Bedroom", "room": "upstairs", "offers": ["ovos.intercom"]}])
    skill._send_peers = MagicMock(return_value={"delivered": [{"id": "b-bed", "name": "Bedroom"}]})
    return skill


def _answer(skill, handler, data=None):
    skill.bus.emit.reset_mock()
    handler(Message("ovos.intercom.x", data or {}))
    return skill.bus.emit.call_args[0][0].data


def test_status_through_the_house(page):
    data = _answer(page, page._handle_status)
    assert data["way"] == "house" and data["can_send"] is True and data["receive_state"] == "yes"
    assert data["devices"] == [{"id": "b-bed", "name": "Bedroom", "room": "upstairs", "via": "house"}]


def test_status_with_the_lan_too(page, monkeypatch):
    lan = MagicMock()
    lan.scan.return_value = {"bedroom": {"ip": "1", "port": 2, "peer": "b-bed"}, "garage": {"ip": "3", "port": 4}}
    monkeypatch.setattr(ovos_skill_intercom, "lan_module", lambda: lan)
    page.lan = MagicMock(port=1)
    data = _answer(page, page._handle_status)
    assert data["way"] == "both"
    assert [(d["id"], d["via"]) for d in data["devices"]] == [("b-bed", "house"), ("lan:garage", "lan")]


def test_status_not_connected(skill):
    skill._peer_devices = MagicMock(return_value=None)
    data = _answer(skill, skill._handle_status)
    assert data["way"] == "none" and data["can_send"] is False and data["devices"] == []


def test_a_test_message(page):
    assert _answer(page, page._handle_test, {"id": "b-bed"}) == {"ok": True}
    assert page._send_peers.call_args[0] == (["b-bed"], "this is a test message from the intercom")
    page._send_peers.return_value = {"delivered": [], "unreachable": [{"id": "b-bed", "name": "Bedroom"}]}
    assert _answer(page, page._handle_test, {"id": "b-bed"}) == {"error": "intercom.err.test"}


def test_a_test_message_in_danish(page, monkeypatch):
    monkeypatch.setattr(type(page), "lang", "da-dk", raising=False)
    _answer(page, page._handle_test, {"id": "b-bed"})
    assert page._send_peers.call_args[0][1] == "det her er en prøvebesked fra samtaleanlægget"


# -- take messages: off on a device with no speaker -----------------------------

def test_receive_off_sends_but_takes_nothing(skill):
    skill.settings["receive"] = False
    assert _answer(skill, skill._handle_ping) == {"ok": True, "receive": False}
    skill.bus.emit.reset_mock()
    skill._handle_peer_message(Message("ovos.intercom.message", {"text": "hi"}, {"peers": {"from": "a-pi"}}))
    answer = skill.bus.emit.call_args[0][0]
    assert answer.data == {"ok": False, "error": {"code": "not_receiving"}}
    assert len(skill.bus.emit.call_args_list) == 1            # nothing to say


def test_turning_it_off_asks_peers_again(skill):
    skill._receiving = True
    skill.settings["receive"] = False
    skill._on_settings_changed()
    assert skill.bus.emit.call_args[0][0].msg_type == "ovos.peers.probe"
    skill.bus.emit.reset_mock()
    skill._on_settings_changed()                                # nothing changed: no new probe
    skill.bus.emit.assert_not_called()


def test_receive_off_is_not_advertised_on_the_lan(skill):
    skill.lan = MagicMock()
    skill.settings["receive"] = False
    skill._advertise()
    skill.lan.unadvertise.assert_called_once()
    skill.lan.advertise.assert_not_called()
