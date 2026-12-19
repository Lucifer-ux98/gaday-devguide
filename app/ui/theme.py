"""Gaday AI visual identity: dark forest green + charcoal, translucent green glass.

Design intent (from the product brief): calm and premium, restrained mint only for
active/success states, low-opacity borders, readable contrast with or without blur.
Qt style sheets have no backdrop-filter/box-shadow, so blur is done natively by the
window (see glass.py) and depth by QGraphicsDropShadowEffect where it matters.
"""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtGui import QColor, QFont

# ============================================================================================================ TOKENS
# The single source of truth for colour, material, type, spacing, radius, shadow and motion. Every screen (Chat and Agency)
# reads these; no widget hard-codes a colour.

# name -> hex or (r, g, b, a)
P = {
    # atmosphere
    "ink":         "#060A08",   # near-black, bottom of the window gradient
    "base":        "#0A100C",   # charcoal-green window base
    "base_hi":     "#122019",   # lighter end of the base gradient (deep forest)
    "charcoal":    "#141917",
    # legacy glass names (cards); kept so existing code keeps its look
    "glass":       (22, 36, 28, 150),
    "glass_solid": "#16241C",
    "glass_hi":    (34, 54, 42, 170),
    "glass_hi_solid": "#1F3328",
    "border":      (170, 214, 188, 36),  # ~14% sage
    "border_hi":   (170, 214, 188, 70),
    "highlight":   (220, 245, 230, 22),  # inner top highlight on glass
    "shadow":      "#000000",
    "code_bg":     (18, 31, 25, 225),    # fenced code panels inside messages
    # brand
    "emerald":     "#1E5641",
    "forest":      "#2F6B4F",   # primary buttons
    "forest_hi":   "#3A8260",
    "forest_press":"#285C44",
    "mint":        "#7FE0B0",   # active / success only, used sparingly
    "close_red":   "#C42B1C",   # Windows 11 close-button hover (system colour, caption only)
    "close_press": "#B42A1D",
    "jade":        "#2E9C72",   # atmosphere light pools (behind glass only, never behind text directly)
    "aurora":      "#56D49F",   # atmosphere aurora cores
    # text
    "text":        "#E8EFE9",
    "muted":       "#9AAEA1",
    "faint":       "#7D9184",
    # restrained status accents
    "info":        "#8DB8D6",
    "review":      "#B9A8DE",
    "warn":        "#E2B766",
    "danger":      "#E58676",
    "user_bubble": (47, 107, 79, 190),
    "user_bubble_solid": "#285C44",
    "on_accent":   "#FFFFFF",   # 0.61: text on the green buttons and selections (white in both themes)
}


class Layer:
    """One material in the layer hierarchy. ``tint`` is laid over the blurred backdrop (``blur`` = radius in logical px),
    ``solid`` is the opaque fallback when glass is off. ``sheen`` = strength of the emerald reflection."""
    __slots__ = ("name", "tint", "solid", "border", "highlight", "radius", "shadow", "blur", "sheen")

    def __init__(self, name, tint, solid, border, highlight, radius, shadow=None, blur=16, sheen=14):
        self.name, self.tint, self.solid, self.border, self.highlight, self.radius, self.shadow = (
            name, tint, solid, border, highlight, radius, shadow)
        self.blur, self.sheen = blur, sheen


RADIUS = {"xs": 6, "sm": 8, "md": 12, "lg": 18, "xl": 22, "xxl": 30, "pill": 999}   # xxl: windows (0.60, softer)

# Only the window gets a real blur (Qt cannot blur what is behind a child widget). Layers differ in tint, opacity, border,
# highlight and shadow, from quiet (content) to prominent (dialog). shadow = (blur radius, y offset, alpha) or None.
LAYERS = {
    #                    tint over the blurred backdrop   solid fallback  border hl  radius        shadow           blur sheen
    "content":  Layer("content",  (20, 38, 29, 112),  "#0E1712", 34, 20, RADIUS["xl"], None,            blur=26, sheen=12),
    "sidebar":  Layer("sidebar",  (22, 42, 32, 124),  "#101A15", 44, 28, RADIUS["lg"], None,            blur=38, sheen=18),
    "card":     Layer("card",     (34, 62, 48, 92),   "#16241C", 50, 32, RADIUS["md"], None,            blur=30, sheen=16),
    "floating": Layer("floating", (34, 62, 48, 136),  "#18281F", 58, 36, RADIUS["lg"], (32, 10, 130), blur=32, sheen=20),
    "composer": Layer("composer", (38, 70, 54, 128),  "#1A2C22", 70, 44, RADIUS["lg"], (34, 10, 140), blur=34, sheen=26),
    "dialog":   Layer("dialog",   (22, 42, 32, 182),  "#17261E", 64, 38, RADIUS["xxl"], (48, 16, 150), blur=40, sheen=20),
    "popover":  Layer("popover",  (26, 48, 37, 200),  "#18281F", 72, 40, RADIUS["md"], (24, 8, 130),  blur=26, sheen=18),
}
# The atmosphere every glass surface blurs (rendered by ui/backdrop.render_atmosphere).
ATMOSPHERE = {
    # (centre x, centre y, radius as a fraction of the window's longer side, colour token, alpha at the centre)
    "glows": [(0.10, 0.06, 0.42, "jade", 150), (0.92, 0.30, 0.36, "jade", 120), (0.55, 1.05, 0.48, "emerald", 185),
              (0.30, 0.62, 0.20, "jade", 70), (0.72, 0.62, 0.18, "aurora", 40), (0.02, 0.95, 0.30, "forest", 160)],
    # aurora ribbons: (start y, amplitude, colour token, alpha of the bright core)
    "ribbons": [(0.26, 0.16, "aurora", 150), (0.60, -0.14, "aurora", 120), (0.88, 0.10, "mint", 95)],
    "bokeh": 46,
    "vignette": 95,
}
FROST_MAX = 70              # 0.70.5: alpha of the frost over Windows' live blur at Main background blur 100 %
WINDOW_ALPHA_BLUR = 200     # opacity of the atmospheric gradient over the real blur; keeps muted text >= 4.5:1 even over a white desktop

