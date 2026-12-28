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

## Centris updates

Every day the "Update centris" workflow looks for a newer Centris that passed its own checks. It builds and tests the game with
it, and commits it to `main` if everything works. If not, the game keeps its version and an issue links to the failed run. It can
also be started by hand under Actions. Players get the update with the next release.

## Releases

The [releases page](https://github.com/alondero/macplaymonopoly/releases) has ready-made builds for Windows and Android. They leave out the
original's pictures, sounds, text and other data, so you need your own copy of `Monopoly_2.1.sit`:

1. Unpack the download.
2. Put `Monopoly_2.1.sit` in its folder, still packed.
3. Start the game. The first start reads your copy, which can take a minute.

On Android (5.0 or later, 64-bit ARM), install the `.apk` instead. It asks for `Monopoly_2.1.sit` when it first starts. Its icon is the
original's, the only picture from it that the app holds.

v0.0.1 predates these builds and holds only source code.

Maintainers publish a release with *Actions > Release > Run workflow*, which asks for a version tag such as `v1.0.0`. The
workflow builds and tests the game, checks that none of the original's data is in the executable, and checks that the
download plays like the ordinary build once completed. It takes the original from a private repository, which needs the
first two of these settings under *Settings > Secrets and variables > Actions*:

- the variable `ORIGINALS_REPO`: the private repository with `Monopoly_2.1.sit` in its root, as `owner/name`;
- the secret `ORIGINALS_PAT`: a fine-grained token that can only read the contents of that repository;
- the secret `ANDROID_KEYSTORE`: the key that signs the Android app, as a keystore file in base64;
- the secret `ANDROID_KEYSTORE_PASSWORD`: its password.

Make the keystore once and keep a copy of it: Android installs an update only if it has the same key.

```sh
keytool -genkeypair -keystore release.keystore -storetype PKCS12 -alias release -keyalg RSA -keysize 4096 -validity 20000 -dname "CN=release"
base64 -w0 release.keystore
```

**Do not share the result of an ordinary `centris build`: it contains the original's data.** To make a build you can
share, run `python -m centris package . v1.0.0` (needs `pip install pyinstaller`).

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

## Licence

The code in this repository is released under the MIT licence; see [LICENSE](LICENSE). The licence does not cover
Monopoly itself, which belongs to its owners and is not included. This project is not affiliated with or
endorsed by them or by Apple Inc.
