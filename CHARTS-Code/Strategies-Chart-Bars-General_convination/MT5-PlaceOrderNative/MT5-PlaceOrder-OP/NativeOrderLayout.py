"""Shared-memory layout, version 4: the one definition that the EA, the DLL, the hub and the chart share.

Each record is a list of (name, struct format) pairs. Offsets come from those formats, so the layout is written
once, here. SHARED-MEMORY-NATIVE.md says the same thing in words. Little-endian. A name of None marks padding.
Run this file to print the tables for the spec.
"""
import struct

MAGIC = 0x34424F47            # "GOB4" when written little-endian
LAYOUT = 4
ABI = 4                       # NativeOrderBridge.dll version this layout needs
MAP_NAME = "Local\\NativeOrderBridgeV4"
ORDER_EVENT = MAP_NAME + "OrderRung"   # hub -> EA: rung after an order is written
STATE_EVENT = MAP_NAME + "StateRung"   # EA -> hub and chart: rung after the state is published
TOTAL_SIZE = 131072           # bytes mapped
ALIGN = 256                   # every section starts on this boundary
HEAD = 64                     # an array section: a 64-byte head, then its records

PARAM_SLOTS = 16
MAX_OPEN = 64                 # open orders of this EA kept in the block
MAX_CLOSED = 256              # closed trades of this EA kept, newest first
MAX_BARS = 512                # closed candles of the chart's period, oldest first
ORDER_SLOTS = 16              # orders the hub may have waiting for the EA
RESULT_SLOTS = 64             # outcomes the EA may have waiting for the hub

# ---- fixed sections --------------------------------------------------------------------------------------------
HEADER = [
    ("magic", "I"), ("layout", "I"), ("total_size", "I"), ("abi", "I"),
    ("ea_heartbeat", "I"), ("ea_version", "I"), ("ea_started", "q"),
    ("hub_heartbeat", "I"), (None, "4x"), ("hub_time", "q"),
    ("state_epoch", "I"), (None, "20x"),
]
PARAMS = [
    ("seq", "I"), ("version", "I"), ("count", "I"), (None, "4x"), ("values", f"{PARAM_SLOTS}d"),
]
MARKET = [
    ("seq", "I"), (None, "4x"), ("symbol", "16s"), ("bid", "d"), ("ask", "d"),
    ("tick_msc", "q"), ("server_time", "q"), ("gmt_time", "q"),
    ("server_offset_s", "i"), ("period_min", "i"), ("account", "q"),
    ("demo", "B"), ("ea_trading", "B"), (None, "6x"), ("currency", "8s"),
    ("updated_us", "d"),
    ("bar_time", "q"), ("bar_open", "d"), ("bar_high", "d"), ("bar_low", "d"), ("bar_close", "d"),
]

# ---- array sections: a head, then records -----------------------------------------------------------------------
ARRAY_HEAD = [("seq", "I"), ("count", "I"), ("capacity", "I"), ("record_size", "I"),
              ("updated_us", "d"), (None, "40x")]   # updated_us: when the section was last written (microseconds)
BARS_HEAD = [("seq", "I"), ("count", "I"), ("capacity", "I"), ("period_min", "I"),
             ("last_bar_time", "q"), ("updated_us", "d"), (None, "32x")]
RING_HEAD = [("head", "I"), ("tail", "I"), ("capacity", "I"), ("slot_size", "I"), ("overflow", "I"),
             (None, "44x")]

OPEN_RECORD = [
    ("ticket", "q"), ("side", "I"), (None, "4x"), ("volume", "d"), ("open_time", "q"),
    ("open_price", "d"), ("sl", "d"), ("tp", "d"), ("profit", "d"), ("comment", "64s"),
]
CLOSED_RECORD = [
    ("ticket", "q"), ("side", "I"), (None, "4x"), ("volume", "d"), ("open_time", "q"),
    ("open_price", "d"), ("sl", "d"), ("tp", "d"), ("close_time", "q"), ("close_price", "d"),
    ("profit", "d"), ("comment", "48s"),
]
BAR_RECORD = [("time", "q"), ("open", "d"), ("high", "d"), ("low", "d"), ("close", "d")]

