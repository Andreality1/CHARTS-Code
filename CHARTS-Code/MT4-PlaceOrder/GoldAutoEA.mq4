//+------------------------------------------------------------------+
//| GoldAutoEA.mq4                                                    |
//| Automatic EMA 9/21 crossover, long only, on closed bars.          |
//| Same rules as Strategies-Outside/app.py (ema_rules):              |
//|   Entry: the fast EMA crosses above the slow EMA on the last      |
//|          closed bar. Buy at market at the start of the next bar. |
//|          Stop = entry - InpStopATR x ATR(14) of that bar.         |
//|   Exit:  the fast EMA crosses below the slow EMA on the last      |
//|          closed bar. Close at market at the start of the next bar.|
//|   The stop also sits on the broker side at all times.             |
//| No hub, no DLL, no arming, no manual signals.                     |
//| Writes MQL4\Files\auto_log.csv (one row per closed bar) and       |
//| auto_bars.csv (the bars used, so the calculation can be checked). |
//+------------------------------------------------------------------+
#property strict

input string InpSymbol         = "XAUUSDm";   // must match the chart
input int    InpTimeframe      = 60;          // minutes: 60 = H1, the tested rule's timeframe
input bool   InpTradingEnabled = true;        // the EA's own on/off
input bool   InpAllowLive      = false;       // false = demo accounts only
input int    InpFastEMA        = 9;
input int    InpSlowEMA        = 21;
input int    InpATRPeriod      = 14;
input double InpStopATR        = 2.0;         // stop = entry - this x ATR
input int    InpLookbackBars   = 300;         // closed bars used (300 to 5000)
input double InpVolume         = 0.01;
input double InpMaxDailyLoss   = 50.0;        // account currency; stops NEW entries only
input int    InpSlippage       = 30;          // points
input int    InpMagic          = 20261129;

datetime lastBar = 0;

int OnInit()
{
   if(Symbol() != InpSymbol)
   {
      Print("GoldAutoEA: attach to ", InpSymbol, " (chart is ", Symbol(), ")");
      return(INIT_FAILED);
   }
   if(!InpAllowLive && !IsDemo())
   {
      Print("GoldAutoEA: live account blocked. Set InpAllowLive only after demo tests pass.");
      return(INIT_FAILED);
   }
   if(InpFastEMA < 2 || InpSlowEMA <= InpFastEMA || InpATRPeriod < 2
      || InpLookbackBars < 300 || InpLookbackBars > 5000)
   {
      Print("GoldAutoEA: check the inputs: fast EMA below slow EMA, ATR period 2 or more, lookback 300 to 5000");
      return(INIT_FAILED);
   }
   Print(StringFormat("GoldAutoEA started. Demo=%s trading=%s timeframe=%d EMA %d/%d ATR %d stop %.2f x ATR volume %.2f magic %d",
         (IsDemo() ? "true" : "false"), (InpTradingEnabled ? "true" : "false"), InpTimeframe,
         InpFastEMA, InpSlowEMA, InpATRPeriod, InpStopATR, InpVolume, InpMagic));
   return(INIT_SUCCEEDED);
}

void OnTick()
{
   if(Symbol() != InpSymbol) return;
   datetime bar = iTime(Symbol(), InpTimeframe, 0);
   if(bar == 0) return;
   if(lastBar == 0)              // first tick after attaching: start counting from this bar
   {
      lastBar = bar;
      return;
   }
   if(bar == lastBar) return;    // only once per new bar
   lastBar = bar;
   OnNewBar();
}

// Runs once when a bar closes: works out the EMAs and ATR on the closed bars,
// checks the crossover on the last closed bar, and acts at market.
void OnNewBar()
{
   int n = InpLookbackBars;
   int available = iBars(Symbol(), InpTimeframe);
   if(available < n + 2)
   {
      LogBar(0, 0, 0, 0, 0, "NONE", "SKIP_HISTORY", 0, 0, 0,
             "only " + IntegerToString(available) + " bars; scroll the chart back to load more");
      return;
   }

   // Closed bars, oldest first: index 0 is shift n, index n-1 is shift 1 (the bar that just closed).
   double hi[], lo[], cl[];
   datetime tm[];
   ArrayResize(hi, n);
   ArrayResize(lo, n);
   ArrayResize(cl, n);
   ArrayResize(tm, n);
   for(int k = 0; k < n; k++)
   {
      int shift = n - k;
      hi[k] = iHigh(Symbol(), InpTimeframe, shift);
      lo[k] = iLow(Symbol(), InpTimeframe, shift);
      cl[k] = iClose(Symbol(), InpTimeframe, shift);
      tm[k] = iTime(Symbol(), InpTimeframe, shift);
   }

   // EMAs seeded with the first close, as in app.py.
   double fe[], se[];
   ArrayResize(fe, n);
   ArrayResize(se, n);
   double alpha_fast = 2.0 / (InpFastEMA + 1);
   double alpha_slow = 2.0 / (InpSlowEMA + 1);
   fe[0] = cl[0];
   se[0] = cl[0];
   for(int k = 1; k < n; k++)
   {
      fe[k] = fe[k-1] + alpha_fast * (cl[k] - fe[k-1]);
      se[k] = se[k-1] + alpha_slow * (cl[k] - se[k-1]);
   }

   // Wilder ATR, as in app.py.
   double tr[], at[];
   ArrayResize(tr, n);
   ArrayResize(at, n);
   tr[0] = hi[0] - lo[0];
   for(int k = 1; k < n; k++)
      tr[k] = MathMax(hi[k] - lo[k], MathMax(MathAbs(hi[k] - cl[k-1]), MathAbs(lo[k] - cl[k-1])));
   double seed = 0;
   for(int k = 0; k < InpATRPeriod; k++)
      seed += tr[k];
   for(int k = 0; k < n; k++)
      at[k] = 0;
   at[InpATRPeriod - 1] = seed / InpATRPeriod;
   for(int k = InpATRPeriod; k < n; k++)
      at[k] = (at[k-1] * (InpATRPeriod - 1) + tr[k]) / InpATRPeriod;

   int last = n - 1;
   int prev = n - 2;
   bool crossUp   = (fe[prev] <= se[prev] && fe[last] > se[last]);
   bool crossDown = (fe[prev] >= se[prev] && fe[last] < se[last]);
   string cross = crossUp ? "UP" : (crossDown ? "DOWN" : "NONE");

   WriteBars(n, tm, hi, lo, cl);

   int longTicket = FindLong();
   int ticket = 0;
   double price = 0;
   double stop = 0;
   string action = "NONE";
   if(crossDown)
   {
      if(longTicket == 0)                     action = "CROSS_DOWN_FLAT";
      else if(!InpTradingEnabled)             action = "SKIP_TRADING_OFF";
      else                                    action = CloseLong(longTicket, price);
      if(action == "CLOSE_SENT")              ticket = longTicket;
   }
   else if(crossUp)
   {
      if(longTicket > 0)                      action = "CROSS_UP_HOLDING";
      else if(!InpTradingEnabled)             action = "SKIP_TRADING_OFF";
      else if(DailyPnL() <= -InpMaxDailyLoss) action = "SKIP_DAILY_LOSS";
      else                                    action = OpenLong(at[last], ticket, price, stop);
   }
   LogBar(tm[last], cl[last], fe[last], se[last], at[last], cross, action, ticket, price, stop, "");
}

