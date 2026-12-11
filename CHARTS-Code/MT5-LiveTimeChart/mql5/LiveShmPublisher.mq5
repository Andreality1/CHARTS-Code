//+------------------------------------------------------------------+
//| LiveShmPublisher.mq5                                             |
//| Publishes one symbol/timeframe into a named shared-memory block |
//| (layout v2, see README.md): the live quote, the forming bar, the |
//| closed bars and the tick table (the last InpTickCount ticks).    |
//| Memory only: no files, no network, no trading.                   |
//+------------------------------------------------------------------+
#property copyright "CodeTrade"
#property version   "2.00"
#property description "Publishes live MT5 data and the last ticks into named shared memory."

input string          InpSymbol     = "";             // Symbol to publish (empty = chart symbol)
input ENUM_TIMEFRAMES InpTimeframe  = PERIOD_CURRENT; // Timeframe (PERIOD_CURRENT = chart timeframe)
input int             InpClosedBars = 500;            // Closed bars kept in shared memory (10..5000)
input int             InpTickCount  = 20;             // Last ticks kept in the tick table (1..1000)
input int             InpTimerMs    = 100;            // Check interval in milliseconds (minimum 10)
input string          InpShmName    = "";             // Shared-memory name (empty = Local\MT5LIVE_<SYMBOL>_<TF>)

//--- Win32 API. Requires "Allow DLL imports" to be enabled in the terminal.
#import "kernel32.dll"
long CreateFileMappingW(long hFile, long lpAttributes, int flProtect, int dwMaximumSizeHigh, int dwMaximumSizeLow, string lpName);
long MapViewOfFile(long hFileMappingObject, int dwDesiredAccess, int dwFileOffsetHigh, int dwFileOffsetLow, long dwNumberOfBytesToMap);
int  UnmapViewOfFile(long lpBaseAddress);
int  CloseHandle(long hObject);
void RtlMoveMemory(long dst, double &src[], long length);
void RtlMoveMemory(long dst, uchar &src[], long length);
#import

const int    WIN_PAGE_READWRITE = 0x04;
const int    WIN_FILE_MAP_ALL   = 0x000F001F;

//--- layout v2. Every number is a little-endian float64 (8 bytes).
const double SHM_MAGIC      = 0x4D54354C;   // identifies a feed written by this publisher
const double SHM_LAYOUT_VER = 2.0;
const int    SHM_HDR_BYTES  = 256;          // 24 numeric slots (bytes 0..191) + symbol name (192..255)
const int    SHM_NUM_SLOTS  = 24;
const int    SHM_NAME_OFF   = 192;
const int    SHM_NAME_BYTES = 64;
const int    SHM_LIVE_OFF   = 256;          // live quote block: 8 doubles
const int    SHM_FORM_OFF   = 320;          // forming bar block: 8 doubles
const int    SHM_CLOSED_OFF = 384;          // closed bars: capacity x 8 doubles, oldest first
const int    SHM_BAR_BYTES  = 64;
const int    SHM_TICK_BYTES = 64;           // tick row: seq, time_msc, bid, ask, last, volume, flags, volume_real

//--- header slot indexes (byte offset = index * 8)
const int H_MAGIC      = 0;
const int H_VERSION    = 1;
const int H_TOTAL      = 2;   // total bytes of the block
const int H_HDR_BYTES  = 3;
const int H_SEQ        = 4;   // seqlock: odd while a write is in progress, even when stable
const int H_STATUS     = 5;   // 1 = publisher running, 0 = stopped cleanly
const int H_TF         = 6;   // ENUM_TIMEFRAMES value (PERIOD_M1 = 1, PERIOD_H1 = 16385)
const int H_DIGITS     = 7;
const int H_POINT      = 8;
const int H_CAP        = 9;   // closed-bar capacity
const int H_COUNT      = 10;  // closed bars valid right now
const int H_LIVE_OFF   = 11;
const int H_FORM_OFF   = 12;
const int H_CLOSED_OFF = 13;
const int H_BAR_BYTES  = 14;
const int H_PUBLISHES  = 15;  // number of writes (data writes plus heartbeats)
const int H_PUB_UTC    = 16;  // UTC seconds of the last write
const int H_LAST_BAR   = 17;  // open time (server seconds) of the newest closed bar
const int H_TICK_OFF   = 18;  // byte offset of the tick table
const int H_TICK_CAP   = 19;  // tick-table capacity in rows
const int H_TICK_COUNT = 20;  // tick rows valid right now, oldest first
const int H_TICK_TOTAL = 21;  // seq of the newest tick stored
const int H_TICK_BYTES = 22;  // bytes per tick row

