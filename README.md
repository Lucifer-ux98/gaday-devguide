# Gaday DevGuide

[![Tests](https://github.com/Lucifer-ux98/gaday-devguide/actions/workflows/tests.yml/badge.svg)](https://github.com/Lucifer-ux98/gaday-devguide/actions/workflows/tests.yml)
[![Release](https://img.shields.io/github/v/release/Lucifer-ux98/gaday-devguide)](https://github.com/Lucifer-ux98/gaday-devguide/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Learn any project folder or program on your PC, then ask about it — with AI models that run on your own computer.**

Gaday DevGuide reads a code project or a Windows program (.exe) and answers your questions about it: how it works,
where things are, who calls what, why something changed, and how to use a program nobody documented. It answers with
the language models in [Ollama](https://ollama.com) on your PC. Nothing is uploaded; DevGuide only reads.

![An answer with the file, the method and the lines](docs/screenshots/answer.png)

## What it does

- **Learns a whole project folder**: code in 17 languages (Python, C/C++, C#, Java, Kotlin, Go, Rust,
  JavaScript/TypeScript, PHP, Ruby, Swift, Dart, Lua, SQL, shell, PowerShell …), documents and settings files.
  Files that hold keys or passwords are never read.
- **Answers that point to the exact place**: every answer names the file, the function and the lines; one click opens
  that file at that line in your editor.
- **Understands how the code fits together** (tree-sitter): where each function is defined and every place that calls
  it; it ranks the code over the call graph so it reads the most connected code first.
- **Remembers the history**: in a git project it reads the commits (when, why and who) without running git.
- **Learns programs, not only code**: pick an .exe and DevGuide reads it without ever running it — its version, what it
  was made with, the libraries it uses, the texts inside it, and for .NET programs their namespaces, classes and
  methods (never decompiled).
- **Finds a program's documentation on your PC**: manuals, help files, PDF and Word documents in its install folder,
  its Start menu folder and Windows' list of installed programs.
- **Stays up to date**: when you save a file it reads again only what changed.
- **Fits your PC**: the context is sized to your graphics card, and a long conversation is shortened to fit.
- **Ollama and models** (the gear next to the model box): install or start Ollama, see and remove models, and
  download new ones — suggestions for your PC from ollama.com with their exact size, or any model name, checked first.
  A download starts only after you confirm.
- Glass window with blur and opacity, dark and light themes, English, Russian and Korean.

![A program learnt without running it](docs/screenshots/program.png)

## Requirements

- Windows 11 (64-bit). It also runs from source on Linux for development.
- [Ollama](https://ollama.com). DevGuide can install it for you (it asks first and checks the installer's signature),
  starts it when it opens and stops it when it closes.
- A language model in Ollama — DevGuide can download one for you (the gear next to the model box). An embedding model
  (for example from the "Search by meaning" suggestions) lets it search by meaning as well as by words.

## Install

Download `GadayDevGuide-Setup-<version>.exe` from [Releases](https://github.com/Lucifer-ux98/gaday-devguide/releases) and run it. It installs for the current user, with
no administrator password and no licence key.

## Run from source

```
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m gdg
```

`python -m gdg --check REPORT.txt` runs a self-check of the installed libraries and writes a report.

## Build the installer (Windows)

```
python scripts/build_gdg.py                    # dist/installer/GadayDevGuide-Setup-<version>.exe
python scripts/build_gdg.py --skip-installer   # just the program folder and a portable zip
```

It needs Python 3.11+ and [Inno Setup 6](https://jrsoftware.org/isinfo.php) (offered through winget). The packaged
program checks itself before the installer is made. Code signing is optional (`GADAY_SIGN_THUMBPRINT` or
`GADAY_SIGN_CMD`).

### Releases

The **Release** workflow (`.github/workflows/release.yml`) builds the installer and the portable zip on GitHub's
Windows machine and attaches them, with their SHA-256 checksums, to a GitHub Release. Set the version in
`gdg/__init__.py` and `packaging/gdg.iss`, commit, then push a matching tag:

```
git tag v1.1.0
git push origin v1.1.0
```

To try the build without making a Release: Actions → Release → Run workflow; the files are kept with the run. The
installer is not code-signed, so Windows SmartScreen shows a warning the first time it is opened.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a stand-in for Ollama's API (`tests/fake_ollama.py`), so no model or network is needed. The
**Tests** workflow runs them on every push.

## How it is built

- `gdg/` — DevGuide itself: learning (`learn.py`, `index.py`, `syntax.py`, `rank.py`, `history.py`, `exe.py`,
  `dotnet.py`, `related.py`), answering (`guide.py`), the window (`window.py`, `shell.py`), Ollama (`ollama_life.py`,
  `models_panel.py`).
- `app/` — the parts of [Gaday AI](docs/GADAY_DEVGUIDE.md) it shares: the glass window and theme, the Ollama client and
  model catalog, the document reader, translations.
- `packaging/` and `scripts/` — the PyInstaller recipe, the Inno Setup installer and the build script.

More in [docs/GADAY_DEVGUIDE.md](docs/GADAY_DEVGUIDE.md).

## Privacy

DevGuide reads the folders and programs you pick and keeps what it learnt in `%LOCALAPPDATA%\Gaday DevGuide`. It never
changes, runs or uploads them. It reaches the internet only to install Ollama, to ask ollama.com for model suggestions
in Ollama and models, and through Ollama when you download a model.

## Licence

[MIT](LICENSE). Third-party components and their licences: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
