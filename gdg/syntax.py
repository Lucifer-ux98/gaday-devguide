"""Code structure with tree-sitter: where each function, method, class, struct, interface … is defined (with its
class, so ``Cart.total``), and every call (who calls what, from which function). Used to cut files into passages
along real definitions, for the project map, and for the guide's ``find_uses`` tool.

The grammars are separate MIT-licensed packages (tree-sitter-python, tree-sitter-cpp, …) compiled into their wheels
and bundled in DevGuide's installer: nothing is downloaded. When a grammar is missing or a file does not parse,
DevGuide falls back to its line patterns (index.cut_declarations). Python's own files are cut with Python's ``ast``,
which is exact; tree-sitter still finds their calls.
"""
from __future__ import annotations

import importlib
import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("gdg.syntax")

# extension -> (grammar module, function returning the language, our name for the language)
GRAMMARS = {
    ".py": ("tree_sitter_python", "language", "python"), ".pyw": ("tree_sitter_python", "language", "python"),
    ".js": ("tree_sitter_javascript", "language", "javascript"), ".mjs": ("tree_sitter_javascript", "language", "javascript"),
    ".cjs": ("tree_sitter_javascript", "language", "javascript"), ".jsx": ("tree_sitter_javascript", "language", "javascript"),
    ".ts": ("tree_sitter_typescript", "language_typescript", "typescript"),
    ".tsx": ("tree_sitter_typescript", "language_tsx", "typescript"),
    ".c": ("tree_sitter_c", "language", "c"), ".h": ("tree_sitter_cpp", "language", "cpp"),
    ".cc": ("tree_sitter_cpp", "language", "cpp"), ".cpp": ("tree_sitter_cpp", "language", "cpp"),
    ".cxx": ("tree_sitter_cpp", "language", "cpp"), ".hpp": ("tree_sitter_cpp", "language", "cpp"),
    ".hh": ("tree_sitter_cpp", "language", "cpp"), ".cs": ("tree_sitter_c_sharp", "language", "csharp"),
    ".java": ("tree_sitter_java", "language", "java"), ".go": ("tree_sitter_go", "language", "go"),
    ".rs": ("tree_sitter_rust", "language", "rust"), ".kt": ("tree_sitter_kotlin", "language", "kotlin"),
    ".kts": ("tree_sitter_kotlin", "language", "kotlin"), ".php": ("tree_sitter_php", "language_php", "php"),
    ".rb": ("tree_sitter_ruby", "language", "ruby"), ".swift": ("tree_sitter_swift", "language", "swift"),
    ".lua": ("tree_sitter_lua", "language", "lua"), ".sh": ("tree_sitter_bash", "language", "bash"),
    ".bash": ("tree_sitter_bash", "language", "bash"), ".scala": ("tree_sitter_scala", "language", "scala"),
    ".dart": ("tree_sitter_dart", "language", "dart"),
}

# node type -> kind of definition, per language ("container" kinds hold methods: Class.method)
_CLASSES = {"class", "struct", "interface", "enum", "trait", "impl", "module", "namespace", "object", "protocol",
            "record", "union", "type"}