//--- state
string          g_sym        = "";
ENUM_TIMEFRAMES g_tf         = PERIOD_CURRENT;
string          g_shmName    = "";
int             g_cap        = 0;
int             g_tickCap    = 0;
int             g_tickOff    = 0;
long            g_hMap       = 0;
long            g_view       = 0;
bool            g_ready      = false;

double          g_hdr[24];       // numeric header slots 0..23
uchar           g_name[64];      // symbol name bytes
double          g_live[8];       // live quote block
double          g_form[8];       // forming bar block
double          g_closed[];      // closed bars block, 8 doubles per bar, oldest first
int             g_closedCount = 0;
bool            g_needClosed  = true;
datetime        g_formTime    = 0;
datetime        g_lastPubUtc  = 0;

// tick table: a ring of the newest ticks; it is written to shared memory oldest first
double          g_ring[];                       // g_tickCap rows x 8 doubles
int             g_ringHead  = 0;                // next row to write
int             g_ringCount = 0;                // rows in use
double          g_tickTotal = 0.0;              // seq of the newest tick stored
double          g_publishedTickTotal = -1.0;    // g_tickTotal as last written to shared memory
double          g_tickOut[];                    // the ring copied oldest first
long            g_lastMsc         = 0;          // time_msc of the newest tick stored
int             g_storedAtLast    = 0;          // stored ticks that share g_lastMsc
bool            g_copyTicksWarned = false;

//--- copies the last g_cap CLOSED bars into g_closed (chronological order)
bool RefreshClosed()
{
   MqlRates rates[];
   ArraySetAsSeries(rates, false);                        // index 0 = oldest
   const int n = CopyRates(g_sym, g_tf, 1, g_cap, rates); // shift 1 = last closed bar
   if(n <= 0)
      return false;

   ArrayResize(g_closed, n * 8);
   for(int i = 0; i < n; i++)
   {
      const int b = i * 8;
      g_closed[b + 0] = (double)rates[i].time;
      g_closed[b + 1] = rates[i].open;
      g_closed[b + 2] = rates[i].high;
      g_closed[b + 3] = rates[i].low;
      g_closed[b + 4] = rates[i].close;
      g_closed[b + 5] = (double)rates[i].tick_volume;
      g_closed[b + 6] = (double)rates[i].real_volume;
      g_closed[b + 7] = (double)rates[i].spread;
   }
   g_closedCount        = n;
   g_hdr[H_LAST_BAR]    = (double)rates[n - 1].time;
   return true;
}

//--- appends one tick to the ring. seq numbers the ticks of this run: 1, 2, 3, ...
void PushTick(const MqlTick &t)
{
   g_tickTotal += 1.0;
   const int b = g_ringHead * 8;
   g_ring[b + 0] = g_tickTotal;
   g_ring[b + 1] = (double)t.time_msc;
   g_ring[b + 2] = t.bid;
   g_ring[b + 3] = t.ask;
   g_ring[b + 4] = t.last;
   g_ring[b + 5] = (double)t.volume;
   g_ring[b + 6] = (double)t.flags;
   g_ring[b + 7] = t.volume_real;
   g_ringHead = (g_ringHead + 1) % g_tickCap;
   if(g_ringCount < g_tickCap)
      g_ringCount++;
}

//--- copies every tick the terminal has added since the last call into the ring.
//--- Returns true if at least one new tick was added.
bool IngestTicks()
{
   bool added = false;
   MqlTick buf[];
   for(int pass = 0; pass < 20; pass++)                         // at most 20 batches of 1000 per cycle
   {
      const long startMsc = (long)TimeCurrent() * 1000 - 60000;   // first call: the last minute of ticks
      const ulong from = (ulong)((g_lastMsc > 0) ? g_lastMsc : startMsc);
      const int n = CopyTicks(g_sym, buf, COPY_TICKS_ALL, from, 1000);
      if(n < 0)
      {
         if(!g_copyTicksWarned)
         {
            Print("LiveShmPublisher: CopyTicks failed for ", g_sym, " (error ", GetLastError(), ")");
            g_copyTicksWarned = true;
         }
         break;
      }
      if(n == 0)
         break;

      // The batch starts at g_lastMsc, so its first g_storedAtLast ticks with that time are already stored.
      int skip = g_storedAtLast;
      for(int i = 0; i < n; i++)
      {
         const long msc = buf[i].time_msc;
         if(msc < g_lastMsc)
            continue;
         if(msc == g_lastMsc && skip > 0)
         {
            skip--;
            continue;
         }
         if(msc != g_lastMsc)
         {
            g_lastMsc      = msc;
            g_storedAtLast = 0;
            skip           = 0;
         }
         g_storedAtLast++;
         PushTick(buf[i]);
         added = true;
      }
      if(n < 1000)
         break;
   }
   return added;
}

