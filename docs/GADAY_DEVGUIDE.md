# Gaday DevGuide

A separate program from Gaday AI, with its own installer and no licence key. You pick a **project folder** or a
**program (.exe)**; DevGuide learns it and then answers your questions about it with the language models already
installed in Ollama on this PC. Everything stays on the PC; DevGuide only reads.

## Using it

- **Learn a folder**: code in any common language (Python, C/C++, C#, Java, Kotlin, Go, Rust, JavaScript/TypeScript,
  PHP, Ruby, Swift, Dart, Lua, SQL, shell, PowerShell, notebooks …) and documents (Markdown, text, reStructuredText,
  HTML, settings files). Secrets (keys, certificates, `.env`) are never read. A whole drive is refused.
- **Learn a program (.exe or .dll)**: DevGuide reads the file without running it (version information, what it is
  made with, the libraries and functions it uses, the texts inside it: messages, command-line options, addresses,
  registry keys, file names), the files in its folder, and **its documentation found on this PC** (below).
- Ask in any language. Answers name files, functions and lines; links open the file in VS Code (or the default
  program) at that line. Each project keeps its conversation; **New conversation** (Ctrl+L) starts over.
- **Learn again** reads only what changed.
- The sidebar hides and shows as in Gaday AI: ‹ / › at the top left or Ctrl+B, with a slide; the choice is kept, and a
  window narrower than 820 px folds it away by itself until it is wide again.
- Appearance (Ctrl+Shift+A): see-through glass, blur, opacity, theme and language, as in Gaday AI. English, Russian
  and Korean.

## Code structure (tree-sitter)

`gdg/syntax.py` reads source code with tree-sitter grammars for 17 languages (Python, JavaScript, TypeScript/TSX, C,
C++, C#, Java, Go, Rust, Kotlin, PHP, Ruby, Swift, Lua, Bash, Scala, Dart). For each file it records every
definition (function, method, class, struct, interface, enum, trait, impl, namespace …, with its class:
`Shop.Cart.Total`, `Server.Start` for Go's `func (s *Server) Start()`) and every call (the name called, what it was
called on, and the function it was called from). This gives:

- **Passages cut along real definitions** in every language: a function or class whole; a long class as its head
  plus one passage per method; namespaces are see-through. Python keeps its own exact `ast` cutting.
- **find_symbol** looks in the definitions first (`Cart.Total`, `Shop::Cart::Total`, `Server.Start` all work).
- **find_uses**, a new tool for the model: who calls a function or creates a class, with file, line, the calling
  function and the line of code, plus where it is defined.
- **The project map** lists definitions per file and the project's functions called from the most places. Only
  calls that surely mean the project's function count (plain calls, `module.function`, `self`/`this` or bare calls
  inside the same class, `Class.method`); `time.time()` or `widget.addItem()` do not, even when the project defines
  a function with that name. Everyday names (`get`, `connect`, `sum` …) are left out.

The grammars are separate MIT-licensed packages with the grammar compiled in; the installer bundles them and nothing is
downloaded. A file in a language without a grammar, a file over 600 KB, or a missing grammar falls back to DevGuide's
line patterns. Learning the Gaday AI project (753 files) takes about 7 s instead of 3 s on a 2-core PC and finds
about 10,000 definitions and 77,000 calls. An index learnt before this is learnt again the first time (schema 2).

## Which code matters (ranking over the call graph)

`gdg/rank.py` takes the idea of Aider's "repo map": PageRank over the definitions and the calls between them, written
over DevGuide's own tables (no extra package). A call only links to a definition it can mean: the same language
family, a plain call to a top-level function, `module.function`, `Class.method`, `self`/`this` or a bare call inside
the same class, or a variable named after the class (`cart.total()` → `Cart.total`); a plain call that only shares a
name links weakly, and `widget.width()`, `time.time()` or everyday names never do. Calls from tests weigh less.

