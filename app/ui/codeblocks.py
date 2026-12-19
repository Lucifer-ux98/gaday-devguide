"""Code-block presentation for rendered markdown: background panel + syntax highlighting."""
from __future__ import annotations

import re

from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat

try:
    from pygments.lexers import get_lexer_by_name
    from pygments.token import Comment, Keyword, Name, Number, String, Token
    from pygments.util import ClassNotFound
    HAVE_PYGMENTS = True
except ImportError:                      # highlighting is optional; blocks still get the panel
    HAVE_PYGMENTS = False

MAX_HIGHLIGHT_CHARS = 20_000
from . import theme  # noqa: E402

_FENCE_RE = re.compile(r"```[^\n`]*\n(.*?)```", re.DOTALL)
_PY_FENCE_RE = re.compile(r"```[ \t]*(?:python|py|python3)[ \t]*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_code_blocks(markdown: str) -> list[str]:
    """The contents of every fenced block in a markdown string (for the Copy code button)."""
    return [m.group(1).rstrip("\n") for m in _FENCE_RE.finditer(markdown or "")]


def extract_python_blocks(markdown: str) -> list[str]:
    """Only the blocks marked as Python (what the Run code… button offers)."""
    return [m.group(1).rstrip("\n") for m in _PY_FENCE_RE.finditer(markdown or "")]


def _token_format(tt) -> QTextCharFormat | None:
    f = QTextCharFormat()
    if tt in Comment:
        f.setForeground(QColor(theme.CODE["comment"])); f.setFontItalic(True)
    elif tt in Keyword:
        f.setForeground(QColor(theme.CODE["keyword"]))
    elif tt in String:
        f.setForeground(QColor(theme.CODE["string"]))
    elif tt in Number:
        f.setForeground(QColor(theme.CODE["number"]))
    elif tt in Name.Function or tt in Name.Class:
        f.setForeground(QColor(theme.CODE["name"])); f.setFontWeight(QFont.Weight.DemiBold)
    elif tt in Name.Builtin:
        f.setForeground(QColor(theme.CODE["builtin"]))
    else:
        return None
    return f


def style_code_blocks(doc: QTextDocument, highlight: bool = True) -> int:
    """Give fenced blocks a panel background and (optionally) highlight them. Returns block count."""
    fences: list[list] = []              # [language, [blocks]]
    b = doc.begin()
    prev_fenced = False
    while b.isValid():
        fmt = b.blockFormat()
        fenced = fmt.hasProperty(QTextFormat.Property.BlockCodeFence)
        if fenced:
            lang = fmt.stringProperty(QTextFormat.Property.BlockCodeLanguage)
            if prev_fenced:
                fences[-1][1].append(b)
            else:
                fences.append([lang, [b]])
        prev_fenced = fenced
        b = b.next()

    for lang, blocks in fences:
        for i, blk in enumerate(blocks):
            f = QTextBlockFormat(blk.blockFormat())
            f.setBackground(theme.c("code_bg"))   # 0.61: the current theme's panel
            f.setLeftMargin(12); f.setRightMargin(12)
            f.setTopMargin(10 if i == 0 else 0); f.setBottomMargin(10 if i == len(blocks) - 1 else 0)
            QTextCursor(blk).setBlockFormat(f)
        if highlight and HAVE_PYGMENTS and lang:
            text = "\n".join(b.text() for b in blocks)
            if len(text) <= MAX_HIGHLIGHT_CHARS:
                try:
                    lexer = get_lexer_by_name(lang)
                except ClassNotFound:
                    continue
                base = blocks[0].position()
                cur = QTextCursor(doc)
                for idx, tt, val in lexer.get_tokens_unprocessed(text):
                    cf = _token_format(tt)
                    if cf is None or not val.strip():
                        continue
                    cur.setPosition(base + idx)
                    cur.setPosition(base + idx + len(val), QTextCursor.MoveMode.KeepAnchor)
                    cur.mergeCharFormat(cf)
    return sum(len(b) for _, b in fences)
