"""Regression tests for the module-level singleton guards against a
confirmed platform bug (OpenVoiceOS/ovos-core#887): plugin skills can
be instantiated twice at startup. Two separate resources need
guarding, not one: the HTTP listener (_active_server) and the mDNS
advertisement (_active_advertisement) - guarding only the server was
tried first and found insufficient (the second instance's own mDNS
registration failed outright because the stale first instance's
advertisement was still live). Both live in lan.py, the LAN way."""
import socket
from unittest.mock import MagicMock

import pytest

import ovos_skill_intercom.lan as mod


def _skill(code="1234"):
    s = MagicMock()
    s.settings = {"intercom_code": code}
    return s


@pytest.fixture(autouse=True)
def _reset_singleton_state():
    mod._active_server = None
    mod._active_advertisement = None
    yield
    if mod._active_server is not None:
        try:
            mod._active_server.stop()
        except Exception:
            pass
    mod._active_server = None
    mod._active_advertisement = None


def test_first_start_sets_active_server():
    lan = mod.Lan(_skill())
    lan.start()
    assert mod._active_server is lan.server
    lan.stop()


def test_second_start_stops_the_first_and_becomes_active():
    """The race from ovos-core#887: two instances both start. Only the
    second's server remains running - the first's port is really closed."""
    first = mod.Lan(_skill())
    first.start()
    first_server, first_port = first.server, first.server.port

    second = mod.Lan(_skill())
    second.start()
    assert mod._active_server is second.server is not first_server
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", first_port), timeout=1).close()
    second.stop()


def test_stop_of_stale_instance_does_not_raise_or_clear_the_active_one():
    first = mod.Lan(_skill())
    first.start()
    second = mod.Lan(_skill())
    second.start()
    first.stop()                               # its server is stopped already
    assert mod._active_server is second.server
    second.stop()
    assert mod._active_server is None


# ---------------------------------------------------------------
# mDNS advertisement singleton - a fake Zeroconf (no multicast), still
# exercising the real advertise/unadvertise code paths.
# ---------------------------------------------------------------

class _FakeZeroconf:
    def __init__(self):
        self.registered = []
        self.unregistered = []
        self.closed = False

    def register_service(self, info):
        self.registered.append(info)

    def unregister_service(self, info):
        self.unregistered.append(info)

    def close(self):
        self.closed = True


@pytest.fixture
def fake_mdns(monkeypatch):
    monkeypatch.setattr(mod, "Zeroconf", _FakeZeroconf)
    monkeypatch.setattr(mod, "get_local_ip", lambda: "192.168.1.50")


def _advertised(name="living room", peer=None):
    lan = mod.Lan(_skill())
    lan.start()
    lan.advertise(name, peer)
    return lan


def test_first_advertisement_registers_and_sets_active(fake_mdns):
    lan = _advertised(peer="a-pi")
    zc, info = mod._active_advertisement
    assert zc.registered == [info] and info.properties == {b"peer": b"a-pi"}
    lan.stop()


def test_second_advertisement_unregisters_the_stale_one_first(fake_mdns):
    first = _advertised()
    first_zc, first_info = mod._active_advertisement
    second = _advertised()
    assert first_zc.unregistered == [first_info] and first_zc.closed is True
    second_zc, second_info = mod._active_advertisement
    assert second_zc is not first_zc and second_zc.registered == [second_info]
    second.stop()


def test_stop_clears_active_advertisement_only_if_still_self(fake_mdns):
    first = _advertised()
    second = _advertised()
    first.stop()
    assert mod._active_advertisement is not None and mod._active_advertisement[0] is second._zc
    second.stop()
    assert mod._active_advertisement is None


def test_same_name_is_not_advertised_again(fake_mdns):
    lan = _advertised()
    zc = lan._zc
    lan.advertise("Living Room")
    assert lan._zc is zc
    lan.advertise("Living Room", "a-pi")       # its peers id came: advertised again
    assert lan._zc is not zc
    lan.stop()
