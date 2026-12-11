# MT5 port: validation checklist

Scope: the MT5 copy in this folder (`MT5-PlaceOrder`). The MT4 copy (`MT4-PlaceOrder`) is not changed.
Use a **DEMO account only** for the live steps. The EA applies the same rules to every account, so a demo run
proves the same code path that a real account would use. Do not run the live steps on a real account without an
explicit decision to do so.

## 1. Checked here (done)

| Check | Result |
|---|---|
| MetaEditor 64 compile of `GoldOrderEA.mq5` (with `GoldOrderTrade.mqh`, `GoldOrderFiles.mqh`) | 0 errors, 0 warnings |
| `build_mt5.bat`: 64-bit `build\GoldOrderBridge_mt5_x64.dll` (own shared-memory names `Local\GoldOrderBridgeMT5`) | built, machine type x64 |
| Unit tests (`test_bridge.py`, 64-bit test DLL) | 112 OK |
| Headless browser check of the MT5 page against the MT5 hub | 40 of 40 checks pass |

## 2. Set up MT5 (once)

1. Copy the 64-bit DLL to the MT5 terminal (the data folder is `D0E8209F77C8CF37AD8BF550E51FF075`):
```powershell
Copy-Item -LiteralPath "C:\Users\Elity\Desktop\CodeTrade\MT5-PlaceOrder\build\GoldOrderBridge_mt5_x64.dll" -Destination "C:\Users\Elity\AppData\Roaming\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075\MQL5\Libraries\GoldOrderBridge.dll" -Force
```
2. Copy the EA and its two include files to the MT5 experts folder:
```powershell
Copy-Item -LiteralPath "C:\Users\Elity\Desktop\CodeTrade\MT5-PlaceOrder\GoldOrderEA.mq5","C:\Users\Elity\Desktop\CodeTrade\MT5-PlaceOrder\GoldOrderTrade.mqh","C:\Users\Elity\Desktop\CodeTrade\MT5-PlaceOrder\GoldOrderFiles.mqh" -Destination "C:\Users\Elity\AppData\Roaming\MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075\MQL5\Experts" -Force
```
3. Open `GoldOrderEA.mq5` in MetaEditor 64 and press F7. Expect 0 errors and 0 warnings.
4. In MT5: AutoTrading button on; Tools > Options > Expert Advisors: "Allow automated trading" and "Allow DLL imports" ticked.
5. Confirm the account keeps one position per order (hedging). On a netting account, orders merge into one
   position and the page's ticket model does not work. Stop here if the account is netting.
6. Start the MT5 hub: `Start-Bridge-Hub.bat` in `MT5-PlaceOrder`. The page opens at http://127.0.0.1:8792.

## 3. EA inputs (attach to one XAUUSDm chart only)

| Input | Value | Why |
|---|---|---|
| InpSymbol | XAUUSDm | The EA refuses any other symbol |
| InpTradingEnabled | true | The EA's own on/off |
| InpMinLot / InpMaxLot | 0.01 / 0.05 | Same limits as MT4 |
| InpMaxSignalAgeSeconds | 30 | An older order is refused |
| InpMagic | 20261128 | Identifies this EA's positions |
| InpLiveMilliseconds | 250 | Files are written every 250 ms |
| InpChartBars | 300 | Candles in bars.csv |
| InpResultsFile | orders_results.csv | Outcome file |

There is no Account mode input. Allow DLL imports in the EA's Common tab.

## 4. Live demo steps (each has an expected result)

1. Attach GoldOrderEA to the XAUUSDm chart. Experts tab: `GoldOrderEA started. Version 7. Demo=true ...`.
   No line saying "could not open the shared block".
2. In `MQL5\Files`, `market.csv`, `bars.csv` and `trades.csv` update every ~0.25 s. `bars.csv` has 300 rows.
   Headers match the MT4 headers.
3. Page at http://127.0.0.1:8792: the banner says "DEMO is marked". The bid and ask are shown.
4. **Refusals.** Switch the DEMO toggle off, press BUY: "Nothing is marked" and no order.
   Switch it back on.
5. **Placed order.** Volume 0.01, stop 10, take 10, press BUY. Expect "Placed (ticket N) at ...".
   In MT5: one position with that ticket, the stop and take 10 dollars from the entry, comment `sigN`.
   `orders_results.csv` has a row with status 1 and ticket N.
6. The page's open orders show ticket N, the same volume, and the stop and take. `trades.csv` has an OPEN row for N.
7. **Close from the page.** Press Close on ticket N. Expect "Closed (ticket N) at ...". The MT5 position is gone.
   `trades.csv` has a CLOSED row with the close price and profit. `orders_results.csv` has status 5.
8. **Close all.** Place two small orders, press Close all. Both close and the progress line reports 2 of 2.
9. **Broker refusal.** Place an order with stop 0.01. Expect the broker's message, not a crash (an "invalid
   stops" text if the broker's minimum distance is larger). This also checks the MT5 error codes in `hub.py`.
10. **Hub off.** Close the hub window and press BUY on the page. The page shows that the hub is not answering. Restart
    the hub: the banner says DEMO is marked again (every start marks DEMO).
11. **Ticket size.** Every ticket shown is below 2,147,483,647 (the hub stores tickets as 32-bit numbers).

## 5. What the checks above cannot prove

- The live order path (fills, filling mode, position tickets, the close price) runs only against your broker.
  Steps 5 to 8 are the proof.
- The MT5 error texts in `hub.py` come from the MQL5 documentation. Step 9 shows whether the broker's codes match.
- Two XAUUSDm charts would share the files and the order slot, as in MT4. Run one chart.
- This folder holds only the MT5 port. The MT4 project, with its own files, is in `MT4-PlaceOrder`.
