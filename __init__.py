"""
skill OVOS Intercom

"send a message to the bedroom", "say it in the kitchen", "say it on all
devices" - a spoken message to another OVOS device in the house, with an
optional spoken reply sent back. See README.md and DEVELOPMENT.md for the
full design reasoning; the single sentence that matters most: THIS SKILL
SPEAKS MESSAGES, IT NEVER EXECUTES COMMANDS. A received message is only
ever passed to self.speak() - never routed through the intent pipeline,
and nothing but the text ever goes between the devices.

Two ways, picked by themselves:

- **Peers** (ovos-PHAL-plugin-peers): when the device is in a house or a
  My Emkay. The message is an addressed offer, ``ovos.intercom.message``,
  sent to a named device, a room or everyone (peers' SPEC.md 2.4).
  Encrypted, no code to say, and the house decides who may send to whom.
  Works in Emkay (a browser) and on any OVOS.
- **The local network** (``lan.py``, zeroconf + HTTP): plain OVOS installs
  in no house. Only with ``ovos-skill-intercom[lan]`` installed and a
  household code set - and never in a browser.

Peers is tried first; what it doesn't reach goes over the LAN, never twice
to the same device.

The control panel page (controlpanel.json, bus prefix ``ovos.intercom.``):
``ovos.intercom.status`` says how this device sends, whether it takes
messages, and which devices it can send to; ``ovos.intercom.test`` sends one
of them a test message. "Take messages" off (``receive``, a Home with no
speaker): the device still sends, but peers no longer offers it as a place
to send to, and it isn't advertised on the LAN.
"""
import re
import sys
import threading
import time
import uuid
from pathlib import Path

from ovos_bus_client.message import Message
from ovos_workshop.decorators import intent_handler
from ovos_workshop.skills import OVOSSkill

from .common import INCOMING_MESSAGE_BUS_EVENT, match, normalize_code, normalize_name
from . import screen

#: the addressed offer peers carries (its SPEC.md 2.4) - text only
PEERS_NS = "ovos.intercom"
PEERS_MESSAGE = "ovos.intercom.message"
#: asked by peers, on this device only: does the intercom run here?
PEERS_PING = "ovos.intercom.ping"
PEERS_SENT = "ovos.peers.sent"
ALL = "all"
#: a message is something to say, not a document
MAX_TEXT = 1000
#: how long to wait for peers to say who got it (it waits 5 s per device)
SEND_WAIT = 8
#: how long an answer to a message a satellite sent goes back to it
REPLY_WINDOW = 15 * 60


def lan_module():
    """The LAN way when it can work here: zeroconf installed (the [lan]
    extra) and not a browser, which can neither listen nor browse."""
    if sys.platform == "emscripten":
        return None
    try:
        from . import lan
        return lan
    except ImportError:
        return None


