// Types for /api/stocks-research/* -- mirror trading/stocks_research/router.py.

export type StockMarket = "NSE" | "US";
export type ScanStatus = "QUEUED" | "RUNNING" | "COMPLETED" | "FAILED";

export interface StocksResearchConfig {
  markets: { id: StockMarket; label: string; needs_tickers: boolean; max_tickers?: number }[];
  defaults: { min_score: number; volume_multiple: number; rsi_min: number; top_n: number };
  metric_labels: Record<string, string>;
  bands: { min: number; name: string }[];
  schedule: {
    enabled: boolean;
    nse_run_time_ist: string;
    us_run_time_ist: string;
    us_watchlist: string[];
    fundamentals_ttl_days: number;
  };
}

export type ScanUniverse = "NIFTY500" | "CUSTOM";

export interface ScanRequest {
  market: StockMarket;
  tickers?: string[];
  universe?: ScanUniverse;
  show_all?: boolean;
  min_score?: number;
  volume_multiple?: number;
  rsi_min?: number;
  top_n?: number;
}

export interface ScanResultRow {
  rank: number;
  ticker: string;
  yahoo_symbol: string;
  name: string | null;
  sector: string | null;
  industry: string | null;
  currency: string;
  price: number;
  change_pct: number | null;
  pe: number | null;
  score: number;
  band: string;
  kind: "non_financial" | "bank" | "financial";
  coverage: number;
  metrics_of: number;
  points: Record<string, number | null>;
  values: Record<string, { baseline: number | null; latest: number | null }>;
  notes: string[];
  volume: number;
  avg_volume_20: number;
  volume_ratio: number;
  rsi: number;
  bar_date: string;
  passes?: { volume: boolean; rsi: boolean; score: boolean };
  passed_all?: boolean;
}

export interface SymbolMatch {
  ticker: string;
  yahoo_symbol: string;
  name: string;
  exchange: string | null;
  type: string | null;
}

export interface ScanFunnel {
  universe: number;
  with_prices?: number;
  volume_pass?: number;
  rsi_pass?: number;
  technical_pass?: number;
  scored?: number;
  score_pass?: number;
  bar_date?: string | null;
  missing_prices?: string[];
}

export interface ScanRun {
  scan_id: string;
  market: StockMarket;
  trigger: "MANUAL" | "SCHEDULED";
  status: ScanStatus;
  stage: string | null;
  progress_done: number;
  progress_total: number;
  params: Required<Omit<ScanRequest, "universe" | "show_all">> & { universe?: ScanUniverse; show_all?: boolean };
  funnel: ScanFunnel | null;
  error: string | null;
  requested_by: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  result_count: number;
  results?: ScanResultRow[] | null;
}

export interface SubmitScanResponse {
  created: boolean;
  run: ScanRun;
}

export const isTerminal = (s: ScanStatus | undefined) => s === "COMPLETED" || s === "FAILED";
