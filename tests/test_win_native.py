import struct
import unittest
import zlib
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import win_native


class TestWinNative(unittest.TestCase):
    def test_is_file_manager_window_matches_explorer_and_rejects_editors(self):
        self.assertTrue(win_native.is_file_manager_window("CabinetWClass", "explorer"))
        self.assertTrue(win_native.is_file_manager_window("Progman", "explorer"))
        self.assertTrue(win_native.is_file_manager_window("WorkerW", ""))
        self.assertTrue(win_native.is_file_manager_window("SomeClass", "OneCommander"))
        self.assertFalse(win_native.is_file_manager_window("Chrome_WidgetWin_1", "Code"))
        self.assertFalse(win_native.is_file_manager_window("Notepad", "notepad"))

    def test_dib_to_png_decodes_32bit_bottom_up_and_24bit_top_down(self):
        # 32-bit BGRA bottom-up 2x2: bottom row = (Red, Green), top row = (Blue, White)
        hdr32 = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 32, 0, 16, 0, 0, 0, 0)
        row_bot = bytes([0, 0, 255, 255, 0, 255, 0, 255])
        row_top = bytes([255, 0, 0, 255, 255, 255, 255, 255])
        png = win_native.dib_to_png(hdr32 + row_bot + row_top)
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        # Extract IDAT payload and verify top-down RGB scanlines
        idat_idx = png.index(b"IDAT")
        idat_len = struct.unpack(">I", png[idat_idx - 4 : idat_idx])[0]
        raw = zlib.decompress(png[idat_idx + 4 : idat_idx + 4 + idat_len])
        # Filter 0 + Blue(0,0,255) + White(255,255,255), Filter 0 + Red(255,0,0) + Green(0,255,0)
        expected = bytes([0, 0, 0, 255, 255, 255, 255, 0, 255, 0, 0, 0, 255, 0])
        self.assertEqual(raw, expected)

        # 24-bit BGR top-down 1x1 (height=-1) with 4-byte row padding (3 bytes + 1 pad)
        hdr24 = struct.pack("<IiiHHIIiiII", 40, 1, -1, 1, 24, 0, 4, 0, 0, 0, 0)
        png24 = win_native.dib_to_png(hdr24 + bytes([10, 20, 30, 0]))
        idat2 = png24.index(b"IDAT")
        len2 = struct.unpack(">I", png24[idat2 - 4 : idat2])[0]
        self.assertEqual(zlib.decompress(png24[idat2 + 4 : idat2 + 4 + len2]), bytes([0, 30, 20, 10]))

    def test_dib_to_png_rejects_corrupt_data(self):
        with self.assertRaises(ValueError):
            win_native.dib_to_png(b"short")

    def test_clamp_square_to_area_keeps_ring_inside_monitor(self):
        area = (0, 0, 1920, 1040)
        self.assertEqual(win_native.clamp_square_to_area(500, 400, 280, area), (360, 260))
        self.assertEqual(win_native.clamp_square_to_area(20, 30, 280, area), (0, 0))
        self.assertEqual(win_native.clamp_square_to_area(1900, 1030, 280, area), (1640, 760))

    def test_detect_windows_apps_finds_installed_archivers_and_managers(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            winrar = root / "WinRAR" / "WinRAR.exe"
            winrar.parent.mkdir(parents=True)
            winrar.write_bytes(b"MZ")
            sevenz = root / "7-Zip" / "7zFM.exe"
            sevenz.parent.mkdir(parents=True)
            sevenz.write_bytes(b"MZ")

            found = win_native.detect_windows_apps(search_roots=[root])
            ids = [a["id"] for a in found]
            self.assertIn("winrar", ids)
            self.assertIn("7zip", ids)
            by_id = {a["id"]: a for a in found}
            self.assertEqual(Path(by_id["winrar"]["path"]), winrar.resolve())
            self.assertEqual(Path(by_id["7zip"]["path"]), sevenz.resolve())

    def test_open_received_file_rejects_missing_and_builds_custom_command(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertFalse(win_native.open_received_file(root / "nope.zip"))
            target = root / "archive.zip"
            target.write_bytes(b"PK")
            fake_exe = root / "WinRAR.exe"
            fake_exe.write_bytes(b"MZ")

            with mock.patch.object(win_native, "_IS_WIN", True), \
                 mock.patch.object(win_native.subprocess, "Popen") as popen:
                ok = win_native.open_received_file(target, mode="custom", custom_exe=str(fake_exe))
                self.assertTrue(ok)
                popen.assert_called_once_with([str(fake_exe.resolve()), str(target.resolve())])

    def test_open_received_file_explorer_uses_shell_select_with_fallback(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "photo.png"
            target.write_bytes(b"PNG")
            with mock.patch.object(win_native, "_IS_WIN", True), \
                 mock.patch.object(win_native, "_shell_reveal_file", return_value=False), \
                 mock.patch.object(win_native.subprocess, "Popen") as popen:
                ok = win_native.open_received_file(target, mode="explorer")
                self.assertTrue(ok)
                popen.assert_called_once_with(["explorer.exe", f"/select,{target.resolve()}"])

    def test_explorer_selection_helpers_exist_and_handle_empty_data_object(self):
        self.assertEqual(win_native.VK_RBUTTON, 0x02)
        self.assertEqual(win_native.extract_cf_hdrop_from_data_object(0), [])
        sel = win_native.get_active_explorer_selection()
        self.assertIsInstance(sel, list)


if __name__ == "__main__":
    unittest.main()
