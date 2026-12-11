//+------------------------------------------------------------------+
//| GoldOrderTrade.mqh - the rules and the orders (MT5)              |
//| The same checks as the MT4 EA, minus every account check. A      |
//| position is identified by its ticket; closes use that ticket.    |
//+------------------------------------------------------------------+
#include <Trade/Trade.mqh>

CTrade g_trade;

// Returns 0 when the order may be sent, otherwise the refusal code. The EA applies the same rules whatever account
// MT5 is logged into: the website switch, its own switch, the hub, the signal's age, the volume, the levels, the
// open trades and the daily loss. The hub decides, before it sends an order, what the person marked.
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

// The position opened by an order: the order's own ticket when MT5 uses it, otherwise this EA's newest position on
// this symbol. Returns 0 when none is found.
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

// Sends the order at the current Ask (buy) or Bid (sell). The levels come from that price; a distance of 0 means no
// level. The outcome is checked against what was sent, then posted to the hub.
void PlaceAndConfirm(int id, int side, double volume, double stopDistance, double takeDistance,
                     int slippage, double written, double read_us)
{
   bool buy = (side == SIDE_BUY_CODE);
   int digits = (int)SymbolInfoInteger(_Symbol, SYMBOL_DIGITS);
   double price = SymbolInfoDouble(_Symbol, buy ? SYMBOL_ASK : SYMBOL_BID);
   double sl = 0;
   double tp = 0;
   if(stopDistance > 0)
      sl = NormalizeDouble(buy ? price - stopDistance : price + stopDistance, digits);
   if(takeDistance > 0)
      tp = NormalizeDouble(buy ? price + takeDistance : price - takeDistance, digits);
   string comment = "sig" + IntegerToString(id);
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints((ulong)slippage);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   double sent_us = GB_NowUs();
   if(buy) g_trade.Buy(volume, _Symbol, price, sl, tp, comment);
   else    g_trade.Sell(volume, _Symbol, price, sl, tp, comment);
   uint code = g_trade.ResultRetcode();
   if(code != TRADE_RETCODE_DONE && code != TRADE_RETCODE_PLACED)
   {
      Finish(id, ST_BROKER_ERROR, 0, (int)code, 0, 0, 0, volume, written, read_us, sent_us, GB_NowUs());
      return;
   }
   ulong position = FindPosition(g_trade.ResultOrder());
   if(position == 0 || !PositionSelectByTicket(position))
   {
      Finish(id, ST_MISMATCH, 0, 0, 0, sl, tp, volume, written, read_us, sent_us, GB_NowUs());
      return;
   }
   double gotPrice = PositionGetDouble(POSITION_PRICE_OPEN);
   double gotSl = PositionGetDouble(POSITION_SL);
   double gotTp = PositionGetDouble(POSITION_TP);
   double gotVolume = PositionGetDouble(POSITION_VOLUME);
   bool same = (MathAbs(gotVolume - volume) < 0.000001
                && MathAbs(gotSl - sl) < _Point / 2
                && MathAbs(gotTp - tp) < _Point / 2);
   Finish(id, same ? ST_PLACED : ST_MISMATCH, (int)position, 0, gotPrice, gotSl, gotTp,
          gotVolume, written, read_us, sent_us, GB_NowUs());
}

// Closes one position of this EA at market. The switches that stop new trades do not stop a close.
// Refused if the hub is not running, the request is older than InpMaxSignalAgeSeconds, or the ticket is
// not an open position of this EA on this symbol.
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
   if(!PositionSelectByTicket((ulong)ticket)
      || PositionGetInteger(POSITION_MAGIC) != InpMagic
      || PositionGetString(POSITION_SYMBOL) != _Symbol)
   {
      Finish(id, ST_REFUSED, ticket, RF_NOT_OPEN, 0, 0, 0, 0, written, read_us, 0, GB_NowUs());
      return;
   }
   double lots = PositionGetDouble(POSITION_VOLUME);
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   double sent_us = GB_NowUs();
   g_trade.PositionClose((ulong)ticket, (ulong)slippage);
   uint code = g_trade.ResultRetcode();
   if(code != TRADE_RETCODE_DONE)
   {
      Finish(id, ST_BROKER_ERROR, ticket, (int)code, 0, 0, 0, lots, written, read_us, sent_us, GB_NowUs());
      return;
   }
   Finish(id, ST_CLOSED, ticket, 0, g_trade.ResultPrice(), 0, 0, lots, written, read_us, sent_us, GB_NowUs());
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

// Number of open positions of this EA on this symbol.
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

// Closed deals today plus floating P/L of open positions, for this magic number (swap and commission included).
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