DEFS = {
    "python": {"function_definition": "function", "class_definition": "class"},
    "javascript": {"function_declaration": "function", "generator_function_declaration": "function",
                   "class_declaration": "class", "method_definition": "method", "variable_declarator": "function"},
    "typescript": {"function_declaration": "function", "generator_function_declaration": "function",
                   "class_declaration": "class", "abstract_class_declaration": "class", "method_definition": "method",
                   "interface_declaration": "interface", "type_alias_declaration": "type", "enum_declaration": "enum",
                   "variable_declarator": "function", "method_signature": "method", "module": "namespace",
                   "internal_module": "namespace"},
    "c": {"function_definition": "function", "struct_specifier": "struct", "union_specifier": "union",
          "enum_specifier": "enum"},
    "cpp": {"function_definition": "function", "struct_specifier": "struct", "class_specifier": "class",
            "union_specifier": "union", "enum_specifier": "enum", "namespace_definition": "namespace"},
    "csharp": {"class_declaration": "class", "interface_declaration": "interface", "struct_declaration": "struct",
               "enum_declaration": "enum", "record_declaration": "record", "method_declaration": "method",
               "constructor_declaration": "method", "namespace_declaration": "namespace",
               "file_scoped_namespace_declaration": "namespace", "property_declaration": "property"},
    "java": {"class_declaration": "class", "interface_declaration": "interface", "enum_declaration": "enum",
             "record_declaration": "record", "method_declaration": "method", "constructor_declaration": "method",
             "annotation_type_declaration": "interface"},
    "go": {"function_declaration": "function", "method_declaration": "method", "type_spec": "type"},
    "rust": {"function_item": "function", "struct_item": "struct", "enum_item": "enum", "trait_item": "trait",
             "impl_item": "impl", "mod_item": "module", "union_item": "union", "macro_definition": "function"},
    "kotlin": {"class_declaration": "class", "object_declaration": "object", "function_declaration": "function"},
    "php": {"function_definition": "function", "class_declaration": "class", "method_declaration": "method",
            "interface_declaration": "interface", "trait_declaration": "trait", "enum_declaration": "enum"},
    "ruby": {"method": "method", "singleton_method": "method", "class": "class", "module": "module"},
    "swift": {"function_declaration": "function", "class_declaration": "class", "protocol_declaration": "protocol",
              "init_declaration": "method"},
    "lua": {"function_declaration": "function"},
    "bash": {"function_definition": "function"},
    "scala": {"class_definition": "class", "object_definition": "object", "trait_definition": "trait",
              "function_definition": "function"},
    "dart": {"class_definition": "class", "function_signature": "function", "method_signature": "method",
             "enum_declaration": "enum", "mixin_declaration": "class", "extension_declaration": "class"},
}
# node type -> the field that holds what is called
CALLS = {
    "python": {"call": "function"},
    "javascript": {"call_expression": "function", "new_expression": "constructor"},
    "typescript": {"call_expression": "function", "new_expression": "constructor"},
    "c": {"call_expression": "function"},
    "cpp": {"call_expression": "function", "new_expression": "type"},
    "csharp": {"invocation_expression": "function", "object_creation_expression": "type"},
    "java": {"method_invocation": "name", "object_creation_expression": "type"},
    "go": {"call_expression": "function"},
    "rust": {"call_expression": "function", "macro_invocation": "macro"},
    "kotlin": {"call_expression": ""},
    "php": {"function_call_expression": "function", "member_call_expression": "name",
            "scoped_call_expression": "name", "object_creation_expression": ""},
    "ruby": {"call": "method"},
    "swift": {"call_expression": ""},
    "lua": {"function_call": "name"},
    "bash": {"command": "name"},
    "scala": {"call_expression": "function"},
    "dart": {},
}
_NAME_TYPES = {"identifier", "type_identifier", "field_identifier", "property_identifier", "simple_identifier",
               "constant", "name", "namespace_identifier", "word", "destructor_name", "operator_name",
               "qualified_identifier", "scoped_identifier", "scoped_type_identifier", "private_property_identifier",
               "command_name"}
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_SKIP_CALLS = {"if", "for", "while", "switch", "return", "sizeof", "super", "this", "self", "print", "echo", "len",
               "str", "int", "range", "isinstance", "println", "printf", "require", "include", "typeof", "new"}
MAX_PARSE_BYTES = 600_000


@dataclass
class Definition:
    name: str              # "total"
    qual: str              # "Cart.total"
    kind: str              # "function", "method", "class", …
    start: int             # 1-based lines
    end: int
    depth: int             # 0: top level


@dataclass
class Call:
    name: str              # what is called ("total" for cart.total(…))
    line: int
    caller: str            # the definition it is in ("Cart.checkout"), "" at top level
    recv: str = ""         # what it is called on ("cart" for cart.total(…), "self", a module); "" for a plain call


_lock = threading.Lock()
_parsers: dict[tuple[str, str], object] = {}
_missing: set[str] = set()


def language_of(path: str) -> str:
    g = GRAMMARS.get(Path(path).suffix.lower())
    return g[2] if g else ""


def parser_for(path: str):
    """A tree-sitter parser for this file's language, or None (no grammar installed: DevGuide's patterns are used)."""
    g = GRAMMARS.get(Path(path).suffix.lower())
    if g is None:
        return None
    mod, attr, _lang = g
    key = (mod, attr)
    with _lock:
        if key in _parsers:
            return _parsers[key]
        if mod in _missing:
            return None
        try:
            import tree_sitter as ts
            lang = ts.Language(getattr(importlib.import_module(mod), attr)())
            p = ts.Parser(lang)
        except Exception as e:                            # noqa: BLE001 - a missing grammar only means patterns
            log.info("no tree-sitter grammar %s (%s): using patterns", mod, e)
            _missing.add(mod)
            return None
        _parsers[key] = p
        return p


def available() -> list[str]:
    """The languages whose grammar is installed."""
    out = []
    for ext, (_m, _a, lang) in GRAMMARS.items():
        if lang not in out and parser_for("x" + ext) is not None:
            out.append(lang)
    return out