- **For each question** the ranking starts from what the first search found and the code names in the question
  (`snake_case`, `camelCase`, `Class.method`, quoted names), and the guide reads first "the code most connected to
  this question": short `file: line: signature` lines (at most about 1,800 characters).
- **The project map** lists "the code the rest of the project relies on most".
- The graph is built once per learnt state (0.6 s for Gaday AI's 10,000 definitions on a 2-core PC); each question
  then takes a few milliseconds.

## Staying up to date

With **Update when files change** ticked (the project header; on by default), DevGuide watches the project (up to
2,000 folders and the 4,000 most recently changed files it reads; .git, node_modules and build output are not
watched). 2.5 s after the last change it reads again only the files that changed; when nothing it reads changed (a
temporary file, say) it stops there, without a new map or new vectors. It never does this in the middle of an answer:
the update waits for the answer to finish. "Learn again" still reads everything.

## .NET programs

For a .NET program (C#, VB.NET, F#) `gdg/dotnet.py` reads, with dnfile, what its metadata lists in plain view: the
assembly and version, the .NET libraries it references (and so what it is built with: WPF, Windows Forms, MAUI,
Avalonia, ASP.NET Core, Unity, Entity Framework …), its namespaces and types (classes, interfaces, enums, structs,
delegates) with their methods, properties and events, the native Windows functions it calls (P/Invoke) and the files
embedded in it. This is a table of contents, not decompiling: method bodies are never read, and the program is never
run. The note is `@program/<name>/dotnet.md`.

## Git history

For a project in a git repository (also a folder inside a bigger repository) `gdg/history.py` reads, with dulwich, the
.git folder: `@git/recent.md` lists the newest 40 commits with the files they changed, and the guide's `git_history`
tool shows one file's history, the commits whose message mentions a word, or what one commit changed (its diff, at
most 400 lines). Git is never run, nothing goes over the network, nothing in the repository changes, and authors are
shown by name without their email address. On a 3,400-commit repository each question takes under a second.

## A program's documentation

When you pick an .exe, `gdg/related.py` also looks for what was written about it:

| Where | What is read |
| --- | --- |
| The program's folder and its install folder (one or two levels up from `bin\`, `x64\`, `app-1.2.3\` …; never a drive, Program Files or your home folder) | manuals, help, readme, release notes, FAQ, man pages; every document in a `doc`, `docs`, `help` or `manual` folder |
| Next to the .exe | files named like it (`tool.chm`, `tool.pdf` for `tool.exe`) |
| Windows' list of installed programs (the Uninstall keys, read only) | name, version, publisher, install folder and date; its readme; help, support and update links (listed, never opened) |
| The program's Start-menu folder | the documents its shortcuts point to; web shortcuts are listed, not opened |
| Its folders in ProgramData, AppData\Roaming and AppData\Local | documentation is read; **settings files are only listed by name** (they can hold your data and passwords) |

Formats: PDF and Word (with Gaday AI's document reader), compiled help `.chm` (unpacked with Windows' own `hh.exe`,
or 7-Zip, into a temporary folder), RTF, HTML, Markdown, text, man pages. At most 60 documents, 400,000 characters
each and 8 million in all; anything left out is named in `@program/related.md` with the reason.

The documents become notes in the project (`@docs/…`), searched with the code; `@program/related.md` lists what was
found where. The guide is told to look in `@docs` first for how to use a program, its options and settings, and to
name the document it answers from. The project header shows how many documents were found.

## Ollama

DevGuide starts Ollama hidden when it opens (if it is not running) and, when it closes, unloads the models it used
and stops the Ollama it started — unless Gaday AI is open and using it. If Ollama is missing it offers to install it
from ollama.com (it asks first and checks the installer's signature). It never assumes a model is installed: it lists
what Ollama has and picks the best of those for answering.

**Ollama and models** (1.1.0, the gear next to the model box), as in Gaday AI:
- Ollama's state (running, its version, where models are kept), **Install Ollama…** or **Start Ollama**;
- the installed models (which answer, which search by meaning) with their size, each with **Remove…** (asks first);
- **Download a model**: suggestions for this PC from ollama.com (For code, General, Reasoning, Search by meaning),
  each the largest variant that fits the graphics card, with its exact download size from Ollama's registry; or a
  typed name, checked in the registry first (cloud-only models are refused). DevGuide holds no list of model names.
  A download starts only after a question that shows the size and the free disk space; it can be cancelled (what was
  downloaded is kept) and goes on if the window is closed. When it finishes, the model box lists the new model.

## Never longer than the model's context

Ollama refuses a prompt longer than the context the model has ("the prompt is longer than the context length currently
available to the model"). DevGuide counts tokens per script (about 3.5 characters a token for English and code, 1.3
for Korean, 2.5 for Russian), keeps room for the answer (a quarter of a small context, 3,500 tokens at most) and for
the tools' descriptions, and never asks for more context than the model was made for (`<architecture>.context_length`
from Ollama). When a step would not fit, it shortens the least needed first: the oldest tool results, the ranking
hints and the map, the oldest earlier questions and answers, the first search, and only then the newest messages. If
Ollama still refuses, the same step is tried again with a third less (three times); after that the answer says plainly
that the question did not fit and what to do (a new conversation, a narrower question, a model with a longer context).

## Not running out of memory

- The context size is chosen from the model's size and the graphics card's free memory (`context_for`): the full
  16,384 tokens when the model uses at most half of the card, then 12,288, 8,192 or 4,096.
- When Ollama still reports that the model does not fit, the same step is tried again with half the context (down to
  4,096 tokens), shortening the oldest tool results first. At the minimum it stops and names the smaller models that
  are installed.
- Earlier answers kept in the conversation are cut to 3,000 characters; only the last six turns are kept.
- Searches by meaning read the vectors in batches (never all at once), and Ollama is started with a lean environment.

## Where things are

- Program: `gdg/` (`main.py` start-up and `--ask`/`--check`, `window.py`, `shell.py` the glass window, `learn.py`,
  `index.py`, `syntax.py` code structure, `rank.py`, `watch.py`, `dotnet.py`, `history.py`, `exe.py` the program reader, `related.py` the documentation finder, `guide.py` the answers,
  `ollama_life.py`, `projects.py`, `selfcheck.py`, `brand.py`, `paths.py`).
- Data: `%LOCALAPPDATA%\Gaday DevGuide` (`projects.json`, `projects\<id>\index.db` and `chat.json`, `logs\`).
  `GDG_DATA_DIR` moves it (tests).
- Logo: `assets/gdg_logo.png`, `assets/gdg.png`, `assets/gdg.ico` (drawn by `tools/make_devguide_logo.py`: Gaday's
  emerald G with a faceted `</>` in its hollow).
- Build: `build_gdg_installer.bat` or `python scripts/build_gdg.py` → `dist\installer\GadayDevGuide-Setup-<version>.exe`
  and a portable zip. `packaging/gdg.spec`, `packaging/gdg.iss` (no licence page; its own AppId, never Gaday AI's),
  `packaging/gdg_launcher.py`, `packaging/gdg_after_install.txt`. The build runs the packaged program's self-check
  (`--check`) and stops if it fails. Signing works as for Gaday AI.
- Run from the source folder: `run_gdg.bat`, or `python -m gdg`. One question in the terminal:
  `python -m gdg --ask "How do I add a user?" --project D:\code\shop`.
- Tests: `tests/test_gdg.py`, `tests/test_gdg_syntax.py` (tree-sitter), `tests/test_gdg_rank.py`,
  `tests/test_gdg_dotnet.py`, `tests/test_gdg_git.py`, `tests/test_gdg_context.py`, `tests/ui/test_gdg_ui.py`,
  `tests/ui/test_gdg_watch_ui.py`, `tests/ui/test_gdg_sidebar_ui.py`.

DevGuide uses a few parts of Gaday AI (the window's look, the Ollama client, the document reader, the hardware
check) and none of its licence, conversations, harness, PC control or phone code; the spec leaves those out and a
test checks that they are never loaded.
