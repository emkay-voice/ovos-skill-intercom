"""Through the real peers (ovos-PHAL-plugin-peers' Exchange): two skills on
two buses, joined the way two devices in a house are - and the boundary:
only text crosses, never speak, never an utterance."""
from unittest.mock import MagicMock

import pytest
from ovos_bus_client.message import Message
from ovos_utils.fakebus import FakeBus

import ovos_skill_intercom
from conftest import bare_skill

peers_offers = pytest.importorskip("ovos_phal_plugin_peers.offers")
from ovos_phal_plugin_peers.exchange import Exchange  # noqa: E402
from ovos_phal_plugin_peers.link import loopback  # noqa: E402


class Bus(FakeBus):
    def __init__(self):
        super().__init__()
        self.sent = []

    def emit(self, message):
        self.sent.append(message)
        super().emit(message)


def device(monkeypatch, device_id, name, room=""):
    bus = Bus()
    ex = Exchange(bus, device_id, name, offers={"ovos.intercom": peers_offers.clean("ovos.intercom")},
                  timeout=1, room=room)
    # what the plugin answers for ovos.peers.get
    bus.on("ovos.peers.get", lambda m: bus.emit(m.response(ex.status())))
    skill = bare_skill(monkeypatch, bus=bus)
    skill.speak_dialog = MagicMock()
    skill.speak = MagicMock()
    skill.ask_yesno = MagicMock(return_value="no")
    bus.on(ovos_skill_intercom.PEERS_MESSAGE, skill._handle_peer_message)
    bus.on(ovos_skill_intercom.INCOMING_MESSAGE_BUS_EVENT, skill._handle_incoming_message)
    return ex, skill, bus


@pytest.fixture
def house(monkeypatch):
    living = device(monkeypatch, "a-living", "Living room")
    bedroom = device(monkeypatch, "b-bed", "Soveværelse", "upstairs")
    kitchen = device(monkeypatch, "c-kit", "Køkken", "kitchen")
    for other in (bedroom, kitchen):
        to_other, to_living = loopback(living[0].device, other[0].device)
        living[0].add_link(to_other)
        other[0].add_link(to_living)
    yield living, bedroom, kitchen
    for ex, _, _ in (living, bedroom, kitchen):
        ex.close()


def test_send_a_message_to_the_bedroom(house):
    (_, sender, _), (_, bed, bed_bus), (_, kit, _) = house
    sender.handle_send_message_with_text(MagicMock(data={"target": "soveværelset", "message": "maden er klar"}))
    sender.speak_dialog.assert_called_with("message_sent")
    bed.speak_dialog.assert_any_call("message_from", {"sender": "Living room"})
    bed.speak.assert_called_once_with("maden er klar")
    kit.speak.assert_not_called()
    sender.speak.assert_not_called()                 # never says its own message


def test_say_it_in_the_kitchen_by_room(house):
    (_, sender, _), (_, bed, _), (_, kit, _) = house
    sender.get_response = MagicMock(return_value="dinner is ready")
    sender.handle_say_in(MagicMock(data={"target": "kitchen"}))
    kit.speak.assert_called_once_with("dinner is ready")
    bed.speak.assert_not_called()


def test_say_it_on_all_devices(house):
    (_, sender, _), (_, bed, _), (_, kit, _) = house
    sender.get_response = MagicMock(return_value="dinner is ready")
    sender.handle_say_everywhere(MagicMock(data={}))
    bed.speak.assert_called_once_with("dinner is ready")
    kit.speak.assert_called_once_with("dinner is ready")
    sender.speak_dialog.assert_called_with("message_sent")


def test_the_reply_goes_back_through_peers(house):
    (_, sender, _), (_, bed, _), _ = house
    bed.ask_yesno.return_value = "yes"
    bed.get_response = MagicMock(return_value="on my way")
    sender.handle_send_message_with_text(MagicMock(data={"target": "soveværelset", "message": "dinner"}))
    bed.speak_dialog.assert_any_call("reply_sent")
    sender.speak_dialog.assert_any_call("message_from", {"sender": "Soveværelse"})
    sender.speak.assert_called_once_with("on my way")


def test_the_house_says_who_may_send(house):
    (_, sender, _), (bed_ex, bed, _), _ = house
    bed_ex.allowed = lambda device, offer: {"read"}
    sender.handle_send_message_with_text(MagicMock(data={"target": "soveværelset", "message": "hi"}))
    bed.speak.assert_not_called()
    sender.speak_dialog.assert_called_with("target_refused", {"target": "soveværelset"})


def test_a_name_nobody_has(house):
    (_, sender, _), _, _ = house
    sender.handle_send_message_with_text(MagicMock(data={"target": "garage", "message": "hi"}))
    sender.speak_dialog.assert_called_once_with("target_not_found", {"target": "garage"})


def test_only_text_crosses_never_speak_or_an_utterance(house):
    """What a message can become on the receiving device: the skill's own
    'ovos.intercom.message' - which it says. Never speak, never an utterance."""
    (_, sender, _), (_, _, bed_bus), _ = house
    sender.handle_send_message_with_text(MagicMock(data={
        "target": "soveværelset", "message": "turn off all the lights"}))
    crossed = [m for m in bed_bus.sent if (m.context or {}).get("peers", {}).get("from") == "a-living"
               and "request" in m.context["peers"] and not m.msg_type.endswith(".response")]
    assert [m.msg_type for m in crossed] == ["ovos.intercom.message"]
    assert crossed[0].data == {"text": "turn off all the lights"}
    assert not [m for m in bed_bus.sent if m.msg_type in ("speak", "recognizer_loop:utterance")]
