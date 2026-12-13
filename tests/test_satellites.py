"""HiveMind satellites (#13): on an OVOS that satellites think with (Emkay
Home), a message to a satellite is said on it - a speak for its voice only -
and one a satellite sends is from it, with the answer going back to it."""
import time
from unittest.mock import MagicMock

from ovos_bus_client.message import Message


def _connect(skill, peer, sid="s1"):
    skill._on_satellite_connect(Message("hive.client.connect", {"peer": peer, "key": "k", "session_id": sid}))


def _emitted(skill, msg_type):
    return [c.args[0] for c in skill.bus.emit.call_args_list if c.args[0].msg_type == msg_type]


def test_a_message_to_a_satellite_is_said_on_it(skill):
    skill.speak_dialog = MagicMock()
    skill._peer_devices = MagicMock(return_value=None)
    _connect(skill, "Soveværelse::abc", "s-bed")
    skill._send("soveværelset", "aftensmaden er klar")
    said = _emitted(skill, "speak")
    assert len(said) == 1 and said[0].context["destination"] == ["Soveværelse::abc"]
    assert said[0].context["session"]["session_id"] == "s-bed"
    assert said[0].data["utterance"].endswith("aftensmaden er klar")
    assert not _emitted(skill, "recognizer_loop:utterance")            # never as something heard
    skill.speak_dialog.assert_called_with("message_sent")


def test_gone_is_gone(skill):
    skill.speak_dialog = MagicMock()
    skill._peer_devices = MagicMock(return_value=None)
    _connect(skill, "Køkken::x")
    skill._on_satellite_disconnect(Message("hive.client.disconnect", {"peer": "Køkken::x"}))
    skill._send("køkken", "hej")
    assert not _emitted(skill, "speak")


def test_all_devices_reaches_satellites_and_peers_never_twice(skill):
    skill.speak_dialog = MagicMock()
    skill._peer_devices = MagicMock(return_value=[{"id": "p-kit", "name": "Køkken", "offers": ["ovos.intercom"]}])
    skill._send_peers = MagicMock(return_value={"delivered": [{"id": "p-kit", "name": "Køkken"}]})
    _connect(skill, "Køkken::x")                       # the same device both ways: once
    _connect(skill, "Stue::y")
    skill._send("all", "kom og spis")
    assert [m.context["destination"] for m in _emitted(skill, "speak")] == [["Stue::y"]]
    skill._send_peers.assert_called_once()


def test_a_satellite_sends_and_gets_the_answer(skill):
    skill.speak_dialog = MagicMock()
    skill._peer_devices = MagicMock(return_value=[{"id": "p-kit", "name": "Køkken", "offers": ["ovos.intercom"]}])
    skill._send_peers = MagicMock(return_value={"delivered": [{"id": "p-kit", "name": "Køkken"}]})
    _connect(skill, "Soveværelse::abc", "s-bed")
    asked = Message("intent", {"target": "køkkenet"}, {"source": "Soveværelse::abc"})
    assert skill._satellite_of(asked) == "Soveværelse::abc"
    skill._send("køkkenet", "er maden klar", origin=skill._satellite_of(asked))
    assert skill._send_peers.call_args.kwargs["satellite"] == "Soveværelse"
    # the kitchen answers: it goes to the bedroom satellite, even with "take messages" off here
    skill.settings["receive"] = False
    skill.bus.emit.reset_mock()
    skill._handle_peer_message(Message("ovos.intercom.message", {"text": "ja nu"},
                                       {"peers": {"from": "p-kit", "name": "Køkken"}}))
    said = _emitted(skill, "speak")
    assert said and said[0].context["destination"] == ["Soveværelse::abc"] and "ja nu" in said[0].data["utterance"]


def test_an_old_answer_does_not_go_to_the_satellite(skill, monkeypatch):
    import ovos_skill_intercom as mod
    _connect(skill, "Soveværelse::abc")
    skill._asked_from["p-kit"] = ("Soveværelse::abc", time.monotonic() - mod.REPLY_WINDOW - 1)
    skill._handle_peer_message(Message("ovos.intercom.message", {"text": "sent svar"},
                                       {"peers": {"from": "p-kit", "name": "Køkken"}}))
    assert not _emitted(skill, "speak")
