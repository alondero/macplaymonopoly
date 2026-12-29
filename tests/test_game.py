"""Monopoly: recompiler regression checks and scripted runs of the real game.

    python -m unittest discover -s tests -v            (everything, from the repository root)
"""
import ctypes
import hashlib
import os
import struct
import subprocess
import tempfile
import time
import unittest

import extract as game_extract
from centris import extract as centris_extract
from centris.build import RUNTIME
from centris.formats import archive, rsrc
from centris.m68k.emit import emit_function
from centris.testing import Harness, M68kRecompilerChecks

H = Harness(__file__)
ROOT = H.root
EXE = H.exe
TEST_DATA = H.test_data
run_game = H.run_game
run_script = H.run_script
read_rsrc = H.rsrc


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
            elif line.startswith("mac|"):
                mac.append(dict(p.split("=", 1) for p in line[4:].split("|") if "=" in p))
            else:
                windows.append(dict(p.split("=", 1) for p in line.split("|") if "=" in p))
    return state, windows, mac


NEW_TWO_PLAYER_GAME = [
    "wait 120", "click 270 176", "wait 300",
    "menu 129 1", "wait 180", "key return", "wait 240", "key return", "wait 300"]
# The deterministic roll sequence after New Player: Player 1 buys Vermont Avenue and St. James
# Place, and Player 2 buys Kentucky Avenue.
PLAYER_DEEDS_BOUGHT = [
    "click 415 310", "wait 1800", "key return", "wait 900",   # Player 1 buys Vermont Ave.
    "click 415 310", "wait 1800",                             # Player 2 lands elsewhere
    "click 415 310", "wait 1800", "key return", "wait 900",   # Player 1 buys St. James Place
    "click 415 310", "wait 1800", "key return", "wait 900",   # Player 2 buys Kentucky Ave.
]
# Player 1 now owns two deeds, Player 2 owns one, and the Buy dialog is offering Illinois Avenue
# to Player 1.
SECOND_PURCHASE_OFFERED = NEW_TWO_PLAYER_GAME + PLAYER_DEEDS_BOUGHT + [
    "click 415 310", "wait 1800", "waitdialog 320 164 60"]
OPEN_PLAYER_1_DEEDS = ["menucmd 34049", "wait 200"]
OPEN_PLAYER_2_DEEDS = ["menucmd 34050", "wait 200"]


def snapshot(name):
    """Script lines that record the windows and the screen under build/<name>."""
    return [f"dumpwindows build/{name}.txt", f"screenshot build/{name}.bmp"]


def remove_snapshots(*names):
    for name in names:
        for ext in ("txt", "bmp"):
            path = os.path.join(ROOT, "build", f"{name}.{ext}")
            if os.path.exists(path):
                os.remove(path)


def visible_mac_windows(name):
    _, _, mac = parse_windows_dump(os.path.join(ROOT, "build", f"{name}.txt"))
    return {m["title"]: m for m in mac if m["visible"] == "1"}


def content_height(window):
    _, top, _, bottom = (int(v) for v in window["content"].split(","))
    return bottom - top


def screen_crop(name, x0, y0, x1, y1):
    w, h, px = read_bmp(os.path.join(ROOT, "build", f"{name}.bmp"))
    return b"".join(bmp_pixel_bgr(px, w, h, x, y) for y in range(y0, y1) for x in range(x0, x1))


def installer_applications():
    try:
        source = centris_extract.resolve_source(H.game)
    except centris_extract.SourceError as e:
        raise unittest.SkipTest(f"{H.game.name}: {str(e).splitlines()[0]}") from None
    outer = archive.unpack(source)
    inner = b"".join(segment[100:] for segment in game_extract.installer_segments(outer))
    with tempfile.TemporaryDirectory(prefix="monopoly-test-") as tmp:
        inner_path = os.path.join(tmp, "inner.sit")
        with open(inner_path, "wb") as f:
            f.write(inner)
        return [f for f in archive.unpack(inner_path) if f.kind == "m68k"]

