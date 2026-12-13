"""Shared pytest fixtures for the intercom skill test suite. The package is
installed (pip install -e .), so it is imported as ovos_skill_intercom, with
its own modules - common and lan - as they are installed."""
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# the tests import their helpers from here (pytest runs in importlib mode)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ovos_skill_intercom as _module  # noqa: E402
import ovos_skill_intercom.lan  # noqa: E402,F401  (the [lan] extra is installed for the tests)

ROOT = Path(__file__).resolve().parents[1]
Intercom = _module.Intercom


def bare_skill(monkeypatch, bus=None, settings=None):
    """An Intercom with no OVOS around it: the bus is a mock unless one is given."""
    s = Intercom.__new__(Intercom)
    s.log = MagicMock()
    s.skill_id = "ovos-skill-intercom.test"
    s.status = MagicMock()
    s._bus = bus if bus is not None else MagicMock()
    s._settings = dict(settings or {})
    monkeypatch.setattr(Intercom, "lang", "en-us", raising=False)
    s.res_dir = str(ROOT)
    s._lang_resources = {}
    s.lan = None
    s._peers = {}
    s._satellites, s._asked_from = {}, {}
    return s


@pytest.fixture
def skill(monkeypatch):
    return bare_skill(monkeypatch)
