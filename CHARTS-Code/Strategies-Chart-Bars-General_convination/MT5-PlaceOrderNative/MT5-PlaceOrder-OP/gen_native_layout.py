"""Writes NativeOrderLayout.h from NativeOrderLayout.py, so the DLL and the Python side use the same offsets.

Run: python gen_native_layout.py   (test_bridge4.py checks that the header is up to date)
"""
import os

import NativeOrderLayout as L

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "NativeOrderLayout.h")

PREFIXES = [
    ("HDR", L.HEADER), ("PAR", L.PARAMS), ("MKT", L.MARKET), ("ARH", L.ARRAY_HEAD),
    ("BRH", L.BARS_HEAD), ("RGH", L.RING_HEAD), ("OPN", L.OPEN_RECORD), ("CLS", L.CLOSED_RECORD),
    ("BAR", L.BAR_RECORD), ("ORD", L.ORDER_SLOT), ("RES", L.RESULT_SLOT),
]


def header_text():
    out = ["/* Generated from NativeOrderLayout.py by gen_native_layout.py. Do not edit by hand. */",
           "#ifndef GOLD_LAYOUT4_H", "#define GOLD_LAYOUT4_H", ""]
    out.append(f"#define L4_MAGIC 0x{L.MAGIC:08X}u")
    out.append(f"#define L4_LAYOUT {L.LAYOUT}")
    out.append(f"#define L4_ABI {L.ABI}")
    out.append(f"#define L4_TOTAL_SIZE {L.TOTAL_SIZE}")
    out.append(f"#define L4_PARAM_SLOTS {L.PARAM_SLOTS}")
    out.append(f"#define L4_HEAD {L.HEAD}")
    out.append(f"#define L4_MAX_OPEN {L.MAX_OPEN}")
    out.append(f"#define L4_MAX_CLOSED {L.MAX_CLOSED}")
    out.append(f"#define L4_MAX_BARS {L.MAX_BARS}")
    out.append(f"#define L4_ORDER_SLOTS {L.ORDER_SLOTS}")
    out.append(f"#define L4_RESULT_SLOTS {L.RESULT_SLOTS}")
    out.append("")
    for name, (offset, _size) in L.SECTIONS.items():
        out.append(f"#define L4_SEC_{name.upper()} {offset}")
    out.append("")
    for prefix, fields in PREFIXES:
        table, size = L.field_table(fields)
        out.append(f"#define L4_{prefix}_SIZE {size}")
        for field, (offset, fmt) in table.items():
            name = f"L4_{prefix}_{field.upper()}"
            out.append(f"#define {name} {offset}")
            if fmt.endswith("s"):
                out.append(f"#define {name}_BYTES {int(fmt[:-1])}")
        out.append("")
    out.append("#endif")
    return "\n".join(out) + "\n"


def write():
    with open(OUT, "w", encoding="ascii", newline="\n") as f:
        f.write(header_text())
    return OUT


if __name__ == "__main__":
    print("written", write())