# Left of the Auction button, which covers the other die when a property is offered.
FIRST_DIE = "click 378 311"
SM_CXMAXTRACK = 59
SM_CYMAXTRACK = 60


class ExtractionTest(unittest.TestCase):
    def test_extracts_the_colour_application(self):
        fork = H.rsrc()
        self.assertEqual(len(fork), 1626367)
        resources = rsrc.parse(fork)
        code = [r for r in resources if r.type == b"CODE"]
        sounds = [r for r in resources if r.type == b"snd "]
        self.assertEqual(len(code), 18)
        self.assertEqual(sum(len(r.data) for r in code), 124722)
        self.assertEqual(len(sounds), 33)

    def test_installer_contains_the_bw_application(self):
        bw = [f for f in installer_applications() if "B&W" in f.name]
        self.assertEqual(len(bw), 1)
        self.assertEqual(len(bw[0].rsrc), 1403535)

    def test_missing_archive_explains_what_to_provide(self):
        missing = os.path.join(ROOT, "build", "definitely-missing.sit")
        with self.assertRaises(centris_extract.SourceError) as cm:
            centris_extract.ensure_inputs(H.game, source=missing)
        self.assertIn("definitely-missing.sit", str(cm.exception))
        self.assertIn("--source", str(cm.exception))


class RecompilerTest(M68kRecompilerChecks, unittest.TestCase):
    H = H

    def test_scaled_inline_jump_table_is_recovered(self):
        f = self.funcs[0x27DF2]
        self.assertIn(0x27E0E, f.jump_tables)
        self.assertEqual(f.jump_tables[0x27E0E], [0x27E10, 0x27E1E, 0x27E2C, 0x27E3A, 0x27E48, 0x27E56, 0x27E64])

    def test_mid_body_function_entry_is_first_executed(self):
        body = emit_function(self.an, self.funcs[0x23C54], self.funcs)
        entry = body.index("goto L_023C54;")
        first_epilogue = body.index("L_023C48:")
        self.assertLess(entry, first_epilogue)

    def test_32bit_multiply_updates_destination_register(self):
        f = self.funcs[0x276A2]
        ins = f.insns[0x276E2]
        self.assertEqual((ins.op, ins.extra), ("mull", 0x7000))
        body = emit_function(self.an, f, self.funcs)
        self.assertIn("mul_long(0x7000u, D(6));", body)


class GameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        H.build()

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
        self.assertGreater(len({px[i:i + 3] for i in range(0, len(px), 3 * 97)}), 4)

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
        colours = {px[i:i + 3] for i in range(0, len(px), 3)}
        self.assertGreater(len(colours), 12)
        self.assertIn(b"\x33\x00\xff", colours, "logo red is missing from the board")
        self.assertIn(b"\xcc\xff\xcc", colours, "board light-green background is missing")
        for name, bgr in (
            ("orange", b"\x00\x66\xff"),
            ("yellow", b"\x00\xe6\xff"),
            ("red", b"\x10\x00\xff"),
            ("green", b"\x4a\xaa\x00"),
            ("dark magenta", b"\x4b\x00\x99"),
            ("light blue", b"\xed\xd7\x87"),
            ("navy", b"\x7b\x30\x00"),
            ("purple", b"\x47\x00\x34"),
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
        colours = {game_px[i:i + 3] for i in range(0, len(game_px), 3)}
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

    def test_the_first_roll_waits_for_its_jingle(self):
        # The game plays effects that belong in sequence, such as the whistle and the jail door,
        # with calls that return when the sound ends. The 6-second jingle before the first roll
        # is one of them: the roll must not reach the status text while it plays.
        during, after = "jingle_during", "jingle_after"
        remove_snapshots("jingle_before", during, after)
        r = run_script("jingle_script.txt", [
            *NEW_TWO_PLAYER_GAME, *snapshot("jingle_before"), "click 415 310", "wait 300",
            *snapshot(during), "wait 600", *snapshot(after), "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        before, during, after = (screen_crop(name, 322, 105, 492, 283)
                                 for name in ("jingle_before", during, after))
        self.assertEqual(before, during, "the roll did not wait for the jingle")
        self.assertNotEqual(before, after, "the roll never followed the jingle")

    def test_picture_button_custom_draw_binds_owner_port(self):
        with open(os.path.join(RUNTIME, "control.c")) as f:
            src = f.read()
        start = src.index("    if (kind == KIND_CUSTOM) {")
        end = src.index("    if (kind == 0) {", start)
        branch = src[start:end]
        self.assertIn("uint32_t saved_port = qd_port();", branch)
        self.assertIn("if (saved_port != w) qd_set_port(w);", branch)
        self.assertIn("if (saved_port != w) qd_set_port(saved_port);", branch)
        self.assertLess(branch.index("qd_set_port(w);"), branch.index("guest_call_c(drawproc,"))
        self.assertLess(branch.index("guest_call_c(drawproc,"), branch.index("qd_set_port(saved_port);"))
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
            *NEW_TWO_PLAYER_GAME,
            "screenshot build/status_icons.bmp",
            *PLAYER_DEEDS_BOUGHT,
            *OPEN_PLAYER_2_DEEDS,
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
        # After buying Kentucky Avenue, Player 2's deed row is a small card icon followed by
        # text on the white window. The just-bought deed's title is legitimately highlighted,
        # but the card itself must keep its natural 20x19 shape and colour band.
        white = count_pixels(deed_px, w, h, 57, 137, 167, 158, lambda r, g, b: (r, g, b) == (255, 255, 255))
        self.assertGreater(white, 1000,
                           f"Player 2's Kentucky deed row fills its control instead of leaving a white background ({white} white pixels)")
        icon_black = count_pixels(deed_px, w, h, 57, 137, 78, 158, lambda r, g, b: (r, g, b) == (0, 0, 0))
        self.assertLess(icon_black, 300,
                        f"Player 2's Kentucky deed card icon is a solid black block ({icon_black} black pixels)")
        self.assertGreater(count_chromatic(deed_px, w, h, 57, 137, 78, 158), 40,
                           "Player 2's Kentucky deed card icon has no colour band")

    def test_all_seven_players_complete_turns_and_control_wraps_round(self):
        shots = [f"build/turns_{n:02d}.bmp" for n in range(40)]
        lines = [
            "wait 120", "click 270 176", "wait 300",
            "menu 129 1", "wait 180", "key return", "wait 240"]
        for _ in range(5):
            lines += ["click 184 281", "wait 240"]
        lines += ["key return", "wait 400"]
        for shot in shots:
            lines += [f"screenshot {shot}", FIRST_DIE, "wait 300", "key return", "wait 300"]
        r = run_script("roundtrip_test_script.txt", [*lines, "quit"], timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        turns = []
        for shot in shots:
            w, h, px = read_bmp(os.path.join(ROOT, shot))
            # A pair of small dice in the Status window marks the player whose turn it is.
            marked = [player for player in range(1, 8)
                      if count_pixels(px, w, h, 325, 40 + 17 * player, 343, 53 + 17 * player,
                                      lambda r, g, b: (r, g, b) == (255, 255, 204)) > 20]
            if len(marked) == 1 and turns[-1:] != marked:
                turns += marked
        self.assertEqual(set(turns), set(range(1, 8)), f"not every player had a turn: {turns}")
        self.assertIn(turns[0], turns[1:], f"play did not come back to the first player: {turns}")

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
        dumps = ["t_start.txt", "t_dialog.txt", "t_game.txt", "t_scale3.txt", "t_scale4.txt", "t_scale5.txt", "t_scale2.txt", "t_close.txt"]
        for name in dumps:
            path = os.path.join(ROOT, "build", name)
            if os.path.exists(path):
                os.remove(path)
        r = run_script("ui_native_script.txt", [
            "wait 240", "click 270 176", "wait 90", "dumpwindows build/t_start.txt",
            "menucmd 33025", "wait 120", "dumpwindows build/t_dialog.txt",
            "key return", "wait 120", "key return", "wait 150", "dumpwindows build/t_game.txt",
            "menucmd 61442", "wait 60", "dumpwindows build/t_scale3.txt",
            "menucmd 61443", "wait 60", "dumpwindows build/t_scale4.txt",
            "menucmd 61444", "wait 60", "dumpwindows build/t_scale5.txt",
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

        def assert_client(window, width, height):
            """Windows keeps a sizable window within the desktop, so a small one cuts large scales short."""
            most = [ctypes.windll.user32.GetSystemMetrics(n) for n in (SM_CXMAXTRACK, SM_CYMAXTRACK)]
            frame = (40, 100)
            for actual, wanted, limit, around in zip(window["client"].split("x"), (width, height), most, frame, strict=True):
                if wanted + around <= limit:
                    self.assertEqual(int(actual), wanted, window)
                else:
                    self.assertLessEqual(limit - around, int(actual), window)
                    self.assertLessEqual(int(actual), wanted, window)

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
        self.assertNotIn("&Level:", menu, "the dialog's pop-up menu is on the menu bar")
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

        # Enhancements > UI Scale 3x, 4x, 5x and 2x rescale every native window live.
        state, wins, _ = load("t_scale3.txt")
        self.assertEqual(state.get("scale"), "3")
        assert_client(by_title(wins, "Monopoly", ""), 939, 939)
        assert_client(by_title(wins, "Status"), 552, 885)
        state, wins, _ = load("t_scale4.txt")
        self.assertEqual(state.get("scale"), "4")
        assert_client(by_title(wins, "Monopoly", ""), 1252, 1252)
        assert_client(by_title(wins, "Status"), 736, 1180)
        state, wins, _ = load("t_scale5.txt")
        self.assertEqual(state.get("scale"), "5")
        assert_client(by_title(wins, "Monopoly", ""), 1565, 1565)
        assert_client(by_title(wins, "Status"), 920, 1475)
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
            rsrc_files = [os.path.join(data_dir, n) for n in os.listdir(data_dir) if n.endswith(".rsrc")]
            self.assertEqual(len(rsrc_files), 1, os.listdir(data_dir))
            with open(rsrc_files[0], "rb") as f:
                saved = f.read()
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

    def test_windowed_animations_and_purchase_present_live(self):
        if os.name != "nt":
            self.skipTest("Win32 live-window presentation check only runs on Windows")

        import ctypes.wintypes as wt

        user32 = ctypes.WinDLL("user32")
        gdi32 = ctypes.WinDLL("gdi32")
        wnd_enum_proc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        user32.SetProcessDPIAware.argtypes = []
        user32.SetProcessDPIAware.restype = wt.BOOL
        user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        user32.GetWindowThreadProcessId.restype = wt.DWORD
        user32.IsWindowVisible.argtypes = [wt.HWND]
        user32.IsWindowVisible.restype = wt.BOOL
        user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.EnumWindows.argtypes = [wnd_enum_proc, wt.LPARAM]
        user32.EnumWindows.restype = wt.BOOL
        user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        user32.GetClientRect.restype = wt.BOOL
        user32.GetDC.argtypes = [wt.HWND]
        user32.GetDC.restype = wt.HDC
        user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        user32.ReleaseDC.restype = ctypes.c_int

        gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
        gdi32.CreateCompatibleDC.restype = wt.HDC
        gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
        gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
        gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        gdi32.SelectObject.restype = wt.HGDIOBJ
        gdi32.BitBlt.argtypes = [
            wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD,
        ]
        gdi32.BitBlt.restype = wt.BOOL
        gdi32.GetDIBits.argtypes = [
            wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT,
            ctypes.c_void_p, ctypes.c_void_p, wt.UINT,
        ]
        gdi32.GetDIBits.restype = ctypes.c_int
        gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
        gdi32.DeleteObject.restype = wt.BOOL
        gdi32.DeleteDC.argtypes = [wt.HDC]
        gdi32.DeleteDC.restype = wt.BOOL

        user32.SetProcessDPIAware()

        class BitmapInfoHeader(ctypes.Structure):
            _fields_ = [
                ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
            ]

        def enum_pid_windows(pid):
            found = []
            def cb(hwnd, _lparam):
                p = wt.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                if p.value == pid and user32.IsWindowVisible(hwnd):
                    buf = ctypes.create_unicode_buffer(256)
                    user32.GetWindowTextW(hwnd, buf, 256)
                    found.append((hwnd, buf.value))
                return True
            user32.EnumWindows(wnd_enum_proc(cb), 0)
            return found

        # Capture via GetDC + BitBlt rather than PrintWindow: PrintWindow dispatches
        # WM_PAINT/WM_PRINTCLIENT, which would force a repaint and mask missing host presentation.
        def capture_client(hwnd):
            rect = wt.RECT()
            if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
                return None
            w, h = rect.right - rect.left, rect.bottom - rect.top
            if w <= 0 or h <= 0:
                return None
            hdc = user32.GetDC(hwnd)
            if not hdc:
                return None
            memdc = None
            bmp = None
            old = None
            try:
                memdc = gdi32.CreateCompatibleDC(hdc)
                if not memdc:
                    return None
                bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
                if not bmp:
                    return None
                old = gdi32.SelectObject(memdc, bmp)
                if not old:
                    return None
                if not gdi32.BitBlt(memdc, 0, 0, w, h, hdc, 0, 0, 0x00CC0020):
                    return None
                bmi = BitmapInfoHeader(
                    biSize=ctypes.sizeof(BitmapInfoHeader),
                    biWidth=w, biHeight=-h, biPlanes=1, biBitCount=24,
                )
                stride = ((w * 3 + 3) // 4) * 4
                buf = ctypes.create_string_buffer(stride * h)
                if gdi32.GetDIBits(memdc, bmp, 0, h, buf, ctypes.byref(bmi), 0) != h:
                    return None
                return w, h, stride, buf.raw
            finally:
                if old and memdc:
                    gdi32.SelectObject(memdc, old)
                if bmp:
                    gdi32.DeleteObject(bmp)
                if memdc:
                    gdi32.DeleteDC(memdc)
                user32.ReleaseDC(hwnd, hdc)

        with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, "build"), prefix="win32-anim-") as tmp:
            shot = os.path.join(tmp, "macfb.bmp")
            dump = os.path.join(tmp, "wins.txt")
            shot_rel = os.path.relpath(shot, ROOT).replace("\\", "/")
            dump_rel = os.path.relpath(dump, ROOT).replace("\\", "/")
            script_path = os.path.join(tmp, "script.txt")
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir, exist_ok=True)
            lines = [
                "wait 240", "click 270 176", "wait 120",
                "menu 129 1", "wait 90", "key return", "wait 90", "key return", "wait 120",
            ]
            for _ in range(6):
                lines += [
                    FIRST_DIE, "wait 360", "key return", "wait 120",
                    f"dumpwindows {dump_rel}", f"screenshot {shot_rel}", "wait 90",
                    "key return", "wait 120",
                    f"dumpwindows {dump_rel}", f"screenshot {shot_rel}", "wait 90",
                ]
            lines.append("quit")
            with open(script_path, "w") as f:
                f.write("\n".join(lines) + "\n")

            t0 = time.monotonic()
            game_started = False
            buy_open = False
            buy_closed_mono = None
            buy_closed_wall = None
            status_roll_hashes = set()
            board_move_hashes = set()
            status_last_seen = None
            status_before_buy_close = None
            status_after_buy_close = None
            board_after_buy_close = None
            board_captured_wall = 0.0
            with subprocess.Popen(
                [EXE, "--script", script_path, "--data-dir", data_dir],
                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            ) as proc:
                try:
                    while proc.poll() is None and time.monotonic() - t0 < 120:
                        wins = enum_pid_windows(proc.pid)
                        titles = {t for _, t in wins if t}
                        if "Status" in titles:
                            game_started = True
                        if "Buy" in titles:
                            buy_open = True
                        elif buy_open and buy_closed_mono is None:
                            buy_closed_mono = time.monotonic()
                            buy_closed_wall = time.time()
                        for hwnd, title in wins:
                            if title not in ("Monopoly", "Status"):
                                continue
                            captured_wall = time.time()
                            cap = capture_client(hwnd)
                            if cap is None:
                                continue
                            w, h, stride, raw = cap
                            hsh = hashlib.md5(raw).hexdigest()
                            if game_started and not buy_open:
                                if title == "Status":
                                    status_roll_hashes.add(hsh)
                                elif title == "Monopoly":
                                    board_move_hashes.add(hsh)
                            if buy_open and buy_closed_mono is None and title == "Status":
                                # Keep the first settled picture: a later one can already show the purchase.
                                if status_before_buy_close is None and hsh == status_last_seen:
                                    status_before_buy_close = hsh
                                status_last_seen = hsh
                            if buy_closed_mono is not None and time.monotonic() - buy_closed_mono >= 1.0:
                                if title == "Status":
                                    status_after_buy_close = hsh
                                elif title == "Monopoly":
                                    board_after_buy_close = (w, h, stride, raw)
                                    board_captured_wall = captured_wall
                        if (buy_closed_wall is not None and board_after_buy_close is not None
                                and status_after_buy_close is not None
                                and os.path.exists(shot) and os.path.exists(dump)
                                and os.path.getmtime(dump) >= buy_closed_wall + 1.0
                                and os.path.getmtime(shot) >= buy_closed_wall + 1.0
                                # The script waits after each screenshot, so both show the same moment.
                                and 0 <= board_captured_wall - os.path.getmtime(shot) < 0.75
                                and os.path.getsize(dump) > 0
                                and os.path.getsize(shot) >= 54):
                            with open(shot, "rb") as f:
                                hdr = f.read(6)
                            if len(hdr) == 6 and os.path.getsize(shot) >= struct.unpack_from("<I", hdr, 2)[0]:
                                break
                        time.sleep(0.03)
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()

            self.assertGreaterEqual(
                len(status_roll_hashes), 5,
                f"dice roll did not animate on Win32 Status window ({len(status_roll_hashes)} frames)",
            )
            self.assertGreaterEqual(
                len(board_move_hashes), 3,
                f"token movement did not animate on Win32 Monopoly window ({len(board_move_hashes)} frames)",
            )
            self.assertIsNotNone(buy_closed_mono, "no property Buy dialog completed during scripted turns")
            self.assertIsNotNone(status_before_buy_close, "the Status window never settled while Buy was open")
            self.assertIsNotNone(status_after_buy_close)
            self.assertNotEqual(
                status_after_buy_close, status_before_buy_close,
                "Win32 Status window did not repaint after buying a property",
            )
            self.assertIsNotNone(board_after_buy_close)
            self.assertTrue(os.path.exists(shot) and os.path.exists(dump), "Mac backing-store dump missing")

            # Verify the Win32 Monopoly window matches the Mac backing store across the Title Deed
            # ownership line (where '-- $XX --' updates to 'Owned by Player N').
            bw, bh, bstride, braw = board_after_buy_close
            _, _, mac_wins = parse_windows_dump(dump)
            board_mac = next(m for m in mac_wins if m["title"] == "Board")
            board_x0, board_y0, board_x1, board_y1 = (int(v) for v in board_mac["content"].split(","))
            board_w, board_h = board_x1 - board_x0, board_y1 - board_y0
            self.assertGreater(board_w, 0)
            self.assertGreater(board_h, 0)
            self.assertEqual(bw % board_w, 0, f"unexpected Win32 board width {bw} for Mac width {board_w}")
            scale = bw // board_w
            self.assertGreaterEqual(scale, 1)
            self.assertGreaterEqual(bh, 255 * scale)
            self.assertGreaterEqual(bw, 235 * scale)
            mw, mh, mpx = read_bmp(shot)
            self.assertLessEqual(board_x0 + 235, mw)
            self.assertLessEqual(board_y0 + 255, mh)
            mstride = ((mw * 3 + 3) // 4) * 4
            mismatches = 0
            for y in range(215, 255):
                for x in range(80, 235):
                    mo = (mh - 1 - (board_y0 + y)) * mstride + (board_x0 + x) * 3
                    mb, mg, mr = mpx[mo], mpx[mo + 1], mpx[mo + 2]
                    wo = (y * scale) * bstride + (x * scale) * 3
                    wb, wg, wr = braw[wo], braw[wo + 1], braw[wo + 2]
                    if (wb, wg, wr) != (mb, mg, mr):
                        mismatches += 1
            self.assertEqual(
                mismatches, 0,
                f"Win32 Monopoly Title Deed differs from Mac backing store by {mismatches} pixels after purchase",
            )

    def test_buying_can_wait_while_a_deed_is_mortgaged(self):
        names = ("buy_mortgage_before", "buy_mortgage_after", "buy_mortgage_bought")
        remove_snapshots(*names)
        r = run_script("buy_mortgage_script.txt", [
            *SECOND_PURCHASE_OFFERED, *OPEN_PLAYER_1_DEEDS, *snapshot(names[0]),
            "click 87 129", "wait 60", "menu 131 5", "wait 200", *snapshot(names[1]),
            "click 204 306", "wait 600", *snapshot(names[2]), "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        before, after, bought = (visible_mac_windows(n) for n in names)
        self.assertIn("Buy", before)
        self.assertIn("Buy", after, "mortgaging a deed closed the Buy dialog")

        def cash(name, player):
            top = 58 + 17 * (player - 1)
            return screen_crop(name, 440, top, 493, top + 15)

        def red_slash(name):
            w, h, px = read_bmp(os.path.join(ROOT, "build", f"{name}.bmp"))
            return count_pixels(px, w, h, 38, 118, 60, 142, lambda r, g, b: r > 200 and g < 60 and b < 60)

        self.assertEqual(red_slash(names[0]), 0)
        self.assertGreater(red_slash(names[1]), 10, "Player 1's own deed was not marked as mortgaged")
        self.assertNotEqual(cash(names[0], 1), cash(names[1], 1), "Player 1 received no mortgage cash")
        self.assertEqual(cash(names[0], 2), cash(names[1], 2), "Player 2's cash changed")
        self.assertNotIn("Buy", bought, "the purchase could not be completed after mortgaging")
        self.assertNotEqual(cash(names[1], 1), cash(names[2], 1), "Player 1 did not pay for the property")
        self.assertGreater(content_height(bought["Player 1"]), content_height(after["Player 1"]),
                           "the bought deed is missing from Player 1's window")

    def test_buying_can_wait_while_a_deed_is_traded(self):
        names = ("buy_trade_before", "buy_trade_confirm", "buy_trade_after")
        remove_snapshots(*names)
        r = run_script("buy_trade_script.txt", [
            *SECOND_PURCHASE_OFFERED, *OPEN_PLAYER_2_DEEDS, *OPEN_PLAYER_1_DEEDS, *snapshot(names[0]),
            "mousedown 87 129", "wait 20", "mousemove 150 129", "wait 20", "mousemove 198 130", "wait 20",
            "mouseup", "wait 300", *snapshot(names[1]),
            "click 232 273", "wait 300", *snapshot(names[2]), "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        before, confirm, after = (visible_mac_windows(n) for n in names)
        self.assertIn("Buy", before)
        self.assertIn("Confirm Trade", confirm, "dropping a deed on another player's window arranged no trade")
        self.assertNotIn("Confirm Trade", after)
        self.assertIn("Buy", after, "trading a deed closed the Buy dialog")
        self.assertLess(content_height(after["Player 1"]), content_height(before["Player 1"]),
                        "the traded deed is still in Player 1's window")
        self.assertGreater(content_height(after["Player 2"]), content_height(before["Player 2"]),
                           "the traded deed did not reach Player 2's window")

    def test_deselected_deed_can_be_dragged_to_another_player(self):
        name = "deed_drag"
        remove_snapshots(name)
        r = run_script("deed_drag_script.txt", [
            *NEW_TWO_PLAYER_GAME, *PLAYER_DEEDS_BOUGHT,
            *OPEN_PLAYER_1_DEEDS, *OPEN_PLAYER_2_DEEDS,
            "click 180 100", "wait 120",
            "mousedown 105 147", "wait 20", "mousemove 80 135", "wait 20", "mousemove 38 100", "wait 20",
            "mouseup", "wait 300", *snapshot(name), "quit"])
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertNotIn("FATAL", r.stderr)
        self.assertIn("Confirm Trade", visible_mac_windows(name))

    def test_buy_dialog_leaves_the_other_native_windows_enabled(self):
        turns = 8
        with tempfile.TemporaryDirectory(dir=os.path.join(ROOT, "build"), prefix="buy-modeless-") as tmp:
            rel = os.path.relpath(tmp, ROOT).replace("\\", "/")
            lines = [
                "wait 240", "click 270 176", "wait 180",
                "menu 129 1", "waitdialog 356 116 300", "wait 30", "key return", "wait 90", "key return", "wait 120"]
            for turn in range(turns):
                lines += [
                    FIRST_DIE, "wait 240", f"dumpwindows {rel}/offer{turn}.txt",
                    "menucmd 34049", "wait 15", f"dumpwindows {rel}/deeds{turn}.txt",
                    "menucmd 33034", "wait 15", f"dumpwindows {rel}/options{turn}.txt",
                    "key return", "wait 15", f"dumpwindows {rel}/closed{turn}.txt",
                    f"dumpwindows {rel}/done{turn}.txt",
                    "close Player 1", "wait 15", "key return", "wait 60"]
            script = os.path.join(tmp, "script.txt")
            with open(script, "w") as f:
                f.write("\n".join([*lines, "quit"]) + "\n")
            data_dir = os.path.join(tmp, "data")
            os.makedirs(data_dir)

            def enabled(stage, turn):
                _, wins, _ = parse_windows_dump(os.path.join(tmp, f"{stage}{turn}.txt"))
                return {w["title"]: w["enabled"] for w in wins if w["visible"] == "1"}

            # Windowed dice are not repeatable, so play on, and in another game if need be, until a
            # player lands on an unowned property.
            found = None
            for _ in range(3):
                for name in os.listdir(tmp):
                    if name.endswith(".txt") and name != "script.txt":
                        os.remove(os.path.join(tmp, name))
                with subprocess.Popen([EXE, "--script", script, "--data-dir", data_dir], cwd=ROOT,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
                    try:
                        deadline = time.monotonic() + 75
                        turn = 0
                        while found is None and turn < turns and time.monotonic() < deadline:
                            if os.path.exists(os.path.join(tmp, f"done{turn}.txt")):
                                if "Buy" in enabled("offer", turn):
                                    found = turn
                                turn += 1
                            elif proc.poll() is not None:
                                break
                            else:
                                time.sleep(0.05)
                    finally:
                        if proc.poll() is None:
                            proc.terminate()
                if found is not None:
                    break
            self.assertIsNotNone(found, "no property was offered for sale")
            everything = {"Monopoly": "1", "Status": "1", "Buy": "1"}
            self.assertEqual(enabled("offer", found), everything)
            self.assertEqual(enabled("deeds", found), {**everything, "Player 1": "1"})
            self.assertEqual(enabled("options", found),
                             {"Monopoly": "0", "Status": "0", "Buy": "0", "Player 1": "0", "Options": "1"},
                             "Options must still block the other windows")
            self.assertEqual(enabled("closed", found), {**everything, "Player 1": "1"})

    def test_game_opens_no_console_window(self):
        with open(EXE, "rb") as f:
            pe = f.read(4096)
        header = struct.unpack_from("<I", pe, 0x3C)[0]
        subsystem = struct.unpack_from("<H", pe, header + 0x5C)[0]
        self.assertEqual(subsystem, 2, "monopoly.exe is a console program (subsystem 3), not a Windows one (2)")


if __name__ == "__main__":
    unittest.main()
