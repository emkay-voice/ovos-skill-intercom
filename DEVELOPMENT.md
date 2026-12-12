# Development

## Why fixed intents, and the non-negotiable speak-only boundary

See README.md and the module docstring in `__init__.py` for the full
reasoning - the single sentence that matters most: **this skill
speaks messages, it never executes commands**. A received message is
only ever passed to `self.speak()`, never routed through the intent
pipeline. That boundary is why this can be a small, self-contained
skill instead of a much bigger, much more dangerous piece of
infrastructure - see "Why not just relay to the target's messagebus"
and "Why this isn't a smaller HiveMind" in the README.

## Two ways: through the house first, the local network as an option

Since 0.3 a message goes **through peers** ([ovos-PHAL-plugin-peers](https://github.com/emkay-voice/ovos-PHAL-plugin-peers))
when the device is in a house or a My Emkay, and over **the local network**
(zeroconf + HTTP, `lan.py`) only for plain OVOS installs in no house:

- `__init__.py` - the skill: intents, receiving, and picking the way.
- `common.py` - what both share: `normalize_code()`, `normalize_name()`,
  `match()` (how a spoken target finds a device) and the incoming bus event.
- `lan.py` - the LAN way. Imported only when zeroconf is installed (the
  `[lan]` extra), never in a browser, and started only while a household code
  is set.

Why both, in one skill: peers is the better way - encrypted, no code to say,
the house decides who may send, and it works in Emkay. But a plain OVOS with
no house should still have an intercom without setting one up. Splitting the
LAN way into a skill of its own was considered and rejected: two skills would
claim the same sentences ("send a message to the bedroom") and fight over
them in the intent pipeline, and the reply and "all devices" across both ways
would need a protocol between two skills. One skill with an optional extra
gives the same separation without that.

### Through peers

The message is peers' addressed offer `ovos.intercom` (its SPEC.md 2.4):

```python
Message("ovos.intercom.message", {"text": "dinner is ready"},
        {"peers_to": ["<device id>", ...], "peers_send": "<id>"})
```

- The skill resolves the spoken target itself, from `ovos.peers.get`'s
  devices that have the offer (names and rooms, with `match()` - the same
  rule peers uses), and sends to their ids. "all devices" (`all_devices.voc`)
  sends to all of them.
- Peers answers once per device and ends with `ovos.peers.sent {id,
  delivered, unreachable, refused}`; the skill waits for its own id.
- On the receiving device the message arrives with `context.peers = {from,
  name, request}`. The skill answers `{"ok": true}` at once with
  `message.response()` (as a doorbell rings whether or not anyone answers),
  then hands it to its own bus thread to be said. A message **without**
  `context.peers` is the device's own, on its way out, and is ignored - the
  sending skill hears its own emit too.
- `ovos.intercom.ping` is answered so peers' probe sees the intercom runs
  here: that is what makes peers offer `ovos.intercom` on this device, with
  no configuration. `ovos.peers.probe` on start makes it look at once.
- Peers never lets `speak` or an utterance cross; only
  `ovos.intercom.message`, with its text, ever does. The text is capped at
  1000 characters and its whitespace collapsed.

### Both together

Peers first; then, over the LAN, the targets peers didn't deliver to. A LAN
device that is also in peers advertises its peers device id in its mDNS TXT
record (`peer`, not a secret), so the sender skips it when peers reached it
- never the same message twice. A reply goes back the way the message came:
to `context.peers.from` through peers, or to the sender's IP and reply port
over the LAN.

### The control panel page

`controlpanel.json` (the control panel's format: its docs/controlpanel-json.md),
with its words in `locale/<lang>/controlpanel.json` and the menu icon
`controlpanel.svg` (an outline of the app icon). It replaces
`settingsmeta.json`: the forms save the skill's own `settings.json`.

- `ovos.intercom.status` - `{way, can_send, receive, receive_state, devices}`:
  `way` is `house`, `lan`, `both` or `none`; `devices` are peers' devices
  that have the intercom (`via: house`) and, with the LAN on, the LAN's that
  peers doesn't know (`via: lan`, id `lan:<name>`).
- `ovos.intercom.test` - `{id}`: `test_message.dialog` sent to that device;
  `{"ok": true}` or `{"error": "intercom.err.test"}`.
- `receive` (default true). Off: the ping answers `{"receive": false}`, so
  peers (≥ 0.3) makes `ovos.intercom` *send-only* here - the device still
  sends, the others never see it as a receiver; a message that comes anyway
  is answered `not_receiving`; and it isn't advertised on the LAN (the server
  stays, for replies). Changing it sends `ovos.peers.probe`, so peers looks
  at once.

## Article-stripping via substring match, not per-locale article lists

Caught via live testing on real hardware (two devices on the actual
LAN), not a unit test guess: `"send a message to the bedroom"`
resolves to `send_message.intent`'s `{target}` slot as `"the
bedroom"` - Padatious captures whatever follows "to " literally, it
doesn't know "the" is a droppable article. Meanwhile a device only
ever advertises its bare configured name (`"bedroom"`) via mDNS.
`normalize_name()` lowercases and collapses whitespace but never
stripped articles, so an exact-match lookup failed on completely
ordinary phrasing - `discover_peer("the bedroom")` couldn't find a
device advertised as `"bedroom"`, and the user was correctly, if
misleadingly, told "I can't find a device called the bedroom".

Fixed by checking substring containment as a fallback after an exact
match fails (now `common.match()`, the same rule peers uses for
`context.peers_to`; the longest contained name wins, and a name must be at
least 3 letters to be found inside a target): if a known device's normalized name is CONTAINED in the
normalized spoken target, treat it as a match. This generalizes
across "the"/"a"/"an" and equivalent leading articles in other
languages without needing a maintained per-locale article list -
`"the bedroom"` contains `"bedroom"`; `"det soveværelse"` would
contain `"soveværelse"` the same way, no da-dk-specific code needed.
The check is deliberately one-directional (device name found IN the
spoken target, not the reverse) - a device named just `"a"` matching
every utterance containing the letter "a" would be a much worse
failure mode than the one this fixes.

## Threat model: a WiFi-password-equivalent, not HiveMind-grade

The shared household code is proportionate to "keep casual LAN
presence out," not "defend against a targeted attacker." Concretely,
and disclosed rather than glossed over:
- The code is sent in **cleartext** inside the HTTP POST body on
  every message - anyone passively sniffing LAN traffic could
  capture it. Acceptable for a trusted home LAN, the same trust
  boundary a WiFi password itself already assumes.
- The receiver **tells the sender** whether a code mismatch or a
  missing code was the reason a message wasn't delivered
  (`STATUS_WRONG_CODE` / `STATUS_NO_CODE_SET`), rather than staying
  silent either way. This is a deliberate trade-off, not an
  oversight: knowing "the code's wrong" vs. "nothing's configured
  yet" is far more useful for a household member fixing a real setup
  problem than it is dangerous as an oracle for guessing a 4-digit-
  or-passphrase-strength secret in a household-trust setting - but it
  IS marginally more information than staying completely silent on
  every rejection would leak. Worth being explicit that this was a
  deliberate choice, not something overlooked.
- No encryption on the wire at all (plain HTTP, not HTTPS) - same
  trust boundary as above; adding TLS would need certificate
  management this project has no infrastructure for yet.

## Why not depend on ovos-skill-network-scanner

Investigated and rejected. `ovos-skill-network-scanner` registers its
own `ovos.plugin.skill` entry point
(confirmed in its `setup.py`) - declaring it as a pip dependency of
this skill would cause OVOS's plugin manager to discover and
potentially load network-scanner as an active skill on every device
that installs this one, whether or not that was wanted, plus pull in
its `mac-vendor-lookup` dependency for a device that may not want
network scanning at all. On top of that side effect, the actual code
overlap turned out smaller than it first looked: network-scanner
*passively browses* for already-existing, standard service types
(Chromecast, printers, ...); this skill needs to both *advertise* its
own custom service type and browse specifically for that type - a
different task, not the same function reused. `get_local_ip()` is
duplicated here (a small, well-known UDP-connect trick, not a
meaningful chunk of unique logic) rather than imported.

## Household-wide shared code, not pairwise pairing

Every device that should participate says the SAME code once
(`"set intercom code to ..."`) rather than each PAIR of devices
needing its own separate secret - scales linearly (N devices = N
spoken setup commands) instead of quadratically (N devices =
N*(N-1)/2 pairwise setups), which matters a lot once a household has
more than 2-3 intercom-capable devices. The code is just a normalized
STRING comparison (see `normalize_code()`), not a parsed number - a
passphrase and a digit PIN are equally valid, whichever a household
prefers.

## The LAN way is on only with a code

Up to 0.2 a device advertised itself as soon as it had a name, even
without a code, so a sender got `target_no_code_set` rather than "not
found". Since 0.3 the LAN way is opt-in: the server and the advertisement
run only while a household code is set - a device in a house needs no code
at all, and shouldn't open a port on the LAN for nothing. The name defaults
to the device's name in the house. `target_no_code_set` is still said when
an older device answers that way. The code itself is never in the advertised
mDNS data.

## Wire protocol (the LAN way)

A single HTTP POST endpoint (`/message`) on a dynamically-chosen
port (`HTTPServer(("0.0.0.0", 0), ...)` - the OS picks a free port,
advertised via mDNS, so there's no fixed-port collision risk across
devices or other services).

Request body:
```json
{"sender_name": "...", "code": "...", "message": "...", "reply_port": 1234}
```

Response body:
```json
{"status": "ok" | "no_code_set" | "wrong_code"}
```

Including the sender's own `reply_port` in the request means a
reply can be sent directly back to the request's source IP (captured
from the HTTP connection itself) + that port - no second mDNS lookup
needed to send a reply, and it's inherently addressed back to the
exact device that sent the original message, not a fresh
name-based lookup that could resolve differently if IPs changed
in between.

`send_message()` returns `None` (not a `STATUS_*` string) when the
peer couldn't be reached at all (timeout, connection refused,
malformed response) - callers must distinguish "unreachable" from
"reachable but rejected", they are not the same case.