def _text(node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", "replace")


def _name_of(node, lang: str, src: bytes) -> str:
    """The defined name of a definition node."""
    if lang == "rust" and node.type == "impl_item":
        t = node.child_by_field_name("type")
        return _IDENT.findall(_text(t, src))[-1] if t is not None and _IDENT.findall(_text(t, src)) else ""
    if node.type == "variable_declarator":
        v = node.child_by_field_name("value")
        if v is None or v.type not in ("arrow_function", "function_expression", "function", "generator_function"):
            return ""
    n = node.child_by_field_name("name")
    if n is None and lang in ("c", "cpp") and node.type == "function_definition":
        d = node.child_by_field_name("declarator")
        while d is not None and d.child_by_field_name("declarator") is not None and d.type != "qualified_identifier":
            d = d.child_by_field_name("declarator")
        n = d
    if n is None:
        for c in node.named_children:
            if c.type in _NAME_TYPES:
                n = c
                break
    if n is None:
        return ""
    t = _text(n, src).strip()
    if lang in ("c", "cpp") and "::" in t:
        return t.replace("::", ".")                       # void N::K::run() is N.K.run
    found = _IDENT.findall(t)
    return found[-1] if found and n.type not in ("qualified_identifier",) else (t if t.isidentifier() else
                                                                                (found[-1] if found else ""))


def _callee(node, field: str, src: bytes) -> tuple[str, str]:
    """(the name called, what it is called on)."""
    target = node.child_by_field_name(field) if field else None
    if target is None:
        target = node.named_children[0] if node.named_children else None
    if target is None:
        return "", ""
    t = _text(target, src)
    t = re.sub(r"<[^<>()]*>", "", t)                    # generic arguments: List<int>.of → List.of
    for _ in range(8):                                   # inner calls' arguments: Cart().total → Cart.total
        t2 = re.sub(r"\([^()]*\)", "", t)
        if t2 == t:
            break
        t = t2
    t = re.sub(r"\[[^\[\]]*\]", "", t)                    # items[0].save → items.save
    found = _IDENT.findall(t)
    if not found:
        return "", ""
    recv = found[-2] if len(found) > 1 else ""
    if not recv and t[:t.rfind(found[-1])].rstrip().endswith((".", "->", "::", "?.")):
        recv = "?"                                       # (ROOT / "x").read_text(): called on an expression
    if field == "name" and node.type in ("method_invocation", "member_call_expression", "scoped_call_expression"):
        obj = node.child_by_field_name("object") or node.child_by_field_name("scope")
        objs = _IDENT.findall(_text(obj, src)) if obj is not None else []
        recv = objs[-1] if objs else ""
    if node.type == "call" and field == "method":                         # ruby: receiver field
        r = node.child_by_field_name("receiver")
        rs = _IDENT.findall(_text(r, src)) if r is not None else []
        recv = rs[-1] if rs else ""
    return found[-1], recv


def analyse(path: str, text: str) -> tuple[list[Definition], list[Call]] | None:
    """Definitions and calls of a source file, or None when tree-sitter cannot read it (no grammar, too big)."""
    p = parser_for(path)
    if p is None:
        return None
    src = text.encode("utf-8", "replace")
    if len(src) > MAX_PARSE_BYTES:
        return None
    lang = language_of(path)
    try:
        tree = p.parse(src)
    except Exception:                                    # noqa: BLE001 - patterns instead
        return None
    defs_t, calls_t = DEFS.get(lang, {}), CALLS.get(lang, {})
    defs: list[Definition] = []
    calls: list[Call] = []
    stack = [(tree.root_node, [], 0)]
    while stack:
        node, scope, depth = stack.pop()
        here = scope
        kind = defs_t.get(node.type)
        if kind and not (node.type in ("struct_specifier", "class_specifier", "union_specifier", "enum_specifier")
                         and node.child_by_field_name("body") is None):     # "struct S x;" uses S, defines nothing
            name = _name_of(node, lang, src)
            if name:
                start, end = node.start_point[0] + 1, node.end_point[0] + 1
                if lang == "dart" and node.type in ("function_signature", "method_signature"):
                    nxt = node.next_named_sibling
                    if nxt is not None and nxt.type == "function_body":
                        end = nxt.end_point[0] + 1
                parent = node.parent
                if parent is not None and parent.type in ("decorated_definition", "export_statement",
                                                          "template_declaration"):
                    start = parent.start_point[0] + 1
                if kind == "function" and scope and scope[-1][1] in _CLASSES:
                    kind = "method"
                owner = [s for s, _k in scope]
                if lang == "go" and node.type == "method_declaration":       # func (t *T) M() is T.M
                    r = node.child_by_field_name("receiver")
                    types = _IDENT.findall(_text(r, src)) if r is not None else []
                    if types:
                        owner = [types[-1]]
                qual = ".".join(owner + [name])
                defs.append(Definition(name, qual, kind, start, end, len(scope)))
                here = (scope if owner == [s for s, _k in scope] else [(o, "type") for o in owner]) + [(name, kind)]
        field = calls_t.get(node.type)
        if field is not None:
            callee, recv = _callee(node, field, src)
            if callee and callee not in _SKIP_CALLS and not (lang == "bash" and callee in ("cd", "ls", "rm", "cp")):
                caller = ".".join(s for s, k in scope if k not in ("namespace", "module")) if scope else ""
                calls.append(Call(callee, node.start_point[0] + 1, caller, recv))
        for c in reversed(node.children):
            stack.append((c, here, depth + 1))
    defs.sort(key=lambda d: (d.start, d.depth))
    calls.sort(key=lambda c: c.line)
    return defs, calls


def outline(path: str, text: str, limit: int = 200) -> list[str]:
    """Top-level definitions for the project map ("class Cart", "checkout()")."""
    got = analyse(path, text)
    if got is None:
        return []
    out = []
    for d in got[0]:
        if d.depth == 0 or (d.depth == 1 and d.kind in _CLASSES):
            out.append(f"{d.kind} {d.qual}" if d.kind in _CLASSES else d.qual + "()")
        if len(out) >= limit:
            break
    return out
