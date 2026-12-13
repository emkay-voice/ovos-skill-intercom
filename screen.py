"""The intercom on a screen (issue #8): a message is seen as well as heard.

A short chime and a ringing card when a message comes in - who it's from
and the message, so it can be read if it was missed, and how to answer -
then the reply when it's sent; on the sending device a small card says
whether it arrived. Everything is drawn as SVG and sent as a data: URI to
the stock SYSTEM_ImageFrame, so it works on any OVOS GUI with nothing
shipped or fetched; the rings move where the GUI animates SVG.
"""
import base64
import math
import struct
import tempfile
import wave
from pathlib import Path
from xml.sax.saxutils import escape

#: how long a card stays before the screen is let go
SCREEN_SECONDS = 45
#: colours: the ringing card, a card that says it went well, or didn't
BG, ACCENT, TEXT, SOFT = "#0b1020", "#ffd23f", "#eef2ff", "#9aa3b5"
OK, NOT_OK = "#4ade80", "#f87171"


def data_url(svg: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")


def wrap(text, width):
    """Lines of at most `width` characters (words are not broken)."""
    lines, line = [], ""
    for word in str(text).split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    return lines + ([line] if line else [])


def _bubble(cx, cy, colour):
    """A speech bubble with three dots: the intercom's sign."""
    return (f'<g transform="translate({cx - 46},{cy - 40})">'
            f'<path d="M14 0h64a14 14 0 0 1 14 14v40a14 14 0 0 1-14 14H40l-18 14v-14h-8A14 14 0 0 1 0 54V14A14 14 0 0 1 14 0z" '
            f'fill="{colour}"/>'
            f'<circle cx="28" cy="34" r="6" fill="{BG}"/><circle cx="46" cy="34" r="6" fill="{BG}"/>'
            f'<circle cx="64" cy="34" r="6" fill="{BG}"/></g>')


def _rings(cx, cy):
    """Rings going out from the bubble, as a phone that rings (SMIL)."""
    out = []
    for i in range(3):
        begin = f"{i * 0.6:.1f}s"
        out.append(f'<circle cx="{cx}" cy="{cy}" r="60" fill="none" stroke="{ACCENT}" stroke-width="4" opacity="0">'
                   f'<animate attributeName="r" from="60" to="130" dur="1.8s" begin="{begin}" repeatCount="indefinite"/>'
                   f'<animate attributeName="opacity" values="0.8;0" dur="1.8s" begin="{begin}" repeatCount="indefinite"/>'
                   f'</circle>')
    return "".join(out)


def card(title, message="", hint="", reply="", ringing=False, state=None, portrait=False):
    """One card: the intercom's sign (ringing, or a tick/cross for `state`
    True/False), a title, the message, a hint and a reply under it."""
    W, H = (480, 900) if portrait else (800, 480)
    width = 30 if portrait else 46
    cx, cy = W / 2, 120 if portrait else 105
    parts = [f'<rect width="{W}" height="{H}" fill="{BG}"/>']
    if ringing:
        parts.append(_rings(cx, cy))
    colour = ACCENT if state is None else (OK if state else NOT_OK)
    parts.append(_bubble(cx, cy, colour))
    y = cy + 105
    parts.append(f'<text x="{cx}" y="{y}" text-anchor="middle" font-size="30" font-weight="bold" fill="{colour}" '
                 f'font-family="DejaVu Sans, Arial, sans-serif">{escape(str(title))}</text>')
    y += 52
    for line in wrap(message, width)[:6]:
        parts.append(f'<text x="{cx}" y="{y}" text-anchor="middle" font-size="27" fill="{TEXT}" '
                     f'font-family="DejaVu Sans, Arial, sans-serif">{escape(line)}</text>')
        y += 38
    if reply:
        y += 10
        for line in wrap(f"↩ {reply}", width)[:3]:
            parts.append(f'<text x="{cx}" y="{y}" text-anchor="middle" font-size="24" fill="{ACCENT}" '
                         f'font-family="DejaVu Sans, Arial, sans-serif">{escape(line)}</text>')
            y += 34
    if hint:
        parts.append(f'<text x="{cx}" y="{H - 30}" text-anchor="middle" font-size="21" fill="{SOFT}" '
                     f'font-family="DejaVu Sans, Arial, sans-serif">{escape(str(hint))}</text>')
    return data_url(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">'
                    + "".join(parts) + "</svg>")


def chime(folder=None) -> str:
    """A short two-note chime (a wav, made once): heard before a message."""
    path = Path(folder or tempfile.gettempdir()) / "ovos-skill-intercom-chime.wav"
    if path.exists():
        return str(path)
    rate, frames = 22050, []
    for freq, ms in ((880, 180), (660, 380)):
        n = int(rate * ms / 1000)
        for i in range(n):
            t = i / rate
            amp = 0.45 * math.exp(-4 * t / (ms / 1000)) * min(1.0, i / 200)
            frames.append(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * freq * t))))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "w") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(b"".join(frames))
    return str(path)
