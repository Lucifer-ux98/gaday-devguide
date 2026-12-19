# Third-party notices

Gaday DevGuide is MIT-licensed (LICENSE). It uses the following, each under its own licence.

## thinking-orbs (the animated "thinking" indicator)
- **Source:** https://github.com/Jakubantalik/thinking-orbs, version 0.3.1, by Jakub Antalik (credits also name Alex Brinza).
- **Licence:** MIT. The full text is in `app/ui/orbs/LICENSE`, which is copied into the installed program.
- **What DevGuide uses:** a Python port of the geometry engine and the tuned presets (`app/ui/orbs/engine.py`), drawn with
  Qt (`app/ui/orbs/widget.py`).

## Tesseract OCR (reading scanned PDFs and pictures)
- **Source:** https://github.com/tesseract-ocr/tesseract. **Licence:** Apache-2.0. Not shipped: when Tesseract is installed,
  DevGuide uses it to read scanned PDF manuals.

## tree-sitter and its grammars (Gaday DevGuide's code structure)
- **Source:** https://github.com/tree-sitter/py-tree-sitter and the grammars tree-sitter-python, -javascript,
  -typescript, -c, -cpp, -c-sharp, -java, -go, -rust, -php, -ruby, -bash, -scala (https://github.com/tree-sitter),
  tree-sitter-kotlin (https://github.com/fwcd/tree-sitter-kotlin), tree-sitter-swift
  (https://github.com/alex-pinkus/tree-sitter-swift), tree-sitter-lua (https://github.com/tree-sitter-grammars/tree-sitter-lua),
  tree-sitter-dart (https://github.com/UserNobody14/tree-sitter-dart). **Licence:** MIT. Finds
  where functions and classes are defined and who calls them; bundled in its installer, nothing is downloaded.

## dnfile and pefile (Gaday DevGuide reading .NET programs)
- **Source:** https://github.com/malwarefrank/dnfile and https://github.com/erocarrera/pefile. **Licence:** MIT.
  Reads the names a .NET program lists in its metadata (namespaces, classes, methods, referenced
  libraries); the code is never decompiled and the program is never run. The test data `tests/data/dotnet/ClrLoader.dll`
  comes from clr-loader (https://github.com/pythonnet/clr-loader, MIT).

## dulwich (Gaday DevGuide reading git history)
- **Source:** https://github.com/jelmer/dulwich. **Licence:** Apache-2.0 OR GPL-2.0-or-later; Gaday DevGuide uses it
  under Apache-2.0. Reads a project's .git folder (commits, the files they changed, their changes) without running git
  or using the network. Its dependency urllib3 (https://github.com/urllib3/urllib3, MIT) is bundled with it, unused.

## Qt and PySide6
- **Source:** https://www.qt.io and https://wiki.qt.io/Qt_for_Python (The Qt Company). **Licence:** LGPL-3.0.
  The window is drawn with Qt through PySide6, used as separate libraries (the installer ships them unmodified).
- `app/i18n/qtbase_ru.qm` and `app/i18n/qtbase_ko.qm` are Qt's own translations of its standard buttons and menus
  (Yes, No, Cancel, Copy …), copied unchanged from PySide6 (LGPL-3.0). Used only with the Russian or Korean interface.

## Ollama
- **Source:** https://ollama.com (https://github.com/ollama/ollama, MIT). Not shipped: DevGuide talks to an installed
  Ollama, and installs it from ollama.com only after you confirm (the installer's signature is checked). Models are
  downloaded by Ollama only when you press Download and confirm; each model has its own licence, shown on ollama.com.

Python packages DevGuide depends on are listed in `requirements.txt`, each under its own licence.
