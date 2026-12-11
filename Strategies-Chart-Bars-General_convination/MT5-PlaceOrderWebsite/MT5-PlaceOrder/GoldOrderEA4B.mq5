//+------------------------------------------------------------------+
//| GoldOrderEA4.mq5 - the order EA on the layout-4 shared block      |
//| (SHARED-MEMORY-V4.md). The hub queues an order in the block; this |
//| EA takes it at once, applies the rules, sends it, and posts the   |
//| outcome back. The price, the open and closed trades and the       |
//| candles go into the same block. No file is written: the hub keeps |
//| the record. Path: page -> hub -> block -> this EA -> broker.      |
//| The EA judges nothing about the account: the person marks it.     |
//+------------------------------------------------------------------+
#property copyright "Local order bridge"
#property version   "8.00"

#define EA_VERSION 8
#define ABI_VERSION 4
#define HUB_MAX_AGE_SECONDS 5
#define SIDE_BUY_CODE 1
#define SIDE_SELL_CODE 2
#define KIND_OPEN 1
#define KIND_CLOSE 2
#define MAX_PENDING 64
#define MAX_OPEN_ROWS 64
#define MAX_CLOSED_ROWS 256
#define MAX_BAR_ROWS 512

// Outcome codes (same numbers as STATUS_NAMES in bridge.py)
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
#define RF_BLOCK 12
#define RF_EA_OFF 13
#define RF_NOT_OPEN 14

input string InpSymbol              = "";       // empty: trade the symbol of the chart the EA is attached to (any gold symbol)
input bool   InpTradingEnabled      = true;     // the EA's own on/off
input double InpMinLot              = 0.01;
input double InpMaxLot              = 0.05;     // the page's max volume also applies
input int    InpMaxSignalAgeSeconds = 30;       // an older order is refused
input int    InpMagic               = 20261201; // terminal B's own number: never the same as terminal A's (20261200)
input int    InpPollMilliseconds    = 1;        // the timer period, in ms: after each return the loop starts again at the next timer call
input int    InpChartBars           = 300;      // closed candles put in the block

#import "GoldOrderBridge4B.dll"
   int    G4_Version();
   int    G4_Open();
   void   G4_Close();
   int    G4_SetInfo(int version, long started);
   int    G4_ReadParams(double &values[], int count);
   int    G4_Heartbeat();
   int    G4_WaitOrder(int ms);
   int    G4_HubAge();
   double G4_NowUs();
   int    G4_TakeOrder(int &id, int &kind, int &side, double &volume, double &stop, double &take, long &ticket, long &created, double &written);
   int    G4_PostResult(int id, int status, int code, int kind, long ticket, double volume, double price, double sl, double tp, double written, double read, double sent, double confirmed);
   int    G4_PublishMarket(string symbol, string currency, double &v[]);
   int    G4_OrdersBegin();
   int    G4_OrderRow(int index, double &f[], string comment);
   int    G4_OrdersEnd(int count);
   int    G4_ClosedBegin();
   int    G4_ClosedRow(int index, double &f[], string comment);
   int    G4_ClosedEnd(int count);
   int    G4_BarsBegin(int periodMinutes);
   int    G4_BarRow(int index, double &f[]);
   int    G4_BarsEnd(int count, long lastBarTime);
#import

#include <Trade/Trade.mqh>

CTrade   g_trade;
bool     bridgeOpen = false;
bool     hubAlive = false;
double   params[16];                 // the page's parameters, read at each order
bool     ordersDirty = true;         // an open position changed: publish the open list
bool     closedDirty = true;         // a deal was added: publish the closed list
int      closedBuiltFor = -1;        // HistoryDealsTotal when the closed rows were last built
double   closedNums[][10];
string   closedComments[];
int      closedCount = 0;
datetime lastBarTime = 0;
ulong    lastMarketMs = 0;
double   lastBid = 0;
double   lastAsk = 0;
long     lastTickMsc = 0;
int      lastPositions = -1;         // the position count at the last pass of the loop
ulong    lastBarsMs = 0;
ulong    lastHubMs = 0;
long     eaStarted = 0;

// Outcomes the result ring had no room for: kept in order and posted when there is room.
int      pendingCount = 0;
int      pendingId[MAX_PENDING];
int      pendingStatus[MAX_PENDING];
int      pendingCode[MAX_PENDING];
int      pendingKind[MAX_PENDING];
long     pendingTicket[MAX_PENDING];
double   pendingNums[MAX_PENDING][8]; // volume, price, sl, tp, written, read, sent, confirmed

