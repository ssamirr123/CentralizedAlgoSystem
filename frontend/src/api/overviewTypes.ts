// GET /api/overview — the TCC Overview page (see trading/api/overview_routes.py).

export interface OverviewTotals {
  day_realised: number;
  live_open: number;
  day_total: number;
  mtd: number;
  ytd: number;
  from_peak: number;
  worst_fall: number;
  win_days_mtd: number;
  days_mtd: number;
}

export interface OverviewRisk {
  daily_loss_limit?: number;
  day_pnl?: number;
  dd_stop?: number;
  dd_now?: number;
}

export interface OverviewHealth {
  position_check?: "OK" | "MISMATCH" | "UNAVAILABLE" | "PAPER" | null;
  position_check_when?: string | null;
  pending_orders?: number;
  blocked?: boolean;
}

export interface OverviewAlgo {
  algo: string;
  server: string;
  status: string;
  enabled: boolean;
  trading_mode: string | null;
  running_lots: number | null;
  last_heartbeat: string | null;
  stale: boolean;
  live_open: number | null;
  day_realised: number;
  mtd: number;
  open_legs: number;
  strategies: number;
  risk: OverviewRisk | null;
  health: OverviewHealth | null;
}

export interface OverviewStrategy {
  algo: string;
  server: string;
  strategy: string | null; // null = algo without a per-strategy breakdown
  today: number;
  open_mtm: number | null;
  open_legs: number | null;
  mtd: number;
  ytd: number;
  last30: number[];
  last_entry: string | null;
  expected_month: number | null;
  expected_to_date: number | null;
}

export interface OverviewResponse {
  as_of: string;
  day: string;
  mode: string[];
  totals: OverviewTotals;
  algos: OverviewAlgo[];
  strategies: OverviewStrategy[];
  intraday: { t: string; total: number }[];
  equity: { date: string; cum: number; dd: number }[];
  months: string[];
  month_grid: { algo: string; server: string; months: Record<string, number> }[];
  share_mtd: { algo: string; mtd: number }[];
}
