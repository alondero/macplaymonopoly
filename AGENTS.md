# Project verification

- Build with `python build.py`.
- Run the full test suite with `python -m unittest discover -s tests -v`.
- Run a Python syntax check with `python -m compileall -q recomp runtime tests`.
- Run lint with `python -m ruff check build.py recomp tests`.
- Scripted headless runs use `monopoly.exe --headless --script SCRIPT --data-dir DATA_DIR`.
- This directory is not a git repository; keep backup copies or use tests before broad rewrites.
