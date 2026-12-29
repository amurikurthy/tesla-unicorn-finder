"""Our own drawing of a plain four-door fastback and two seats, in a car's colors. Not a photo, and not any maker's art."""
import re

# (words in an ad, tone). The first that fits wins, so the exact names come before the plain ones
PAINT = (("midnight silver|dark gr[ae]y|charcoal|graphite|stealth", "#565d64"), ("titanium", "#8d857a"), ("dolphin|steel", "#6d747a"), ("light silver|san simeon|quicksilver|silver", "#a4abb0"), ("light blue|sky blue", "#6f9cc4"),
         ("deep blue|dark blue|navy", "#28508f"), ("obsidian|solid black|black", "#24292d"), ("pearl|solid white|white", "#cdd3d4"), ("maroon|burgundy|dark red", "#74222c"), ("red", "#a32632"), ("sequoia|dark green", "#2f5a46"),
         ("green", "#3f7a58"), ("gr[ae]y", "#737a80"), ("blue", "#2f5da3"), ("brown|bronze", "#6a4c3a"), ("gold|beige|champagne", "#a8946a"), ("orange|copper", "#b5652f"), ("yellow", "#b99b34"), ("purple", "#5b4680"))
SEATS = (("black|ebony", "#2b3034"), ("white", "#cdd3d4"), ("cream|beige|ivory", "#c3b08d"), ("tan|caramel|brown", "#9c7a55"), ("gr[ae]y", "#7b8287"), ("red", "#8b2a33"))

SHAPES = """<svg class="shapes" aria-hidden="true"><symbol id="car" viewBox="0 0 200 66">
<ellipse cx="101" cy="60.5" rx="90" ry="3" fill="#000" stroke="none" opacity=".35"/>
<path d="M7 45c0-6 4-9.5 12-11.5 13-3 27-5 41-7C74 17.5 91 11 111 11c23 0 42 7 57 16.5 12 .8 21 3 23.5 7.5 1.5 3 1.8 7 1.3 11-.3 2.5-1.8 4-4.3 4H14c-4.5 0-7-1.5-7-5z" fill="currentColor"/>
<path d="M69 27.5C81 19.5 95 15.5 111 15.5c18 0 33 4.5 45 12.5-8 1.3-20 1.8-33 1.8-19 0-39-.5-54-2.3z" fill="#0c1214" stroke-width=".8"/>
<path d="M108 15.6l-1 14.1M139 20.5l-4 9M62 32c-2 6-2 11 0 17M107 31v18M143 30c3 5 1 10-5 13" fill="none" stroke-width=".9" opacity=".7"/>
<path d="M92 34.5h9M127 34.5h9" stroke-width="1.3" opacity=".8"/><path d="M16 35.5c5-1.3 9-1.8 14-2l-3 3.5H14z" fill="#dfe7e6" stroke="none" opacity=".75"/><path d="M181 31.5l10 2.5.8 3-9-1.5z" fill="#c4323c" stroke="none"/>
<g stroke="#8b979a" stroke-width="1"><circle cx="41" cy="49" r="11.5" fill="#0a0e10"/><circle cx="158" cy="49" r="11.5" fill="#0a0e10"/><circle cx="41" cy="49" r="7" fill="#59646a"/><circle cx="158" cy="49" r="7" fill="#59646a"/>
<path d="M41 42.5v13M35 46l12 6M47 46l-12 6M158 42.5v13M152 46l12 6M164 46l-12 6" stroke="#1a2225" stroke-width="1.5"/></g></symbol>
<symbol id="seats" viewBox="0 0 120 80"><g fill="currentColor"><path id="seat" d="M20 12c0-3 2-5 5-5h12c3 0 5 2 5 5v6c0 2-1 3-3 3H23c-2 0-3-1-3-3zM15 27c0-3 2-5 5-5h22c3 0 5 2 5 5l3 27H12zM11 58c0-2 2-3 4-3h32c2 0 4 1 4 3l1 9c0 3-2 5-5 5H15c-3 0-5-2-5-5z"/><use href="#seat" x="58"/></g>
<path d="M23 27l-2 25M39 27l2 25M81 27l-2 25M97 27l2 25M20 63h22M78 63h22" fill="none" opacity=".6"/></symbol></svg>"""


def tone(text, names):
    """A color for the words in an ad, or None. With two colors, the one named first counts, like red with a black roof."""
    low = re.sub(r"(light|gray|grey|black|white|dark)\s+(headliner|roof|wheels|trim|decor)", "", str(text or "").lower())
    hits = [(m.start(), n, color) for n, (words, color) in enumerate(names) if (m := re.search(rf"\b(?:{words})", low))]
    if not hits:
        return None
    first = min(hits)
    exact = min(hits, key=lambda h: h[1])   # "gray (midnight silver)" goes by the exact name
    return exact[2] if exact[1] < 6 else first[2]


def svg(shape, color, label, cls):
    """One drawing. Without a known color it's an outline."""
    look = f'color="{color}" stroke="#93a0a3"' if color else 'color="#182023" stroke="#7f8b8e" stroke-dasharray="4 3"'
    return f'<svg class="{cls}" role="img" aria-label="{label}" stroke-width="1.2" stroke-linejoin="round" {look}><use href="#{shape}"/></svg>'


def car(paint, cls="thumb"):
    return svg("car", tone(paint, PAINT), "Drawing in the car's paint color" if tone(paint, PAINT) else "Drawing, paint unknown", cls)


def seats(interior):
    return svg("seats", tone(interior, SEATS), "Drawing in the seat color" if tone(interior, SEATS) else "Drawing, seat color unknown", "inside")