# One order waiting for the EA: kind 1 = open (side, volume, stop and take distances), kind 2 = close (ticket).
ORDER_SLOT = [
    ("id", "I"), ("kind", "I"), ("side", "I"), (None, "4x"), ("volume", "d"),
    ("stop_distance", "d"), ("take_distance", "d"), ("ticket", "q"), ("created", "q"), ("written_us", "d"),
]
# One outcome waiting for the hub: the four time stamps are in microseconds on the QueryPerformanceCounter clock.
RESULT_SLOT = [
    ("id", "I"), ("status", "I"), ("code", "I"), ("kind", "I"), ("ticket", "q"), ("volume", "d"),
    ("price", "d"), ("sl", "d"), ("tp", "d"), ("written_us", "d"), ("read_us", "d"), ("sent_us", "d"),
    ("confirmed_us", "d"), ("when", "q"), (None, "32x"),
]


def field_table(fields):
    """Returns (table, size). table maps each named field to (offset, format); size is the total in bytes."""
    table, pos = {}, 0
    for name, fmt in fields:
        if name is not None:
            if name in table:
                raise ValueError(f"duplicate field {name!r}")
            table[name] = (pos, fmt)
        pos += struct.calcsize("<" + fmt)
    return table, pos


OPEN_SIZE = field_table(OPEN_RECORD)[1]
CLOSED_SIZE = field_table(CLOSED_RECORD)[1]
BAR_SIZE = field_table(BAR_RECORD)[1]
ORDER_SLOT_SIZE = field_table(ORDER_SLOT)[1]
RESULT_SIZE = field_table(RESULT_SLOT)[1]

# name -> (offset, size) for every section, in the order they sit in the block.
SECTION_SPECS = [
    ("header", ALIGN),
    ("params", ALIGN),
    ("market", ALIGN),
    ("orders", HEAD + MAX_OPEN * OPEN_SIZE),
    ("closed", HEAD + MAX_CLOSED * CLOSED_SIZE),
    ("bars", HEAD + MAX_BARS * BAR_SIZE),
    ("order_ring", HEAD + ORDER_SLOTS * ORDER_SLOT_SIZE),
    ("result_ring", HEAD + RESULT_SLOTS * RESULT_SIZE),
]
SECTIONS = {}
_pos = 0
for _name, _size in SECTION_SPECS:
    SECTIONS[_name] = (_pos, _size)
    _pos = (_pos + _size + ALIGN - 1) // ALIGN * ALIGN
USED_SIZE = _pos


def record_offset(section, index, record_size):
    """Offset in the block of record number index in an array section."""
    return SECTIONS[section][0] + HEAD + index * record_size


def pack(fields, values):
    """Bytes of one record. values maps each field name to its value (a tuple for a multi-value format)."""
    table, size = field_table(fields)
    buf = bytearray(size)
    for name, (offset, fmt) in table.items():
        value = values.get(name, 0)
        struct.pack_into("<" + fmt, buf, offset, *(value if isinstance(value, tuple) else (value,)))
    return bytes(buf)


def unpack(fields, buf, base=0):
    """Reads one record from buf at base. A field with one value comes back as that value."""
    table, _ = field_table(fields)
    out = {}
    for name, (offset, fmt) in table.items():
        values = struct.unpack_from("<" + fmt, buf, base + offset)
        out[name] = values[0] if len(values) == 1 else values
    return out


def describe():
    """Markdown tables of the sections and records, for the spec."""
    lines = ["Sections (byte offsets in the block):", "", "| Section | Offset | Size |", "|---|---:|---:|"]
    for name, (offset, size) in SECTIONS.items():
        lines.append(f"| {name} | {offset} | {size} |")
    records = [("Header (section header)", HEADER), ("Params head", PARAMS), ("Market", MARKET),
               ("Array head", ARRAY_HEAD), ("Bars head", BARS_HEAD), ("Ring head", RING_HEAD),
               ("Open order record", OPEN_RECORD), ("Closed trade record", CLOSED_RECORD),
               ("Candle record", BAR_RECORD), ("Order slot", ORDER_SLOT), ("Result slot", RESULT_SLOT)]
    for title, fields in records:
        table, size = field_table(fields)
        lines += ["", f"{title} ({size} bytes):", "", "| Field | Offset | Format |", "|---|---:|---|"]
        for name, (offset, fmt) in table.items():
            lines.append(f"| {name} | {offset} | {fmt} |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe())
    print(f"\nUsed: {USED_SIZE} of {TOTAL_SIZE} bytes")