class Intercom(OVOSSkill):
    """Speak-only messages between devices - see the module docstring."""

    def initialize(self):
        self.lan = None
        self._peers = {}                    # peers' last status: this device's id, name, devices
        self.add_event(INCOMING_MESSAGE_BUS_EVENT, self._handle_incoming_message)
        self.add_event(PEERS_MESSAGE, self._handle_peer_message)
        self.add_event(PEERS_PING, self._handle_ping)
        self.add_event("ovos.intercom.status", self._handle_status)
        self.add_event("ovos.intercom.test", self._handle_test)
        self.add_event("ovos.peers.get.response", self._on_peers_status)
        self.add_event("ovos.peers.changed", self._on_peers_status)
        # an OVOS that HiveMind satellites think with (Emkay Home): who is
        # connected, so a message can be said on a satellite (#13)
        self._satellites = {}               # peer -> {"name", "session_id"}
        self._asked_from = {}               # device id messaged from a satellite -> (satellite peer, when)
        self.add_event("hive.client.connect", self._on_satellite_connect)
        self.add_event("hive.client.disconnect", self._on_satellite_disconnect)
        # a new code or name in settings.json, a settings UI or a synced
        # backend: ovos-workshop calls this after reloading settings
        self.settings_change_callback = self._on_settings_changed
        self._receiving = self._receives()
        self._update_lan()
        # tell peers the intercom runs here (it offers ovos.intercom then),
        # and learn this device's id and name in the house
        self.bus.emit(Message("ovos.peers.probe"))
        self.bus.emit(Message("ovos.peers.get"))

    def shutdown(self):
        if getattr(self, "lan", None) is not None:
            self.lan.stop()
            self.lan = None

    # -----------------------------------------------------------
    # The LAN way: on while a household code is set
    # -----------------------------------------------------------
    def _own_name(self):
        return normalize_name(self.settings.get("intercom_name")) or \
            normalize_name(getattr(self, "_peers", {}).get("name"))

    def _receives(self):
        """Does this device take messages? Off on one with no speaker."""
        return self.settings.get("receive", True) is not False

    def _on_settings_changed(self):
        self._update_lan()
        if self._receives() != getattr(self, "_receiving", True):
            self._receiving = self._receives()
            self.bus.emit(Message("ovos.peers.probe"))      # peers asks again: offered or send-only

    def _advertise(self):
        """On the LAN only while it takes messages; the server stays, for replies."""
        if self._receives():
            self.lan.advertise(self._own_name(), self._peers.get("device"))
        else:
            self.lan.unadvertise()

    def _update_lan(self):
        mod = lan_module()
        code = normalize_code(self.settings.get("intercom_code"))
        if mod is None or code is None:
            if self.lan is not None:
                self.lan.stop()
                self.lan = None
            return
        if self.lan is None:
            self.lan = mod.Lan(self)
            self.lan.start()
        self._advertise()

    def _on_peers_status(self, message):
        if isinstance(message.data, dict) and message.data.get("device"):
            self._peers = message.data
            if self.lan is not None:
                self._advertise()

    # -----------------------------------------------------------
    # HiveMind satellites (#13): an Emkay that lets the house think
    # -----------------------------------------------------------
    def _on_satellite_connect(self, message):
        peer = (message.data or {}).get("peer") or ""
        if "::" in peer:
            self._satellites[peer] = {"name": peer.split("::", 1)[0],
                                      "session_id": (message.data or {}).get("session_id") or ""}

    def _on_satellite_disconnect(self, message):
        self._satellites.pop((message.data or {}).get("peer") or "", None)

    def _satellite_of(self, message):
        """The satellite a request came from (hivemind-core stamps its peer as
        the source), or None when it was said here."""
        source = (message.context or {}).get("source") if message is not None else None
        for peer in source if isinstance(source, list) else [source]:
            if peer in getattr(self, "_satellites", {}):
                return peer
        return None

    def _say_on_satellite(self, peer, sender, text):
        """Say a message on a satellite: a speak for its voice only, never a
        sentence its listener heard - the boundary holds over HiveMind too."""
        sat = self._satellites.get(peer) or {}
        line = f"{self._line('message_from', {'sender': sender})}. {text}" if sender else text
        self.bus.emit(Message("speak", {"utterance": line, "expect_response": False},
                              {"destination": [peer], "source": "ovos-skill-intercom",
                               "session": {"session_id": sat.get("session_id") or ""}}))

    # -----------------------------------------------------------
    # On a screen (#8)
    # -----------------------------------------------------------
    def _line(self, name, data=None):
        """The first line of locale/<lang>/<name>.dialog, filled in - for the screen."""
        path = self._locale_file(f"{name}.dialog")
        if path is None:
            return ""
        line = next((l.strip() for l in path.read_text(encoding="utf-8").splitlines()
                     if l.strip() and not l.startswith("#")), "")
        try:
            line = line.format(**(data or {}))
        except (KeyError, IndexError, ValueError):
            pass
        return line[:1].upper() + line[1:]

    def _show(self, image):
        """A card on the screen for a while, where there is one."""
        try:
            gui = self.gui
            gui["image"] = image
            gui["title"] = ""
            gui["caption"] = ""
            gui["fill"] = "PreserveAspectFit"
            gui["background_color"] = screen.BG
            gui.show_page("SYSTEM_ImageFrame", override_idle=screen.SCREEN_SECONDS)
        except Exception as e:  # no GUI here: heard only
            self.log.debug(f"intercom: nothing shown: {e}")

    def _chime(self):
        """A short chime before a message is said."""
        try:
            self.play_audio(screen.chime(), instant=True)
        except Exception as e:
            self.log.debug(f"intercom: no chime: {e}")

    # -----------------------------------------------------------
    # Receiving
    # -----------------------------------------------------------
    def _handle_ping(self, message):
        # receive False: peers makes the offer send-only here (its SPEC.md 2.4)
        self.bus.emit(message.response({"ok": True, "receive": self._receives()}))

    def _handle_peer_message(self, message):
        """A message another device sent through peers. Without
        context.peers it is this device's own, on its way out: not for us."""
        peers = (message.context or {}).get("peers") or {}
        if not peers.get("from"):
            return
        text = " ".join(str((message.data or {}).get("text") or "").split())[:MAX_TEXT]
        if not text:
            self.bus.emit(message.response({"ok": False, "error": {"code": "empty"}}))
            return
        sender = " ".join(str((message.data or {}).get("satellite") or "").split())[:60] or peers.get("name") or ""
        asked = getattr(self, "_asked_from", {}).get(peers["from"])
        if asked and asked[0] in getattr(self, "_satellites", {}) and time.monotonic() - asked[1] < REPLY_WINDOW:
            # an answer to a message a satellite sent: back to that satellite
            self.bus.emit(message.response({"ok": True}))
            self._say_on_satellite(asked[0], sender, text)
            return
        if not self._receives():
            self.bus.emit(message.response({"ok": False, "error": {"code": "not_receiving"}}))
            return
        # answered before it is said: the sender hears "sent" while it rings here
        self.bus.emit(message.response({"ok": True}))
        self.bus.emit(Message(INCOMING_MESSAGE_BUS_EVENT, {
            "sender_name": sender, "message": text, "peer": peers["from"]}))

    def _handle_incoming_message(self, message):
        """On the skill's own bus thread: say it, and offer a reply."""
        sender_name = message.data.get("sender_name") or ""
        text = message.data.get("message") or ""
        peer = message.data.get("peer")
        sender_ip = message.data.get("sender_ip")
        reply_port = message.data.get("reply_port")

        can_reply = bool(peer or (sender_ip and reply_port))
        title = self._line("message_from", {"sender": sender_name})
        self._chime()
        self._show(screen.card(title, text, hint=self._line("screen_reply_hint") if can_reply else "",
                               ringing=True))
        self.speak_dialog("message_from", {"sender": sender_name})
        self.speak(text)

        if not can_reply:
            return  # no way to send a reply even if they wanted to

        if self.ask_yesno("want_to_reply") != "yes":
            return
        self.speak_dialog("say_your_reply")
        reply_text = self.get_response()
        if not reply_text:
            return

        # the reply goes back the way the message came
        if peer:
            result = self._send_peers([peer], reply_text)
            ok = bool(result and result.get("delivered"))
        else:
            lan = lan_module()
            ok = lan is not None and getattr(self, "lan", None) is not None and lan.send_message(
                sender_ip, reply_port, self._own_name() or "",
                normalize_code(self.settings.get("intercom_code")) or "",
                reply_text, self.lan.port) == lan.STATUS_OK
        self._show(screen.card(title, text, reply=reply_text, state=ok,
                               hint=self._line("reply_sent" if ok else "reply_failed")))
        self.speak_dialog("reply_sent" if ok else "reply_failed")

    # -----------------------------------------------------------
    # Setting up the LAN way
    # -----------------------------------------------------------
    @intent_handler("set_intercom_code.intent")
    def handle_set_intercom_code(self, message):
        code = normalize_code(message.data.get("code"))
        if code is None:
            self.speak_dialog("code_not_understood")
            return
        self.settings["intercom_code"] = code
        self._update_lan()
        self.speak_dialog("code_set")

    @intent_handler("set_intercom_name.intent")
    def handle_set_intercom_name(self, message):
        name = normalize_name(message.data.get("name"))
        if name is None:
            self.speak_dialog("name_not_understood")
            return
        self.settings["intercom_name"] = name
        self._update_lan()
        self.speak_dialog("name_set", {"name": name})

    # -----------------------------------------------------------
    # Sending
    # -----------------------------------------------------------
    def _locale_file(self, name):
        """locale/<lang>/<name> in this device's language (or its nearest), or None."""
        lang = (self.lang or "en-us").lower()
        base = Path(self.res_dir) / "locale"
        # the folder whatever the case of its tag: "pt-pt" is locale/pt-PT
        folder = next((d.name for d in base.iterdir() if d.name.lower() == lang), lang) if base.is_dir() else lang
        path = base / folder / name
        if not path.exists():
            candidates = sorted((Path(self.res_dir) / "locale").glob(lang.split("-")[0] + f"-*/{name}"))
            path = candidates[0] if candidates else Path(self.res_dir) / "locale" / "en-US" / name
        return path if path.exists() else None

    def _voc(self, name):
        """The phrases of locale/<lang>/<name>.voc, longest first."""
        path = self._locale_file(f"{name}.voc")
        if path is None:
            return []
        words = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip().lower()
            if line and not line.startswith("#"):
                words.extend(p.strip() for p in line.split("|") if p.strip())
        return sorted(set(words), key=len, reverse=True)

    def _message_separators(self):
        return self._voc("message_separator")

    def _split_target_and_text(self, target_raw):
        """"bedroom saying dinner is ready" -> ("bedroom", "dinner is
        ready"). Padatious can match the one-shot sentence against
        send_message.intent too, putting the whole rest of the sentence
        into {target}; this recovers the message from it. The separator
        words are in message_separator.voc per language."""
        target_raw = (target_raw or "").strip()
        lowered = target_raw.lower()
        best = None
        for sep in self._message_separators():
            m = re.search(r"\b" + re.escape(sep) + r"\b", lowered)
            if m and m.start() > 0 and (best is None or m.start() < best.start()):
                best = m
        if best is None:
            return target_raw, None
        target = target_raw[:best.start()].strip()
        text = target_raw[best.end():].strip()
        return target, (text or None)

    def _is_all(self, target):
        """"all devices", "alle enheder", "the whole house" (all_devices.voc)."""
        return any(re.search(r"\b" + re.escape(w) + r"\b", target) for w in self._voc("all_devices"))

    def _peer_devices(self):
        """The devices peers can send a message to, or None when peers
        isn't here, or doesn't carry the intercom from this device."""
        answer = self.bus.wait_for_response(Message("ovos.peers.get"), "ovos.peers.get.response", timeout=2)
        if answer is None or not isinstance(answer.data, dict):
            return None
        self._peers = answer.data
        if PEERS_NS not in (answer.data.get("offering") or []):
            return None
        return [d for d in answer.data.get("devices") or [] if PEERS_NS in (d.get("offers") or [])]

    def _send_peers(self, ids, text, satellite=None):
        """Send through peers to these device ids; what ovos.peers.sent
        said ({"delivered", "unreachable", "refused"}), or None. `satellite`:
        the name of the satellite it is from, when one asked (#13)."""
        send = uuid.uuid4().hex
        done = threading.Event()
        result = {}

        def sent(message):
            if (message.data or {}).get("id") == send:
                result.update(message.data)
                done.set()
        self.bus.on(PEERS_SENT, sent)
        try:
            self.bus.emit(Message(PEERS_MESSAGE, {"text": text[:MAX_TEXT], **({"satellite": satellite} if satellite else {})},
                                  {"peers_to": list(ids), "peers_send": send}))
            done.wait(SEND_WAIT)
        finally:
            self.bus.remove(PEERS_SENT, sent)
        return result or None

    def _who(self, target, devices, on_lan, everyone):
        """(peers device ids, LAN names) a spoken target means."""
        peer_ids = []
        if devices:
            if everyone:
                peer_ids = [d["id"] for d in devices]
            else:
                names = {}
                for d in devices:
                    for n in (d.get("name"), d.get("room")):
                        if normalize_name(n):
                            names.setdefault(normalize_name(n), []).append(d["id"])
                for n in match(target, names):
                    peer_ids.extend(i for i in names[n] if i not in peer_ids)
        lan_names = list(on_lan) if everyone else match(target, on_lan)
        return peer_ids, lan_names

    def _satellites_for(self, target, everyone, origin, taken):
        """The satellites a spoken target means - never the one that asked,
        and never one a peers device or the LAN of the same name reaches."""
        sats = {p: s for p, s in getattr(self, "_satellites", {}).items() if p != origin}
        if everyone:
            found = list(sats)
        else:
            names = {}
            for p, s in sats.items():
                names.setdefault(normalize_name(s["name"]), []).append(p)
            found = [p for n in match(target, names) for p in names[n]]
        return [p for p in found if normalize_name(sats[p]["name"]) not in taken]

    def _send(self, target_raw, text=None, origin=None):
        """Send `text` to the device(s) a spoken target means, asking for
        the text first when the sentence didn't include it. `origin`: the
        satellite that asked (#13) - the message is then from it."""
        target = normalize_name(target_raw)
        if target is None:
            self.speak_dialog("target_not_understood")
            return
        everyone = target == ALL or self._is_all(target)

        devices = self._peer_devices()
        lan = lan_module() if getattr(self, "lan", None) is not None else None
        on_lan = lan.scan() if lan else {}
        peer_ids, lan_names = self._who(target, devices, on_lan, everyone)
        taken = {normalize_name(d.get("name")) for d in devices or [] if d["id"] in peer_ids} | set(lan_names)
        sat_peers = self._satellites_for(target, everyone, origin, taken)
        sender = (self._satellites.get(origin) or {}).get("name") if origin else None

        if not peer_ids and not lan_names and not sat_peers:
            if devices is None and lan is None and not getattr(self, "_satellites", {}):
                self.speak_dialog("no_way_to_send")
            elif everyone:
                self.speak_dialog("no_devices")
            else:
                self.speak_dialog("target_not_found", {"target": target_raw})
            return
        if lan_names and not peer_ids and not sat_peers and not (sender or self._own_name()):
            self.speak_dialog("own_name_not_set")
            return

        if not text:
            self.speak_dialog("what_to_say")
            text = self.get_response()
            if not text:
                return

        delivered, failed, refused, statuses = [], [], [], []
        if peer_ids:
            result = self._send_peers(peer_ids, text, **({"satellite": sender} if sender else {})) or {
                "unreachable": [{"id": i, "name": i} for i in peer_ids]}
            delivered += result.get("delivered") or []
            refused += result.get("refused") or []
            failed += result.get("unreachable") or []
            if origin:                          # their answer goes back to the satellite
                for d in result.get("delivered") or []:
                    self._asked_from[d["id"]] = (origin, time.monotonic())
        for peer in sat_peers:                  # said on the satellite (HiveMind)
            self._say_on_satellite(peer, sender or self._own_name() or "", text)
            delivered.append({"id": peer, "name": self._satellites[peer]["name"]})
        got = {d["id"] for d in delivered + refused} | {normalize_name(d.get("name")) for d in delivered + refused}
        code = normalize_code(self.settings.get("intercom_code")) or ""
        for name in lan_names:
            info = on_lan[name]
            if info.get("peer") in got or name in got:
                continue                        # reached through peers already: never twice
            status = lan.send_message(info["ip"], info["port"], sender or self._own_name() or "", code, text,
                                      self.lan.port)
            statuses.append(status)
            entry = {"id": info.get("peer") or name, "name": name}
            (delivered if status == lan.STATUS_OK else failed).append(entry)
        # a device peers couldn't reach, but the LAN did, wasn't missed
        reached = {d["id"] for d in delivered} | {normalize_name(d["name"]) for d in delivered}
        failed = [d for d in failed if d["id"] not in reached and normalize_name(d["name"]) not in reached]

        if delivered and not failed and not refused:
            key, data = "message_sent", {}
        elif delivered:
            key, data = "message_sent_some", {"missing": ", ".join(d["name"] for d in failed + refused)}
        elif everyone:
            key, data = "not_delivered_any", {}
        elif refused:
            key, data = "target_refused", {"target": target_raw}
        elif lan and statuses and all(s == lan.STATUS_WRONG_CODE for s in statuses):
            key, data = "target_code_mismatch", {"target": target_raw}
        elif lan and statuses and all(s == lan.STATUS_NO_CODE_SET for s in statuses):
            key, data = "target_no_code_set", {"target": target_raw}
        else:
            key, data = "target_unreachable", {"target": target_raw}
        # on the sending device: a small card that says whether it arrived (#8)
        self._show(screen.card(self._line(key, data), text, state=bool(delivered)))
        if data:
            self.speak_dialog(key, data)
        else:
            self.speak_dialog(key)

    # -----------------------------------------------------------
    # The control panel page
    # -----------------------------------------------------------
    def _status(self):
        """How this device sends, whether it takes messages, and where to."""
        devices = self._peer_devices()
        rows = [{"id": d["id"], "name": d.get("name") or d["id"], "room": d.get("room") or "", "via": "house"}
                for d in devices or []]
        lan = lan_module() if getattr(self, "lan", None) is not None else None
        if lan:
            known = {r["id"] for r in rows} | {normalize_name(r["name"]) for r in rows}
            for name, info in sorted(lan.scan().items()):
                if info.get("peer") not in known and name not in known:
                    rows.append({"id": "lan:" + name, "name": name, "room": "", "via": "lan"})
        way = ("both" if lan else "house") if devices is not None else ("lan" if lan else "none")
        receive = self._receives()
        return {"way": way, "can_send": way != "none", "receive": receive,
                "receive_state": "yes" if receive else "no", "devices": rows}

    def _handle_status(self, message):
        self.bus.emit(message.response(self._status()))

    def _handle_test(self, message):
        """A test message to one device of the page's list."""
        target = str((message.data or {}).get("id") or "")
        path = self._locale_file("test_message.dialog")
        text = path.read_text(encoding="utf-8").strip().splitlines()[0] if path else "test"
        ok = False
        if target.startswith("lan:"):
            lan = lan_module() if getattr(self, "lan", None) is not None else None
            info = lan.scan().get(target[4:]) if lan else None
            ok = bool(info) and lan.send_message(
                info["ip"], info["port"], self._own_name() or "",
                normalize_code(self.settings.get("intercom_code")) or "", text, self.lan.port) == lan.STATUS_OK
        elif target:
            result = self._send_peers([target], text)
            ok = bool(result and result.get("delivered"))
        self.bus.emit(message.response({"ok": True} if ok else {"error": "intercom.err.test"}))

    @intent_handler("send_message.intent")
    def handle_send_message(self, message):
        target_raw, text = self._split_target_and_text(message.data.get("target"))
        self._send(target_raw, text, origin=self._satellite_of(message))

    @intent_handler("send_message_with_text.intent")
    def handle_send_message_with_text(self, message):
        target_raw, text = self._split_target_and_text(message.data.get("target"))
        text = (message.data.get("message") or "").strip() or text
        self._send(target_raw, text, origin=self._satellite_of(message))

    @intent_handler("say_in.intent")
    def handle_say_in(self, message):
        """"say it in the kitchen" - asks what to say."""
        self._send(message.data.get("target"), origin=self._satellite_of(message))

    @intent_handler("say_everywhere.intent")
    def handle_say_everywhere(self, message):
        """"say it on all devices" - asks what to say."""
        self._send(ALL, origin=self._satellite_of(message))