//+------------------------------------------------------------------+
int OnInit()
{
   if(InpSymbol != "" && _Symbol != InpSymbol)
   {
      Print("GoldOrderEA4: attach to ", InpSymbol, " (chart is ", _Symbol, ")");
      return(INIT_FAILED);
   }
   bridgeOpen = (G4_Open() == 1);
   if(!bridgeOpen)
   {
      Print("GoldOrderEA4: could not open the shared block (is GoldOrderBridge4.dll in MQL5\\Libraries?)");
      return(INIT_FAILED);
   }
   if(G4_Version() != ABI_VERSION)
   {
      Print("GoldOrderEA4: DLL is version ", G4_Version(), ", this EA needs ", ABI_VERSION);
      G4_Close();
      bridgeOpen = false;
      return(INIT_FAILED);
   }
   eaStarted = (long)TimeGMT();
   G4_SetInfo(EA_VERSION, eaStarted);
   EventSetMillisecondTimer((InpPollMilliseconds < 1) ? 1 : InpPollMilliseconds);
   PublishMarket();
   PublishOrders();
   PublishClosed();
   PublishBarsIfNew();
   Print(StringFormat("GoldOrderEA4 started. Version %d. Layout 4 block open, timer %d ms, magic %d, trading %s",
         EA_VERSION, InpPollMilliseconds, InpMagic, (InpTradingEnabled ? "on" : "off")));
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(bridgeOpen) G4_Close();
   bridgeOpen = false;
}

// One pass of the loop. It never waits: it takes a queued order at once, then publishes what changed since the last
// pass. The heartbeat, the price, the open trades and the candles all go out from here, not from the ticks.
void Cycle()
{
   G4_Heartbeat();
   ProcessOrders();
   // A position opened, closed or changed since the last pass: the open and the closed lists are published again.
   // While the loop runs MetaTrader does not deliver the trade events, so this count check stands in for them.
   int positions = PositionsTotal();
   if(positions != lastPositions)
   {
      lastPositions = positions;
      ordersDirty = true;
      closedDirty = true;
   }
   // The market goes out when the bid, the ask or the tick changes, and at least every 250 ms.
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   long tickMsc = SymbolInfoInteger(_Symbol, SYMBOL_TIME_MSC);
   ulong now = GetTickCount64();
   if(bid != lastBid || ask != lastAsk || tickMsc != lastTickMsc || now - lastMarketMs >= 250)
   {
      lastBid = bid;
      lastAsk = ask;
      lastTickMsc = tickMsc;
      PublishMarket();
      lastMarketMs = now;
      // The floating profit moves with every price: while a trade of this EA is open, its list goes out with the market.
      if(OpenTradeCount() > 0) ordersDirty = true;
   }
   if(ordersDirty) PublishOrders();
   if(closedDirty) PublishClosed();
   if(now - lastBarsMs >= 250)
   {
      PublishBarsIfNew();
      lastBarsMs = now;
   }
   if(now - lastHubMs >= 250)
   {
      CheckHub();
      lastHubMs = now;
   }
}

// The loop: Cycle() again and again with no wait, so a queued order is taken the moment it is in the block. It returns
// to MetaTrader about once a second, so the terminal can deliver its own events, and the timer calls it again at once.
void OnTimer()
{
   if(!bridgeOpen) return;
   ulong until = GetTickCount64() + 1000;
   while(!IsStopped())
   {
      Cycle();
      if(GetTickCount64() >= until) break;
   }
}

// A tick that arrives between two loops: one pass, so nothing waits for the next loop.
void OnTick()
{
   if(!bridgeOpen) return;
   Cycle();
}

void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
{
   ordersDirty = true;
   closedDirty = true;
}

//+------------------------------------------------------------------+
// Takes every order the hub has queued, one at a time, and handles each before the next.
void ProcessOrders()
{
   FlushPending();
   if(!bridgeOpen) return;
   int id = 0, kind = 0, side = 0;
   double volume = 0, stop = 0, take = 0, written = 0;
   long ticket = 0, created = 0;
   while(G4_TakeOrder(id, kind, side, volume, stop, take, ticket, created, written) == 1)
   {
      double read_us = G4_NowUs();
      if(kind == KIND_CLOSE) CloseTicket(id, ticket, created, written, read_us);
      else HandleOpen(id, side, volume, stop, take, created, written, read_us);
   }
}

