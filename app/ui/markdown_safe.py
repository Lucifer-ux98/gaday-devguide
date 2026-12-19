"""Make a model's Markdown safe for Qt's Markdown reader (0.38.1).

Qt's reader (md4c + QTextMarkdownImporter) drops **everything after** an HTML tag it cannot pair: a stray `</think>`
that a reasoning model leaves in its answer, `<br>`, `List<int>` written in prose, an unclosed `<b>`. The answer was
complete (copying it gave all of it) but the chat showed only the part before that tag.

What changes, outside code blocks and `inline code` only:
- a `<think>…</think>` block is removed (it is the model's reasoning, shown elsewhere); a lone `<think>` or `</think>`
  becomes a paragraph break;
- `<br>` becomes a line break (a space inside a table row);
- a tag that is opened and closed in order (`<b>…</b>`, `<sub>…</sub>`) stays, Qt shows it;
- every other tag-like text is escaped, so it is shown as typed (`List<int>`, `<foo>`, `<img …>`).
Code is never touched.
"""
from __future__ import annotations

import re

_FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_CODE_SPAN = re.compile(r"(`+)(.+?)\1", re.S)
_TAG = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9-]*)((?:\s[^<>]*)?)(/?)>")
_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.S | re.I)
_THINK_TAG = re.compile(r"</?think\b[^>]*>", re.I)
_BR = re.compile(r"<br\s*/?>", re.I)
_VOID = {"br", "hr", "img", "input", "meta", "link", "wbr", "source", "embed", "area", "base", "col", "param", "track"}


def _split_code(text: str) -> list[tuple[bool, str]]:
    """(is_code, part): fenced blocks are code; an unclosed fence runs to the end (as Qt reads it)."""
    parts: list[tuple[bool, str]] = []
    buf: list[str] = []
    fence = None
    for line in text.splitlines(keepends=True):
        m = _FENCE.match(line)
        if fence is None:
            if m:
                if buf:
                    parts.append((False, "".join(buf)))
                buf, fence = [line], m.group(1)
            else:
                buf.append(line)
        else:
            buf.append(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
                parts.append((True, "".join(buf)))
                buf, fence = [], None
    if buf:
        parts.append((fence is not None, "".join(buf)))
    return parts


def _fix_tags(prose: str) -> str:
    """Escape every tag Qt would not pair; keep the ones opened and closed in order."""
    tags = list(_TAG.finditer(prose))
    keep: set[int] = set()
    stack: list[tuple[str, int]] = []
    for i, m in enumerate(tags):
        closing, name, selfclose = m.group(1) == "/", m.group(2).lower(), m.group(4) == "/"
        if name in _VOID or selfclose:
            continue
        if not closing:
            stack.append((name, i))
        elif stack and stack[-1][0] == name:
            keep.update({stack.pop()[1], i})
        # a close that does not match the innermost open tag stays unpaired (escaped)
    out, last = [], 0
    for i, m in enumerate(tags):
        out.append(prose[last:m.start()])
        out.append(m.group(0) if i in keep else "\\" + m.group(0))
        last = m.end()
    out.append(prose[last:])
    return "".join(out)


def _prose(part: str) -> str:
    # inline code spans stay as they are: cut them out, fix the rest, put them back
    spans: list[str] = []

    def hold(m):
        spans.append(m.group(0))
        return f"\x00{len(spans) - 1}\x00"
    s = _CODE_SPAN.sub(hold, part)
    s = _THINK_BLOCK.sub("", s)
    s = _THINK_TAG.sub("\n\n", s)
    s = "".join(_BR.sub(" " if line.lstrip().startswith("|") else "  \n", line) for line in s.splitlines(keepends=True))
    s = "".join(_fix_tags(b) for b in re.split(r"(\n[ \t]*\n)", s))   # Qt pairs tags within a paragraph only
    return re.sub(r"\x00(\d+)\x00", lambda m: spans[int(m.group(1))], s)


def safe_markdown(text: str) -> str:
    if not text or "<" not in text:
        return text or ""
    return "".join(p if code else _prose(p) for code, p in _split_code(text))
