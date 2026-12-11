# Template-Strategy-01

A copy of the Live Lab strategy chart with the saved HistData bars, and one standard way to add a strategy. Copy this folder, paste a strategy folder into it, and run the chart. Nothing in this folder points back to the HistData program.

## What is in this folder

- `live-lab\`: the chart.
  - `start_chart.bat`: the launcher. Double-click it.
  - `start_chart.py`: starts the chart for one strategy folder.
  - `histdata_mt5.py`: a stand-in for the MetaTrader 5 package. It answers the chart's questions from the saved bars. Nothing is sent to a broker.
  - `feed_source.py`: the chart's ticks. The week comes from the feed project's week file (`MT5-LiveTimeChart\python\data\XAUUSDm_M1_history.csv`, the feed brief's source A), then the live closed bars and ticks come from the MT5 feed in shared memory (read-only).
  - `history_dukascopy.py`: an optional downloader of the same kind of one-minute history from Dukascopy into the project's data folder. The chart does not use it now.
  - `app.py`: the Live Lab server.
  - `index.html`: the page for a strategy with its own chart (`OWN_CHART = True`).
  - `chart.html`: the page for a strategy without one.
- `cache\`: the saved bars, `bars.bin` (about 20 MB) and `index.json` (the bar counts). They hold hourly, 15-minute, 5-minute and daily bars in UTC, from 15 Nov 2021 to 13 Nov 2026.
- `histdata_cache.py`: reads the saved bars from `cache\`. This template version does not read the one-minute zip files.
- `validate_model.py`: the standard validation. It runs a strategy on the saved bars and writes three reports into the strategy's folder. The chart compares its numbers with those reports.
- `example-moving-average\`: an example strategy (a moving-average crossover). It shows the format. Its rules are not a recommendation.

## What it needs

- **Python 3**, tested with 3.11.9. Only the standard library is used, so there is nothing to install with pip. The launcher uses the `py` launcher if it is installed, otherwise `python`.
- **Windows**, for the `.bat` launcher, and a free port between 8789 and 8799. The launcher picks one.
- **The `cache\` folder** with both files. If `index.json` and `bars.bin` do not agree, the chart stops and says so. Copy the cache again.
- **One folder per strategy**, with a `strategy.py` that defines:
  - `NAME`: the name shown on the page.
  - `RULES`: a short text of the rules.
  - `PARAMS`: the default values, as a dictionary.
  - `PARAM_INFO`: the values the chart lets you change, with key, label, min, max and step.
  - `run(data, params=None, full_lines=False, start_ms=None)`: the rules. It returns the dictionary described in `example-moving-average\strategy.py`.
  - Optional: `NEARBY` (two lists of values for the nearby-settings check), `OWN_CHART` (True opens the chart on the Days and hours tab), and `LINE_BARS`.

## Run the chart

1. Double-click `live-lab\start_chart.bat`. Or, in a terminal in `live-lab`, give the strategy folder name: `start_chart.bat my-strategy`. Without a name it shows `quantum-xauusd`.
2. Open the link in the window, `http://127.0.0.1:<port>/chart`.
3. Keep the window open while you use the chart. Close it to stop.

Each timeframe button runs the strategy on its own bars (hourly for Days and hours, then 15 min and 5 min), and each run is compared with its own report. The newest, still-forming bar is left out of the runs.

## Add a strategy from another source

1. Paste the strategy's folder into this folder, or copy `example-moving-average` and change its `strategy.py`. Give the folder its own name, for example `my-strategy`, and check that its `strategy.py` defines the names above.
2. Run the standard validation from this folder:

   ```powershell
   python -B validate_model.py my-strategy
   ```

   It writes `validation-results-HISTDATA-H1.txt`, `-M15.txt` and `-M5.txt` into `my-strategy`.
3. Show it in the chart:

   ```powershell
   live-lab\start_chart.bat my-strategy
   ```

Changing the values in the chart's "Values you set" box tries other values without editing the file. Changing `strategy.py` needs the chart to be started again.

## Refresh the bars

The chart reads only `cache\`. To use newer or different bars, build the cache in the HistData program with its `histdata_cache.py` (`python -B histdata_cache.py --rebuild`, run from that program's folder), then copy both files from its cache folder into this `cache\` folder.

## Assumptions

- HistData gives bid prices only. Every bar carries a spread of 200 points ($0.20).
- All times are UTC.
- No commission, slippage or broker is modelled, and no ticks are available, so the tick chart stays empty.

## Differences from the Live Lab in the HistData program

- `histdata_cache.py` here reads the saved bars only, and the launcher uses `python` or `py -3` instead of the program's `.venv`.
- `chart.html` says HistData instead of MT5. Its code is otherwise unchanged. `app.py` and `index.html` are unchanged.
- `styles.json`, where the chart saves shape styles, is not copied. The chart creates it when you save a style.