//--- one seqlock-protected write: header (odd) -> blocks -> header (even)
void PublishBlocks(const bool writeClosed, const bool writeTicks)
{
   g_hdr[H_SEQ] += 1.0;                                   // odd: readers must wait
   RtlMoveMemory(g_view, g_hdr, SHM_NUM_SLOTS * 8);

   RtlMoveMemory(g_view + SHM_LIVE_OFF, g_live, 64);
   RtlMoveMemory(g_view + SHM_FORM_OFF, g_form, 64);
   if(writeClosed && g_closedCount > 0)
      RtlMoveMemory(g_view + SHM_CLOSED_OFF, g_closed, g_closedCount * SHM_BAR_BYTES);
   if(writeTicks && g_ringCount > 0)
   {
      for(int i = 0; i < g_ringCount; i++)
      {
         const int src = (((g_ringHead - g_ringCount + i) % g_tickCap) + g_tickCap) % g_tickCap;
         for(int k = 0; k < 8; k++)
            g_tickOut[i * 8 + k] = g_ring[src * 8 + k];
      }
      RtlMoveMemory(g_view + g_tickOff, g_tickOut, g_ringCount * SHM_TICK_BYTES);
   }

   g_hdr[H_COUNT]       = (double)g_closedCount;
   g_hdr[H_TICK_COUNT]  = (double)g_ringCount;
   g_hdr[H_TICK_TOTAL]  = g_tickTotal;
   g_hdr[H_PUBLISHES]  += 1.0;
   g_hdr[H_PUB_UTC]     = (double)TimeGMT();
   g_hdr[H_SEQ]        += 1.0;                             // even: block is stable
   RtlMoveMemory(g_view, g_hdr, SHM_NUM_SLOTS * 8);
   if(writeTicks)
      g_publishedTickTotal = g_tickTotal;
}

//--- reads the quote, the forming bar, new ticks and (when needed) closed bars, then publishes
void PublishCycle()
{
   if(!g_ready)
      return;

   // 1) live quote
   double newLive[8];
   ArrayInitialize(newLive, 0.0);
   MqlTick tk;
   if(SymbolInfoTick(g_sym, tk))
   {
      newLive[0] = tk.bid;
      newLive[1] = tk.ask;
      newLive[2] = tk.last;
      newLive[3] = (double)tk.volume;
      newLive[4] = (double)tk.time_msc;
      newLive[5] = (double)tk.flags;
      newLive[6] = tk.volume_real;
      newLive[7] = (double)SymbolInfoInteger(g_sym, SYMBOL_SPREAD);
   }

   // 2) forming bar (shift 0)
   double newForm[8];
   ArrayInitialize(newForm, 0.0);
   MqlRates cur[];
   ArraySetAsSeries(cur, false);
   if(CopyRates(g_sym, g_tf, 0, 1, cur) == 1)
   {
      newForm[0] = (double)cur[0].time;
      newForm[1] = cur[0].open;
      newForm[2] = cur[0].high;
      newForm[3] = cur[0].low;
      newForm[4] = cur[0].close;
      newForm[5] = (double)cur[0].tick_volume;
      newForm[6] = (double)cur[0].real_volume;
      newForm[7] = (double)cur[0].spread;
      if(cur[0].time != g_formTime)          // a new bar opened, so the previous one just closed
      {
         g_formTime   = cur[0].time;
         g_needClosed = true;
      }
   }

   // 3) ticks: every tick the terminal has added since the last cycle goes into the tick table
   bool changed = IngestTicks();

   for(int i = 0; i < 8; i++)
   {
      if(newLive[i] != g_live[i] || newForm[i] != g_form[i])
         changed = true;
      g_live[i] = newLive[i];
      g_form[i] = newForm[i];
   }

   // 4) closed bars: only after a bar closed, or while a previous refresh keeps failing
   bool closedWritten = false;
   if(g_needClosed && RefreshClosed())
   {
      g_needClosed  = false;
      closedWritten = true;
      changed       = true;
   }

   // 5) publish when something changed. The tick table is written only when a new tick was added;
   //    otherwise a heartbeat once per second tells readers the publisher is alive.
   const bool writeTicks = (g_tickTotal != g_publishedTickTotal);
   const datetime nowUtc = TimeGMT();
   if(!changed && !writeTicks && nowUtc - g_lastPubUtc < 1)
      return;
   g_lastPubUtc = nowUtc;
   PublishBlocks(closedWritten, writeTicks);
}

