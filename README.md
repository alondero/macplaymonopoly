# Monopoly for Macintosh, rebuilt with Centris

This repository builds the 68020 Macintosh version of Monopoly 2.1 into a native Windows
program. It uses [Centris](https://github.com/alondero/centris), a static recompiler and
Macintosh Toolbox runtime. Static recompilation translates the original program's machine code
to C once at build time; the finished program does not contain an emulator.

The original game is not included and must not be committed. You need your own copy of the
`Monopoly_2.1.sit` StuffIt archive.

## Setup

Use Windows, Python 3.11 or later, and the MinGW-w64 C compiler. Clone with submodules, or
initialise the Centris submodule after cloning:

```powershell
git submodule update --init
python -m venv .venv
.\.venv\Scripts\python -m pip install -e centris -r requirements.txt
```

Put `Monopoly_2.1.sit` in the repository root. If your copy is elsewhere, create the ignored
local configuration file `game.local.toml`:

```toml
[source]
archive = "D:/path/to/Monopoly_2.1.sit"
```

## Build and run

Run these commands from PowerShell:

```powershell
.\.venv\Scripts\python -m centris build .
.\monopoly.exe
```

The build writes `monopoly.exe` and a `MonopolyData` folder for saves and preferences. Use
`--clean` after changing extraction or hook code:

```powershell
.\.venv\Scripts\python -m centris build . --clean
```

## Tests and checks

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python -m compileall -q extract.py tests
.\.venv\Scripts\python -m ruff check extract.py tests
```

The tests run the real recompiled game headlessly, driven by scripts with deterministic virtual
time. A manual scripted run looks like:

```powershell
.\monopoly.exe --headless --script path\to\script.txt --data-dir path\to\data
```

## Project layout

| File or folder | Purpose |
| --- | --- |
| `centris/` | Generic recompiler and runtime, as a git submodule |
| `game.toml` | Monopoly's machine-independent build and runtime settings |
| `game.local.toml` | Machine-specific source archive path; never committed |
| `extract.py` | Extractor for Monopoly's split installer archive |
| `hooks.c` | Method dispatch, window and dialog behaviour, and the queue calls behind deed selection |
| `tests/test_game.py` | Recompiler regression checks and scripted game tests |

## Legal note

Monopoly is a commercial game. This repository contains only the porting configuration, hooks
and tests. Do not commit the original archive, extracted resources, built executables, save data
or `game.local.toml`. Monopoly is a trademark of its respective owner; this project is not
affiliated with or endorsed by that owner, Apple Inc., or the original publisher.