SPACE = {"xxs": 2, "xs": 4, "sm": 8, "md": 12, "lg": 16, "xl": 24, "xxl": 32}
TYPE = {"caption": 8, "small": 9, "body": 10, "h3": 11, "h2": 13, "h1": 16, "title": 20}       # point sizes
MOTION = {"instant": 0, "fast": 120, "normal": 180, "slow": 240}                             # milliseconds
STATES = {"disabled_opacity": 0.45, "focus_ring": "mint", "hover_border": "border_hi", "pressed": "forest_press"}

# agent / task / project statuses -> (colour token, label)
STATUS = {
    "WAITING":            ("faint",  "Waiting"),
    "RUNNING":            ("mint",   "Running"),
    "WAITING_FOR_REVIEW": ("review", "Waiting for review"),
    "REVISION_REQUIRED":  ("warn",   "Revision required"),
    "APPROVED":           ("info",   "Approved"),
    "FAILED":             ("danger", "Failed"),
    "BLOCKED":            ("danger", "Blocked"),
    "PAUSED":             ("warn",   "Paused"),
    "CANCELLED":          ("faint",  "Cancelled"),
    "COMPLETED":          ("mint",   "Completed"),
    "PLANNING":           ("info",   "Planning"),
    "FIRED":              ("faint",  "Replaced"),
    "SPLIT":              ("faint",  "Split into smaller tasks"),
}


def layer(name: str) -> Layer:
    return LAYERS[name]


def layer_fill(name: str, blur: bool):
    from PySide6.QtGui import QColor
    L = LAYERS[name]
    return QColor(*L.tint) if blur else QColor(L.solid)


def layer_css(name: str, blur: bool) -> str:
    L = LAYERS[name]
    if blur:
        r, g, b, a = L.tint
        return f"rgba({r},{g},{b},{a / 255:.3f})"
    return L.solid


def status_color(status: str) -> str:
    tok = STATUS.get(status, ("muted", status))[0]
    return P[tok] if isinstance(P[tok], str) else css(tok)


# --------------------------------------------------------------------------------------------- contrast (WCAG 2.x)
def _lum(hexcol: str) -> float:
    h = hexcol.lstrip("#")
    ch = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    ch = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in ch]
    return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]


def contrast(fg: str, bg: str) -> float:
    a, b = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


# The desktop wallpaper as background (ui/wallpaper.py, ui/backdrop.DesktopSource):
#   soft = blur of the wallpaper seen directly behind the window (logical px), dim = minimum darkening (ink, alpha),
#   max_lum = the brightest the dimmed wallpaper may get (relative luminance), so the window always reads as dark glass.
WALLPAPER = {"soft": 5, "dim": 70, "dim_max": 230, "max_lum": 0.20}