void HandleOpen(int id, int side, double volume, double stopDistance, double takeDistance, long created,
                double written, double read_us)
{
   if(G4_ReadParams(params, 16) < 0)
   {
      PostOutcome(id, ST_REFUSED, 0, RF_BLOCK, KIND_OPEN, volume, 0, 0, 0, written, read_us, 0, G4_NowUs());
      return;
   }
   int reason = CheckSignal(side, volume, stopDistance, takeDistance, created);
   if(reason != 0)
   {
      PostOutcome(id, ST_REFUSED, 0, reason, KIND_OPEN, volume, 0, 0, 0, written, read_us, 0, G4_NowUs());
      return;
   }
   PlaceAndConfirm(id, side, volume, stopDistance, takeDistance, (int)params[5], written, read_us);
}

// Returns 0 when the order may be sent, otherwise the refusal code. The same rules as GoldOrderEA (v7), without any
// account check.
int CheckSignal(int side, double volume, double stopDistance, double takeDistance, long created)
{
   if(params[0] < 0.5)                                        return(RF_WEBSITE_OFF);
   if(!InpTradingEnabled)                                     return(RF_EA_OFF);
   int age = G4_HubAge();
   if(age < 0 || age > HUB_MAX_AGE_SECONDS)                   return(RF_HUB);
   if((long)TimeGMT() - created > InpMaxSignalAgeSeconds)     return(RF_OLD);
   if(side != SIDE_BUY_CODE && side != SIDE_SELL_CODE)        return(RF_SIDE);
   double largest = MathMin(params[2], InpMaxLot);
   if(volume < InpMinLot || volume > largest)                 return(RF_VOLUME);
   double steps = volume / 0.01;
   if(MathAbs(steps - MathRound(steps)) > 0.000001)           return(RF_VOLUME);
   if(stopDistance < 0 || takeDistance < 0)                   return(RF_LEVELS);
   if(OpenTradeCount() >= (int)params[3])                     return(RF_MAX_OPEN);
   if(DailyPnL() <= -params[4])                               return(RF_DAILY_LOSS);
   return(0);
}

// The position opened by an order: the order's own ticket when MT5 uses it, otherwise this EA's newest position.
ulong FindPosition(ulong order)
{
   if(order > 0 && PositionSelectByTicket(order)) return(order);
   ulong newest = 0;
   long newestTime = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      long when = PositionGetInteger(POSITION_TIME);
      if(newest == 0 || when >= newestTime)
      {
         newest = t;
         newestTime = when;
      }
   }
   return(newest);
}

void PlaceAndConfirm(int id, int side, double volume, double stopDistance, double takeDistance, int slippage,
                     double written, double read_us)
{
   bool buy = (side == SIDE_BUY_CODE);
   int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double price = SymbolInfoDouble(_Symbol, buy ? SYMBOL_ASK : SYMBOL_BID);
   double sl = 0;
   double tp = 0;
   if(stopDistance > 0) sl = NormalizeDouble(buy ? price - stopDistance : price + stopDistance, digits);
   if(takeDistance > 0) tp = NormalizeDouble(buy ? price + takeDistance : price - takeDistance, digits);
   string comment = "sig" + IntegerToString(id);
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints((ulong)slippage);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   double sent_us = G4_NowUs();
   if(buy) g_trade.Buy(volume, _Symbol, price, sl, tp, comment);
   else    g_trade.Sell(volume, _Symbol, price, sl, tp, comment);
   uint code = g_trade.ResultRetcode();
   if(code != TRADE_RETCODE_DONE && code != TRADE_RETCODE_PLACED)
   {
      PostOutcome(id, ST_BROKER_ERROR, 0, (int)code, KIND_OPEN, volume, 0, 0, 0, written, read_us, sent_us, G4_NowUs());
      return;
   }
   ulong position = FindPosition(g_trade.ResultOrder());
   if(position == 0 || !PositionSelectByTicket(position))
   {
      PostOutcome(id, ST_MISMATCH, 0, 0, KIND_OPEN, volume, 0, sl, tp, written, read_us, sent_us, G4_NowUs());
      return;
   }
   double gotPrice = PositionGetDouble(POSITION_PRICE_OPEN);
   double gotSl = PositionGetDouble(POSITION_SL);
   double gotTp = PositionGetDouble(POSITION_TP);
   double gotVolume = PositionGetDouble(POSITION_VOLUME);
   bool same = (MathAbs(gotVolume - volume) < 0.000001
                && MathAbs(gotSl - sl) < _Point / 2
                && MathAbs(gotTp - tp) < _Point / 2);
   PostOutcome(id, same ? ST_PLACED : ST_MISMATCH, (long)position, 0, KIND_OPEN, gotVolume, gotPrice, gotSl, gotTp,
               written, read_us, sent_us, G4_NowUs());
}

