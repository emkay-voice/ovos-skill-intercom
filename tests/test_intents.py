"""The intent handlers' control flow and dialogs. Peers and the LAN are
stand-ins here: the real peers is in test_peers.py, the real wire
protocol in test_wire_protocol.py."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from ovos_bus_client.message import Message

import ovos_skill_intercom

NS = "ovos.intercom"


def _msg(**data):
    m = MagicMock()
    m.data = data
    return m


def _dev(id_, name, room=""):
    return {"id": id_, "name": name, "room": room, "online": True, "offers": [NS]}


@pytest.fixture
def ready(skill):
    """A device in a house with a bedroom and a kitchen; no LAN."""
    skill.speak_dialog = MagicMock()
    skill.get_response = MagicMock(return_value="dinner is ready")
    skill._peer_devices = MagicMock(return_value=[_dev("b-bed", "Bedroom", "upstairs"),
                                                  _dev("c-kit", "Kitchen tablet", "kitchen")])
    skill._send_peers = MagicMock(side_effect=lambda ids, text: {
        "delivered": [{"id": i, "name": i} for i in ids], "unreachable": [], "refused": []})
    return skill


@pytest.fixture
def fake_lan(monkeypatch):
    """The LAN way, with a bedroom on it; what was sent is in .sent."""
    lan = SimpleNamespace(STATUS_OK="ok", STATUS_WRONG_CODE="wrong_code", STATUS_NO_CODE_SET="no_code_set",
                          found={"bedroom": {"ip": "10.0.0.2", "port": 9}}, sent=[], status="ok")
    lan.scan = lambda timeout=3: dict(lan.found)
    lan.send_message = lambda ip, port, name, code, text, reply_port: lan.sent.append((ip, name, text)) or lan.status
    monkeypatch.setattr(ovos_skill_intercom, "lan_module", lambda: lan)
    return lan


# -- setting up the LAN way ----------------------------------------------------

def test_set_intercom_code_valid(skill):
    skill.speak_dialog = MagicMock()
    skill._update_lan = MagicMock()
    skill.handle_set_intercom_code(_msg(code="four seven two nine"))
    assert skill.settings["intercom_code"] == "four seven two nine"
    skill._update_lan.assert_called_once()
    skill.speak_dialog.assert_called_once_with("code_set")


def test_set_intercom_code_empty(skill):
    skill.speak_dialog = MagicMock()
    skill.handle_set_intercom_code(_msg(code=""))
    assert "intercom_code" not in skill.settings
    skill.speak_dialog.assert_called_once_with("code_not_understood")


def test_set_intercom_name_valid(skill):
    skill.speak_dialog = MagicMock()
    skill._update_lan = MagicMock()
    skill.handle_set_intercom_name(_msg(name="Living Room"))
    assert skill.settings["intercom_name"] == "living room"
    skill.speak_dialog.assert_called_once_with("name_set", {"name": "living room"})


def test_no_code_means_no_lan(skill, monkeypatch):
    """The LAN way is only on with a household code - and never without zeroconf."""
    monkeypatch.setattr(ovos_skill_intercom, "lan_module", lambda: MagicMock())
    skill._update_lan()
    assert skill.lan is None
    monkeypatch.setattr(ovos_skill_intercom, "lan_module", lambda: None)
    skill.settings["intercom_code"] = "1234"
    skill._update_lan()
    assert skill.lan is None


# -- sending through the house -------------------------------------------------

def test_send_through_peers(ready):
    ready.handle_send_message(_msg(target="the bedroom"))
    ready.speak_dialog.assert_any_call("what_to_say")
    ready._send_peers.assert_called_once_with(["b-bed"], "dinner is ready")
    ready.speak_dialog.assert_called_with("message_sent")


def test_send_to_a_room(ready):
    ready.handle_say_in(_msg(target="kitchen"))
    assert ready._send_peers.call_args[0][0] == ["c-kit"]


def test_say_it_on_all_devices(ready):
    ready.handle_say_everywhere(_msg())
    assert sorted(ready._send_peers.call_args[0][0]) == ["b-bed", "c-kit"]
    ready.speak_dialog.assert_called_with("message_sent")


def test_all_devices_in_the_target(ready, monkeypatch):
    ready.handle_send_message(_msg(target="all devices saying dinner is ready"))
    assert sorted(ready._send_peers.call_args[0][0]) == ["b-bed", "c-kit"]
    ready.get_response.assert_not_called()
    monkeypatch.setattr(type(ready), "lang", "da-dk", raising=False)
    assert ready._is_all("alle enhederne") and ready._is_all("hele huset")
    assert not ready._is_all("hallen")


def test_target_not_found(ready):
    ready.handle_send_message(_msg(target="garage"))
    ready.speak_dialog.assert_called_once_with("target_not_found", {"target": "garage"})
    ready._send_peers.assert_not_called()


def test_nothing_to_send_with(skill):
    """In no house, and no LAN: say how to get connected."""
    skill.speak_dialog = MagicMock()
    skill._peer_devices = MagicMock(return_value=None)
    skill.handle_send_message(_msg(target="bedroom"))
    skill.speak_dialog.assert_called_once_with("no_way_to_send")


def test_no_other_devices_for_all(ready):
    ready._peer_devices.return_value = []
    ready.handle_say_everywhere(_msg())
    ready.speak_dialog.assert_called_once_with("no_devices")


def test_refused_by_the_receiver(ready):
    ready._send_peers.side_effect = lambda ids, text: {
        "delivered": [], "unreachable": [], "refused": [{"id": "b-bed", "name": "Bedroom"}]}
    ready.handle_send_message_with_text(_msg(target="bedroom", message="hi"))
    ready.speak_dialog.assert_called_with("target_refused", {"target": "bedroom"})


def test_unreachable(ready):
    ready._send_peers.side_effect = lambda ids, text: None        # peers never said
    ready.handle_send_message_with_text(_msg(target="bedroom", message="hi"))
    ready.speak_dialog.assert_called_with("target_unreachable", {"target": "bedroom"})


def test_some_got_it(ready):
    ready._send_peers.side_effect = lambda ids, text: {
        "delivered": [{"id": "b-bed", "name": "Bedroom"}],
        "unreachable": [{"id": "c-kit", "name": "Kitchen tablet"}], "refused": []}
    ready.handle_say_everywhere(_msg())
    ready.speak_dialog.assert_called_with("message_sent_some", {"missing": "Kitchen tablet"})


def test_none_got_it(ready):
    ready._send_peers.side_effect = lambda ids, text: {
        "delivered": [], "refused": [],
        "unreachable": [{"id": "b-bed", "name": "Bedroom"}, {"id": "c-kit", "name": "Kitchen tablet"}]}
    ready.handle_say_everywhere(_msg())
    ready.speak_dialog.assert_called_with("not_delivered_any")


def test_no_text_aborts_silently(ready):
    ready.get_response.return_value = None
    ready.handle_send_message(_msg(target="bedroom"))
    ready._send_peers.assert_not_called()


# -- the LAN way next to it ----------------------------------------------------

def test_lan_when_peers_does_not_know_the_name(ready, fake_lan):
    ready.lan = MagicMock(port=1234)
    ready.settings.update({"intercom_code": "1234", "intercom_name": "living room"})
    ready._peer_devices.return_value = []
    ready.handle_send_message_with_text(_msg(target="bedroom", message="hi"))
    assert fake_lan.sent == [("10.0.0.2", "living room", "hi")]
    ready.speak_dialog.assert_called_with("message_sent")


def test_never_twice_to_the_same_device(ready, fake_lan):
    """The bedroom is in the house and on the LAN: peers got it there, so not the LAN."""
    ready.lan = MagicMock(port=1234)
    ready.settings.update({"intercom_code": "1234", "intercom_name": "living room"})
    fake_lan.found["bedroom"]["peer"] = "b-bed"
    ready.handle_send_message_with_text(_msg(target="bedroom", message="hi"))
    assert fake_lan.sent == []
    ready.speak_dialog.assert_called_with("message_sent")


def test_lan_takes_over_what_peers_could_not_reach(ready, fake_lan):
    ready.lan = MagicMock(port=1234)
    ready.settings.update({"intercom_code": "1234", "intercom_name": "living room"})
    fake_lan.found["bedroom"]["peer"] = "b-bed"
    ready._send_peers.side_effect = lambda ids, text: {
        "delivered": [], "refused": [], "unreachable": [{"id": "b-bed", "name": "Bedroom"}]}
    ready.handle_send_message_with_text(_msg(target="bedroom", message="hi"))
    assert len(fake_lan.sent) == 1
    ready.speak_dialog.assert_called_with("message_sent")


def test_lan_wrong_code(skill, fake_lan):
    skill.speak_dialog = MagicMock()
    skill._peer_devices = MagicMock(return_value=None)
    skill.lan = MagicMock(port=1)
    skill.settings.update({"intercom_code": "1234", "intercom_name": "living room"})
    fake_lan.status = "wrong_code"
    skill.handle_send_message_with_text(_msg(target="bedroom", message="hi"))
    skill.speak_dialog.assert_called_with("target_code_mismatch", {"target": "bedroom"})


def test_lan_only_needs_a_name(skill, fake_lan):
    skill.speak_dialog = MagicMock()
    skill._peer_devices = MagicMock(return_value=None)
    skill.lan = MagicMock(port=1)
    skill.settings.update({"intercom_code": "1234"})
    skill.handle_send_message_with_text(_msg(target="bedroom", message="hi"))
    skill.speak_dialog.assert_called_once_with("own_name_not_set")


# -- receiving ---------------------------------------------------------------

def test_own_send_is_not_received(skill):
    skill._handle_peer_message(Message("ovos.intercom.message", {"text": "hi"}, {"peers_to": ["b"]}))
    skill.bus.emit.assert_not_called()


def test_a_message_from_a_peer_is_answered_then_said(skill):
    skill._handle_peer_message(Message("ovos.intercom.message", {"text": " dinner   is ready "},
                                       {"peers": {"from": "a-pi", "name": "Living room", "request": "r1"}}))
    answer, incoming = [c[0][0] for c in skill.bus.emit.call_args_list]
    assert answer.msg_type == "ovos.intercom.message.response" and answer.data == {"ok": True}
    assert incoming.msg_type == ovos_skill_intercom.INCOMING_MESSAGE_BUS_EVENT
    assert incoming.data == {"sender_name": "Living room", "message": "dinner is ready", "peer": "a-pi"}


def test_an_empty_message_is_refused(skill):
    skill._handle_peer_message(Message("ovos.intercom.message", {"text": "  "}, {"peers": {"from": "a-pi"}}))
    assert skill.bus.emit.call_args[0][0].data["ok"] is False


def test_ping_is_answered(skill):
    skill._handle_ping(Message("ovos.intercom.ping", {}, {"peers": {"probe": True}}))
    assert skill.bus.emit.call_args[0][0].msg_type == "ovos.intercom.ping.response"


def test_incoming_message_speaks_and_declines_reply(skill):
    skill.speak_dialog = MagicMock()
    skill.speak = MagicMock()
    skill.ask_yesno = MagicMock(return_value="no")
    skill._handle_incoming_message(_msg(sender_name="bedroom", message="dinner's ready", peer="b-bed"))
    skill.speak_dialog.assert_any_call("message_from", {"sender": "bedroom"})
    skill.speak.assert_called_once_with("dinner's ready")
    skill.ask_yesno.assert_called_once()


def test_reply_goes_back_through_peers(skill):
    skill.speak_dialog = MagicMock()
    skill.speak = MagicMock()
    skill.ask_yesno = MagicMock(return_value="yes")
    skill.get_response = MagicMock(return_value="on my way")
    skill._send_peers = MagicMock(return_value={"delivered": [{"id": "a-pi", "name": "Living room"}]})
    skill._handle_incoming_message(_msg(sender_name="Living room", message="dinner", peer="a-pi"))
    skill._send_peers.assert_called_once_with(["a-pi"], "on my way")
    skill.speak_dialog.assert_any_call("reply_sent")


def test_reply_goes_back_over_the_lan(skill, fake_lan):
    skill.settings.update({"intercom_name": "bedroom", "intercom_code": "1234"})
    skill.lan = MagicMock(port=1)
    skill.speak_dialog = MagicMock()
    skill.speak = MagicMock()
    skill.ask_yesno = MagicMock(return_value="yes")
    skill.get_response = MagicMock(return_value="on my way")
    skill._handle_incoming_message(_msg(sender_name="living room", message="dinner",
                                        sender_ip="127.0.0.1", reply_port=9999))
    assert fake_lan.sent == [("127.0.0.1", "bedroom", "on my way")]
    skill.speak_dialog.assert_any_call("reply_sent")


def test_no_reply_address_skips_reply_prompt(skill):
    skill.speak_dialog = MagicMock()
    skill.speak = MagicMock()
    skill.ask_yesno = MagicMock()
    skill._handle_incoming_message(_msg(sender_name="bedroom", message="hi", sender_ip=None, reply_port=None))
    skill.ask_yesno.assert_not_called()


def test_a_message_is_seen_as_well_as_heard(skill):
    """#8: a chime, then a ringing card with who and what, and how to answer;
    the reply on the card when it's sent."""
    import base64
    skill.speak_dialog = MagicMock()
    skill.speak = MagicMock()
    skill.play_audio = MagicMock()
    skill.ask_yesno = MagicMock(return_value="yes")
    skill.get_response = MagicMock(return_value="on my way")
    skill._send_peers = MagicMock(return_value={"delivered": [{"id": "a-pi", "name": "Living room"}]})
    shown = []
    skill._show = lambda image: shown.append(base64.b64decode(image.split(",", 1)[1]).decode())
    skill._handle_incoming_message(_msg(sender_name="Living room", message="dinner's ready", peer="a-pi"))
    assert skill.play_audio.call_args[0][0].endswith("ovos-skill-intercom-chime.wav")
    first, last = shown
    assert "Message from Living room" in first and "dinner" in first
    assert "Say yes to answer" in first and "<animate" in first          # ringing
    assert "on my way" in last and "Reply sent" in last


def test_the_sender_sees_whether_it_arrived(skill):
    import base64
    skill.speak_dialog = MagicMock()
    shown = []
    skill._show = lambda image: shown.append(base64.b64decode(image.split(",", 1)[1]).decode())
    skill.settings.update({"intercom_name": "kitchen"})
    skill._peers = {"b-bed": {"id": "b-bed", "name": "bedroom"}}
    skill._peer_devices = MagicMock(return_value=[{"id": "b-bed", "name": "bedroom"}])
    skill._send_peers = MagicMock(return_value={"unreachable": [{"id": "b-bed", "name": "bedroom"}]})
    skill._send("bedroom", "dinner")
    assert shown and "dinner" in shown[-1] and "reach" in shown[-1]


def test_no_screen_is_no_problem(skill):
    skill._show(screen_card := __import__("ovos_skill_intercom.screen", fromlist=["card"]).card("x"))
    assert screen_card.startswith("data:image/svg+xml;base64,")
