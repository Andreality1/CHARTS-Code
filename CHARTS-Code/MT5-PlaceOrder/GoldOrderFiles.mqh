//+------------------------------------------------------------------+
//| GoldOrderFiles.mqh - the files the page reads (MT5)              |
//| Same names, columns and order as the MT4 EA, so the hub and the  |
//| page read them unchanged. Written to MQL5\Files.                 |
//+------------------------------------------------------------------+

// Whether MT5 reports a demo login. Only written to market.csv for the page; no decision is made with it.
bool IsDemoAccount()
{
   return(AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO);
}

// One trade-table row for the open position of this EA that is selected now.
string OpenLine()
{
   string comment = PositionGetString(POSITION_COMMENT);
   StringReplace(comment, ",", ";");
   StringReplace(comment, "\r", " ");
   StringReplace(comment, "\n", " ");
   string side = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? "buy" : "sell";
   return StringFormat("OPEN,%d,%s,%.2f,%d,%.5f,%.5f,%.5f,%d,%.5f,%.2f,%s\r\n",
      (int)PositionGetInteger(POSITION_TICKET), side, PositionGetDouble(POSITION_VOLUME),
      (int)PositionGetInteger(POSITION_TIME), PositionGetDouble(POSITION_PRICE_OPEN),
      PositionGetDouble(POSITION_SL), PositionGetDouble(POSITION_TP), 0, 0.0,
      PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP), comment);
}

// The closed trades of this EA, newest first (at most 200). One row per closing deal, with the opening deal and the
// costs of the same position. Times are MT5 server time, as in the MT4 files.
string ClosedLines()
{
   string out = "";
   if(!HistorySelect(0, TimeCurrent())) return(out);
   int listed = 0;
   for(int j = HistoryDealsTotal() - 1; j >= 0 && listed < 200; j--)
   {
      ulong exitDeal = HistoryDealGetTicket(j);
      if(exitDeal == 0) continue;
      if(HistoryDealGetInteger(exitDeal, DEAL_ENTRY) != DEAL_ENTRY_OUT) continue;
      if(HistoryDealGetInteger(exitDeal, DEAL_MAGIC) != InpMagic) continue;
      if(HistoryDealGetString(exitDeal, DEAL_SYMBOL) != _Symbol) continue;
      long position = HistoryDealGetInteger(exitDeal, DEAL_POSITION_ID);
      ulong entryDeal = 0;
      double profit = 0;
      for(int k = 0; k < HistoryDealsTotal(); k++)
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
      string comment = HistoryDealGetString(entryDeal, DEAL_COMMENT);
      StringReplace(comment, ",", ";");
      StringReplace(comment, "\r", " ");
      StringReplace(comment, "\n", " ");
      string side = (HistoryDealGetInteger(entryDeal, DEAL_TYPE) == DEAL_TYPE_BUY) ? "buy" : "sell";
      out += StringFormat("CLOSED,%d,%s,%.2f,%d,%.5f,%.5f,%.5f,%d,%.5f,%.2f,%s\r\n",
         (int)position, side, HistoryDealGetDouble(entryDeal, DEAL_VOLUME),
         (int)HistoryDealGetInteger(entryDeal, DEAL_TIME), HistoryDealGetDouble(entryDeal, DEAL_PRICE),
         sl, tp, (int)HistoryDealGetInteger(exitDeal, DEAL_TIME), HistoryDealGetDouble(exitDeal, DEAL_PRICE),
         profit, comment);
      listed++;
   }
   return(out);
}

// This EA's trades for the page: every open position, then the latest closed ones. The whole file is written in
// one call, so the page never reads half of it.
void WriteTrades()
{
   if(HistorySelect(0, TimeCurrent()) && HistoryDealsTotal() != closedLinesFor)
   {
      closedLines = ClosedLines();
      closedLinesFor = HistoryDealsTotal();
   }
   string text = "state,ticket,side,lots,open_time,open_price,stop_loss,take_profit,close_time,close_price,profit,comment\r\n";
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong t = PositionGetTicket(i);
      if(t == 0) continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      text += OpenLine();
   }
   text += closedLines;
   int h = FileOpen("trades.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, text);
   FileClose(h);
}

// The price, the clocks, the EA's version and the account MT5 is logged into, as MT5 reports them. The page and the
// hub decide what they mean. The server offset is server time minus GMT, rounded to 15 minutes.
void WriteMarket()
{
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   datetime lastTick = (datetime)SymbolInfoInteger(_Symbol, SYMBOL_TIME);
   double tickAge = (double)(TimeCurrent() - lastTick);
   int offset = (int)MathRound((TimeCurrent() - TimeGMT()) / 900.0) * 900;
   int h = FileOpen("market.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, "unix_utc,symbol,bid,ask,last_tick_age_s,demo,account_currency,server_time,server_offset_s,period_min,ea_version,ea_started,account,ea_trading\r\n");
   FileWriteString(h, StringFormat("%d,%s,%.5f,%.5f,%.1f,%d,%s,%d,%d,%d,%d,%d,%I64d,%d\r\n",
         (int)TimeGMT(), _Symbol, bid, ask, tickAge, (IsDemoAccount() ? 1 : 0),
         AccountInfoString(ACCOUNT_CURRENCY), (int)TimeCurrent(), offset, PeriodSeconds(_Period) / 60,
         EA_VERSION, eaStarted, AccountInfoInteger(ACCOUNT_LOGIN), (InpTradingEnabled ? 1 : 0)));
   FileClose(h);
}

// The candles of this chart's period for the page, oldest first. Bars not loaded yet are skipped.
void WriteBars()
{
   int avail = iBars(_Symbol, _Period);
   int n = (avail < InpChartBars) ? avail : InpChartBars;
   string text = "bar_time,open,high,low,close\r\n";
   for(int i = n - 1; i >= 0; i--)
   {
      datetime t = iTime(_Symbol, _Period, i);
      if(t == 0) continue;
      text += StringFormat("%d,%.5f,%.5f,%.5f,%.5f\r\n", (int)t,
            iOpen(_Symbol, _Period, i), iHigh(_Symbol, _Period, i),
            iLow(_Symbol, _Period, i), iClose(_Symbol, _Period, i));
   }
   int h = FileOpen("bars.csv", FILE_WRITE | FILE_TXT | FILE_ANSI);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, text);
   FileClose(h);
}
//+------------------------------------------------------------------+
