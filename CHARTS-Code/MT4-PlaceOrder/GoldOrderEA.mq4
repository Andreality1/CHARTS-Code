//+------------------------------------------------------------------+
//| GoldOrderEA.mq4                                                   |
//| Places and closes the orders sent from the order page. Path:      |
//|   page -> hub (Python) -> GoldOrderBridge.dll -> this EA -> broker |
//| The hub rings an event when it writes an order. The EA sleeps on  |
//| that event in OnTimer and takes the order at once. Every          |
//| InpLiveMilliseconds it also writes the files the page reads, in   |
//| MQL4\Files: market.csv, trades.csv and bars.csv.                  |
//| The stop and take of an order are dollar distances from its       |
//| price; 0 means none. The broker decides whether it accepts them,  |
//| and its answer goes back to the hub. The EA does the same work    |
//| for every account. It reports which account MT4 is logged into;   |
//| the page and the hub decide what that means.                      |
//+------------------------------------------------------------------+
#property strict

#define EA_VERSION 7                 // the page warns when an older GoldOrderEA is on the chart

input string InpSymbol              = "XAUUSDm";
input string InpResultsFile         = "orders_results.csv";  // one row per outcome, in MQL4\Files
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

int  waitMilliseconds = 230;  // OnTimer sleeps for the hub's ring, at most this long (set in OnInit)
bool bridgeOpen = false;      // the shared block is open
bool hubAlive = false;        // the hub has touched the block recently
int  bridgeVersion = -1;      // last parameter version printed
int  eaStarted = 0;           // when this EA started, GMT seconds (shown on the page)
string closedLines = "";      // closed-trade rows for trades.csv, rebuilt when the history changes
int    closedLinesFor = -1;   // the history count those rows were built for

