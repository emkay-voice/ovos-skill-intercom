"""The local-network way: zeroconf + a small HTTP server, for plain OVOS
installs that are in no house and no My Emkay. Optional - installed with
``ovos-skill-intercom[lan]`` and used only when a household code is set.
Never in a browser (Emkay): it can neither listen nor browse there.

Proportionate to "keep casual LAN presence out", the same security level
as a household WiFi password, not "defend against a targeted attacker" -
see DEVELOPMENT.md "Threat model". Through peers, messages are encrypted
and the house decides who may send to whom; this way only has the code.
"""
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from ovos_bus_client.message import Message
from zeroconf import ServiceBrowser, ServiceInfo, ServiceListener, Zeroconf

from .common import INCOMING_MESSAGE_BUS_EVENT, match, normalize_code, normalize_name

SERVICE_TYPE = "_ovosintercom._tcp.local."

# Response statuses the receiver's HTTP endpoint can return - see
# DEVELOPMENT.md "Wire protocol" for the full request/response shape.
STATUS_OK = "ok"
STATUS_NO_CODE_SET = "no_code_set"
STATUS_WRONG_CODE = "wrong_code"


def get_local_ip():
    """Best-effort local IP detection via a UDP 'connect' that never
    actually sends any data - just asks the OS which local address
    and interface it would use for that destination. Works even with
    no real internet access, as long as a route exists. See
    DEVELOPMENT.md "Why not depend on ovos-skill-network-scanner"."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


# ---------------------------------------------------------------
# mDNS - advertise this device so others find its address by name,
# and browse for the others. Carries NO secret (mDNS TXT records are
# broadcast in cleartext): only, when the device is in peers too, its
# peers device id - so a sender that reached it through peers doesn't
# send it the same message again over the LAN.
# ---------------------------------------------------------------

def build_service_info(name, ip, port, peer_id=None):
    return ServiceInfo(
        SERVICE_TYPE,
        f"{name}.{SERVICE_TYPE}",
        addresses=[socket.inet_aton(ip)],
        port=port,
        properties={"peer": peer_id} if peer_id else {},
    )


class _PeerCollectingListener(ServiceListener):
    """Collects every advertised intercom device as plain data - no
    skill or bus here, so it is testable on its own."""

    def __init__(self):
        self.found = {}

    def add_service(self, zc, type_, name):
        info = zc.get_service_info(type_, name)
        if info is None:
            return
        addresses = info.parsed_addresses()
        if not addresses:
            return
        peer_name = name[: -(len(SERVICE_TYPE) + 1)] if name.endswith(SERVICE_TYPE) else name
        found = {"ip": addresses[0], "port": info.port}
        props = info.properties if isinstance(info.properties, dict) else {}
        peer = props.get(b"peer")
        if isinstance(peer, bytes) and peer:
            found["peer"] = peer.decode("utf-8", "replace")
        self.found[normalize_name(peer_name)] = found

    def remove_service(self, zc, type_, name):
        pass

    def update_service(self, zc, type_, name):
        self.add_service(zc, type_, name)


def scan(timeout=3):
    """Every intercom device on the LAN: {normalized name: {"ip", "port",
    "peer"?}}. A fresh, short scan per send rather than a browser kept
    running - messages are infrequent, a few seconds is fine."""
    zc = Zeroconf()
    listener = _PeerCollectingListener()
    try:
        ServiceBrowser(zc, SERVICE_TYPE, listener)
        time.sleep(timeout)
        return dict(listener.found)
    except Exception:
        return {}
    finally:
        zc.close()


def discover_peer(target_name, timeout=3):
    """{"ip", "port"} of the device a spoken target means, or None - see
    common.match() for how "the bedroom" finds "bedroom"."""
    found = scan(timeout)
    names = match(target_name, found)
    return found[names[0]] if names else None


# ---------------------------------------------------------------
# Wire protocol - a single HTTP POST endpoint, as narrow as possible:
# it accepts exactly {sender_name, code, message, reply_port} and can
# only ever result in the message being SAID on the receiving end.
# Requests are handled in a background thread outside OVOS' own bus
# thread - the handler does only the minimum (parse, check the code,
# answer) and hands the rest to the skill over the bus. See
# DEVELOPMENT.md "Bridging a background thread into OVOS's bus".
# ---------------------------------------------------------------

def send_message(ip, port, sender_name, code, message, reply_port, timeout=5):
    """POSTs a message to a peer's intercom endpoint. Returns the
    peer's status string, or None if the peer couldn't be reached at
    all - None is a DIFFERENT case from any STATUS_* value."""
    import http.client
    body = json.dumps({
        "sender_name": sender_name,
        "code": code,
        "message": message,
        "reply_port": reply_port,
    }).encode("utf-8")
    conn = http.client.HTTPConnection(ip, port, timeout=timeout)
    try:
        conn.request("POST", "/message", body=body,
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        return data.get("status")
    except Exception:
        return None
    finally:
        conn.close()


def _make_handler(skill):
    """A handler class bound to this skill instance (HTTPServer wants a
    class, instantiated per request, so state goes in by closure)."""

    class IntercomRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # don't spam OVOS's logs with routine HTTP access lines

        def do_POST(self):
            if self.path != "/message":
                self.send_response(404)
                self.end_headers()
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                self.send_response(400)
                self.end_headers()
                return

            own_code = normalize_code(skill.settings.get("intercom_code"))
            sender_code = normalize_code(payload.get("code"))

            if own_code is None:
                status = STATUS_NO_CODE_SET
            elif sender_code != own_code:
                status = STATUS_WRONG_CODE
            else:
                status = STATUS_OK

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"status": status}).encode("utf-8"))

            if status == STATUS_OK:
                skill.bus.emit(Message(INCOMING_MESSAGE_BUS_EVENT, {
                    "sender_name": payload.get("sender_name") or "",
                    "message": payload.get("message") or "",
                    "sender_ip": self.client_address[0],
                    "reply_port": payload.get("reply_port"),
                }))

    return IntercomRequestHandler


class IntercomServer:
    """The background HTTPServer. Port 0: the OS picks a free one, and
    it is advertised via mDNS, so nothing needs to know it in advance."""

    def __init__(self, skill):
        self.skill = skill
        self.httpd = HTTPServer(("0.0.0.0", 0), _make_handler(skill))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def port(self):
        return self.httpd.server_address[1]

    def start(self):
        self.thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


# Module-level (not per-instance) singleton guards against a
# confirmed platform bug (OpenVoiceOS/ovos-core#887) that can
# instantiate every plugin skill on a device TWICE at startup. Two
# separate resources need this, not one: the HTTP listener and the
# mDNS registration - guarding only the server was found insufficient
# by live testing (the second registration failed outright while the
# first, same-named advertisement was still live, leaving peers
# pointed at a dead port). See DEVELOPMENT.md "Self-healing against
# duplicate instantiation".
_active_server = None
_active_advertisement = None  # (Zeroconf, ServiceInfo) tuple, or None
_active_server_lock = threading.Lock()


class Lan:
    """The LAN way for one skill instance: its server and advertisement."""

    def __init__(self, skill):
        self.skill = skill
        self.server = None
        self._zc = None
        self._info = None
        self.advertised = None          # (name, peer id) now advertised

    @property
    def port(self):
        return self.server.port if self.server else None

    def start(self):
        global _active_server
        with _active_server_lock:
            if _active_server is not None:
                self.skill.log.warning(
                    "Another Intercom instance's server is already running in this "
                    "process (OpenVoiceOS/ovos-core#887) - stopping the stale one.")
                try:
                    _active_server.stop()
                except Exception:
                    self.skill.log.exception("Failed to stop stale Intercom server")
            self.server = IntercomServer(self.skill)
            self.server.start()
            _active_server = self.server

    def stop(self):
        global _active_server
        self.unadvertise()
        if self.server is None:
            return
        try:
            self.server.stop()
        except Exception:
            pass        # stopped already by a later duplicate instance - not an error
        with _active_server_lock:
            if _active_server is self.server:
                _active_server = None
        self.server = None

    def advertise(self, name, peer_id=None):
        """Advertise this device under ``name`` (again, if it changed)."""
        global _active_advertisement
        name = normalize_name(name)
        if (name, peer_id) == self.advertised:
            return
        self.unadvertise()
        ip = get_local_ip()
        if name is None or ip is None or self.server is None:
            return
        with _active_server_lock:
            if _active_advertisement is not None:
                old_zc, old_info = _active_advertisement
                try:
                    old_zc.unregister_service(old_info)
                except Exception:
                    pass
                try:
                    old_zc.close()
                except Exception:
                    pass
                _active_advertisement = None
            zc = Zeroconf()
            info = build_service_info(name, ip, self.server.port, peer_id)
            try:
                zc.register_service(info)
                self._zc, self._info = zc, info
                self.advertised = (name, peer_id)
                _active_advertisement = (zc, info)
            except Exception:
                self.skill.log.exception("Failed to register intercom mDNS service")

    def unadvertise(self):
        global _active_advertisement
        zc, info = self._zc, self._info
        if zc is not None and info is not None:
            try:
                zc.unregister_service(info)
            except Exception:
                pass
            try:
                zc.close()
            except Exception:
                pass
            with _active_server_lock:
                if _active_advertisement is not None and _active_advertisement[0] is zc:
                    _active_advertisement = None
        self._zc = self._info = None
        self.advertised = None