void LogBar(datetime barTime, double close, double fast, double slow, double atrValue,
            string cross, string action, int ticket, double price, double stop, string note)
{
   StringReplace(note, ",", ";");
   string line = StringFormat("%d,%d,%.8f,%.8f,%.8f,%.8f,%s,%s,%d,%.8f,%.8f,%s",
                              (int)TimeGMT(), (int)barTime, close, fast, slow, atrValue,
                              cross, action, ticket, price, stop, note);
   int h = FileOpen("auto_log.csv", FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h != INVALID_HANDLE)
   {
      if(FileSize(h) == 0)
         FileWriteString(h, "logged_gmt,bar_server_time,close,ema_fast,ema_slow,atr,cross,action,ticket,price,stop,note\r\n");
      FileSeek(h, 0, SEEK_END);
      FileWriteString(h, line + "\r\n");
      FileClose(h);
   }
   Print("GoldAutoEA: bar ", (int)barTime, " cross ", cross, " action ", action,
         " ticket ", ticket, " fast ", DoubleToString(fast, 4), " slow ", DoubleToString(slow, 4),
         " atr ", DoubleToString(atrValue, 4), " ", note);
}

void WriteBars(int n, datetime &tm[], double &hi[], double &lo[], double &cl[])
{
   int h = FileOpen("auto_bars.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE)
   {
      Print("GoldAutoEA: cannot write auto_bars.csv, error ", GetLastError());
      return;
   }
   FileWriteString(h, "bar_server_time,high,low,close\r\n");
   for(int k = 0; k < n; k++)
      FileWriteString(h, StringFormat("%d,%.8f,%.8f,%.8f\r\n", (int)tm[k], hi[k], lo[k], cl[k]));
   FileClose(h);
}

// The open long position of this EA on this symbol, or 0 if there is none.
int FindLong()
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES)) continue;
      if(OrderSymbol() == Symbol() && OrderMagicNumber() == InpMagic && OrderType() == OP_BUY)
         return(OrderTicket());
   }
   return(0);
}

// Buys at the ask. Stop = ask - InpStopATR x ATR of the signal bar. No take-profit (as tested).
string OpenLong(double atrValue, int &ticket, double &price, double &stop)
{
   ticket = 0;
   if(atrValue <= 0) return("SKIP_ATR_ZERO");
   double ask = MarketInfo(Symbol(), MODE_ASK);
   double distance = InpStopATR * atrValue;
   double minimum = MarketInfo(Symbol(), MODE_STOPLEVEL) * MarketInfo(Symbol(), MODE_POINT);
   if(distance < minimum) return("SKIP_STOP_TOO_CLOSE");
   stop = NormalizeDouble(ask - distance, Digits);
   int t = OrderSend(Symbol(), OP_BUY, InpVolume, ask, InpSlippage, stop, 0, "auto ema9/21", InpMagic, 0, clrGreen);
   if(t < 0) return("ORDER_ERROR " + IntegerToString(GetLastError()));
   ticket = t;
   if(OrderSelect(t, SELECT_BY_TICKET)) price = OrderOpenPrice();
   return("BUY_PLACED");
}

// Closes the long at the bid.
string CloseLong(int ticket, double &price)
{
   if(!OrderSelect(ticket, SELECT_BY_TICKET, MODE_TRADES)) return("CLOSE_NOT_FOUND");
   double bid = MarketInfo(Symbol(), MODE_BID);
   price = bid;
   if(!OrderClose(ticket, OrderLots(), bid, InpSlippage, clrRed))
      return("CLOSE_ERROR " + IntegerToString(GetLastError()));
   return("CLOSE_SENT");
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
