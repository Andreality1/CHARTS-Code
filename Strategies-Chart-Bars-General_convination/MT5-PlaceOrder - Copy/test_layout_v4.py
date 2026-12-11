"""Checks the version 4 shared-memory layout (layout_v4.py): sizes, alignment, placement and packing."""
import struct
import unittest

import layout_v4 as L


def aligned(fmt, offset):
    """True when a numeric field sits on its natural boundary (strings and padding are exempt)."""
    kind = fmt.lstrip("0123456789")
    if kind in ("s", "x"):
        return True
    natural = {"q": 8, "d": 8, "I": 4, "i": 4, "B": 1}[kind]
    return offset % natural == 0


class SizeTests(unittest.TestCase):
    def test_records_have_the_sizes_the_spec_says(self):
        self.assertEqual(L.OPEN_SIZE, 128)
        self.assertEqual(L.CLOSED_SIZE, 128)
        self.assertEqual(L.BAR_SIZE, 40)
        self.assertEqual(L.ORDER_SLOT_SIZE, 64)
        self.assertEqual(L.RESULT_SIZE, 128)

    def test_heads_fit_their_space(self):
        for fields, room in [(L.HEADER, L.ALIGN), (L.PARAMS, L.ALIGN), (L.MARKET, L.ALIGN),
                             (L.ARRAY_HEAD, L.HEAD), (L.BARS_HEAD, L.HEAD), (L.RING_HEAD, L.HEAD)]:
            self.assertLessEqual(L.field_table(fields)[1], room)
        self.assertEqual(L.field_table(L.ARRAY_HEAD)[1], L.HEAD)
        self.assertEqual(L.field_table(L.BARS_HEAD)[1], L.HEAD)
        self.assertEqual(L.field_table(L.RING_HEAD)[1], L.HEAD)

    def test_params_hold_sixteen_values(self):
        table, _ = L.field_table(L.PARAMS)
        self.assertEqual(table["values"][1], "16d")


class PlacementTests(unittest.TestCase):
    def test_sections_are_aligned_disjoint_and_inside_the_block(self):
        items = sorted(L.SECTIONS.items(), key=lambda item: item[1][0])
        previous_end = 0
        for name, (offset, size) in items:
            self.assertEqual(offset % L.ALIGN, 0, name)
            self.assertGreaterEqual(offset, previous_end, name)
            previous_end = offset + size
        self.assertLessEqual(L.USED_SIZE, L.TOTAL_SIZE)
        self.assertLessEqual(previous_end, L.TOTAL_SIZE)

    def test_every_numeric_field_is_on_its_natural_boundary(self):
        tables = [L.field_table(fields)[0] for fields in
                  (L.HEADER, L.PARAMS, L.MARKET, L.ARRAY_HEAD, L.BARS_HEAD, L.RING_HEAD,
                   L.OPEN_RECORD, L.CLOSED_RECORD, L.BAR_RECORD, L.ORDER_SLOT, L.RESULT_SLOT)]
        for table in tables:
            for name, (offset, fmt) in table.items():
                self.assertTrue(aligned(fmt, offset), f"{name} at {offset} ({fmt})")

    def test_record_offsets_step_by_the_record_size(self):
        first = L.record_offset("orders", 0, L.OPEN_SIZE)
        self.assertEqual(first, L.SECTIONS["orders"][0] + L.HEAD)
        self.assertEqual(L.record_offset("orders", 1, L.OPEN_SIZE) - first, L.OPEN_SIZE)
        last = L.record_offset("orders", L.MAX_OPEN - 1, L.OPEN_SIZE) + L.OPEN_SIZE
        self.assertLessEqual(last, L.SECTIONS["orders"][0] + L.SECTIONS["orders"][1])

    def test_magic_is_gob4_in_the_file(self):
        self.assertEqual(L.MAGIC.to_bytes(4, "little"), b"GOB4")

    def test_field_names_are_unique(self):
        for fields in (L.HEADER, L.MARKET, L.OPEN_RECORD, L.CLOSED_RECORD, L.ORDER_SLOT, L.RESULT_SLOT):
            L.field_table(fields)  # raises on a duplicate


class PackingTests(unittest.TestCase):
    def test_open_record_round_trips(self):
        values = {"ticket": 123456789, "side": 1, "volume": 0.02, "open_time": 1796195072,
                  "open_price": 4104.214, "sl": 4101.214, "tp": 4108.214, "profit": -2.36,
                  "comment": b"sig7".ljust(64, b"\0")}
        raw = L.pack(L.OPEN_RECORD, values)
        self.assertEqual(len(raw), 128)
        back = L.unpack(L.OPEN_RECORD, raw)
        self.assertEqual(back["ticket"], 123456789)
        self.assertEqual(back["side"], 1)
        self.assertAlmostEqual(back["open_price"], 4104.214)
        self.assertEqual(back["comment"].rstrip(b"\0"), b"sig7")

    def test_order_slot_packs_the_stamp_in_place(self):
        raw = L.pack(L.ORDER_SLOT, {"id": 9, "kind": 1, "side": 2, "volume": 0.01, "written_us": 1.5e9})
        table, _ = L.field_table(L.ORDER_SLOT)
        offset, fmt = table["written_us"]
        self.assertEqual(struct.unpack_from("<d", raw, offset)[0], 1.5e9)


if __name__ == "__main__":
    unittest.main()
