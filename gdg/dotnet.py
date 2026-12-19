"""A .NET program's own description of itself, read with dnfile (MIT) from the metadata every .NET .exe or .dll
carries in plain view: its assembly name and version, the libraries it references, its namespaces and types (classes,
interfaces, enums, structs) with their methods, properties and events, the native Windows functions it calls
(P/Invoke) and the files embedded in it.

This is a table of contents, not decompiling: method bodies (the IL code) are never read or turned back into source,
and the program is never run.
"""
from __future__ import annotations

import logging
from pathlib import Path

log = logging.getLogger("gdg.dotnet")

MAX_TYPES = 1500
MAX_MEMBERS = 30
_HIDDEN_NS = ("Microsoft.CodeAnalysis", "System.Runtime.CompilerServices", "Microsoft.CodeAnalysis.Embedded")


def _s(x) -> str:
    try:
        return "" if x is None else str(x)
    except Exception:                                    # noqa: BLE001 - a damaged string: left out
        return ""


def _hidden(name: str) -> bool:
    """Names the compiler makes (<Module>, <>c, <Main>d__3, backing fields)."""
    return not name or "<" in name or name.startswith("__") or "$" in name


def _type_name(idx) -> str:
    try:
        row = idx.row
    except Exception:                                    # noqa: BLE001
        return ""
    if row is None:
        return ""
    ns, name = _s(getattr(row, "TypeNamespace", "")), _s(getattr(row, "TypeName", ""))
    return f"{ns}.{name}" if ns else name


def read_dotnet(path: Path) -> dict | None:
    """What a .NET program says about itself, or None (not .NET, dnfile missing, unreadable)."""
    try:
        import dnfile
    except ImportError:
        return None
    try:
        pe = dnfile.dnPE(str(path), fast_load=False)
    except Exception as e:                               # noqa: BLE001
        log.info("dnfile could not read %s: %s", path, e)
        return None
    try:
        net = getattr(pe, "net", None)
        if net is None or getattr(net, "mdtables", None) is None:
            return None
        md = net.mdtables
        out: dict = {"assembly": "", "version": "", "refs": [], "types": [], "pinvoke": [], "resources": [],
                     "modules": [], "type_count": 0}
        if md.Assembly and md.Assembly.rows:
            a = md.Assembly.rows[0]
            out["assembly"] = _s(a.Name)
            out["version"] = f"{a.MajorVersion}.{a.MinorVersion}.{a.BuildNumber}.{a.RevisionNumber}"
        if md.AssemblyRef:
            for r in md.AssemblyRef.rows:
                out["refs"].append((_s(r.Name), f"{r.MajorVersion}.{r.MinorVersion}.{r.BuildNumber}.{r.RevisionNumber}"))
        nested: dict[int, object] = {}
        if md.NestedClass:
            for n in md.NestedClass.rows:
                try:
                    nested[id(n.NestedClass.row)] = n.EnclosingClass.row
                except Exception:                        # noqa: BLE001
                    pass

        def outer_of(row) -> tuple[str, str]:
            """(the enclosing types' names joined, the outermost type's namespace) of a nested type."""
            names, ns, seen = [], "", 0
            cur = nested.get(id(row))
            while cur is not None and seen < 10:
                names.insert(0, _s(cur.TypeName))
                ns = _s(cur.TypeNamespace)
                cur = nested.get(id(cur))
                seen += 1
            return ".".join(names), ns
        props: dict[int, list[str]] = {}
        if md.PropertyMap:
            for pm in md.PropertyMap.rows:
                try:
                    props[id(pm.Parent.row)] = [_s(p.row.Name) for p in (pm.PropertyList or [])]
                except Exception:                        # noqa: BLE001
                    pass
        events: dict[int, list[str]] = {}
        if md.EventMap:
            for em in md.EventMap.rows:
                try:
                    events[id(em.Parent.row)] = [_s(e.row.Name) for e in (em.EventList or [])]
                except Exception:                        # noqa: BLE001
                    pass
        rows = md.TypeDef.rows if md.TypeDef else []
        for t in rows:
            name, ns = _s(t.TypeName), _s(t.TypeNamespace)
            outer, outer_ns = outer_of(t)
            if outer:
                ns = ns or outer_ns
            if _hidden(name) or _hidden(outer.replace(".", "")) and outer or ns.startswith(_HIDDEN_NS):
                continue
            out["type_count"] += 1
            if len(out["types"]) >= MAX_TYPES:
                continue
            f = t.Flags
            base = _type_name(t.Extends) if t.Extends is not None else ""
            if getattr(f, "tdInterface", False):
                kind = "interface"
            elif base == "System.Enum":
                kind = "enum"
            elif base == "System.ValueType":
                kind = "struct"
            elif base == "System.MulticastDelegate":
                kind = "delegate"
            else:
                kind = "class"
            methods, ctor = [], False
            for m in (t.MethodList or []):
                r = m.row
                mname = _s(r.Name)
                if mname in (".ctor", ".cctor"):
                    ctor = ctor or mname == ".ctor"
                    continue
                if _hidden(mname) or getattr(r.Flags, "mdSpecialName", False):     # get_X/set_X are properties
                    continue
                public = bool(getattr(r.Flags, "mdPublic", False))
                methods.append((not public, mname + ("" if public else " (private)")))
            methods.sort()
            counted: dict[str, int] = {}
            for _p, m in methods:
                counted[m] = counted.get(m, 0) + 1
            methods = [(False, m if n == 1 else f"{m} ×{n}") for m, n in counted.items()]
            out["types"].append({
                "ns": ns, "name": f"{outer}.{name}" if outer else name, "kind": kind,
                "public": bool(getattr(f, "tdPublic", False) or getattr(f, "tdNestedPublic", False)),
                "base": "" if base in ("System.Object", "System.Enum", "System.ValueType", "System.MulticastDelegate")
                else base,
                "methods": [m for _p, m in methods], "properties": [p for p in props.get(id(t), []) if not _hidden(p)],
                "events": events.get(id(t), []), "abstract": bool(getattr(f, "tdAbstract", False)),
                "sealed": bool(getattr(f, "tdSealed", False))})
        if md.ImplMap:
            for im in md.ImplMap.rows:
                try:
                    out["pinvoke"].append((_s(im.ImportScope.row.Name), _s(im.ImportName)))
                except Exception:                        # noqa: BLE001
                    pass
        if md.ModuleRef:
            out["modules"] = [_s(r.Name) for r in md.ModuleRef.rows]
        if md.ManifestResource:
            out["resources"] = [_s(r.Name) for r in md.ManifestResource.rows]
        return out
    finally:
        try:
            pe.close()
        except Exception:                                # noqa: BLE001
            pass


