# Project verification

Run commands from PowerShell, from the repository root. MinGW-w64 gcc is at
`C:\ProgramData\mingw64\mingw64\bin`; put it on `PATH` because gcc can fail silently from Git Bash.

- Install dependencies with `.venv\Scripts\python -m pip install -e centris -r requirements.txt`.
- Build with `.venv\Scripts\python -m centris build .`; use `--clean` after changing extraction or hooks.
- Run the full test suite with `.venv\Scripts\python -m unittest discover -s tests -v`.
- Run a Python syntax check with `.venv\Scripts\python -m compileall -q extract.py tests`.
- Run lint with `.venv\Scripts\python -m ruff check extract.py tests`.
- Scripted headless runs use `monopoly.exe --headless --script SCRIPT --data-dir DATA_DIR`.

# Project rules

- Centris is a generic library in the `centris/` submodule. Put Monopoly-specific behaviour in
  `game.toml` or `hooks.c`; report needed Centris changes instead of editing the submodule.
- Never commit the original archive, extracted game data, built executables, data folders or
  `game.local.toml`.
- A bug needs a failing test first. Watch it fail, then make it pass.
- Build, tests, syntax checking and lint must be green before saying work is done.