int OnInit()
{
   g_sym = (InpSymbol == "") ? _Symbol : InpSymbol;
   g_tf  = (InpTimeframe == PERIOD_CURRENT) ? (ENUM_TIMEFRAMES)Period() : InpTimeframe;
   if(!SymbolSelect(g_sym, true))
   {
      Print("LiveShmPublisher: symbol '", g_sym, "' not found. Copy the exact name from Market Watch.");
      return INIT_FAILED;
   }

   g_cap     = MathMax(10, MathMin(5000, InpClosedBars));
   g_tickCap = MathMax(1, MathMin(1000, InpTickCount));
   g_tickOff = SHM_CLOSED_OFF + g_cap * SHM_BAR_BYTES;     // the tick table follows the closed bars
   g_shmName = (InpShmName == "") ? StringFormat("Local\\MT5LIVE_%s_%s", g_sym, StringSubstr(EnumToString(g_tf), 7)) : InpShmName;

   // create (or open) the named block; INVALID_HANDLE_VALUE = backed by the paging file
   const long total = g_tickOff + (long)g_tickCap * SHM_TICK_BYTES;
   g_hMap = CreateFileMappingW(-1, 0, WIN_PAGE_READWRITE, 0, (int)total, g_shmName);
   if(g_hMap == 0)
   {
      Print("LiveShmPublisher: CreateFileMapping failed for ", g_shmName);
      return INIT_FAILED;
   }
   g_view = MapViewOfFile(g_hMap, WIN_FILE_MAP_ALL, 0, 0, total);
   if(g_view == 0)
   {
      Print("LiveShmPublisher: MapViewOfFile failed for ", g_shmName,
            ". If an older publisher with another capacity still holds it, close the readers and restart MT5.");
      CloseHandle(g_hMap);
      g_hMap = 0;
      return INIT_FAILED;
   }

   // constant header fields
   ArrayInitialize(g_hdr, 0.0);
   g_hdr[H_MAGIC]      = SHM_MAGIC;
   g_hdr[H_VERSION]    = SHM_LAYOUT_VER;
   g_hdr[H_TOTAL]      = (double)total;
   g_hdr[H_HDR_BYTES]  = (double)SHM_HDR_BYTES;
   g_hdr[H_STATUS]     = 1.0;
   g_hdr[H_TF]         = (double)g_tf;
   g_hdr[H_DIGITS]     = (double)SymbolInfoInteger(g_sym, SYMBOL_DIGITS);
   g_hdr[H_POINT]      = SymbolInfoDouble(g_sym, SYMBOL_POINT);
   g_hdr[H_CAP]        = (double)g_cap;
   g_hdr[H_LIVE_OFF]   = (double)SHM_LIVE_OFF;
   g_hdr[H_FORM_OFF]   = (double)SHM_FORM_OFF;
   g_hdr[H_CLOSED_OFF] = (double)SHM_CLOSED_OFF;
   g_hdr[H_BAR_BYTES]  = (double)SHM_BAR_BYTES;
   g_hdr[H_TICK_OFF]   = (double)g_tickOff;
   g_hdr[H_TICK_CAP]   = (double)g_tickCap;
   g_hdr[H_TICK_BYTES] = (double)SHM_TICK_BYTES;

   // symbol name, NUL padded
   ArrayInitialize(g_name, 0);
   uchar tmp[];
   StringToCharArray(g_sym, tmp, 0, -1, CP_UTF8);
   for(int i = 0; i < SHM_NAME_BYTES - 1 && i < ArraySize(tmp) && tmp[i] != 0; i++)
      g_name[i] = tmp[i];
   RtlMoveMemory(g_view + SHM_NAME_OFF, g_name, SHM_NAME_BYTES);

   // tick table state
   ArrayResize(g_ring, g_tickCap * 8);
   ArrayInitialize(g_ring, 0.0);
   ArrayResize(g_tickOut, g_tickCap * 8);
   ArrayInitialize(g_tickOut, 0.0);
   g_ringHead           = 0;
   g_ringCount          = 0;
   g_tickTotal          = 0.0;
   g_publishedTickTotal = -1.0;
   g_lastMsc            = 0;
   g_storedAtLast       = 0;
   g_copyTicksWarned    = false;

   g_ready      = true;
   g_formTime   = 0;
   g_lastPubUtc = 0;
   g_needClosed = true;
   PublishCycle();                                        // first consistent write
   EventSetMillisecondTimer(MathMax(10, InpTimerMs));

   Print("LiveShmPublisher: ", g_sym, " ", EnumToString(g_tf), " -> ", g_shmName,
         " (", g_cap, " closed bars, ", g_tickCap, " ticks)");
   return INIT_SUCCEEDED;
}

void OnTimer()
{
   PublishCycle();
}

void OnTick()
{
   PublishCycle();
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if(g_ready)
   {
      g_hdr[H_STATUS] = 0.0;                              // tell readers we stopped
      PublishBlocks(false, false);
   }
   if(g_view != 0)
   {
      UnmapViewOfFile(g_view);
      g_view = 0;
   }
   if(g_hMap != 0)
   {
      CloseHandle(g_hMap);
      g_hMap = 0;
   }
   g_ready = false;
   Print("LiveShmPublisher: stopped (reason ", reason, ")");
}