_FRAMEWORKS = (("PresentationFramework", "WPF (Windows Presentation Foundation)"),
               ("System.Windows.Forms", "Windows Forms"), ("Microsoft.Maui", ".NET MAUI"), ("Avalonia", "Avalonia UI"),
               ("Microsoft.WinUI", "WinUI 3"), ("Microsoft.AspNetCore", "ASP.NET Core"), ("Xamarin", "Xamarin"),
               ("UnityEngine", "Unity (a game)"), ("MonoGame", "MonoGame (a game)"),
               ("Microsoft.EntityFrameworkCore", "Entity Framework Core (a database)"),
               ("Newtonsoft.Json", "Json.NET"), ("System.Data.SQLite", "SQLite"), ("Microsoft.Data.Sqlite", "SQLite"))


def frameworks(info: dict) -> list[str]:
    """What the referenced assemblies show it is built with."""
    names = [n for n, _v in info.get("refs") or []]
    out = []
    for key, what in _FRAMEWORKS:
        if any(n == key or n.startswith(key + ".") for n in names) and what not in out:
            out.append(what)
    return out


def describe(info: dict, exe_name: str) -> str:
    """Markdown for ``@program/<exe>/dotnet.md``."""
    lines = [f"# {exe_name}: its .NET structure", "",
             "What the program's .NET metadata lists in plain view (read with dnfile; the code inside the methods "
             "was not read or decompiled, and the program was not run).", ""]
    if info.get("assembly"):
        lines += ["## Assembly", f"- {info['assembly']} {info.get('version', '')}".rstrip(), ""]
    fw = frameworks(info)
    if fw:
        lines += ["## Built with (from the libraries it references)"] + [f"- {f}" for f in fw] + [""]
    if info.get("refs"):
        lines += ["## Libraries it references (other .NET assemblies)"]
        lines += [f"- {n} {v}" for n, v in info["refs"]] + [""]
    if info.get("pinvoke"):
        by_dll: dict[str, list[str]] = {}
        for dll, fn in info["pinvoke"]:
            by_dll.setdefault(dll, []).append(fn)
        lines += ["## Native functions it calls (P/Invoke)"]
        lines += [f"- {dll}: {', '.join(sorted(set(fns))[:60])}" for dll, fns in sorted(by_dll.items())] + [""]
    if info.get("resources"):
        lines += ["## Files embedded in it (resources)", ", ".join(info["resources"][:200]), ""]
    types = info.get("types") or []
    shown = len(types)
    lines += [f"## Namespaces and types ({info.get('type_count', shown)} in all"
              + (f", the first {shown} shown" if info.get("type_count", shown) > shown else "") + ")"]
    by_ns: dict[str, list[dict]] = {}
    for t in types:
        by_ns.setdefault(t["ns"] or "(no namespace)", []).append(t)
    for ns in sorted(by_ns):
        lines += ["", f"### {ns}"]
        for t in sorted(by_ns[ns], key=lambda t: (not t["public"], t["name"])):
            head = ("public " if t["public"] else "") + ("abstract " if t["abstract"] and t["kind"] == "class" else "") \
                + f"{t['kind']} {t['name']}" + (f" : {t['base']}" if t["base"] else "")
            parts = []
            if t["methods"]:
                ms = t["methods"]
                parts.append("methods: " + ", ".join(ms[:MAX_MEMBERS]) + (f", … ({len(ms)})" if len(ms) > MAX_MEMBERS else ""))
            if t["properties"]:
                parts.append("properties: " + ", ".join(t["properties"][:MAX_MEMBERS]))
            if t["events"]:
                parts.append("events: " + ", ".join(t["events"][:MAX_MEMBERS]))
            lines.append(f"- {head}" + (" — " + "; ".join(parts) if parts else ""))
    return "\n".join(lines)
