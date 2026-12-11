"""Starts the GOLD ORB chart: the same Live Lab page the Strategies-GoldORB launcher opens, with the HistData
bars in place of MetaTrader 5. The page code (app.py, index.html, chart.html) is the same as in BaseFile-Strategies,
except for wording (HistData instead of MT5), a neutral status pill (there is no broker), and the 15 min and 5 min candle buttons.

Run from this folder:   ..\\.venv\\Scripts\\python.exe -B start_chart.py
start_chart.bat does the same, picks a free port, and keeps its window open. Give a strategy folder name to show that strategy instead of gold_orb.
The bars come from the saved bars in HistData-Website\\cache when the zip files have not changed (see histdata_cache.py).
"""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent                     # HistData-Program\live-lab
PROGRAM = HERE.parent                                      # HistData-Program: the strategy folders, and histdata_cache.py
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PROGRAM))

import histdata_mt5  # noqa: E402  the HistData bars, answering the questions MetaTrader 5 would answer

sys.modules["MetaTrader5"] = histdata_mt5  # app.py imports MetaTrader5 and gets the stand-in instead

print("Loading the HistData bars...", flush=True)
counts = histdata_mt5.load()
if not counts[histdata_mt5.TIMEFRAME_H1]:
    sys.exit(f"No HistData bars were found in {histdata_mt5.DATA_FOLDER}. Put the zip files there and start again.")
print(f"  bars from the {histdata_mt5.bars_source}: hourly {counts[histdata_mt5.TIMEFRAME_H1]}, "
      f"daily {counts[histdata_mt5.TIMEFRAME_D1]}, 15-minute {counts[histdata_mt5.TIMEFRAME_M15]}, "
      f"5-minute {counts[histdata_mt5.TIMEFRAME_M5]}", flush=True)

import app  # noqa: E402  the Live Lab app

strategy_folder = PROGRAM / (sys.argv[1] if len(sys.argv) > 1 else "gold_orb")  # gold_orb unless a folder name is given
sys.argv = [str(HERE / "app.py"), "--strategy", str(strategy_folder)]
app.main()
