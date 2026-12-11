"""One-shot sending ("send a message to bedroom saying dinner is ready"),
the locale files, and the LAN way following the settings."""
import json
import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import ovos_skill_intercom

ROOT = Path(__file__).resolve().parents[1]
LOCALE = ROOT / "locale"


def _msg(**data):
    m = MagicMock()
    m.data = data
    return m


@pytest.fixture
def ready(skill):
    skill.speak_dialog = MagicMock()
    skill.get_response = MagicMock(return_value="asked text")
    skill._peer_devices = MagicMock(return_value=[
        {"id": "b-bed", "name": "bedroom", "room": "", "offers": ["ovos.intercom"]},
        {"id": "c-alpha", "name": "alpha", "room": "", "offers": ["ovos.intercom"]}])
    skill._send_peers = MagicMock(return_value={"delivered": [{"id": "b-bed", "name": "bedroom"}]})
    return skill


def test_one_shot_intent_sends_without_asking(ready):
    ready.handle_send_message_with_text(_msg(target="bedroom", message="dinner is ready"))
    ready.get_response.assert_not_called()
    assert ready._send_peers.call_args[0] == (["b-bed"], "dinner is ready")
    ready.speak_dialog.assert_called_once_with("message_sent")


def test_plain_intent_with_message_in_target_is_split(ready):
    ready.handle_send_message(_msg(target="bedroom saying dinner is ready"))
    ready.get_response.assert_not_called()
    assert ready._send_peers.call_args[0] == (["b-bed"], "dinner is ready")


def test_plain_intent_still_asks(ready):
    ready.handle_send_message(_msg(target="bedroom"))
    ready.speak_dialog.assert_any_call("what_to_say")
    assert ready._send_peers.call_args[0][1] == "asked text"


def test_danish_separator(ready, monkeypatch):
    monkeypatch.setattr(type(ready), "lang", "da-dk", raising=False)
    assert ready._split_target_and_text("alpha om at maden er klar") == ("alpha", "maden er klar")
    assert ready._split_target_and_text("alpha og sig hejsa") == ("alpha", "hejsa")
    assert ready._split_target_and_text("soveværelset") == ("soveværelset", None)


def test_separator_must_not_be_the_whole_target(ready):
    assert ready._split_target_and_text("saying") == ("saying", None)


# -- the locale ----------------------------------------------------------------

LANGS = sorted(p.name for p in LOCALE.iterdir() if (p / "send_message.intent").is_file())


# Every language that has the send intent also has the rest. A language
# still being translated (ovos-localize sends one file at a time) is not
# held to it until its send intent arrives.
@pytest.mark.parametrize("lang", LANGS)
def test_every_language_has_every_file(lang):
    for name in sorted(p.name for p in (LOCALE / "en-us").iterdir()):
        assert (LOCALE / lang / name).read_text(encoding="utf-8").strip(), f"{lang}/{name}"


@pytest.mark.parametrize("lang", LANGS)
def test_dialog_fields_match_english(lang):
    for en in (LOCALE / "en-us").glob("*.dialog"):
        fields = set(re.findall(r"\{(\w+)\}", en.read_text()))
        other = set(re.findall(r"\{(\w+)\}", (LOCALE / lang / en.name).read_text(encoding="utf-8")))
        assert other == fields, f"{lang}/{en.name}"


@pytest.mark.parametrize("intent", sorted(LOCALE.glob("*/*.intent")),
                         ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_adjacent_slots(intent):
    # ovos-workshop 9.x drops samples with adjacent slots (OVOS-INTENT-1)
    for line in intent.read_text(encoding="utf-8").splitlines():
        assert not re.search(r"\}\s*\{", line), line


def test_every_dialog_and_intent_is_used():
    """Code that isn't used rots: no locale file the skill never reads."""
    code = (ROOT / "__init__.py").read_text(encoding="utf-8")
    for p in (LOCALE / "en-us").iterdir():
        if p.suffix in (".dialog", ".intent", ".voc"):
            assert f'"{p.stem}' in code, p.name


def test_golden_utterances_name_real_intents():
    intents = {p.stem for p in (LOCALE / "en-us").glob("*.intent")}
    for f in (ROOT / "test" / "end2end").glob("*.jsonl"):
        for line in f.read_text(encoding="utf-8").splitlines():
            assert json.loads(line)["intent_label"] in intents, (f.name, line)


# -- the LAN way follows the settings ------------------------------------------

def test_lan_starts_with_a_code_and_stops_without(skill, monkeypatch):
    made = []

    class FakeLan:
        def __init__(self, s):
            made.append(self)
            self.stopped = False
            self.names = []

        def start(self):
            pass

        def stop(self):
            self.stopped = True

        def advertise(self, name, peer=None):
            self.names.append((name, peer))
    monkeypatch.setattr(ovos_skill_intercom, "lan_module", lambda: MagicMock(Lan=FakeLan))
    skill.settings.update({"intercom_code": "1234", "intercom_name": "Kitchen"})
    skill._update_lan()
    assert made and made[0].names == [("kitchen", None)]
    # peers told us this device's id and name: advertised with the id
    skill._on_peers_status(MagicMock(data={"device": "a-pi", "name": "Kitchen tablet"}))
    assert made[0].names[-1] == ("kitchen", "a-pi")
    skill.settings["intercom_code"] = ""
    skill._update_lan()
    assert made[0].stopped and skill.lan is None


def test_the_lan_name_falls_back_to_the_house_name(skill):
    skill._peers = {"device": "a-pi", "name": "Kitchen Tablet"}
    assert skill._own_name() == "kitchen tablet"
    skill.settings["intercom_name"] = "Køkken"
    assert skill._own_name() == "køkken"