// Closes one position of this EA at market. The trading switches do not stop a close.
void CloseTicket(int id, long ticket, long created, double written, double read_us)
{
   if(G4_ReadParams(params, 16) < 0)
   {
      PostOutcome(id, ST_REFUSED, ticket, RF_BLOCK, KIND_CLOSE, 0, 0, 0, 0, written, read_us, 0, G4_NowUs());
      return;
   }
   int age = G4_HubAge();
   if(age < 0 || age > HUB_MAX_AGE_SECONDS)
   {
      PostOutcome(id, ST_REFUSED, ticket, RF_HUB, KIND_CLOSE, 0, 0, 0, 0, written, read_us, 0, G4_NowUs());
      return;
   }
   if((long)TimeGMT() - created > InpMaxSignalAgeSeconds)
   {
      PostOutcome(id, ST_REFUSED, ticket, RF_OLD, KIND_CLOSE, 0, 0, 0, 0, written, read_us, 0, G4_NowUs());
      return;
   }
   if(!PositionSelectByTicket((ulong)ticket)
      || PositionGetInteger(POSITION_MAGIC) != InpMagic
      || PositionGetString(POSITION_SYMBOL) != _Symbol)
   {
      PostOutcome(id, ST_REFUSED, ticket, RF_NOT_OPEN, KIND_CLOSE, 0, 0, 0, 0, written, read_us, 0, G4_NowUs());
      return;
   }
   double lots = PositionGetDouble(POSITION_VOLUME);
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   double sent_us = G4_NowUs();
   g_trade.PositionClose((ulong)ticket, (ulong)params[5]);
   uint code = g_trade.ResultRetcode();
   if(code != TRADE_RETCODE_DONE)
   {
      PostOutcome(id, ST_BROKER_ERROR, ticket, (int)code, KIND_CLOSE, lots, 0, 0, 0, written, read_us, sent_us, G4_NowUs());
      return;
   }
   PostOutcome(id, ST_CLOSED, ticket, 0, KIND_CLOSE, lots, g_trade.ResultPrice(), 0, 0, written, read_us, sent_us,
               G4_NowUs());
}

//+------------------------------------------------------------------+
// Posts an outcome. When the result ring has no room, the outcome waits here, in order, until there is room.
void PostOutcome(int id, int status, long ticket, int code, int kind, double volume, double price, double sl,
                 double tp, double written, double read_us, double sent_us, double confirmed_us)
{
   bool posted = false;
   if(pendingCount == 0)
      posted = (G4_PostResult(id, status, code, kind, ticket, volume, price, sl, tp, written, read_us, sent_us,
                              confirmed_us) == 1);
   if(!posted)
   {
      if(pendingCount >= MAX_PENDING)
         Print("GoldOrderEA4: result ring and the wait list are full: outcome of order ", id, " lost");
      else
      {
         int i = pendingCount++;
         pendingId[i] = id;
         pendingStatus[i] = status;
         pendingCode[i] = code;
         pendingKind[i] = kind;
         pendingTicket[i] = ticket;
         pendingNums[i][0] = volume;
         pendingNums[i][1] = price;
         pendingNums[i][2] = sl;
         pendingNums[i][3] = tp;
         pendingNums[i][4] = written;
         pendingNums[i][5] = read_us;
         pendingNums[i][6] = sent_us;
         pendingNums[i][7] = confirmed_us;
      }
   }
   Print(StringFormat("GoldOrderEA4: order %d status %d ticket %d code %d price %.5f", id, status, ticket, code, price));
}

