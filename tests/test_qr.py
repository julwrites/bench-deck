"""ISO/IEC 18004 round-trip verification tests for lib/bench_qr.py."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
LIB_DIR = REPO_ROOT / "lib"
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

import bench_qr  # noqa: E402


def _gf_eval(poly: list[int], x: int) -> int:
    acc = 0
    for coef in poly:
        acc = bench_qr._gf_mul(acc, x) ^ coef
    return acc


def decode_qr_matrix(matrix: list[list[bool]]) -> tuple[int, int, str]:
    """Independently decode a QR matrix (ECC Level M, Byte mode) and verify all RS syndromes."""
    size = len(matrix)
    assert (size - 17) % 4 == 0, f"Invalid QR matrix size: {size}"
    version = (size - 17) // 4
    assert 1 <= version <= 10

    # Verify dark module
    assert matrix[size - 8][8] is True, "Dark module missing"

    # Extract both copies of 15-bit format information
    row8_cols = (0, 1, 2, 3, 4, 5, 7, 8)
    col8_rows = (7, 5, 4, 3, 2, 1, 0)
    copy1 = 0
    for col in row8_cols:
        copy1 = (copy1 << 1) | int(matrix[8][col])
    for row in col8_rows:
        copy1 = (copy1 << 1) | int(matrix[row][8])

    copy2 = 0
    for idx in range(7):
        copy2 = (copy2 << 1) | int(matrix[size - 1 - idx][8])
    for idx in range(8):
        copy2 = (copy2 << 1) | int(matrix[8][size - 8 + idx])

    assert copy1 == copy2, f"Format info copies mismatch: {copy1:#x} vs {copy2:#x}"
    unmasked_fmt = copy1 ^ 0x5412
    ecc_bits = (unmasked_fmt >> 13) & 0x3
    mask_id = (unmasked_fmt >> 10) & 0x7
    assert ecc_bits == 0b00, f"Expected ECC Level M (00), got {ecc_bits:02b}"
    assert copy1 == bench_qr.format_info_bits(mask_id, ecc_bits)

    # Verify both copies of version information for Versions 7..10
    if version >= 7:
        v_bl = 0
        v_tr = 0
        for i in range(18):
            if matrix[size - 11 + (i % 3)][i // 3]:
                v_bl |= 1 << i
            if matrix[i // 3][size - 11 + (i % 3)]:
                v_tr |= 1 << i
        expected_v = bench_qr.version_info_bits(version)
        assert v_bl == expected_v and v_tr == expected_v

    # Rebuild function-module mask independently and extract unmasked data bits
    _base, is_func = bench_qr._build_base_matrix(version)
    mask_fn = bench_qr._MASK_FUNCS[mask_id]
    bits: list[int] = []
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for c in (col, col - 1):
                if not is_func[row][c]:
                    bit = matrix[row][c]
                    if mask_fn(row, c):
                        bit = not bit
                    bits.append(int(bit))
        upward = not upward
        col -= 2

    codewords = [
        sum(bits[i + j] << (7 - j) for j in range(8))
        for i in range(0, (len(bits) // 8) * 8, 8)
    ]

    _align, ecc_len, g1_b, g1_d, g2_b, g2_d = bench_qr._VERSION_SPEC_M[version]
    block_data_lens = [g1_d] * g1_b + [g2_d] * g2_b
    num_blocks = len(block_data_lens)
    total_cw = sum(d + ecc_len for d in block_data_lens)
    assert len(codewords) >= total_cw

    # De-interleave data blocks and ECC blocks
    data_blocks: list[list[int]] = [[] for _ in range(num_blocks)]
    ecc_blocks: list[list[int]] = [[] for _ in range(num_blocks)]
    pos = 0
    for i in range(max(block_data_lens)):
        for b_idx in range(num_blocks):
            if i < block_data_lens[b_idx]:
                data_blocks[b_idx].append(codewords[pos])
                pos += 1
    for _i in range(ecc_len):
        for b_idx in range(num_blocks):
            ecc_blocks[b_idx].append(codewords[pos])
            pos += 1

    # Verify every Reed-Solomon block has identically zero syndromes
    for b_idx in range(num_blocks):
        full_cw = data_blocks[b_idx] + ecc_blocks[b_idx]
        for root_idx in range(ecc_len):
            syndrome = _gf_eval(full_cw, bench_qr._GF_EXP[root_idx])
            assert syndrome == 0, f"RS syndrome failure in V{version} block {b_idx} root {root_idx}: {syndrome}"

    # Reassemble bit stream and parse Byte mode payload
    all_data = [byte for block in data_blocks for byte in block]
    data_bits: list[int] = []
    for byte in all_data:
        for shift in range(7, -1, -1):
            data_bits.append((byte >> shift) & 1)

    def read_bits(start: int, width: int) -> int:
        val = 0
        for b in data_bits[start : start + width]:
            val = (val << 1) | b
        return val

    mode = read_bits(0, 4)
    assert mode == 0b0100, f"Expected Byte mode 0100, got {mode:04b}"
    count_width = 8 if version <= 9 else 16
    length = read_bits(4, count_width)
    offset = 4 + count_width
    payload = bytes(read_bits(offset + i * 8, 8) for i in range(length))
    return version, mask_id, payload.decode("utf-8")


class BenchQrTests(unittest.TestCase):
    def test_iso_reference_format_and_version_bits(self) -> None:
        self.assertEqual(bench_qr.format_info_bits(0, 0b00), 0x5412)
        self.assertEqual(bench_qr.format_info_bits(1, 0b00), 0x5125)
        self.assertEqual(bench_qr.version_info_bits(7), 0x07C94)
        self.assertEqual(bench_qr.version_info_bits(8), 0x085BC)
        self.assertEqual(bench_qr.version_info_bits(10), 0x0A4D3)

    def test_roundtrip_decode_across_versions_1_through_10(self) -> None:
        test_payloads = [
            ("hi", 1),
            ("https://example.com", 2),
            ("http://192.168.0.12:8765/?pair=0123456789", 3),
            ("http://192.168.0.12:8765/?pair=" + "a" * 31, 4),
            ("http://192.168.0.12:8765/?pair=" + "b" * 43, 5),
            ("https://bench.example.ts.net:8765/?pair=" + "c" * 60, 6),
            ("https://bench.example.ts.net:8765/?pair=" + "d" * 78, 7),
            ("https://bench.example.ts.net:8765/?pair=" + "e" * 100, 8),
            ("https://bench.example.ts.net:8765/?pair=" + "f" * 130, 9),
            ("https://bench.example.ts.net:8765/?pair=" + "g" * 165, 10),
        ]
        for text, expected_version in test_payloads:
            with self.subTest(version=expected_version, length=len(text)):
                matrix = bench_qr.encode_qr(text)
                version, _mask_id, decoded = decode_qr_matrix(matrix)
                self.assertEqual(version, expected_version)
                self.assertEqual(decoded, text)

    def test_svg_and_terminal_renderers(self) -> None:
        url = "http://192.168.0.12:8765/?pair=example-token-1234567890"
        svg = bench_qr.render_svg(url)
        self.assertTrue(svg.startswith("<svg "))
        self.assertTrue(svg.endswith("</svg>"))
        self.assertIn('fill="#ffffff"', svg)
        self.assertIn('fill="#000000"', svg)

        term = bench_qr.render_terminal(url)
        self.assertIn("\x1b[30;47m", term)
        self.assertGreater(len(term.splitlines()), 15)


if __name__ == "__main__":
    unittest.main()
