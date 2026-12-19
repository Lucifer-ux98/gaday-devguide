"""0.70.4: formulas in answers made readable.

Models answer questions about papers in LaTeX ("the raw score ($\\mathcal{Z}_m$) is the dot product of $s$ and $W$"),
and the chat cannot typeset LaTeX, so the owner saw the raw commands. Before an answer is shown, the maths between
$…$, $$…$$, \\(…\\) and \\[…\\] becomes ordinary text: letters without the font commands, Greek letters, operators and
arrows as symbols, sub- and superscripts as small characters where Unicode has them (Zₘ, x², Wᵀ), fractions as a/b,
roots as √. Code blocks are never touched; a price such as "$5 and $10" is not maths.
"""
from __future__ import annotations

import re

GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
    "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
    "rho": "ρ", "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ",
    "Omega": "Ω",
}
SYMBOLS = {
    "cdot": "·", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠",
    "ne": "≠", "approx": "≈", "sim": "~", "equiv": "≡", "propto": "∝", "in": "∈", "notin": "∉", "subset": "⊂",
    "subseteq": "⊆", "cup": "∪", "cap": "∩", "infty": "∞", "partial": "∂", "nabla": "∇", "sum": "Σ", "prod": "Π",
    "int": "∫", "rightarrow": "→", "to": "→", "leftarrow": "←", "Rightarrow": "⇒", "Leftarrow": "⇐", "leftrightarrow": "↔",
    "Leftrightarrow": "⇔", "mapsto": "↦", "forall": "∀", "exists": "∃", "neg": "¬", "land": "∧", "wedge": "∧", "lor": "∨",
    "vee": "∨", "oplus": "⊕", "otimes": "⊗", "circ": "∘", "ldots": "…", "cdots": "⋯", "dots": "…", "top": "ᵀ",
    "intercal": "ᵀ", "prime": "′", "degree": "°", "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈",
    "rceil": "⌉", "|": "‖", "mid": "|", "emptyset": "∅", "ell": "ℓ", "hbar": "ℏ", "quad": " ", "qquad": "  ", ",": " ",
    ";": " ", ":": " ", "!": "", " ": " ", "{": "{", "}": "}", "%": "%", "$": "$", "&": "&", "_": "_", "#": "#",
}
FUNCS = ("log", "ln", "exp", "sin", "cos", "tan", "max", "min", "arg", "argmax", "argmin", "softmax", "sigmoid", "det",
         "lim", "sup", "inf", "Pr", "E", "Var", "diag", "tr", "sgn")
