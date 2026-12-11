//+------------------------------------------------------------------+
//| GoldOrderEA.mq5 - MT5 version of GoldOrderEA.mq4 (EA_VERSION 7)  |
//| Places and closes the orders sent from the order page (MT5).     |
//| Path: page -> hub (Python) -> GoldOrderBridge.dll -> this EA ->  |
//| broker. The same rules apply whatever account MT5 is logged into.|
//| The EA judges nothing about the account: the person marks the    |
//| account type on the page. Files go to MQL5\Files every           |
//| InpLiveMilliseconds: market.csv, trades.csv, bars.csv.           |
//+------------------------------------------------------------------+
#property copyright "Local order bridge"
#property version   "7.00"

#define EA_VERSION 7

input string InpSymbol              = "XAUUSDm";
input string InpResultsFile         = "orders_results.csv";  // one row per outcome, in MQL5\Files
input bool   InpTradingEnabled      = true;                  // the EA's own on/off
input double InpMinLot              = 0.01;
input double InpMaxLot              = 0.05;                  // the page's max volume also applies
input int    InpMaxSignalAgeSeconds = 30;                    // an older order is refused
input int    InpMagic               = 20261128;
input int    InpLiveMilliseconds    = 250;                   // how often the page's files are written
input int    InpChartBars           = 300;                   // candles written to bars.csv

#import "GoldOrderBridge.dll"
   int    GB_Version();
   int    GB_Open();
   void   GB_Close();
   int    GB_ReadParams(double &values[], int count);
   int    GB_ReadSignal(int &id, int &side, double &volume, double &stopDistance, double &takeDistance, int &created, double &written);
   int    GB_WaitSignal(int timeoutMs);
   int    GB_Ack(int id);
   void   GB_Heartbeat();
   int    GB_HubAge();
   double GB_NowUs();
   int    GB_PostResult(int id, int status, int ticket, int code, double price, double sl, double tp, double volume, double written, double read, double sent, double confirmed);
#import

#define HUB_MAX_AGE_SECONDS 5
#define SIDE_BUY_CODE 1
#define SIDE_SELL_CODE 2

// Outcome codes (same numbers as bridge.py STATUS_NAMES)
#define ST_PLACED 1
#define ST_REFUSED 2
#define ST_BROKER_ERROR 3
#define ST_MISMATCH 4
#define ST_CLOSED 5

// Refusal codes (same numbers as REFUSAL_REASONS in bridge.py)
#define RF_SYMBOL 1
#define RF_SIDE 2
#define RF_VOLUME 3
#define RF_LEVELS 4
#define RF_MAX_OPEN 6
#define RF_DAILY_LOSS 7
#define RF_OLD 8
#define RF_WEBSITE_OFF 10
#define RF_HUB 11
#define RF_EA_OFF 13
#define RF_NOT_OPEN 14

int    waitMilliseconds = 230;   // OnTimer sleeps for the hub's ring, at most this long (set in OnInit)
bool   bridgeOpen = false;       // the shared block is open
bool   hubAlive = false;         // the hub has touched the block recently
int    bridgeVersion = -1;       // last parameter version printed
int    eaStarted = 0;            // when this EA started, GMT seconds (shown on the page)
string closedLines = "";         // closed-trade rows for trades.csv, rebuilt when the history changes
int    closedLinesFor = -1;      // the history count those rows were built for

#include "GoldOrderTrade.mqh"
#include "GoldOrderFiles.mqh"

