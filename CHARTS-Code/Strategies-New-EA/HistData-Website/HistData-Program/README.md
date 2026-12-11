# HistData-Program

This folder holds the GOLD ORB program. It has two websites that read the same HistData bars and show the same strategy. Each website has its own folder. The strategy, the checks, the saved bars and the Python environment are shared.

The source data is kept one level up, in `..\data\`, next to this folder:

- `..\data\HistData-XAUUSD-M1\`: the 16 zip files of one-minute XAU/USD bars from HistData, 15 Nov 2021 to 13 Nov 2026. The November 2026 file ends on the 13th. The code never changes these files.
- `..\data\Exness-XAUUSD-H1-saved.json`: the saved hourly bars from the earlier Exness MT5 session, used by the checks.

If you move this folder, keep the `data` folder next to it.

## Folders

- `live-lab\`: the Live Lab chart, on the HistData bars. Start it with `live-lab\start_chart.bat`.
- `custom-website\`: the earlier custom website, with its own page. Start it with `custom-website\start_website.bat`.
- `gold_orb\`: the GOLD ORB strategy, the validation and its reports. Shared by both websites.
- `checks\`: the data checks, shared. The custom website shows their results.
- `histdata_cache.py`: the saved bars. Shared by both websites and by the validation (see below).
- `validate_model.py`: the standard validation. It checks any model folder the same way (see Models below).
- `_template\`: the blank model to copy when you start a new one (see Models below).
- `.venv\` and `requirements.txt`: the Python environment, shared. The code uses only the Python standard library.
- `..\cache\`: the saved bars themselves, next to the data folder (see below).

## The saved bars: `..\cache\`

The one-minute zip files are read and turned into bars once. The bars are kept in `..\cache\`:

- `bars.bin` (about 19 MB): the bars of four sizes, 5 minutes, 15 minutes, 1 hour and 1 day, in UTC.
- `index.json` (a few lines): the name, size and date of each zip file the bars were built from.

Each start compares `index.json` with the zip files. If they match, the bars are loaded from `bars.bin`, which takes about 0.02 seconds. If a zip file has changed, or `bars.bin` is missing or damaged, the bars are built from the zip files again (about 8 seconds) and saved.

- The cache can be deleted at any time. The next start rebuilds it.
- To rebuild it by hand, from this folder:

```powershell
.\.venv\Scripts\python.exe -B histdata_cache.py --rebuild
```

- The first start after a change takes about 9 seconds. Later starts take about half a second.

## The Live Lab chart: `live-lab\`

Double-click `live-lab\start_chart.bat`. Click the link in the window (http://127.0.0.1:port/chart). Keep the window open while you use the chart; close it to stop. The batch file picks a free port between 8789 and 8799.

- `start_chart.bat` and `start_chart.py`: start the chart on the HistData bars.
- `app.py`, `index.html`, `chart.html`: the Live Lab app and its pages, copied from `BaseFile-Strategies`. `index.html` is the page GOLD ORB uses. `chart.html` is for strategies without their own chart, and it still has the MT5 wording from `BaseFile-Strategies`.
- `histdata_mt5.py`: stands in for the MetaTrader 5 package. It answers the same questions from the saved bars: hourly, 15-minute, 5-minute and daily bars in UTC, bid prices, and a spread of 200 points on each bar.
- `styles.json`: created when you save a shape style.

The chart is the Live Lab layout from `BaseFile-Strategies`. The changes from that layout are the wording (HistData instead of MT5), a neutral status pill (there is no broker to connect to), a line that says when there are no ticks, and the 15 min and 5 min candle buttons. The chart opens on the Days and hours tab. HistData has no ticks, so the ticks tab stays empty.

The Candles buttons above the chart pick the timeframe. Days and Hours show the hourly rules, the timeframe the strategy is defined on. 15 min and 5 min run the same rules on their own bars. Each run is compared with its own report.

To show another strategy, give its folder name: `live-lab\start_chart.bat other_strategy`. Without a name it shows `gold_orb`.

## The earlier custom website: `custom-website\`

Double-click `custom-website\start_website.bat`, then open http://127.0.0.1:8765. Press Ctrl+C in the window to stop it. It loads the same saved bars, in about 0.1 seconds once they exist.

- `start_website.bat` and `server.py`: start and serve the site. It runs the same strategy.
- `web\index.html`: its page.

It is not the Live Lab layout, and `live-lab\start_chart.bat` does not use it.

## Shared folders

- `gold_orb\`: the GOLD ORB strategy. `strategy.py` holds the rules and is unchanged. The folder also has the validation code, the three HistData reports (`validation-results-HISTDATA-H1.txt`, `-M15.txt` and `-M5.txt`), the earlier Exness report `validation-results-EXNESS-H1.txt` for comparison, and the project page `index.html`. `validation-results.txt` is an older copy of the H1 report that nothing reads now.
- `checks\`: `run_checks.py` runs the four data checks. It reads the zip files and the Exness file directly. `checks\results\checks.txt` holds the last results.

## Models: one folder per algorithm

Each model is one folder in this folder, next to `gold_orb`. It holds one file, `strategy.py`, with the rules and the values. The chart and the validation read the same file format, so every new algorithm is added in the same way.

To start a new model:

1. Copy the `_template` folder and give the copy its own name, for example `my-model`.
2. Edit `my-model\strategy.py`: the rules in `run()`, the values in `PARAMS`, and the ranges the chart shows in `PARAM_INFO`. `NEARBY` names the two values varied in the nearby-settings check.
3. Run the standard validation on that folder:

```powershell
.\.venv\Scripts\python.exe -B validate_model.py my-model
```

It writes `validation-results-HISTDATA-H1.txt`, `-M15.txt` and `-M5.txt` into `my-model`.

4. Show the model in the chart:

```powershell
live-lab\start_chart.bat my-model
```

The chart runs the rules of `my-model`, shows its trades, and compares its numbers with the reports in its folder.

Changing the values on the chart page ("Values you set") tries other values without editing the file. Changing `strategy.py` needs the chart to be started again.

The template's rules are only an example, a moving-average crossover. Its standard checks pass with its default values. That shows the format works. It is not a recommendation.

GOLD ORB keeps its own validation, `gold_orb\validate_histdata.py`, with its three extra checks: the literal-points run, trailing switched off, and the optimistic bound. The standard validation runs the core checks, and for GOLD ORB those give the same numbers.

## Run the validation and the checks again

The validation reads the saved bars, and rebuilds them if the zip files have changed. From this folder:

```powershell
.\.venv\Scripts\python.exe -B gold_orb\validate_histdata.py
```

```powershell
.\.venv\Scripts\python.exe -B checks\run_checks.py
```

If the rules or the data change, run the validation again so the reports match.

## What the checks cover

1. **Clock and prices:** for 10 Nov 2026, the HistData hourly closes match the saved Exness closes best with no time shift after converting EST to UTC. The mean difference is $0.22. So the saved Exness times are UTC too, and the 01:00 session is 01:00 UTC.
2. **Spread:** the median spread in the saved Exness bars is 200 points ($0.20). Spikes near the daily break, up to about $2, are not modelled.
3. **Session bar:** made-up 15-minute and 5-minute bars give the expected single trade.
4. **Cross-check:** the out-of-sample hourly results from the two sources are close but not equal. Exness profit factor 0.84, HistData 0.87.

## Assumptions

- HistData gives bid prices only. Every bar gets a spread of 200 points ($0.20). The spread decides much of the result, especially on the 5-minute and 15-minute bars.
- All times are UTC.
- A few one-minute rows are out of order (from June 2026 onward). The code sorts them before building bars.
- Each timeframe is a full run on its own bars, compared with its own report: hourly (Days and Hours), 15-minute and 5-minute.