void FlushPending()
{
   int k = 0;
   while(k < pendingCount
         && G4_PostResult(pendingId[k], pendingStatus[k], pendingCode[k], pendingKind[k], pendingTicket[k],
                          pendingNums[k][0], pendingNums[k][1], pendingNums[k][2], pendingNums[k][3],
                          pendingNums[k][4], pendingNums[k][5], pendingNums[k][6], pendingNums[k][7]) == 1)
      k++;
   if(k == 0) return;
   for(int i = k; i < pendingCount; i++)
   {
      pendingId[i - k] = pendingId[i];
      pendingStatus[i - k] = pendingStatus[i];
      pendingCode[i - k] = pendingCode[i];
      pendingKind[i - k] = pendingKind[i];
      pendingTicket[i - k] = pendingTicket[i];
      for(int c = 0; c < 8; c++) pendingNums[i - k][c] = pendingNums[i][c];
   }
   pendingCount -= k;
}

//+------------------------------------------------------------------+
// Publishes the market: bid, ask, the tick time, the clocks, the account, the flags, and the forming candle.
void PublishMarket()
{
   double v[16];
   v[0] = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   v[1] = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   v[2] = (double)SymbolInfoInteger(_Symbol, SYMBOL_TIME_MSC);
   v[3] = (double)TimeCurrent();
   v[4] = (double)TimeGMT();
   v[5] = MathRound((TimeCurrent() - TimeGMT()) / 900.0) * 900.0;
   v[6] = (double)(PeriodSeconds() / 60);
   v[7] = (double)AccountInfoInteger(ACCOUNT_LOGIN);
   v[8] = IsDemoAccount() ? 1 : 0;
   v[9] = InpTradingEnabled ? 1 : 0;
   v[10] = G4_NowUs();
   v[11] = (double)iTime(_Symbol, _Period, 0);
   v[12] = iOpen(_Symbol, _Period, 0);
   v[13] = iHigh(_Symbol, _Period, 0);
   v[14] = iLow(_Symbol, _Period, 0);
   v[15] = iClose(_Symbol, _Period, 0);
   G4_PublishMarket(_Symbol, AccountInfoString(ACCOUNT_CURRENCY), v);
}

bool IsDemoAccount()
{
   return(AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO);
}

// The open positions of this EA on this symbol, newest first.
void PublishOrders()
{
   double row[8];
   int n = 0;
   G4_OrdersBegin();
   for(int i = PositionsTotal() - 1; i >= 0 && n < MAX_OPEN_ROWS; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      row[0] = (double)PositionGetInteger(POSITION_TICKET);
      row[1] = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? SIDE_BUY_CODE : SIDE_SELL_CODE;
      row[2] = PositionGetDouble(POSITION_VOLUME);
      row[3] = (double)PositionGetInteger(POSITION_TIME);
      row[4] = PositionGetDouble(POSITION_PRICE_OPEN);
      row[5] = PositionGetDouble(POSITION_SL);
      row[6] = PositionGetDouble(POSITION_TP);
      row[7] = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
      G4_OrderRow(n, row, PositionGetString(POSITION_COMMENT));
      n++;
   }
   G4_OrdersEnd(n);
   ordersDirty = false;
}