int OnInit()
{
   if(_Symbol != InpSymbol)
   {
      Print("GoldOrderEA: attach to ", InpSymbol, " (chart is ", _Symbol, ")");
      return(INIT_FAILED);
   }
   bridgeOpen = (GB_Open() == 1);
   if(!bridgeOpen)
   {
      Print("GoldOrderEA: could not open the shared block (is GoldOrderBridge.dll in MQL5\\Libraries?)");
      return(INIT_FAILED);
   }
   if(GB_Version() != 3)
   {
      Print("GoldOrderEA: DLL is version ", GB_Version(), ", this EA needs version 3. Copy the current GoldOrderBridge.dll to MQL5\\Libraries.");
      GB_Close();
      bridgeOpen = false;
      return(INIT_FAILED);
   }
   eaStarted = (int)TimeGMT();
   int live = (InpLiveMilliseconds < 100) ? 100 : InpLiveMilliseconds;
   waitMilliseconds = live - 20;   // OnTimer sleeps for the hub's ring, at most this long
   EventSetMillisecondTimer(live);
   Print(StringFormat("GoldOrderEA started. Version %d. Demo=%s EA trading=%s bridge=open max signal age %d s, files every %d ms",
         EA_VERSION, (IsDemoAccount() ? "true" : "false"), (InpTradingEnabled ? "true" : "false"),
         InpMaxSignalAgeSeconds, live));
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(bridgeOpen) GB_Close();
   bridgeOpen = false;
}

// Every InpLiveMilliseconds: sleeps until the hub rings the order event (at most waitMilliseconds), takes the
// order it wrote, then writes the files for the page, the heartbeat, hub liveness, and a log line when the
// parameters change. The sleep is one call per timer event, not a loop.
void OnTimer()
{
   if(bridgeOpen) GB_WaitSignal(waitMilliseconds);
   TakeSignal();
   WriteMarket();
   WriteTrades();
   WriteBars();
   if(!bridgeOpen) return;
   GB_Heartbeat();
   int age = GB_HubAge();
   bool alive = (age >= 0 && age <= HUB_MAX_AGE_SECONDS);
   if(alive != hubAlive)
      Print("GoldOrderEA: hub ", (alive ? "running" : "NOT seen, orders refused"));
   hubAlive = alive;
   double p[16];
   int version = GB_ReadParams(p, 16);
   if(version >= 0 && version != bridgeVersion)
   {
      bridgeVersion = version;
      Print(StringFormat("GoldOrderEA: parameters v%d: trading_on=%.0f volume=%.2f max_volume=%.2f max_open_trades=%.0f max_daily_loss=%.2f slippage_points=%.0f",
            version, p[0], p[1], p[2], p[3], p[4], p[5]));
   }
}

// Takes the order or close waiting in the block, if there is one, and handles it at once.
void TakeSignal()
{
   if(!bridgeOpen) return;
   int id = 0, side = 0, created = 0;
   double volume = 0, stopDistance = 0, takeDistance = 0, written = 0;
   if(GB_ReadSignal(id, side, volume, stopDistance, takeDistance, created, written) != 1) return;
   double read_us = GB_NowUs();
   HandleSignal(id, side, volume, stopDistance, takeDistance, created, written, read_us);
}

void OnTick()
{
   TakeSignal();
}

void HandleSignal(int id, int side, double volume, double stopDistance, double takeDistance,
                  int created, double written, double read_us)
{
   if(volume <= 0)                            // a close request: volume 0, the ticket is in stopDistance
   {
      double cp[16];
      if(GB_ReadParams(cp, 16) < 0) return;   // block busy: tried again at the next wake-up
      CloseTicket(id, (int)stopDistance, created, written, read_us, (int)cp[5]);
      return;
   }
   double p[16];
   if(GB_ReadParams(p, 16) < 0) return;      // block busy: not acknowledged, tried again at the next wake-up
   int reason = CheckSignal(p, side, volume, stopDistance, takeDistance, created);
   if(reason != 0)
   {
      Finish(id, ST_REFUSED, 0, reason, 0, 0, 0, volume, written, read_us, 0, GB_NowUs());
      return;
   }
   PlaceAndConfirm(id, side, volume, stopDistance, takeDistance, (int)p[5], written, read_us);
}
//+------------------------------------------------------------------+
