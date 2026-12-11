# MT5-PlaceOrder-OP: the order app as a native Windows program

This folder holds the native version of the gold order page: a C++ program with a Dear ImGui window (DirectX 11).
It talks to the EA through the same shared-memory block as the browser version. The browser version stays in
`..\MT5-PlaceOrder` and is not used or changed here.

## Files

- `NativeOrderEA.mq5`, `NativeOrderEA.ex5`: the EA for MetaTrader 5 (layout 4).
- `NativeOrderBridge.c`, `NativeOrderBridge.def`: the DLL the EA calls. `build_native.bat` builds it.
- `NativeOrderLayout.py`, `gen_native_layout.py`, `NativeOrderLayout.h`: the shared layout. The header is generated from `NativeOrderLayout.py`.
- `SHARED-MEMORY-NATIVE.md`: the layout specification.
- `app\bridge4.h`, `app\bridge4.cpp`: the hub's side of the block (writes parameters and orders, reads the EA's results).
- `app\hub.h`, `app\hub.cpp`: the order rules (DEMO and REAL marks, limits, refusals, closes).
- `app\order_app.cpp`: the window.
- `app\hub_test.cpp`: the test. It plays the EA through the test DLL, on the test block.
- `app\build_app.bat`: builds `app\build\GoldOrderApp.exe` and `app\build\hub_test.exe`.
- `app\third_party\imgui`: Dear ImGui v1.90.9 (MIT license, see `LICENSE.txt`).

## Build

```powershell
cd 'C:\Users\Elity\Desktop\CodeTrade\Strategies-Chart-Bars-General_convination\MT5-PlaceOrder-OP'
.\build_native.bat
cd .\app
.\build_app.bat
```

Copy `build\NativeOrderBridge_x64.dll` into MetaTrader 5's `MQL5\Libraries` folder, and attach `NativeOrderEA` to the
XAUUSDm chart.

## Run

```powershell
.\build\GoldOrderApp.exe           # the live block (the EA's block)
.\build\GoldOrderApp.exe --test    # the test block, for trying the window with no MetaTrader
.\build\hub_test.exe               # the rules and the block, checked against the test DLL
```

Run `hub_test.exe` from the `app` folder. Only one program may use the live block at a time: do not run the browser
hub (`hub4.py`) and `GoldOrderApp.exe` together on it.

## Not in this folder yet

- The CSV records (`orders.csv`, `interactions.csv`) are not written by the native app. The browser hub writes them.
- The window marks DEMO or REAL. The volume and limit values are the block's defaults and are not editable in the window.
- The browser page, the chart, and the browser hub are not here.