// Rebuilds the closed-trade rows from the history when a deal was added: one row per closing deal, newest first.
void BuildClosedRows()
{
   closedCount = 0;
   if(!HistorySelect(0, TimeCurrent())) return;
   int total = HistoryDealsTotal();
   for(int j = total - 1; j >= 0 && closedCount < MAX_CLOSED_ROWS; j--)
   {
      ulong exitDeal = HistoryDealGetTicket(j);
      if(exitDeal == 0) continue;
      if(HistoryDealGetInteger(exitDeal, DEAL_ENTRY) != DEAL_ENTRY_OUT) continue;
      if(HistoryDealGetInteger(exitDeal, DEAL_MAGIC) != InpMagic) continue;
      if(HistoryDealGetString(exitDeal, DEAL_SYMBOL) != _Symbol) continue;
      long position = HistoryDealGetInteger(exitDeal, DEAL_POSITION_ID);
      ulong entryDeal = 0;
      double profit = 0;
      for(int k = 0; k < total; k++)
      {
         ulong d = HistoryDealGetTicket(k);
         if(d == 0 || HistoryDealGetInteger(d, DEAL_POSITION_ID) != position) continue;
         profit += HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_SWAP)
                   + HistoryDealGetDouble(d, DEAL_COMMISSION);
         if(HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN) entryDeal = d;
      }
      if(entryDeal == 0) continue;
      double sl = 0;
      double tp = 0;
      ulong order = (ulong)HistoryDealGetInteger(entryDeal, DEAL_ORDER);
      if(HistoryOrderSelect(order))
      {
         sl = HistoryOrderGetDouble(order, ORDER_SL);
         tp = HistoryOrderGetDouble(order, ORDER_TP);
      }
      int n = closedCount;
      ArrayResize(closedNums, n + 1);
      ArrayResize(closedComments, n + 1);
      closedNums[n][0] = (double)position;
      closedNums[n][1] = (HistoryDealGetInteger(entryDeal, DEAL_TYPE) == DEAL_TYPE_BUY) ? SIDE_BUY_CODE : SIDE_SELL_CODE;
      closedNums[n][2] = HistoryDealGetDouble(entryDeal, DEAL_VOLUME);
      closedNums[n][3] = (double)HistoryDealGetInteger(entryDeal, DEAL_TIME);
      closedNums[n][4] = HistoryDealGetDouble(entryDeal, DEAL_PRICE);
      closedNums[n][5] = sl;
      closedNums[n][6] = tp;
      closedNums[n][7] = (double)HistoryDealGetInteger(exitDeal, DEAL_TIME);
      closedNums[n][8] = HistoryDealGetDouble(exitDeal, DEAL_PRICE);
      closedNums[n][9] = profit;
      closedComments[n] = HistoryDealGetString(entryDeal, DEAL_COMMENT);
      closedCount++;
   }
   closedBuiltFor = total;
}

void PublishClosed()
{
   if(HistorySelect(0, TimeCurrent()) && HistoryDealsTotal() != closedBuiltFor) BuildClosedRows();
   double row[10];
   G4_ClosedBegin();
   for(int i = 0; i < closedCount; i++)
   {
      for(int k = 0; k < 10; k++) row[k] = closedNums[i][k];
      G4_ClosedRow(i, row, closedComments[i]);
   }
   G4_ClosedEnd(closedCount);
   closedDirty = false;
}

// When a new candle has closed: the last InpChartBars closed candles, oldest first (the forming one is in the market).
void PublishBarsIfNew()
{
   datetime t = iTime(_Symbol, _Period, 1);
   if(t == 0 || t == lastBarTime) return;
   lastBarTime = t;
   int avail = iBars(_Symbol, _Period) - 1;
   int n = MathMin(MathMin(avail, InpChartBars), MAX_BAR_ROWS);
   if(n < 0) n = 0;
   G4_BarsBegin((int)(PeriodSeconds() / 60));
   double row[5];
   for(int i = n; i >= 1; i--)
   {
      row[0] = (double)iTime(_Symbol, _Period, i);
      row[1] = iOpen(_Symbol, _Period, i);
      row[2] = iHigh(_Symbol, _Period, i);
      row[3] = iLow(_Symbol, _Period, i);
      row[4] = iClose(_Symbol, _Period, i);
      G4_BarRow(n - i, row);
   }
   G4_BarsEnd(n, (long)lastBarTime);
}

void CheckHub()
{
   int age = G4_HubAge();
   bool alive = (age >= 0 && age <= HUB_MAX_AGE_SECONDS);
   if(alive != hubAlive)
   {
      Print("GoldOrderEA4: hub ", (alive ? "running" : "NOT seen, orders refused"));
      hubAlive = alive;
   }
}

//+------------------------------------------------------------------+
int OpenTradeCount()
{
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetInteger(POSITION_MAGIC) == InpMagic && PositionGetString(POSITION_SYMBOL) == _Symbol) n++;
   }
   return(n);
}

// Closed deals today plus floating P/L of open positions, for this magic number.
double DailyPnL()
{
   double total = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      total += PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
   }
   long now = (long)TimeCurrent();
   datetime dayStart = (datetime)(now - (now % 86400));
   if(HistorySelect(dayStart, (datetime)now))
   {
      for(int j = HistoryDealsTotal() - 1; j >= 0; j--)
      {
         ulong d = HistoryDealGetTicket(j);
         if(d == 0) continue;
         if(HistoryDealGetInteger(d, DEAL_MAGIC) != InpMagic) continue;
         total += HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_SWAP)
                  + HistoryDealGetDouble(d, DEAL_COMMISSION);
      }
   }
   return(total);
}
//+------------------------------------------------------------------+