## Bridging a background thread into OVOS's bus

The HTTP listener runs in its own background thread
(`threading.Thread(target=httpd.serve_forever)`), entirely outside
OVOS's own event/bus thread. Calling `self.speak_dialog()` or
`self.get_response()` directly from that thread would not be safe -
those are designed to be called from the skill's normal, bus-driven
execution context. The request handler therefore does ONLY the
minimum safe work itself (parse the JSON body, validate the code,
write the HTTP response) and hands off everything interactive to
`self.bus.emit(Message(INCOMING_MESSAGE_BUS_EVENT, {...}))` - the
skill registers a handler for that event via `self.add_event(...)` in
`initialize()`, which runs on the normal thread and is where
`speak_dialog`/`ask_yesno`/`get_response` actually get called. This
is the first skill in this project family that needed to bridge a
raw background thread into OVOS's bus - worth flagging as a new
pattern, not an established one, since it hasn't been used or
reviewed anywhere else yet.

The HTTP response (`{"status": "ok"}`) is written and sent BEFORE
the bus event is emitted and the interactive speak/reply flow begins
- so the sender's "message sent" confirmation is decoupled from
whether the recipient actually engages with it, matching how a real
doorbell/intercom buzzer works: you know it rang, independent of
whether anyone answers.

## Self-healing against duplicate instantiation