int OnInit()
{
   if(Symbol() != InpSymbol)
   {
      Print("GoldOrderEA: attach to ", InpSymbol, " (chart is ", Symbol(), ")");
      return(INIT_FAILED);
   }
   bridgeOpen = (GB_Open() == 1);
   if(!bridgeOpen)
   {
      Print("GoldOrderEA: could not open the shared block (is GoldOrderBridge.dll in MQL4\\Libraries?)");
      return(INIT_FAILED);
   }
   if(GB_Version() != 3)
   {
      Print("GoldOrderEA: DLL is version ", GB_Version(), ", this EA needs version 3. Copy the current GoldOrderBridge.dll to MQL4\\Libraries.");
      GB_Close();
      bridgeOpen = false;
      return(INIT_FAILED);
   }
   eaStarted = (int)TimeGMT();
   int live = (InpLiveMilliseconds < 100) ? 100 : InpLiveMilliseconds;
   waitMilliseconds = live - 20;   // OnTimer sleeps for the hub's ring, at most this long
   EventSetMillisecondTimer(live);
   Print(StringFormat("GoldOrderEA started. Version %d. Demo=%s EA trading=%s bridge=open max signal age %d s, files every %d ms",
         EA_VERSION, (IsDemo() ? "true" : "false"), (InpTradingEnabled ? "true" : "false"),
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

// Takes the order or close waiting in the block, if there is one, and handles it at once. OnTimer calls this
// right after the hub rings; OnTick calls it too, as a fallback.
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

// Returns 0 when the order may be sent, otherwise the refusal code. The EA applies the same rules whatever account
// MT4 is logged into: the website switch, its own switch, the hub, the signal's age, the volume, the levels, the
// open trades and the daily loss. The hub decides, before it sends an order, which account runs and whether the
// account MT4 is logged into is the one ticked. The broker's own rules, such as its minimum stop distance, are
// applied by the broker, and its answer is reported back.
int CheckSignal(double &p[], int side, double volume, double stopDistance, double takeDistance, int created)
{
   if(p[0] < 0.5)                                         return(RF_WEBSITE_OFF);
   if(!InpTradingEnabled)                                 return(RF_EA_OFF);
   int age = GB_HubAge();
   if(age < 0 || age > HUB_MAX_AGE_SECONDS)               return(RF_HUB);
   if((int)TimeGMT() - created > InpMaxSignalAgeSeconds)  return(RF_OLD);
   if(side != SIDE_BUY_CODE && side != SIDE_SELL_CODE)    return(RF_SIDE);
   double largest = MathMin(p[2], InpMaxLot);
   if(volume < InpMinLot || volume > largest)             return(RF_VOLUME);
   double steps = volume / 0.01;
   if(MathAbs(steps - MathRound(steps)) > 0.000001)       return(RF_VOLUME);
   if(stopDistance < 0 || takeDistance < 0)               return(RF_LEVELS);
   if(OpenTradeCount() >= (int)p[3])                      return(RF_MAX_OPEN);
   if(DailyPnL() <= -p[4])                                return(RF_DAILY_LOSS);
   return(0);
}

// Sends the order at the current Ask (buy) or Bid (sell). The levels come from that price, so the
// current spread is already in them; nothing else is added. A distance of 0 means no level.
void PlaceAndConfirm(int id, int side, double volume, double stopDistance, double takeDistance,
                     int slippage, double written, double read_us)
{
   int op = (side == SIDE_BUY_CODE) ? OP_BUY : OP_SELL;
   double price = (op == OP_BUY) ? MarketInfo(Symbol(), MODE_ASK) : MarketInfo(Symbol(), MODE_BID);
   double sl = 0;
   double tp = 0;
   if(stopDistance > 0)
      sl = NormalizeDouble((op == OP_BUY) ? price - stopDistance : price + stopDistance, Digits);
   if(takeDistance > 0)
      tp = NormalizeDouble((op == OP_BUY) ? price + takeDistance : price - takeDistance, Digits);
   color arrow = (op == OP_BUY) ? clrGreen : clrRed;
   double sent_us = GB_NowUs();
   int ticket = OrderSend(Symbol(), op, volume, price, slippage, sl, tp,
                          "sig" + IntegerToString(id), InpMagic, 0, arrow);
   if(ticket < 0)
   {
      Finish(id, ST_BROKER_ERROR, 0, GetLastError(), 0, 0, 0, volume, written, read_us, sent_us, GB_NowUs());
      return;
   }
   if(!OrderSelect(ticket, SELECT_BY_TICKET, MODE_TRADES))
   {
      Finish(id, ST_MISMATCH, ticket, 0, 0, sl, tp, volume, written, read_us, sent_us, GB_NowUs());
      return;
   }
   bool same = (OrderSymbol() == Symbol() && OrderMagicNumber() == InpMagic && OrderType() == op
                && MathAbs(OrderLots() - volume) < 0.000001
                && MathAbs(OrderStopLoss() - sl) < Point / 2
                && MathAbs(OrderTakeProfit() - tp) < Point / 2);
   Finish(id, same ? ST_PLACED : ST_MISMATCH, ticket, 0, OrderOpenPrice(), OrderStopLoss(), OrderTakeProfit(),
          OrderLots(), written, read_us, sent_us, GB_NowUs());
}

// Posts the outcome to the hub, acknowledges the order so it is never handled twice, and logs it.
void Finish(int id, int status, int ticket, int code, double price, double sl, double tp, double volume,
            double written, double read_us, double sent_us, double confirmed_us)
{
   GB_PostResult(id, status, ticket, code, price, sl, tp, volume, written, read_us, sent_us, confirmed_us);
   GB_Ack(id);
   WriteAudit(id, status, ticket, code, price, sl, tp, volume);
}

void WriteAudit(int id, int status, int ticket, int code, double price, double sl, double tp, double volume)
{
   int h = FileOpen(InpResultsFile, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h != INVALID_HANDLE)
   {
      if(FileSize(h) == 0)
         FileWriteString(h, "time_utc,signal_id,status,ticket,code,price,stop_loss,take_profit,volume\r\n");
      FileSeek(h, 0, SEEK_END);
      FileWriteString(h, StringFormat("%d,%d,%d,%d,%d,%.5f,%.5f,%.5f,%.2f\r\n",
         (int)TimeGMT(), id, status, ticket, code, price, sl, tp, volume));
      FileClose(h);
   }
   Print(StringFormat("GoldOrderEA: order %d status %d ticket %d code %d price %.5f", id, status, ticket, code, price));
}

// Closes one open order of this EA at market. The switches that stop new trades do not stop a close.
// Refused if the hub is not running, the request is older than InpMaxSignalAgeSeconds, or the ticket is
// not an open order of this EA on this symbol.
void CloseTicket(int id, int ticket, int created, double written, double read_us, int slippage)
{
   int age = GB_HubAge();
   if(age < 0 || age > HUB_MAX_AGE_SECONDS)
   {
      Finish(id, ST_REFUSED, ticket, RF_HUB, 0, 0, 0, 0, written, read_us, 0, GB_NowUs());
      return;
   }
   if((int)TimeGMT() - created > InpMaxSignalAgeSeconds)
   {
      Finish(id, ST_REFUSED, ticket, RF_OLD, 0, 0, 0, 0, written, read_us, 0, GB_NowUs());
      return;
   }
   if(!OrderSelect(ticket, SELECT_BY_TICKET, MODE_TRADES) || OrderCloseTime() != 0
      || OrderMagicNumber() != InpMagic || OrderSymbol() != Symbol()
      || (OrderType() != OP_BUY && OrderType() != OP_SELL))
   {
      Finish(id, ST_REFUSED, ticket, RF_NOT_OPEN, 0, 0, 0, 0, written, read_us, 0, GB_NowUs());
      return;
   }
   int type = OrderType();
   double lots = OrderLots();
   double price = (type == OP_BUY) ? MarketInfo(Symbol(), MODE_BID) : MarketInfo(Symbol(), MODE_ASK);
   double sent_us = GB_NowUs();
   if(!OrderClose(ticket, lots, price, slippage, clrRed))
   {
      Finish(id, ST_BROKER_ERROR, ticket, GetLastError(), 0, 0, 0, lots, written, read_us, sent_us, GB_NowUs());
      return;
   }
   double closedAt = price;
   if(OrderSelect(ticket, SELECT_BY_TICKET, MODE_HISTORY)) closedAt = OrderClosePrice();
   Finish(id, ST_CLOSED, ticket, 0, closedAt, 0, 0, lots, written, read_us, sent_us, GB_NowUs());
}

// One row of the trade table, for the order that is selected now.
string TradeLine(string state)
{
   string comment = OrderComment();
   StringReplace(comment, ",", ";");
   StringReplace(comment, "\r", " ");
   StringReplace(comment, "\n", " ");
   string side = (OrderType() == OP_BUY) ? "buy" : "sell";
   return StringFormat("%s,%d,%s,%.2f,%d,%.5f,%.5f,%.5f,%d,%.5f,%.2f,%s\r\n",
      state, OrderTicket(), side, OrderLots(), (int)OrderOpenTime(), OrderOpenPrice(),
      OrderStopLoss(), OrderTakeProfit(), (int)OrderCloseTime(), OrderClosePrice(),
      OrderProfit() + OrderSwap() + OrderCommission(), comment);
}

// The closed trades of this EA, newest first (at most 200). Rebuilt only when the history changes.
string BuildClosedLines()
{
   string out = "";
   int listed = 0;
   for(int j = OrdersHistoryTotal() - 1; j >= 0 && listed < 200; j--)
   {
      if(!OrderSelect(j, SELECT_BY_POS, MODE_HISTORY)) continue;
      if(OrderMagicNumber() != InpMagic || OrderSymbol() != Symbol()) continue;
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;
      out += TradeLine("CLOSED");
      listed++;
   }
   return(out);
}

// This EA's trades for the page: every open trade, then the latest closed ones. Times are MT4 server time.
// The whole file is written in one call, so the page never reads half of it.
void WriteTrades()
{
   if(OrdersHistoryTotal() != closedLinesFor)
   {
      closedLines = BuildClosedLines();
      closedLinesFor = OrdersHistoryTotal();
   }
   string text = "state,ticket,side,lots,open_time,open_price,stop_loss,take_profit,close_time,close_price,profit,comment\r\n";
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderMagicNumber() != InpMagic || OrderSymbol() != Symbol()) continue;
      if(OrderType() != OP_BUY && OrderType() != OP_SELL) continue;
      text += TradeLine("OPEN");
   }
   text += closedLines;
   int h = FileOpen("trades.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, text);
   FileClose(h);
}

// The price, the clocks, the EA's version and the account MT4 is logged into, as MT4 reports them. The page and the
// hub decide what they mean. The server offset is server time minus GMT, rounded to 15 minutes.
void WriteMarket()
{
   double bid = MarketInfo(Symbol(), MODE_BID);
   double ask = MarketInfo(Symbol(), MODE_ASK);
   datetime lastTick = (datetime)MarketInfo(Symbol(), MODE_TIME);
   double tickAge = (double)(TimeCurrent() - lastTick);
   int offset = (int)MathRound((TimeCurrent() - TimeGMT()) / 900.0) * 900;
   int h = FileOpen("market.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, "unix_utc,symbol,bid,ask,last_tick_age_s,demo,account_currency,server_time,server_offset_s,period_min,ea_version,ea_started,account,ea_trading\r\n");
   FileWriteString(h, StringFormat("%d,%s,%.5f,%.5f,%.1f,%d,%s,%d,%d,%d,%d,%d,%d,%d\r\n",
         (int)TimeGMT(), Symbol(), bid, ask, tickAge, (IsDemo() ? 1 : 0), AccountCurrency(),
         (int)TimeCurrent(), offset, Period(), EA_VERSION, eaStarted, AccountNumber(), (InpTradingEnabled ? 1 : 0)));
   FileClose(h);
}

// The candles of this chart's period for the page's chart, oldest first. Bars not loaded yet are skipped.
void WriteBars()
{
   int avail = iBars(Symbol(), Period());
   int n = (avail < InpChartBars) ? avail : InpChartBars;
   string text = "bar_time,open,high,low,close\r\n";
   for(int i = n - 1; i >= 0; i--)
   {
      datetime t = iTime(Symbol(), Period(), i);
      if(t == 0) continue;
      text += StringFormat("%d,%.5f,%.5f,%.5f,%.5f\r\n", (int)t,
            iOpen(Symbol(), Period(), i), iHigh(Symbol(), Period(), i),
            iLow(Symbol(), Period(), i), iClose(Symbol(), Period(), i));
   }
   int h = FileOpen("bars.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, text);
   FileClose(h);
}

// ---- exposure checks ------------------------------------------------

int OpenTradeCount()
{
   int n = 0;
   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderMagicNumber() == InpMagic && OrderSymbol() == Symbol()) n++;
   }
   return(n);
}

// Closed trades today plus floating P/L of open trades, for this magic number.
double DailyPnL()
{
   double total = 0;
   datetime dayStart = TimeCurrent() - (TimeCurrent() % 86400);
   for(int i = 0; i < OrdersTotal(); i++)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderMagicNumber() != InpMagic) continue;
      total += OrderProfit() + OrderSwap() + OrderCommission();
   }
   for(int j = OrdersHistoryTotal() - 1; j >= 0; j--)
   {
      if(!OrderSelect(j, SELECT_BY_POS, MODE_HISTORY)) continue;
      if(OrderMagicNumber() != InpMagic) continue;
      if(OrderCloseTime() < dayStart) break;   // history is in time order
      total += OrderProfit() + OrderSwap() + OrderCommission();
   }
   return(total);
}
//+------------------------------------------------------------------+
