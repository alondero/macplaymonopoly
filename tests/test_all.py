"""Decoder, extraction, runtime and scripted game tests.

    python -m unittest discover -s tests -v
"""
import hashlib
import os
import struct
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "recomp"))

import build  # noqa: E402

RSRC = os.path.join(ROOT, "build", "Monopoly.rsrc")
EXE = os.path.join(ROOT, "monopoly.exe")
TEST_DATA = os.path.join(ROOT, "build", "test_data")


def read_rsrc():
    with open(RSRC, "rb") as f:
        return f.read()


def run_game(script, timeout=60, headless=True, data_dir=TEST_DATA, extra_args=()):
    args = [EXE, "--headless"] if headless else [EXE]
    args += ["--script", script, "--data-dir", data_dir, *extra_args]
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, cwd=ROOT)


def run_script(name, lines, **kw):
    path = os.path.join(ROOT, "build", name)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    return run_game(path, **kw)


def read_bmp(path):
    with open(path, "rb") as f:
        data = f.read()
    off = struct.unpack_from("<I", data, 10)[0]
    w, h = struct.unpack_from("<ii", data, 18)
    return w, abs(h), data[off:]


def bmp_pixel_bgr(px, w, h, x, y):
    """Read a pixel using top-left visual coordinates from a bottom-up 24-bit BMP."""
    row = h - 1 - y
    at = (row * w + x) * 3
    return px[at:at + 3]


def count_pixels(px, w, h, x0, y0, x1, y1, predicate):
    count = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            b, g, r = bmp_pixel_bgr(px, w, h, x, y)
            if predicate(r, g, b):
                count += 1
    return count


def count_chromatic(px, w, h, x0, y0, x1, y1):
    return count_pixels(px, w, h, x0, y0, x1, y1, lambda r, g, b: max(r, g, b) - min(r, g, b) > 30)


def pixel_bbox(px, w, h, x0, y0, x1, y1, predicate):
    points = [(x, y) for y in range(y0, y1) for x in range(x0, x1)
              if predicate(*reversed(bmp_pixel_bgr(px, w, h, x, y)))]
    if not points:
        return None
    return (min(x for x, _ in points), min(y for _, y in points),
            max(x for x, _ in points) + 1, max(y for _, y in points) + 1)

def parse_windows_dump(path):
    """Read a dumpwindows file into (state, native windows, Mac windows)."""
    state, windows, mac = {}, [], []
    with open(path) as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("state|"):
                state = dict(p.split("=", 1) for p in line.split("|")[1:] if "=" in p)
            elif line.startswith("title="):
                windows.append(dict(p.split("=", 1) for p in line.split("|") if "=" in p))
            elif line.startswith("mac|"):
                mac.append(dict(p.split("=", 1) for p in line[4:].split("|") if "=" in p))
    return state, windows, mac


class ExtractionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build.ensure_rsrc()

    def test_extracts_color_and_bw_resource_forks(self):
        self.assertEqual(os.path.getsize(RSRC), 1626367)
        self.assertEqual(os.path.getsize(os.path.join(ROOT, "build", "MonopolyBW.rsrc")), 1403535)
        import rsrc
        resources = rsrc.parse(read_rsrc())
        code = [r for r in resources if r.type == b"CODE"]
        sounds = [r for r in resources if r.type == b"snd "]
        self.assertEqual(len(code), 18)
        self.assertEqual(sum(len(r.data) for r in code), 124722)
        self.assertEqual(len(sounds), 33)

    def test_missing_archive_explains_what_to_provide(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit) as cm:
                build.ensure_rsrc(source=os.path.join(tmp, "nope.sit"), out=os.path.join(tmp, "Monopoly.rsrc"))
        self.assertIn("Monopoly_2.1.sit", str(cm.exception))
        self.assertIn("--source", str(cm.exception))


class DecoderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build.ensure_rsrc()

    def test_lengths_match_capstone(self):
        import capstone
        from analyze import Analysis
        from program import Program
        prog = Program(read_rsrc())
        funcs = Analysis(prog).run()
        md = capstone.Cs(capstone.CS_ARCH_M68K, capstone.CS_MODE_M68K_020 | capstone.CS_MODE_BIG_ENDIAN)
        mismatches = []
        checked = 0
        for f in funcs.values():
            for a, ins in f.insns.items():
                if ins.op == "aline":
                    continue
                seg = prog.segment_at(a)
                code = bytes(seg.data[a - seg.base:a - seg.base + 10])
                dis = next(md.disasm(code, a), None)
                if dis is None:
                    continue
                checked += 1
                if dis.size != ins.length:
                    mismatches.append(f"{a:06x}: ours {ins.length} capstone {dis.size} {dis.mnemonic} {dis.op_str}")
        self.assertGreater(checked, 20000)
        self.assertEqual(mismatches[:20], [])

    def test_all_code_decodes(self):
        from analyze import Analysis
        from program import Program
        funcs = Analysis(Program(read_rsrc())).run()
        errors = {hex(a): e for f in funcs.values() for a, e in f.errors.items()}
        self.assertEqual(errors, {})

    def test_scaled_inline_jump_table_is_recovered(self):
        from analyze import Analysis
        from program import Program
        funcs = Analysis(Program(read_rsrc())).run()
        f = funcs[0x27DF2]
        self.assertIn(0x27E0E, f.jump_tables)
        self.assertEqual(f.jump_tables[0x27E0E], [0x27E10, 0x27E1E, 0x27E2C, 0x27E3A, 0x27E48, 0x27E56, 0x27E64])

    def test_mid_body_function_entry_is_first_executed(self):
        from analyze import Analysis
        from emit import emit_function
        from program import Program
        an = Analysis(Program(read_rsrc()))
        funcs = an.run()
        body = emit_function(an, funcs[0x23C54], funcs)
        entry = body.index("goto L_023C54;")
        first_epilogue = body.index("L_023C48:")
        self.assertLess(entry, first_epilogue)

    def test_32bit_multiply_updates_destination_register(self):
        from analyze import Analysis
        from emit import emit_function
        from program import Program
        an = Analysis(Program(read_rsrc()))
        funcs = an.run()
        f = funcs[0x276A2]
        ins = f.insns[0x276E2]
        self.assertEqual((ins.op, ins.extra), ("mull", 0x7000))
        body = emit_function(an, f, funcs)
        self.assertIn("{ uint64_t m = (uint64_t)D(7) * D(6); D(7) = (uint32_t)m;", body)


class GameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build.build()

    def test_every_reachable_trap_is_implemented(self):
        from analyze import Analysis
        from program import Program
        from survey import trap_uses
        from traps import trap_name
        an = Analysis(Program(read_rsrc()))
        used = trap_uses(an, an.run())
        out = subprocess.run([EXE, "--list-traps"], capture_output=True, text=True, timeout=30).stdout
        registered = {int(x, 16) for x in out.split()}
        normal = lambda t: t if t & 0x0800 else 0xA000 | (t & 0xFF)  # noqa: E731
        missing = sorted(f"{t:04X} {trap_name(t)}" for t in used if normal(t) not in registered)
        self.assertEqual(missing, [])

    def test_startup_reaches_event_loop_and_draws(self):
        shot = os.path.join(ROOT, "build", "smoke.bmp")
        if os.path.exists(shot):
            os.remove(shot)
        r = run_script("smoke_script.txt", ["wait 120", "screenshot build/smoke.bmp", "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        self.assertTrue(os.path.exists(shot))
        w, h, px = read_bmp(shot)
        self.assertEqual((w, h), (640, 480))
        self.assertGreater(len(set(px[i:i + 3] for i in range(0, len(px), 3 * 97))), 4)

    def test_clicking_splash_advances_past_it(self):
        for name in ("splash_before.bmp", "splash_after.bmp"):
            path = os.path.join(ROOT, "build", name)
            if os.path.exists(path):
                os.remove(path)
        r = run_script("splash_click_script.txt", [
            "wait 120", "screenshot build/splash_before.bmp",
            "click 270 176", "wait 300", "screenshot build/splash_after.bmp", "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        with open(os.path.join(ROOT, "build", "splash_before.bmp"), "rb") as f:
            before = f.read()
        with open(os.path.join(ROOT, "build", "splash_after.bmp"), "rb") as f:
            after = f.read()
        self.assertNotEqual(after, before)

    def test_board_renders_in_colour(self):
        shot = os.path.join(ROOT, "build", "colour_board.bmp")
        if os.path.exists(shot):
            os.remove(shot)
        r = run_script("colour_script.txt", [
            "wait 120", "click 270 176", "wait 300", "screenshot build/colour_board.bmp", "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        w, h, px = read_bmp(shot)
        self.assertEqual((w, h), (640, 480))
        colours = set(px[i:i + 3] for i in range(0, len(px), 3))
        self.assertGreater(len(colours), 12)
        self.assertIn(b"\x00\x00\xff", colours, "logo red is missing from the board")
        self.assertIn(b"\xcc\xff\xcc", colours, "board light-green background is missing")
        for name, bgr in (
            ("orange", b"\x00\x66\xff"),
            ("yellow", b"\x00\xff\xff"),
            ("red", b"\x33\x00\xff"),
            ("green", b"\x33\x99\x00"),
            ("dark magenta", b"\x33\x00\x99"),
            ("light blue", b"\xff\xcc\x99"),
            ("navy", b"\x66\x33\x00"),
            ("purple", b"\x33\x00\x33"),
        ):
            self.assertIn(bgr, colours, f"{name} property colour is missing from the board")

    def test_new_game_starts_and_runs(self):
        dialog = os.path.join(ROOT, "build", "new_player.bmp")
        started = os.path.join(ROOT, "build", "game_started.bmp")
        for path in (dialog, started):
            if os.path.exists(path):
                os.remove(path)
        r = run_script("new_game_script.txt", [
            "wait 120", "click 270 176", "wait 300",
            "menu 129 1", "wait 120", "screenshot build/new_player.bmp",
            "key return", "wait 120", "key return", "wait 300",
            "screenshot build/game_started.bmp", "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        self.assertTrue(os.path.exists(dialog) and os.path.exists(started))
        w, h, dlg_px = read_bmp(dialog)
        _, _, game_px = read_bmp(started)
        # The centred New Player dialog has text and controls inside its content rectangle.
        dark = sum(1 for y in range(192, 308) for x in range(142, 498)
                   if dlg_px[(y * 640 + x) * 3:(y * 640 + x) * 3 + 3] != b"\xff\xff\xff")
        self.assertGreater(dark, 500)
        self.assertNotEqual(game_px, dlg_px)
        colours = set(game_px[i:i + 3] for i in range(0, len(game_px), 3))
        self.assertGreater(len(colours), 12)

    def test_clicking_dice_starts_first_players_turn(self):
        before_shot = os.path.join(ROOT, "build", "first_turn_before.bmp")
        shot = os.path.join(ROOT, "build", "first_turn.bmp")
        for path in (before_shot, shot):
            if os.path.exists(path):
                os.remove(path)
        r = run_script("first_turn_script.txt", [
            "wait 120", "click 270 176", "wait 300",
            "menu 129 1", "wait 180", "key return", "wait 240", "key return", "wait 300",
            "screenshot build/first_turn_before.bmp",
            "click 415 150", "wait 60", "click 415 310", "wait 900",
            "screenshot build/first_turn.bmp", "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        w, h, before_px = read_bmp(before_shot)
        w2, h2, px = read_bmp(shot)
        self.assertEqual((w, h), (w2, h2))

        def crop(data, x0, y0, x1, y1):
            return b"".join(data[(y * w + x0) * 3:(y * w + x1) * 3] for y in range(y0, y1))

        self.assertNotEqual(crop(before_px, 322, 105, 492, 283), crop(px, 322, 105, 492, 283),
                            "status text did not advance after clicking the dice")

    def test_picture_button_custom_draw_binds_owner_port(self):
        with open(os.path.join(ROOT, "runtime", "control.c")) as f:
            src = f.read()
        start = src.index("    if (kind == KIND_CUSTOM) {")
        end = src.index("    if (kind == 0) {", start)
        branch = src[start:end]
        self.assertIn("uint32_t saved_port = qd_port();", branch)
        self.assertIn("if (saved_port != w) qd_set_port(w);", branch)
        self.assertIn("if (saved_port != w) qd_set_port(saved_port);", branch)
        self.assertLess(branch.index("qd_set_port(w);"), branch.index("call68k(drawproc);"))
        self.assertLess(branch.index("call68k(drawproc);"), branch.index("qd_set_port(saved_port);"))
        self.assertIn("RD32(s + PB_INVERTPROC)", branch)
        self.assertIn("ctx_invert_rect(&d, tr);", branch)
        self.assertIn("ctx_fill_rect(&d, dr, &gray, 11);", branch)
        self.assertIn("d.fg = textcol;", branch)

    def test_status_player_icons_and_deed_window_contents_render(self):
        status_shot = os.path.join(ROOT, "build", "status_icons.bmp")
        deed_shot = os.path.join(ROOT, "build", "deed_window.bmp")
        for path in (status_shot, deed_shot):
            if os.path.exists(path):
                os.remove(path)
        r = run_script("status_deeds_script.txt", [
            "wait 120", "click 270 176", "wait 300",
            "menu 129 1", "wait 180", "key return", "wait 240", "key return", "wait 300",
            "screenshot build/status_icons.bmp",
            "click 415 310", "wait 1000",
            "key return", "wait 500",
            "menucmd 34050", "wait 240",
            "screenshot build/deed_window.bmp", "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)

        w, h, status_px = read_bmp(status_shot)
        self.assertEqual((w, h), (640, 480))
        # Player 1's red car and Player 2's brown dog appear before their names in the Status window.
        self.assertGreater(count_chromatic(status_px, w, h, 326, 59, 352, 75), 10,
                           "Player 1's token icon is missing from the Status window")
        self.assertGreater(count_chromatic(status_px, w, h, 326, 74, 352, 94), 10,
                           "Player 2's token icon is missing from the Status window")
        # The token pictures have natural landscape frames (the car is 21x8 and the dog is 20x14).
        # They must be vertically centred in their square 21x21 controls, not scaled to fill them.
        car = pixel_bbox(status_px, w, h, 335, 50, 375, 90, lambda r, g, b: r > 180 and g < 80 and b < 80)
        self.assertIsNotNone(car, "Player 1's red car is missing from the Status window")
        self.assertLessEqual(car[3] - car[1], 10,
                             f"Player 1's car is vertically stretched: bbox {car}")
        dog = pixel_bbox(status_px, w, h, 335, 70, 375, 110, lambda r, g, b: (r, g, b) == (204, 102, 0))
        self.assertIsNotNone(dog, "Player 2's brown dog is missing from the Status window")
        self.assertLessEqual(dog[3] - dog[1], 14,
                             f"Player 2's dog is vertically stretched: bbox {dog}")

        w, h, deed_px = read_bmp(deed_shot)
        self.assertEqual((w, h), (640, 480))
        # After buying Baltic Avenue, Player 2's deed row is a small card icon followed by
        # text on the white window. The just-bought deed's title is legitimately highlighted,
        # but the card itself must keep its natural 20x19 shape and purple band.
        white = count_pixels(deed_px, w, h, 57, 137, 167, 158, lambda r, g, b: (r, g, b) == (255, 255, 255))
        self.assertGreater(white, 1000,
                           f"Player 2's Baltic deed row fills its control instead of leaving a white background ({white} white pixels)")
        icon_black = count_pixels(deed_px, w, h, 57, 137, 78, 158, lambda r, g, b: (r, g, b) == (0, 0, 0))
        self.assertLess(icon_black, 300,
                        f"Player 2's Baltic deed card icon is a solid black block ({icon_black} black pixels)")
        self.assertGreater(count_chromatic(deed_px, w, h, 57, 137, 78, 158), 40,
                           "Player 2's Baltic deed card icon has no purple colour band")

    def test_all_seven_players_complete_turns_and_control_wraps_round(self):
        shot = os.path.join(ROOT, "build", "roundtrip_test.bmp")
        if os.path.exists(shot):
            os.remove(shot)
        lines = [
            "wait 120", "click 270 176", "wait 300",
            "menu 129 1", "wait 180", "key return", "wait 240"]
        for _ in range(5):
            lines += ["click 184 281", "wait 240"]
        lines += ["key return", "wait 400"]
        for _ in range(10):
            lines += ["click 415 310"]
            for _ in range(3):
                lines += ["wait 1800", "key return"]
            lines += ["wait 900"]
        lines += ["screenshot build/roundtrip_test.bmp", "quit"]
        r = run_script("roundtrip_test_script.txt", lines, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        with open(shot, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        self.assertEqual(digest, "81cf8585937cec1b307120ab820feec8c58c10b7a5081f134041667b86fe3125")

    def test_extended_turn_sequence_does_not_crash(self):
        lines = [
            "wait 120", "click 270 176", "wait 300",
            "menu 129 1", "wait 180", "key return", "wait 240", "key return", "wait 300"]
        for _ in range(8):
            lines += ["click 415 310", "wait 1200", "key return", "wait 600"]
        lines += ["quit"]
        r = run_script("extended_turns_test_script.txt", lines, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)

    def test_native_windows_enhancements_and_close(self):
        dumps = ["t_start.txt", "t_dialog.txt", "t_game.txt", "t_scale3.txt", "t_scale2.txt", "t_close.txt"]
        for name in dumps:
            path = os.path.join(ROOT, "build", name)
            if os.path.exists(path):
                os.remove(path)
        r = run_script("ui_native_script.txt", [
            "wait 90", "click 270 176", "wait 90", "dumpwindows build/t_start.txt",
            "menucmd 33025", "wait 120", "dumpwindows build/t_dialog.txt",
            "key return", "wait 120", "key return", "wait 150", "dumpwindows build/t_game.txt",
            "menucmd 61442", "wait 60", "dumpwindows build/t_scale3.txt",
            "menucmd 61441", "wait 60", "dumpwindows build/t_scale2.txt",
            "wmclose", "wait 120", "dumpwindows build/t_close.txt",
            "quit"], headless=False, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        self.assertTrue(all(os.path.exists(os.path.join(ROOT, "build", n)) for n in dumps))

        def load(name):
            return parse_windows_dump(os.path.join(ROOT, "build", name))

        def visible(windows):
            return [w for w in windows if w.get("visible") == "1"]

        def by_title(windows, title, owner=None):
            found = [w for w in windows if w.get("title") == title and (owner is None or w.get("owner") == owner)]
            self.assertEqual(len(found), 1, f"expected one native {title!r} window owned by {owner!r}: {windows}")
            return found[0]

        # Startup: the Mac Background window is virtual and the board is the only native window.
        state, wins, mac = load("t_start.txt")
        self.assertEqual((state.get("scale"), state.get("headless")), ("2", "0"))
        self.assertEqual([w["title"] for w in visible(wins)], ["Monopoly"])
        board = by_title(wins, "Monopoly")
        self.assertEqual(board["owner"], "")
        self.assertEqual((board["caption"], board["close"]), ("1", "enabled"))
        menu = board["menu"].split(",")
        self.assertIn("&Enhancements", menu)
        self.assertIn("&Help", menu)
        self.assertTrue(all(item not in ("", "&") for item in menu), menu)
        background = next(m for m in mac if m["title"] == "New Window")
        self.assertEqual((background["background"], background["native"], background["visible"]), ("1", "0", "1"))
        self.assertFalse(any(w["title"] == "New Window" for w in wins), "the blank Background layer became a native window")
        board_mac = next(m for m in mac if m["title"] == "Board")
        self.assertEqual((board_mac["native"], board_mac["background"], board_mac["main"]), ("1", "0", "1"))

        # Native Game > New opens the modal New Player dialog owned by the board.
        state, wins, mac = load("t_dialog.txt")
        dialog = by_title(wins, "New Player")
        self.assertEqual((dialog["owner"], dialog["visible"], dialog["enabled"]), ("Monopoly", "1", "1"))
        board = by_title(wins, "Monopoly", "")
        self.assertEqual(board["enabled"], "0", "the board was not disabled while the dialog is modal")
        menu = board["menu"].split(",")
        self.assertIn("&Enhancements", menu)
        self.assertIn("&Level:", menu)
        self.assertTrue(all(item not in ("", "&") for item in menu), menu)
        dialog_mac = next(m for m in mac if m["title"] == "New Player")
        self.assertEqual((dialog_mac["visible"], dialog_mac["native"], dialog_mac["front"]), ("1", "1", "1"))

        # Game running: board is the native main frame, status is an owned tool window.
        state, wins, mac = load("t_game.txt")
        self.assertEqual(sorted(w["title"] for w in visible(wins)), ["Monopoly", "Status"])
        board = by_title(wins, "Monopoly", "")
        self.assertEqual((board["enabled"], board["caption"], board["owner"], board["client"]), ("1", "1", "", "626x626"))
        menu = board["menu"].split(",")
        for item in ("&Board", "&Deeds", "&Enhancements", "&Help"):
            self.assertIn(item, menu)
        status = by_title(wins, "Status")
        self.assertEqual((status["visible"], status["enabled"], status["owner"]), ("1", "1", "Monopoly"))
        self.assertEqual((status["toolwindow"], status["sizable"], status["close"], status["client"]),
                         ("1", "1", "greyed", "368x590"))
        self.assertFalse(any(w["title"] == "New Window" for w in wins))
        self.assertEqual(next(m for m in mac if m["title"] == "Board")["main"], "1")

        # Enhancements > UI Scale 3x and 2x rescale every native window live.
        state, wins, _ = load("t_scale3.txt")
        self.assertEqual(state.get("scale"), "3")
        self.assertEqual(by_title(wins, "Monopoly", "")["client"], "939x939")
        self.assertEqual(by_title(wins, "Status")["client"], "552x885")
        state, wins, _ = load("t_scale2.txt")
        self.assertEqual(state.get("scale"), "2")
        self.assertEqual(by_title(wins, "Monopoly", "")["client"], "626x626")
        self.assertEqual(by_title(wins, "Status")["client"], "368x590")

        # The native close button runs Game > Close, which prompts the modal Ask Save dialog.
        state, wins, mac = load("t_close.txt")
        saves = [w for w in visible(wins) if w["title"] == "Monopoly" and w["owner"] == "Monopoly"]
        self.assertEqual(len(saves), 1, wins)
        self.assertEqual((saves[0]["enabled"], saves[0]["client"], saves[0]["close"]), ("1", "536x200", "absent"))
        self.assertEqual(by_title(wins, "Monopoly", "")["enabled"], "0")
        self.assertEqual(by_title(wins, "Status")["enabled"], "0")
        ask = next(m for m in mac if m["title"] == "Ask Save")
        self.assertEqual((ask["visible"], ask["native"], ask["background"], ask["front"]), ("1", "1", "0", "1"))

    def test_card_auto_close_page_click_does_not_crash(self):
        import tempfile
        before = os.path.join(ROOT, "build", "card_auto_close_before.bmp")
        after = os.path.join(ROOT, "build", "card_auto_close_after.bmp")
        for path in (before, after):
            if os.path.exists(path):
                os.remove(path)
        with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, "build"), prefix="card-options-data-") as data_dir:
            r = run_script("card_auto_close_script.txt", [
                "wait 90", "click 270 176", "wait 60",
                "menucmd 33034", "wait 60", "screenshot build/card_auto_close_before.bmp",
                "click 390 348", "wait 60", "screenshot build/card_auto_close_after.bmp",
                "quit"], data_dir=data_dir)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        with open(before, "rb") as f:
            before_px = f.read()
        with open(after, "rb") as f:
            after_px = f.read()
        self.assertNotEqual(after_px, before_px, "the Card Auto-Close control did not respond to the click")

    def test_game_options_persist_between_sessions(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, "build"), prefix="prefs-data-") as data_dir:
            r = run_script("prefs_save_persist_script.txt", [
                "wait 120", "click 270 176", "wait 200",
                "menucmd 33034", "wait 200",
                "click 200 141", "wait 100",
                "click 188 383", "wait 200",
                "quit"], data_dir=data_dir)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            self.assertNotIn("FATAL", r.stderr)
            files = [os.path.join(data_dir, n) for n in os.listdir(data_dir)]
            self.assertEqual(len(files), 1, files)
            with open(files[0], "rb") as f:
                saved = f.read()
            import rsrc
            opts = [res for res in rsrc.parse(saved) if res.type == b"Opts" and res.id == 1024]
            self.assertEqual(len(opts), 1, "settings file has no Opts resource")
            self.assertEqual(len(opts[0].data), 20)
            self.assertEqual(struct.unpack(">H", opts[0].data[:2])[0], 6)

            shot = os.path.join(ROOT, "build", "prefs_reloaded.bmp")
            if os.path.exists(shot):
                os.remove(shot)
            r = run_script("prefs_reload_persist_script.txt", [
                "wait 120", "click 270 176", "wait 200",
                "menucmd 33034", "wait 200",
                "screenshot build/prefs_reloaded.bmp", "quit"], data_dir=data_dir)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            self.assertNotIn("FATAL", r.stderr)
            w, h, px = read_bmp(shot)
            dark = count_pixels(px, w, h, 169, 136, 179, 146, lambda r, g, b: max(r, g, b) < 64)
            self.assertGreater(dark, 5, "saved game option was not restored on the next run")

    def test_ui_scale_persists_between_sessions(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, "build"), prefix="scale-data-") as data_dir:
            first_dump = os.path.join(ROOT, "build", "ui_scale_before.txt")
            reload_dump = os.path.join(ROOT, "build", "ui_scale_reload.txt")
            for path in (first_dump, reload_dump):
                if os.path.exists(path):
                    os.remove(path)
            r = run_script("ui_scale_save_persist_script.txt", [
                "wait 120", "dumpwindows build/ui_scale_before.txt",
                "scale 3", "wait 60", "quit"], data_dir=data_dir)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            self.assertNotIn("FATAL", r.stderr)
            state, _, _ = parse_windows_dump(first_dump)
            self.assertEqual(state.get("scale"), "2")
            r = run_script("ui_scale_reload_persist_script.txt", [
                "wait 120", "dumpwindows build/ui_scale_reload.txt", "quit"], data_dir=data_dir)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            self.assertNotIn("FATAL", r.stderr)
            state, _, _ = parse_windows_dump(reload_dump)
            self.assertEqual(state.get("scale"), "3")

    def test_startup_does_not_report_out_of_memory(self):
        r = run_script("memory_script.txt", ["wait 120", "quit"], extra_args=("--trace-traps",))
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("Out of memory!", r.stderr)

    def test_game_opens_no_console_window(self):
        with open(EXE, "rb") as f:
            pe = f.read(4096)
        header = struct.unpack_from("<I", pe, 0x3C)[0]
        subsystem = struct.unpack_from("<H", pe, header + 0x5C)[0]
        self.assertEqual(subsystem, 2, "monopoly.exe is a console program (subsystem 3), not a Windows one (2)")


if __name__ == "__main__":
    unittest.main()