SUB = dict(zip("0123456789+-=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))
SUP = dict(zip("0123456789+-=()nijkTt", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱʲᵏᵀᵗ"))
FONTS = ("mathcal", "mathbf", "mathrm", "mathit", "mathbb", "mathsf", "mathtt", "mathfrak", "boldsymbol", "bm",
         "operatorname", "text", "textbf", "textit", "textrm", "mbox", "displaystyle", "scriptstyle")
ACCENTS = {"hat": "̂", "widehat": "̂", "bar": "̄", "overline": "̅", "tilde": "̃",
           "widetilde": "̃", "vec": "⃗", "dot": "̇", "ddot": "̈"}

_MATH = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|(?<![\\$\w])\$(?!\s)([^$\n]{1,300}?)(?<![\s\\])\$(?!\d)",
                   re.S)


def _group(s: str, i: int) -> tuple[str, int]:
    """The {…} group (or the single character / command) starting at s[i]; returns (content, index after it)."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return "", i
    if s[i] == "{":
        depth, j = 0, i
        while j < len(s):
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    return s[i + 1:j], j + 1
            j += 1
        return s[i + 1:], len(s)
    if s[i] == "\\":
        m = re.match(r"\\([A-Za-z]+|.)", s[i:])
        return m.group(0), i + len(m.group(0))
    return s[i], i + 1


def _script(text: str, table: dict, mark: str) -> str:
    plain = convert(text)
    if plain and all(c in table for c in plain):
        return "".join(table[c] for c in plain)
    if mark == "^" and plain in ("T", "⊤", "ᵀ"):
        return "ᵀ"
    if mark == "^" and plain in ("′", "'"):
        return "′"
    body = plain if len(plain) == 1 else f"({plain})"
    return ("\\_" if mark == "_" else "^") + body           # "\_" so Markdown does not read it as italics


def convert(s: str) -> str:
    """LaTeX maths (without the $ signs) to readable text."""
    out: list[str] = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            m = re.match(r"\\([A-Za-z]+|.)", s[i:])
            name = m.group(1)
            i += len(m.group(0))
            if name in ("frac", "dfrac", "tfrac"):
                a, i = _group(s, i)
                b, i = _group(s, i)
                a, b = convert(a), convert(b)
                wrap = lambda x: x if re.fullmatch(r"[\w.′·]+", x) else f"({x})"   # noqa: E731
                out.append(f"{wrap(a)}/{wrap(b)}")
            elif name == "sqrt":
                n = ""
                if i < len(s) and s[i] == "[":
                    j = s.find("]", i)
                    n, i = s[i + 1:j], j + 1
                a, i = _group(s, i)
                a = convert(a)
                root = {"3": "∛", "4": "∜"}.get(n.strip(), "√")
                out.append(root + (a if re.fullmatch(r"\w", a) else f"({a})"))
            elif name in FONTS:
                a, i = _group(s, i)
                out.append(convert(a))
            elif name in ACCENTS:
                a, i = _group(s, i)
                a = convert(a)
                out.append(a + ACCENTS[name] if len(a) == 1 else f"{a}{ACCENTS[name]}")
            elif name in ("left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr"):
                if i < len(s) and s[i] == ".":
                    i += 1
                elif i < len(s) and s[i] == "\\":
                    m2 = re.match(r"\\([A-Za-z]+|.)", s[i:])
                    i += len(m2.group(0))
                    out.append(SYMBOLS.get(m2.group(1), m2.group(1)))
            elif name in ("begin", "end"):
                _, i = _group(s, i)
            elif name in GREEK:
                out.append(GREEK[name])
            elif name in SYMBOLS:
                out.append(SYMBOLS[name])
            elif name in FUNCS:
                out.append(name + ("" if i < len(s) and s[i] in "({[_^" else " "))
            elif name == "\\":
                out.append("; ")
            else:
                out.append(name)                      # an unknown command: its name is still better than a backslash
        elif c in "_^":
            a, i = _group(s, i + 1)
            out.append(_script(a, SUB if c == "_" else SUP, c))
        elif c in "{}":
            i += 1
        elif c == "&":
            out.append(" ")
            i += 1
        elif c == "~":
            out.append(" ")
            i += 1
        else:
            out.append(c)
            i += 1
    return re.sub(r"[ \t]{2,}", " ", "".join(out)).strip()


def _looks_like_math(body: str) -> bool:
    return bool(re.search(r"[\\^_{}=]", body)) or bool(re.fullmatch(r"[A-Za-z]{1,2}\d?'?", body.strip()))


def readable_math(text: str) -> str:
    """The answer with every maths part turned into readable text (code blocks untouched)."""
    if not text or ("$" not in text and "\\(" not in text and "\\[" not in text):
        return text or ""
    from .markdown_safe import _split_code
    parts = []
    for code, part in _split_code(text):
        if code:
            parts.append(part)
            continue

        def sub(m):
            disp = m.group(1) or m.group(2)
            body = disp or m.group(3) or m.group(4) or ""
            if m.group(4) is not None and not _looks_like_math(body):
                return m.group(0)
            t = convert(body)
            return f"\n\n**{t}**\n\n" if disp is not None and "\n" in m.group(0) or (disp and len(t) > 30) else (
                f"**{t}**" if disp is not None else t)
        parts.append(_MATH.sub(sub, part))
    return "".join(parts)
