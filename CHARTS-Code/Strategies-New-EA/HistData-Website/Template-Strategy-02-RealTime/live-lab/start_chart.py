"""Starts the strategy chart: the Live Lab page, with the HistData bars and the MT5 feed in place of MetaTrader 5.

This is the live-lab folder of the template. The strategy folders sit next to it, in the template folder, and the bars
come from the cache folder of the template (see histdata_cache.py). The chart's ticks come from the week file and the MT5 feed (see feed_source.py). Nothing is sent to a broker.

Run from this folder:   python -B start_chart.py <strategy folder>
start_chart.bat does the same, picks a free port, and keeps its window open.
Without a folder name it shows quantum-xauusd.
"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent                     # the live-lab folder of the template
PROGRAM = HERE.parent                                      # the template folder: the strategy folders and histdata_cache.py
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PROGRAM))

import histdata_mt5  # noqa: E402  the HistData bars: symbol details, the strategy's bars and its warm-up ticks
import feed_source  # noqa: E402  the chart's ticks: the history file, then the MT5 feed in shared memory

sys.modules["MetaTrader5"] = feed_source  # app.py imports MetaTrader5 and gets the stand-in instead

print("Loading the HistData bars...", flush=True)
counts = histdata_mt5.load()
if not counts[histdata_mt5.TIMEFRAME_H1]:
    sys.exit(f"No saved bars were found in {histdata_mt5.DATA_FOLDER}. Copy bars.bin and index.json there and start again.")
print(f"  bars from the {histdata_mt5.bars_source}: hourly {counts[histdata_mt5.TIMEFRAME_H1]}, "
      f"daily {counts[histdata_mt5.TIMEFRAME_D1]}, 15-minute {counts[histdata_mt5.TIMEFRAME_M15]}, "
      f"5-minute {counts[histdata_mt5.TIMEFRAME_M5]}", flush=True)

import app  # noqa: E402  the Live Lab app

DEFAULT_STRATEGY = "quantum-xauusd"
strategy_folder = PROGRAM / (sys.argv[1] if len(sys.argv) > 1 else DEFAULT_STRATEGY)  # the default unless a folder name is given
sys.argv = [str(HERE / "app.py"), "--strategy", str(strategy_folder)]
app.main()