def dim_alpha_for(peak_hex: str) -> int:
    """Smallest ink alpha (≥ WALLPAPER["dim"]) that keeps the brightest wallpaper spot behind the window dark enough."""
    ink = tuple(int(P["ink"].lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    a = WALLPAPER["dim"]
    while a < WALLPAPER["dim_max"] and _lum(over((*ink, a), peak_hex)) > WALLPAPER["max_lum"]:
        a += 5
    return min(a, WALLPAPER["dim_max"])


def readable_alpha(tint: tuple, under_hex: str, start: int) -> int:
    """Smallest alpha (≥ start) for a glass tint over ``under_hex`` that keeps body text ≥ 7:1, secondary ≥ 4.5:1 and
    hints ≥ 3:1. Used when a bright wallpaper sits behind the glass."""
    a = start
    while a < 248:
        bg = over((tint[0], tint[1], tint[2], a), under_hex)
        if contrast(P["text"], bg) >= 7.0 and contrast(P["muted"], bg) >= 4.5 and contrast(P["faint"], bg) >= 3.0:
            break
        a += 6
    return min(a, 248)


def readable_tint(tint: tuple, solid_hex: str, under_hex: str) -> tuple[int, int, int, int]:
    """The layer's tint, made opaque enough to read over ``under_hex``; if even an almost opaque tint is too light (a
    light glass colour), the layer's darker solid colour is used as the tint instead."""
    a = readable_alpha(tint, under_hex, tint[3])
    bg = over((tint[0], tint[1], tint[2], a), under_hex)
    if contrast(P["muted"], bg) >= 4.5 and contrast(P["text"], bg) >= 7.0:
        return (tint[0], tint[1], tint[2], a)
    sr, sg, sb = (int(solid_hex.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    return (sr, sg, sb, readable_alpha((sr, sg, sb), under_hex, tint[3]))


# See-through glass (0.15): Windows blurs what is behind the window; Gaday lays its own tint over that blur. Gaday cannot
# see what is behind, so panels with text assume the worst case (a white window behind) when the text guard is on.
SEE_THROUGH = {"tint": (8, 18, 13), "alpha": 140, "min": 40, "max": 235, "worst": "#FFFFFF"}


# The "Clear" glass style (0.16, the default): neutral glass as in the user's other app. Panels are nearly transparent white
# (5 %) with a 1 px white edge (10 %), a 1 px top highlight (7 %) and a soft shadow; buttons inside are 7 % (13 % hover);
# the backdrop blur is 24 px with 165 % saturation; a neutral black tint (40 %) sits over the wallpaper / see-through blur.
# Opacity, blur and tint are user settings. Emerald (Gaday's earlier look) remains available.
CLEAR = {
    "panel": 0.05, "panel_range": (3, 95),          # white fill of a glass panel, percent range of the slider
    "border": 0.10, "highlight": 0.07,
    "button": 0.07, "button_hover": 0.13, "button_line": 0.10, "button_line_hi": 0.18,
    "blur": 24, "blur_range": (0, 40), "saturate": 1.65,
    "composer_blur": 40, "composer_blur_range": (0, 80), "composer_shade": 0.30,
    "tint": 0.40,                                    # black over the backdrop (see-through, wallpaper)
    "light": (255, 255, 255), "dark": (0, 0, 0),
    "void": "#0B0C0F", "solid": "#17191D", "solid_hi": "#1E2025",
    "veil": 0.62,                                    # menus, lists and dialogs: black under their white glass (separate windows)
    # the soft light spots behind everything when nothing else is (x, y as fraction of the window, radius as fraction of
    # its longer side, white strength)
    "ambient": [(0.14, 0.08, 0.48, 0.10), (0.92, 0.30, 0.44, 0.06), (0.40, 1.02, 0.52, 0.045)],
}


# call-to-action buttons in the logo's style (0.25, app/ui/cta.py): faceted emerald with a neural-network mesh
CTA = {
    # 0.32: sampled from the logo itself: lit facet -> mid -> deep facet, the white-mint shine, the bevel and dark rim
    "top": "#03E19A", "mid": "#00B05C", "deep": "#013B29", "shine": "#E7FAF7",
    "bevel": (150, 255, 214), "rim": (1, 22, 8, 150),
    "text": "#FFFFFF", "shadow": (0, 40, 25, 120),
}
# the thinking orbs in emerald (0.25): far dots deep green, near dots bright mint (was grey to white)
ORB = {"far": (9, 58, 39), "near": (125, 245, 192)}
SPEAKING_VEIL = (4, 10, 8)     # the speaking orb's veil over the chat (0.27): near-black green, alpha set by the orb
# the wake word's desktop orb (0.29): full-screen style = Windows' acrylic in emerald plus a light emerald layer
WAKE_FULL = {"tint": (9, 58, 39, 150), "fill": (6, 40, 27, 95), "fill_solid": (6, 40, 27, 220),
             "dim": (3, 20, 14)}           # 0.30: the dark emerald laid over the blurred screen (its opacity is a setting)
# the conversation minimap (0.29; 0.30: tiny circular dots, a turquoise active dot, a dark preview card on hover).
# Greys for a dark theme / a light theme; the minimap picks by the window base's brightness.
# 0.70: the dimmed page behind the sidebar drawer of a narrow window (black, at most this alpha)
SCRIM_ALPHA = 110

# The Intelligence graph's dots by kind of finding (0.69): content colours (like a chart's), readable on both themes.
INTEL_KINDS = {"TARGET": "#7FD1AE", "dns": "#6FA8DC", "infrastructure": "#9FC5E8", "certificate": "#B4A7D6",
               "vulnerability": "#E06666", "threat": "#E69138", "exposure": "#F6B26B", "identity": "#FFD966",
               "organization": "#93C47D", "location": "#76A5AF", "crypto": "#C27BA0", "other": "#999999"}
INTEL_DOT_OUTLINE = (0, 0, 0, 90)

MINIMAP = {
    "dot_dark": (255, 255, 255, 64), "dot_hover_dark": (255, 255, 255, 140),
    "dot_light": (0, 0, 0, 64), "dot_hover_light": (0, 0, 0, 140),
    "active": "#2CD3C0",                                   # vivid turquoise / teal
    "card": (10, 16, 14, 232), "card_border": (255, 255, 255, 22), "card_shadow": (0, 0, 0, 150),
}


class Style:
    """Which glass style is active and its user settings (set by the main window from Settings → Appearance)."""
    name = "emerald"                                 # the app sets "clear" (its default) at start-up
    panel = CLEAR["panel"]                          # Clear: panel white fill, 0..1
    blur = CLEAR["blur"]                            # Clear: backdrop blur radius (logical px)
    composer_blur = CLEAR["composer_blur"]          # the message box: its own blur (0.23, Settings → Appearance)
    composer_shade = CLEAR["composer_shade"]        # ... and how solid it is: black 0..1 under its white glass
    dialog_shade = CLEAR["veil"]                    # 0.62: dialogs and separate windows (agents, accounts …): their own opacity
    frost = 0.0                                     # 0.70.5: frost over Windows' live blur (Main background blur above 20 %)

    @property
    def clear(self) -> bool:
        return self.name == "clear"


STYLE = Style()


def layer_blur(name: str) -> int:
    """The backdrop blur radius a layer uses (Clear: one user-set radius for all glass)."""
    if STYLE.clear:
        return int(STYLE.composer_blur) if name == "composer" else int(STYLE.blur)
    return LAYERS[name].blur


def blur_radii() -> set[int]:
    return {WALLPAPER["soft"], *(layer_blur(n) for n in LAYERS)}


def white(a: float) -> tuple[int, int, int, int]:
    r, g, b = CLEAR["light"]
    return (r, g, b, max(0, min(255, round(a * 255))))


def black(a: float) -> tuple[int, int, int, int]:
    r, g, b = CLEAR["dark"]
    return (r, g, b, max(0, min(255, round(a * 255))))


def clear_panel_alpha(layer: str) -> float:
    """Clear style: white fill of a layer. Floating things (composer, cards) are a touch stronger than the panel setting so
    glass on glass still has depth, like the other app's buttons."""
    base = STYLE.panel
    return min(0.95, base + {"card": 0.02, "floating": 0.03, "composer": 0.03, "dialog": 0.0, "popover": 0.0}.get(layer, 0.0))


@lru_cache(maxsize=512)
def clear_guard_alpha(under_hex: str, panel: float) -> int:
    """Clear style with "keep text readable" on: the least black (0..255) under a white ``panel`` fill so body text is
    ≥ 7:1 and secondary text ≥ 4.5:1 over ``under_hex``."""
    for a in range(0, 256, 3):
        final = over(white(panel), over((*CLEAR["dark"], a), under_hex))
        if contrast(P["text"], final) >= 7 and contrast(P["muted"], final) >= 4.5:
            return a
    return 255


def clear_fills(layer: str, under_hex: str | None, guard: bool) -> list[tuple[int, int, int, int]]:
    """Clear style: what a panel paints over its backdrop, bottom to top (guard black if needed, veil for separate
    windows, white glass)."""
    out = []
    panel = clear_panel_alpha(layer)
    if layer in ("dialog", "popover"):
        veil = STYLE.dialog_shade if layer == "dialog" else CLEAR["veil"]
        if veil > 0:
            out.append(black(veil))
            under_hex = over(black(veil), under_hex) if under_hex else None
    if layer == "composer" and STYLE.composer_shade > 0:      # the message box's own opacity (0.23)
        out.append(black(STYLE.composer_shade))
        under_hex = over(black(STYLE.composer_shade), under_hex) if under_hex else None
    if guard and under_hex:
        g = clear_guard_alpha(under_hex, round(panel, 3))
        if g:
            out.append((*CLEAR["dark"], g))
    out.append(white(panel))
    return out


def window_tint(alpha: int) -> tuple[int, int, int, int]:
    r, g, b = CLEAR["dark"] if STYLE.clear or MODE == "light" else SEE_THROUGH["tint"]
    # 0.62: Window opacity works the same in Light as in Dark, down to 0 % (0.61 kept Light at 75 % or more; from
    # LIGHT_READABLE up, black letters stay readable even with a black window behind Gaday)
    return (r, g, b, max(0, min(255, int(alpha))))


@lru_cache(maxsize=256)
def see_through_tint(layer: str, ancestors: tuple[str, ...], window_alpha: int, guard: bool) -> tuple[int, int, int, int]:
    """The tint a glass layer paints in see-through mode. With ``guard`` it is made opaque enough that body text stays
    ≥ 7:1 (secondary ≥ 4.5:1) even if the blur behind the window were pure white."""
    L = LAYERS[layer]
    if not guard:
        return L.tint
    under = over(window_tint(window_alpha), SEE_THROUGH["worst"])
    for anc in ancestors:
        under = over(see_through_tint(anc, (), window_alpha, guard) if anc in LAYERS else (0, 0, 0, 0), under)
    return readable_tint(L.tint, L.solid, under)


def over(rgba: tuple, under_hex: str) -> str:
    """Composite a translucent colour over an opaque one (to check contrast of tinted glass over the darkest backdrop)."""
    r, g, b, a = rgba
    h = under_hex.lstrip("#")
    ur, ug, ub = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    t = a / 255
    return "#%02X%02X%02X" % (round(r * t + ur * (1 - t)), round(g * t + ug * (1 - t)), round(b * t + ub * (1 - t)))


def c(name: str, alpha_override: int | None = None) -> QColor:
    v = P[name]
    col = QColor(*v) if isinstance(v, tuple) else QColor(v)
    if alpha_override is not None:
        col.setAlpha(alpha_override)
    return col


def css(name: str, blur: bool = True) -> str:
    """CSS colour string. For translucent tokens, returns the solid variant when blur is off."""
    key = name if blur or f"{name}_solid" not in P else f"{name}_solid"
    v = P[key]
    if isinstance(v, tuple):
        r, g, b, a = v
        return f"rgba({r},{g},{b},{a / 255:.3f})"
    return v


# 0.78: Appearance → Text in conversations: the font and size of the messages (yours and Gaday's)
CHAT_FONT_SETTING, CHAT_SIZE_SETTING = "chat_font_family", "chat_font_size"
CHAT_SIZE_RANGE = (8, 22)
CHAT_FONT = {"family": "", "size": 10}          # "" = Gaday's own font; 10 pt = the body size


def set_chat_font(family: str, size) -> bool:
    """Set the conversations' font; True when it changed."""
    try:
        size = max(CHAT_SIZE_RANGE[0], min(CHAT_SIZE_RANGE[1], int(size)))
    except (TypeError, ValueError):
        size = 10
    new = {"family": str(family or "").strip(), "size": size}
    changed = new != CHAT_FONT
    CHAT_FONT.update(new)
    return changed


def chat_font() -> QFont:
    """The font of the messages in the conversation."""
    f = ui_font(CHAT_FONT["size"])
    if CHAT_FONT["family"]:
        f.setFamilies([CHAT_FONT["family"], "Segoe UI Variable Text", "Segoe UI", "Noto Sans", "Sans Serif"])
    return f


def ui_font(size: int = 10, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "Sans Serif"])
    f.setPointSize(size)
    f.setWeight(weight)
    return f


# scrollbar thumbs (0.26.1): white at these strengths over the dark glass
SCROLL = {"idle": "rgba(255, 255, 255, 0.07)", "active": "rgba(255, 255, 255, 0.22)",
          "hot": "rgba(255, 255, 255, 0.34)", "pressed": "rgba(255, 255, 255, 0.46)"}
# syntax colours in code blocks (0.61: tokens, so the light theme has its own)
CODE = {"comment": "#6F8577", "keyword": "#7FE0B0", "string": "#E2C98B", "number": "#E2C98B", "name": "#F2F7F3",
        "builtin": "#A8D5BE"}


def stylesheet(blur: bool) -> str:
    """The whole app's Qt style sheet, generated only from the tokens above. ``blur`` = in-app glass is on: popups (menus,
    combo lists, tooltips) and dialogs then have transparent style backgrounds because ``backdrop.PopupGlass`` paints their
    glass (a blurred capture of the window behind them); with glass off they use the opaque materials."""
    g, ghi = css("glass", blur), css("glass_hi", blur)
    bd, bdh = css("border"), css("border_hi")
    hover, sel = css("glass_hi", blur), P["forest"]
    if STYLE.clear:                                  # Clear: white glass controls (7 %, 13 % on hover) with a 10 % edge
        rgba = lambda t: "rgba(%d, %d, %d, %.3f)" % (t[0], t[1], t[2], t[3] / 255)
        g, ghi = rgba(white(CLEAR["button"])), rgba(white(CLEAR["button"]))
        hover, sel = rgba(white(CLEAR["button_hover"])), rgba(white(CLEAR["button_hover"]))
        bd, bdh = rgba(white(CLEAR["button_line"])), rgba(white(CLEAR["button_line_hi"]))
    pop = "transparent" if blur else LAYERS["popover"].solid
    dlg = "transparent" if blur else LAYERS["dialog"].solid
    R, S, T = RADIUS, SPACE, TYPE
    return f"""
    * {{ color: {P['text']}; outline: 0; }}
    QWidget {{ background: transparent; }}
    QMainWindow {{ background: {P['base']}; }}
    QMenu {{ background: {pop}; border: {'0' if blur else '1px solid ' + bdh}; border-radius: {R['md']}px; padding: {S['xs'] + 4}px; }}
    QMenu::item {{ padding: 7px 18px; border-radius: {R['sm']}px; margin: 1px 2px; }}
    QMenu::item:selected {{ background: {sel}; }}
    QMenu::item:disabled {{ color: {P['faint']}; }}
    QMenu::separator {{ height: 1px; background: {bd}; margin: {S['xs']}px {S['sm']}px; }}
    QLabel {{ background: transparent; }}
    QLabel[role="muted"] {{ color: {P['muted']}; }}
    QLabel[role="faint"] {{ color: {P['faint']}; }}
    QFrame[role="fileCard"] {{ background: {g}; border: 1px solid {bd}; border-radius: {R['md']}px; }}
    QLabel#fileBadge {{ background: {P['emerald']}; color: {P['mint']}; border-radius: {R['sm']}px; font-size: 8pt;
                        font-weight: 600; }}
    QLabel[role="title"] {{ font-size: {T['title']}pt; font-weight: 600; }}
    QLabel[role="h1"] {{ font-size: {T['h1']}pt; font-weight: 600; }}
    QLabel[role="h2"] {{ font-size: {T['h2']}pt; font-weight: 600; }}
    QLabel[role="h3"] {{ font-size: {T['h3']}pt; font-weight: 600; }}
    QLabel[role="caption"] {{ font-size: {T['caption']}pt; color: {P['faint']}; letter-spacing: 0.4px; }}
    QLabel[role="ok"] {{ color: {P['mint']}; }}
    QLabel[role="info"] {{ color: {P['info']}; }}
    QLabel[role="warn"] {{ color: {P['warn']}; }}
    QLabel[role="danger"] {{ color: {P['danger']}; }}

    QPushButton {{ background: {ghi}; border: 1px solid {bd}; border-radius: {R['md']}px;
                   padding: {S['sm']}px {S['lg']}px; }}
    QPushButton:hover {{ border-color: {bdh}; background: {hover}; }}
    QPushButton:focus {{ border-color: {P['mint']}; }}
    QPushButton:pressed {{ background: {g}; }}
    QPushButton:disabled {{ color: {P['faint']}; border-color: {bd}; }}
    QPushButton[kind="primary"] {{ background: {P['forest']}; border: 1px solid {P['forest_hi']}; font-weight: 600;
                                   color: {P['on_accent']}; }}
    QPushButton[kind="primary"]:hover {{ background: {P['forest_hi']}; }}
    QPushButton[kind="primary"]:pressed {{ background: {P['forest_press']}; }}
    QPushButton[kind="primary"]:disabled {{ background: {g}; border-color: {bd}; color: {P['faint']}; }}
    QPushButton[kind="ghost"] {{ background: transparent; border: 1px solid transparent; padding: 6px 10px; color: {P['muted']}; }}
    QPushButton[kind="ghost"]:hover {{ background: {g}; color: {P['text']}; }}
    QPushButton[kind="ghost"]:focus {{ border-color: {bdh}; }}
    QPushButton[kind="nav"] {{ background: transparent; border: 1px solid transparent; text-align: left; padding: 9px 12px; color: {P['muted']}; }}
    QPushButton[kind="nav"]:hover {{ background: {g}; color: {P['text']}; }}
    QPushButton[kind="nav"][active="true"] {{ background: {ghi}; border-color: {bd}; color: {P['mint']}; }}
    QPushButton[kind="chip"] {{ border-radius: 15px; padding: 6px 14px; color: {P['muted']}; background: transparent; }}
    QPushButton[kind="chip"]:hover {{ background: {g}; color: {P['text']}; }}
    QPushButton[kind="chip"][active="true"] {{ background: {P['forest']}; border-color: {P['forest_hi']}; color: {P['on_accent']}; }}
    QPushButton[kind="segment"] {{ background: transparent; border: 1px solid transparent; border-radius: {R['sm']}px;
                                   padding: 6px 16px; color: {P['muted']}; font-weight: 600; }}
    QPushButton[kind="segment"]:hover {{ color: {P['text']}; }}
    QPushButton[kind="segment"][active="true"] {{ background: {hover}; border-color: {bd}; color: {P['mint']}; }}
    QFrame#segmented {{ background: {g}; border: 1px solid {bd}; border-radius: {R['md']}px; }}
    QPushButton[kind="danger"] {{ color: {P['danger']}; }}
    QPushButton[kind="side"][active="true"] {{ background: {ghi}; border-color: {P['forest_hi']}; color: {P['mint']}; }}
    QPushButton[kind="caption"] {{ background: transparent; border: 0; border-radius: {R['sm']}px; padding: 4px 8px; color: {P['muted']}; }}
    QPushButton[kind="caption"]:hover {{ background: {g}; color: {P['text']}; }}

    QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
        background: {g}; border: 1px solid {bd}; border-radius: {R['md']}px; padding: {S['sm']}px {S['md']}px;
        selection-background-color: {P['forest_hi']}; selection-color: {P['on_accent']}; }}
    QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {bdh}; }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {bdh}; }}
    QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {P['faint']}; }}
    QPlainTextEdit[kind="composer"] {{ background: transparent; border: 0; padding: {S['xs']}px {S['xs']}px; }}
    QComboBox::drop-down {{ border: 0; width: 24px; }}
    QComboBox QAbstractItemView {{ background: {pop}; border: {'0' if blur else '1px solid ' + bdh}; selection-background-color: {P['forest']};
        selection-color: {P['on_accent']};
        padding: {S['xs']}px; outline: 0; }}

    QListWidget {{ background: transparent; border: 0; }}
    QListWidget::item {{ padding: 9px 12px; border-radius: {R['sm']}px; margin: 1px 0; color: {P['muted']}; }}
    QListWidget::item:hover {{ background: {g}; color: {P['text']}; }}
    QListWidget::item:selected {{ background: {ghi}; color: {P['text']}; }}

    QTabBar {{ background: transparent; }}
    QTabBar::tab {{ background: transparent; border: 1px solid transparent; border-radius: {R['sm']}px; padding: 6px 14px;
        margin-right: {S['xs']}px; color: {P['muted']}; }}
    QTabBar::tab:hover {{ background: {g}; color: {P['text']}; }}
    QTabBar::tab:selected {{ background: {ghi}; border-color: {bd}; color: {P['mint']}; }}
    QTabWidget::pane {{ border: 0; background: transparent; }}

    QScrollArea {{ background: transparent; border: 0; }}
    /* slim scrollbars (0.26.1): no arrows, no track; a thin thumb that shows while you scroll or point at the area
       (property "active", app/ui/scrollbars.py) and widens under the pointer (property "hot") */
    QScrollBar:vertical {{ background: transparent; border: 0; width: 12px; margin: 3px 2px 3px 0; }}
    QScrollBar:horizontal {{ background: transparent; border: 0; height: 12px; margin: 0 3px 2px 3px; }}
    QScrollBar::handle:vertical {{ background: {SCROLL['idle']}; border-radius: 2px; min-height: 36px; margin: 0 3px; }}
    QScrollBar::handle:horizontal {{ background: {SCROLL['idle']}; border-radius: 2px; min-width: 36px; margin: 3px 0; }}
    QScrollBar[active="true"]::handle:vertical, QScrollBar[active="true"]::handle:horizontal {{ background: {SCROLL['active']}; }}
    QScrollBar[hot="true"]::handle:vertical {{ background: {SCROLL['hot']}; border-radius: 4px; margin: 0 1px; }}
    QScrollBar[hot="true"]::handle:horizontal {{ background: {SCROLL['hot']}; border-radius: 4px; margin: 1px 0; }}
    QScrollBar::handle:vertical:pressed, QScrollBar::handle:horizontal:pressed {{ background: {SCROLL['pressed']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; border: 0; background: none; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
    QSplitter::handle {{ background: transparent; }}

    QSlider::groove:horizontal {{ height: 6px; background: {g}; border: 1px solid {bd}; border-radius: 3px; }}
    QSlider::sub-page:horizontal {{ background: {P['forest_hi']}; border-radius: 3px; }}
    QSlider::handle:horizontal {{ width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: {P['mint']}; border: 1px solid {P['forest']}; }}
    QSlider::handle:horizontal:hover {{ background: {P['text']}; }}
    QProgressBar {{ background: {g}; border: 0; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
    QProgressBar::chunk {{ background: {P['mint']}; border-radius: 4px; }}

    QTextBrowser {{ background: transparent; border: 0; selection-background-color: {P['forest_hi']}; selection-color: {P['on_accent']}; }}
    QCheckBox, QRadioButton {{ spacing: 8px; background: transparent; }}
    QCheckBox:disabled, QRadioButton:disabled {{ color: {P['faint']}; }}
    QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {bdh}; border-radius: 5px; background: {g}; }}
    QCheckBox::indicator:hover {{ border-color: {P['forest_hi']}; }}
    QCheckBox::indicator:checked {{ background: {P['forest_hi']}; border-color: {P['mint']}; }}
    /* 0.80.11: round choices drawn like the ticks (Qt's own dot vanished on the dark glass when chosen) */
    QRadioButton::indicator {{ width: 16px; height: 16px; border: 1px solid {bdh}; border-radius: 8px; background: {g}; }}
    QRadioButton::indicator:hover {{ border-color: {P['forest_hi']}; }}
    QRadioButton::indicator:checked {{ border-color: {P['mint']}; background: qradialgradient(cx:0.5, cy:0.5, radius:0.5,
        fx:0.5, fy:0.5, stop:0 {P['mint']}, stop:0.42 {P['mint']}, stop:0.52 {P['forest_hi']}, stop:1 {P['forest_hi']}); }}
    QTreeView, QTableView {{ background: {g}; alternate-background-color: transparent; border: 1px solid {bd}; border-radius: {R['md']}px;
        gridline-color: {bd}; outline: 0; selection-background-color: {P['forest']}; selection-color: {P['on_accent']}; }}
    QTreeView::item, QTableView::item {{ padding: 4px 6px; border: 0; }}
    QTreeView::item:hover, QTableView::item:hover {{ background: {ghi}; }}
    QTreeView::item:selected, QTableView::item:selected {{ background: {P['forest']}; color: {P['on_accent']}; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{ background: {ghi}; color: {P['muted']}; border: 0; border-bottom: 1px solid {bd}; padding: 6px 8px; font-weight: 600; }}
    QTableCornerButton::section {{ background: {ghi}; border: 0; }}
    QTreeView::indicator, QTableView::indicator {{ width: 16px; height: 16px; border: 1px solid {bdh}; border-radius: 5px; background: {g}; }}
    QTreeView::indicator:checked, QTableView::indicator:checked {{ background: {P['forest_hi']}; border-color: {P['mint']}; }}
    QToolTip {{ background: {pop}; color: {P['text']}; border: {'0' if blur else '1px solid ' + bdh}; border-radius: {R['sm']}px; padding: 7px 9px; }}
    QMessageBox, QDialog {{ background: {dlg}; }}
    QDialog[frameless="true"] {{ background: transparent; }}
    QMessageBox QLabel {{ color: {P['text']}; }}
    """ + _light_sidebar()


def _light_sidebar() -> str:
    """0.66.1, Light theme only: the sidebar's menu, projects and conversations in full black and a little bolder (they
    were the softer secondary black, which read faint on the light sidebar). The chosen page stays green."""
    if MODE != "light":
        return ""
    return f"""
    #sidebar QPushButton[kind="nav"], #sidebar QPushButton[kind="side"] {{ color: {P['text']}; font-weight: 600; }}
    #sidebar QPushButton[kind="nav"][active="true"], #sidebar QPushButton[kind="side"][active="true"] {{ color: {P['mint']}; }}
    #sidebar QListWidget {{ font-weight: 600; }}
    #sidebar QListWidget::item {{ color: {P['text']}; }}
    #sidebar QLineEdit {{ color: {P['text']}; }}
    """


def markdown_css() -> str:
    return f"""
body, p, li {{ color: {P['text']}; }}
a {{ color: {P['mint']}; }}
pre, code {{ font-family: 'Cascadia Mono', Consolas, 'DejaVu Sans Mono', monospace; }}
"""


MARKDOWN_CSS = markdown_css()


# ============================================================================================================ 0.61: LIGHT
# Settings → Appearance → Theme. Dark is Gaday's look so far; Light turns the glass light and every letter black. The
# Clear glass works the same way with the two colours swapped: what was white glass (panels, buttons, edges) becomes a
# little black, and what was the black layer over the desktop (Window opacity, the message box's opacity, the veil under
# menus and dialogs) becomes white. Green stays Gaday's colour, darker where it is text so it reads on light glass.
MODE = "dark"
LIGHT_READABLE = 190        # 75 % white: from this Window opacity up, even with a black window right behind Gaday, body
                            # text stays >= 7:1, secondary text >= 4.5:1, hints >= 3:1 (tests check every layer). 0.62: no
                            # longer a floor; below it what is behind Gaday shows through, as in Dark
LIGHT = {
    "P": {
        "ink": "#E9EEEB", "base": "#F2F5F3", "base_hi": "#FFFFFF", "charcoal": "#E4E9E6",
        "glass": (255, 255, 255, 170), "glass_solid": "#F7F9F8", "glass_hi": (255, 255, 255, 210), "glass_hi_solid": "#FFFFFF",
        "border": (0, 0, 0, 34), "border_hi": (0, 0, 0, 72), "highlight": (255, 255, 255, 120), "shadow": "#000000",
        "code_bg": (255, 255, 255, 150),
        "emerald": "#D3EDE0", "forest": "#2F6B4F", "forest_hi": "#2A7A55", "forest_press": "#245A42",
        "mint": "#06603A", "jade": "#9ED8BE", "aurora": "#B8E9D2",
        "text": "#000000", "muted": "#2B352F", "faint": "#3E4A43",
        "info": "#174E75", "review": "#4C2F86", "warn": "#6B4500", "danger": "#8F1F17",
        "user_bubble": (196, 230, 211, 225), "user_bubble_solid": "#CBE9D8", "on_accent": "#FFFFFF",
    },
    "CLEAR": {"light": (0, 0, 0), "dark": (255, 255, 255), "void": "#EEF1EF", "solid": "#F7F9F8", "solid_hi": "#FFFFFF"},
    "SCROLL": {"idle": "rgba(0, 0, 0, 0.10)", "active": "rgba(0, 0, 0, 0.26)", "hot": "rgba(0, 0, 0, 0.38)",
               "pressed": "rgba(0, 0, 0, 0.50)"},
    "MINIMAP": {"card": (250, 252, 251, 242), "card_border": (0, 0, 0, 26), "card_shadow": (0, 0, 0, 70), "active": "#0E8F80"},
    "CODE": {"comment": "#3E4A43", "keyword": "#06603A", "string": "#6B4500", "number": "#6B4500", "name": "#000000",
             "builtin": "#174E75"},
    "SPEAKING_VEIL": (244, 247, 245),
}
_DARK = {"P": {k: P[k] for k in LIGHT["P"]}, "CLEAR": {k: CLEAR[k] for k in LIGHT["CLEAR"]}, "SCROLL": dict(SCROLL),
         "MINIMAP": {k: MINIMAP[k] for k in LIGHT["MINIMAP"]}, "CODE": dict(CODE), "SPEAKING_VEIL": SPEAKING_VEIL}
MODES = ("dark", "light")


def is_dark() -> bool:
    return MODE == "dark"


def set_mode(mode: str) -> bool:
    """Switch every colour token to the dark or light theme. Returns True when something changed; the window then
    re-applies the style sheet and asks its widgets to repaint (``theme_changed``)."""
    global MODE, SPEAKING_VEIL, MARKDOWN_CSS
    mode = mode if mode in MODES else "dark"
    if mode == MODE:
        return False
    src = LIGHT if mode == "light" else _DARK
    P.update(src["P"])
    CLEAR.update(src["CLEAR"])
    SCROLL.update(src["SCROLL"])
    MINIMAP.update(src["MINIMAP"])
    CODE.update(src["CODE"])
    SPEAKING_VEIL = src["SPEAKING_VEIL"]
    MODE = mode
    MARKDOWN_CSS = markdown_css()
    clear_guard_alpha.cache_clear()
    see_through_tint.cache_clear()
    return True
