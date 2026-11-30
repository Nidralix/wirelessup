import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import qr_svg


class TestQrSvg(unittest.TestCase):
    def test_reed_solomon_known_iso_vector(self):
        # Standard QR Version 1-M test vector (16 data codewords, 10 EC codewords)
        data = [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17]
        expected = [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]
        self.assertEqual(qr_svg._rs_ec(data, 10), expected)

    def test_encode_matrix_versions_and_invariants(self):
        cases = [
            ("http://1.1.1.1:8", 21),          # Version 1 (<= 17 bytes)
            ("http://10.14.208.62:8080", 25),  # Version 2 (<= 32 bytes)
            ("http://192.168.100.255:8080/abcdef", 29),  # Version 3 (<= 53 bytes)
            ("x" * 78, 33),                    # Version 4 (<= 78 bytes)
        ]
        for text, expected_size in cases:
            m = qr_svg.encode_matrix(text)
            self.assertEqual(len(m), expected_size)
            self.assertTrue(all(len(row) == expected_size for row in m))
            # Top-left finder center 3x3 is dark, top-left outer border is dark
            self.assertTrue(m[0][0] and m[3][3] and not m[1][1])
            # Dark module at (size - 8, 8) must always be True
            self.assertTrue(m[expected_size - 8][8])

    def test_encode_matrix_rejects_too_long(self):
        with self.assertRaises(ValueError):
            qr_svg.encode_matrix("a" * 79)

    def test_to_svg_contains_quiet_zone_and_rects(self):
        svg = qr_svg.to_svg("http://10.14.208.62:8080")
        # Version 2 = 25x25 + 4-module quiet zone on each side = 33x33 viewBox
        self.assertIn('viewBox="0 0 33 33"', svg)
        self.assertIn('<rect width="33" height="33" fill="#ffffff"/>', svg)
        self.assertIn('<path d="', svg)
        self.assertTrue(svg.startswith("<svg ") and svg.endswith("</svg>"))

    def test_to_terminal_returns_nonempty_unicode_blocks(self):
        art = qr_svg.to_terminal("http://10.14.208.62:8080")
        lines = art.splitlines()
        # 25 modules + 4 quiet-zone rows = 29 rows -> 15 half-block lines
        self.assertEqual(len(lines), 15)
        self.assertTrue(any(ch in art for ch in ("▀", "▄", "█")))


if __name__ == "__main__":
    unittest.main()
