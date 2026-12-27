# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-skill-intercom/main/icon.png' card_color='#C45A28' width='50' height='50' style='vertical-align:bottom'/> Intercom

Intercom for OVOS - *"send a message to the bedroom"*, *"say it in the
kitchen"*, *"say it on all devices"* - a spoken message to another device in
the house, with an optional spoken reply sent back. Fully offline, in all of
Emkay's 14 languages: English, Danish, Swedish, Norwegian Bokmål, German,
French, Spanish, Italian, Dutch, Portuguese (Portugal and Brazil), Catalan,
Galician and Basque.

It is part of [Emkay](https://github.com/emkay-voice/emkay), OpenVoiceOS in
the browser, and works on any [OpenVoiceOS](https://openvoiceos.org).

[![Build](https://github.com/emkay-voice/ovos-skill-intercom/actions/workflows/publish.yml/badge.svg)](https://github.com/emkay-voice/ovos-skill-intercom/actions/workflows/publish.yml)
[![PyPI version](https://img.shields.io/pypi/v/ovos-skill-intercom.svg)](https://pypi.org/project/ovos-skill-intercom/)

- [The one non-negotiable boundary](#the-one-non-negotiable-boundary)
- [Usage](#usage)
- [Three ways to the other devices](#three-ways-to-the-other-devices)
- [Setup](#setup)
- [The control panel page](#the-control-panel-page)
- [Known limitations](#known-limitations)
- [Install](#install)
- [Development](#development)

## The one non-negotiable boundary

**This skill speaks messages. It never executes commands.** A
received message is only ever passed to `self.speak()` - it is never
routed through the intent pipeline, and nothing but the message's text
goes between the devices: never `speak`, never an utterance.
"Set an alarm in the bedroom from the living room" is explicitly out of
scope; that would be remote *command execution*, a categorically different
(and far more dangerous) capability than delivering a spoken message. See
[DEVELOPMENT.md](https://github.com/emkay-voice/ovos-skill-intercom/blob/main/DEVELOPMENT.md).

## Usage
```
"send a message to the bedroom"
  -> "what should I say?"
  -> [you speak the message]
  -> "message sent"

[on the bedroom device]
  "message from living room"
  [message is spoken]
  "do you want to reply?"
  -> "yes" -> "go ahead, say your reply" -> [you speak it] -> "reply sent"
```

Say the message in the same sentence, send it to a room, or to every device:
```
"send a message to the bedroom saying dinner is ready"   -> "message sent"
"say it in the kitchen"                                  -> "what should I say?"
"say it on all devices"                                  -> "what should I say?"
"send a message to all devices saying dinner is ready"
```
```
"send en besked til soveværelset og sig maden er klar"   (Danish)
"sig det i køkkenet" / "sig det på alle enheder"
"sag es in der küche" / "sag es auf allen geräten"       (German)
"dis-le dans la cuisine" / "dis-le sur tous les appareils" (French)
"dilo en la cocina" / "dilo en todos los dispositivos"   (Spanish)
"dillo in cucina" / "dillo su tutti i dispositivi"       (Italian)
"zeg het in de keuken" / "zeg het op alle apparaten"     (Dutch)
"diz isso na cozinha" / "fala isso na cozinha"           (Portuguese, Portugal / Brazil)
```

All languages but English and Danish are machine translated - corrections
from native speakers are very welcome, here or through
[OVOS Localize](https://github.com/OpenVoiceOS/ovos-localize).

When some devices got the message and some didn't, it says which didn't.

## On a screen

On a device with a screen (Emkay, a Mark II, any OVOS GUI) a message is seen as well as heard: a short chime, then a ringing card with who it's from, the message as text – to read if you missed it – and how to answer. The reply is shown on the card when it's sent. On the sending device a small card says whether the message arrived, or which devices couldn't be reached. The cards are drawn as SVG for the stock `SYSTEM_ImageFrame`, so nothing is shipped or fetched, and the screen is let go after a while.

## Three ways to the other devices

The skill picks by itself - nothing to choose.

**1. Through the house** - [ovos-PHAL-plugin-peers](https://github.com/emkay-voice/ovos-PHAL-plugin-peers).
When the device is in a house or a My Emkay, the message goes as an
*addressed* offer, `ovos.intercom.message` (peers' [SPEC.md 2.4](https://github.com/emkay-voice/ovos-PHAL-plugin-peers/blob/main/SPEC.md#24-addressed-to-a-named-device-a-room-or-everyone)):
to a device by its name in the house, to a room, or to everyone.

- **Encrypted**, over WebRTC on the LAN, and **no code to say** - the
  house's group is the secret.
- **The house decides who may send to whom**: on a device's peers page,
  each device in the house *may control* (send messages here) or *may only
  ask* (may not). My own devices may always.
- Works **in Emkay** (a browser) and on **any OVOS** - with or without
  Emkay Home; a house can also meet in a GitHub repository, a WebDAV folder
  or a shared folder.
- The device's room is peers' `room` setting, so *"say it in the kitchen"*
  reaches every device standing there.

**2. The local network** - zeroconf + a small HTTP server, for plain OVOS
installs in no house. Installed with `ovos-skill-intercom[lan]`, and on
only when a **household code** is set - no code, no LAN. Never in a
browser. The same code on every device; it travels in clear text inside the
message (a WiFi-password level of protection - see
[Known limitations](#known-limitations)).

**3. HiveMind satellites** - on an OVOS that satellites think with (Emkay
Home), the intercom knows which satellites are connected (hivemind-core's
`hive.client.connect` / `disconnect`) and finds them by their name, the same
way as peers' names. A message to one is sent to it as a `speak` addressed to
that satellite: its voice says it, and it is never a sentence its listener
heard - the boundary holds over HiveMind too. A message said *on* a
satellite is from that satellite (*"message from the bedroom"*), and the
answer goes back to it.

**Together**: peers is tried first; a device it doesn't know or can't reach gets
the message over the LAN, and the satellites get theirs through HiveMind.
A device that is both in the house and on the LAN advertises its peers id
(no secret) on the LAN, and a satellite with the same name as a peers or LAN
device is left out, so nothing gets the same message twice. A reply goes back
the way the message came.

## Setup

**In a house or My Emkay:** nothing. Join the house in the control panel
(the house page, or Emkay's own menu), and the intercom is offered to the
others by itself. Set the room in peers' settings if you want to send to rooms.

**On the local network, without a house** - by voice on each device:
```
"set intercom name to living room"
"set intercom code to four seven two nine"
```
Every device says the **same code** - not a separate secret per pair. The
name and code can also be set on the intercom's page in the control panel
(under *Advanced*), or in the skill's `settings.json` (`intercom_name`,
`intercom_code`). Without a name, the device uses its name in the house. A
new name or code takes effect as soon as the settings are saved.

## The control panel page

**Intercom**, in the Home row of the
[control panel](https://github.com/OpenVoiceOS/ovos-control-panel) next to
the house (`controlpanel.json`, in all 14 languages):

- **Now** - how this device sends (through the house, over the local
  network, both, or not yet - with what to do then), and whether it takes
  messages.
- **Devices it can send to**, each with *Send a test message* - to see that
  it works without saying anything.
- **Take messages** - turn it off on a device with no speaker, like an Emkay
  Home in a cupboard. It still sends, but peers no longer offers it as a
  place to send to (peers 0.3's *send-only*), so it never counts as
  *delivered* when nobody heard it.
- **Advanced**: the local network's name and household code, and how it works.

Who may send to whom is set on the house's page (peers), so it is in one place.

## Without the control panel

The settings are in `~/.config/mycroft/skills/ovos-skill-intercom.emkay-voice/settings.json`:

| Setting | Default | What it does |
|---|---|---|
| `receive` | `true` | Take messages. Turn it off on a device with no speaker |
| `intercom_name` | `""` | What the other devices on the local network call this one. `""`: its name in the house |
| `intercom_code` | `""` | The household code, the same on every device. Only for the local network without a house; `""` sends through the house only |

For example, a device in the kitchen, on a network without a house:

```json
{
  "intercom_name": "kitchen",
  "intercom_code": "YOUR-CODE"
}
```

OpenVoiceOS makes the file the first time the skill runs: add your lines inside its `{ }` and keep
the rest. Changes work at once.

## Known limitations

- **The LAN way is a WiFi-password-equivalent, not HiveMind-grade.** No
  encryption on the wire, and the receiver reports *which* kind of rejection
  happened (wrong code vs. no code set). Through the house, messages are
  encrypted and the house decides who may send.
- **LAN discovery is a fresh ~3-second scan per send** (only when the LAN
  way is on).
- **A LAN device that goes offline uncleanly** can leave a stale mDNS
  advertisement in other devices' caches until it expires.
- **Two browsers** (two Emkays) talk through the house only when the
  network lets them find each other (peers' SPEC part 8, points 4 and 6).

See [DEVELOPMENT.md](https://github.com/emkay-voice/ovos-skill-intercom/blob/main/DEVELOPMENT.md) for the reasoning.

## Install

The intercom needs [ovos-PHAL-plugin-peers](https://github.com/emkay-voice/ovos-PHAL-plugin-peers)
0.3 or newer for the house, and pip brings it along. On a normal OVOS that
includes aiortc for WebRTC - its pinned versions have wheels for Python
3.10-3.12.

```bash
pip install ovos-skill-intercom          # through the house (peers, with aiortc on a normal OVOS)
pip install "ovos-skill-intercom[lan]"   # also the local network without a house
```

## Development

See [DEVELOPMENT.md](https://github.com/emkay-voice/ovos-skill-intercom/blob/main/DEVELOPMENT.md).

## Category
**Utility**

## Tags
#intercom #multi-device #messaging #lan #peers

## Questions and ideas

Ask, share an idea or show what you made in [Store & Skills](https://github.com/orgs/emkay-voice/discussions/categories/store-skills) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-skill-intercom/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.