Discovered during live cross-device testing, not anticipated in the
original design: **every plugin skill on an OVOS device can be
instantiated TWICE at startup** if network/internet are already
connected when `SkillManager` starts (the common case) - a genuine
platform-level race condition, filed as
[OpenVoiceOS/ovos-core#887](https://github.com/OpenVoiceOS/ovos-core/issues/887)
after confirming it affects official skills (e.g.
`ovos-skill-ddg.openvoiceos`) equally, not something specific to this
project's skills or their entry-point declarations. Root cause, as
far as traced: `SkillManager.run()` calls `_load_on_startup()`
synchronously on its own thread, while `handle_network_connected`/
`handle_internet_connected` (bus-message handlers dispatched on a
*different* thread) can fire almost immediately if the network is
already up, both ultimately reaching `load_plugin_skills()`'s
`if skill_id not in self.plugin_skills` check on a plain,
unsynchronized dict - a classic time-of-check-to-time-of-use race
that lets both threads pass the check for the same `skill_id` before
either has finished loading it.

For most skills this "only" means a harmlessly doubled spoken
response. For this skill it's a real functional problem: two live
instances means two competing background HTTP listeners and two
competing mDNS advertisements for the same device name, with no
guarantee which one a peer's `discover_peer()` ends up talking to on
any given send.

Rather than wait on an upstream fix, the LAN way (`lan.Lan`) self-heals via
module-level (not per-instance) singleton guards. **Two separate
resources need this, not one** - found out the hard way in v0.0.3,
which only guarded the HTTP server: `_active_server` tracks whichever
`IntercomServer` is currently running, and each `Lan.start()` call
stops any previously-active server before starting its own. That
alone turned out insufficient - live-tested against v0.0.3, the
SECOND instance's own mDNS registration attempt then **failed
outright** (`"Failed to register intercom mDNS service"`), because
the FIRST instance's advertisement (same device name) was still live
under zeroconf's own duplicate-name protection, even though that
first instance's HTTP server had already been stopped. Net effect:
peers would have discovered the stale, dead port, not the live one.
Fixed in v0.0.4 by adding a second, identically-patterned guard,
`_active_advertisement`, covering the mDNS registration the same way
`_active_server` covers the HTTP listener - whichever instance's
`Lan.advertise()` runs last unregisters and closes any
previous advertisement before registering its own.

`Lan.stop()` (called from the skill's `shutdown()`) is defensive both ways for both resources: safe to call
on an already-stopped server or already-unregistered advertisement
(the stale instance being torn down later), and only clears the
module-level pointer if it's still pointing at that specific
instance's own resource (so a stale instance's shutdown can't
accidentally clear the CURRENT active instance's state).

Verified with real `HTTPServer` instances (not mocked) for the server
guard, and a fake (not real-network) `Zeroconf` stand-in for the
advertisement guard - real enough to exercise the actual
register/unregister/close call sequence without needing real
multicast traffic in CI, see
`tests/test_duplicate_instantiation_guard.py`.

## Known limitations

- **No encryption, no code-guessing rate limiting.** See "Threat
  model" above.
- **A stale/renamed device can't be un-advertised remotely** - if a
  device's name is changed, its OLD advertisement is explicitly
  unregistered first (see `Lan.advertise()`), but if a device
  goes offline uncleanly (power loss rather than a graceful shutdown
  calling `shutdown()`), its mDNS advertisement can linger in other
  devices' local zeroconf caches until it naturally expires - a real,
  if minor and self-healing, rough edge.
- **Discovery is a fresh, timed scan per send (~3 seconds), not a
  cached/persistent browser** - a deliberate trade-off (see
  `lan.scan()`'s docstring): simpler, and avoids keeping a
  zeroconf browser running indefinitely for a feature used
  infrequently, at the cost of a few seconds' latency on every send.
- **A reply attempt that fails is reported generically** - the
  receiver doesn't distinguish "the original sender is now
  unreachable" from other failure modes on the reply path in v1; see
  `reply_failed.dialog`.

## Setup
```bash
git clone https://github.com/emkay-voice/ovos-skill-intercom.git
cd ovos-skill-intercom
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"        # Python 3.10-3.12: peers' aiortc pins have no wheels for newer ones yet
```

## Running tests
```bash
pytest tests/ -v
```

The package is installed (`-e`), and the tests import it as
`ovos_skill_intercom` (`tests/pytest.ini`: importlib mode, so pytest never
imports the repository root's `__init__.py` as a plain module).
`tests/test_peers.py` runs two and three skills against the real peers
(`Exchange` over loopback links): a name, a room, all devices, the reply,
the house refusing, and that only `ovos.intercom.message` crosses.

Note: `tests/test_wire_protocol.py` starts real `HTTPServer` instances
bound to `127.0.0.1` on ephemeral ports - no network access beyond
loopback, but not pure unit tests either; this is deliberate, see
that file's module docstring.

## Versioning

The version is `version` in `pyproject.toml`: `X.Y.Z`, or `X.Y.ZaN` for an
alpha (Emkay follows OpenVoiceOS' alpha channel).

## Releasing

Releases are tag-triggered (`v*`), the same way as in the other Emkay repos:
```bash
# bump version in pyproject.toml
git commit -am "vX.Y.ZaN"
git tag vX.Y.ZaN
git push && git push --tags
```
`.github/workflows/publish.yml` runs the tests and builds the wheel on every
push; on a tag it publishes to PyPI (trusted publishing, environment `pypi`)
and makes a GitHub release with the commits since the previous tag as notes.
Alpha tags become pre-releases.

## Style / conventions

- License: Apache-2.0
- `locale/<lang-code>/` layout, `skill.json` inside each locale folder
- All 14 Emkay languages: en-us, da-dk, sv-se, nb-no, de-de, fr-fr, es-es,
  it-it, nl-nl, pt-pt, pt-br, ca-es, gl-es, eu-es (all but English and
  Danish machine translated); a test checks every language has every file
  with the same `{fields}`, and that every locale file is used
