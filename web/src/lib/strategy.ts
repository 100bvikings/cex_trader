export type TripMetrics = {
  trades: number;
  wins: number;
  losses: number;
  win_rate: number;
  net_pnl_usdt: number;
  profit_factor: number | null;
  avg_win_usdt: number;
  avg_loss_usdt: number;
  avg_hold_hours: number;
};

const TYPE_LABEL: Record<string, string> = {
  FUT_TECH_LONG: "技术共振多",
  FUT_TECH_SHORT: "技术共振空",
  FUT_SCALP_REBOUND: "急跌反弹多",
  FUT_SCALP_EXHAUST: "急拉回撤空",
  FUT_STOP_LOSS: "止损",
  FUT_BREAKEVEN_STOP: "保本止损",
  FUT_STALE_ENTRY_EXIT: "久不盈利离场",
  FUT_CORE_TREND_EXIT: "底仓趋势失效",
  FUT_MA_INVALIDATION: "均线失效",
  FUT_TRAILING_STOP: "移动止盈",
  FUT_TIME_STOP: "超时平仓",
  FUT_TAKE_PROFIT: "止盈",
  FUT_PARTIAL_TAKE_PROFIT: "分批止盈",
  FUT_SPIKE_SCALP: "脉冲止盈",
  FUT_REPLACE_SLOT: "满仓替换",
  FUT_BACKTEST_END: "回测结束平仓",
  LONG: "做多",
  SHORT: "做空",
  SPOT: "现货",
  binance_market: "币安行情",
  upbit_listing: "Upbit 上币",
  manual: "手动交易",
  unknown: "未标注",
  MANUAL_OPEN: "手动开仓",
  MANUAL_CLOSE: "手动平仓",
  CLOSE_ALL: "全部平仓",
  UPBIT_LISTING: "Upbit 上币公告",
  PUMP_SPOT: "现货拉升",
  PUMP_FUTURES: "合约拉升",
  RESONANCE: "多市场共振",
  LISTING_LIVE: "新币上线",
  SHORT_SCORE_FOLLOW: "评分跟空",
  SHORT_EXHAUSTION: "拉升衰竭空",
  SELL_STOP_LOSS: "现货止损",
  SELL_TRAILING_STOP: "现货移动止盈",
  SELL_TAKE_PROFIT: "现货止盈",
  SELL_TIME_STOP: "现货超时平仓",
  SELL_STAGNANT: "现货滞涨离场",
  SELL_SOFT: "评分离场",
  SELL_EMA_DEATH_CROSS: "均线死叉",
};

export function typeLabel(t: string) {
  return TYPE_LABEL[t] || t;
}

export function signed(n: number, digits = 2) {
  return `${n >= 0 ? "+" : ""}${n.toFixed(digits)}`;
}

export function pnlClass(n: number) {
  return n > 0 ? "text-bn-green" : n < 0 ? "text-bn-red" : "text-bn-muted";
}
