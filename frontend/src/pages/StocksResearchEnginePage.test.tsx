import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithProviders } from "@/test/utils";
import { StocksResearchEnginePage } from "./StocksResearchEnginePage";
import * as api from "@/api/stocksResearch";
import type { ScanRun, StocksResearchConfig } from "@/api/stocksResearchTypes";

vi.mock("@/api/stocksResearch");

const CONFIG: StocksResearchConfig = {
  markets: [
    { id: "NSE", label: "India — Nifty 500 (NSE)", needs_tickers: false },
    { id: "US", label: "US — tickers you enter", needs_tickers: true, max_tickers: 100 },
  ],
  defaults: { min_score: 6.5, volume_multiple: 2, rsi_min: 50, top_n: 50 },
  metric_labels: { roe: "ROE", valuation_peg: "Valuation (PEG)" },
  bands: [{ min: 8.5, name: "Exceptional" }],
  schedule: { enabled: true, nse_run_time_ist: "16:15", us_run_time_ist: "03:00", us_watchlist: [], fundamentals_ttl_days: 7 },
};

const RUN: ScanRun = {
  scan_id: "s1",
  market: "NSE",
  trigger: "SCHEDULED",
  status: "COMPLETED",
  stage: "DONE",
  progress_done: 1,
  progress_total: 1,
  params: { market: "NSE", tickers: [], min_score: 6.5, volume_multiple: 2, rsi_min: 50, top_n: 50 },
  funnel: { universe: 500, with_prices: 498, volume_pass: 31, rsi_pass: 260, technical_pass: 18, scored: 18, score_pass: 1, bar_date: "2026-12-01" },
  error: null,
  requested_by: "scheduler",
  created_at: "2026-12-01T10:45:00Z",
  started_at: "2026-12-01T10:45:01Z",
  completed_at: "2026-12-01T10:47:00Z",
  result_count: 1,
  results: [
    {
      rank: 1, ticker: "BEL", yahoo_symbol: "BEL.NS", name: "Bharat Electronics", sector: "Industrials", industry: "Aerospace",
      currency: "INR", price: 412.5, change_pct: 3.2, pe: 47.9, score: 8.5, band: "Exceptional", kind: "non_financial",
      coverage: 10, metrics_of: 10, points: { roe: 1, valuation_peg: 0 },
      values: { roe: { baseline: 26, latest: 28 }, valuation_peg: { baseline: null, latest: 2 } },
      notes: [], volume: 30000000, avg_volume_20: 12000000, volume_ratio: 2.5, rsi: 61.2, bar_date: "2026-12-01",
    },
  ],
};

beforeEach(() => {
  vi.mocked(api.getStocksResearchConfig).mockResolvedValue(CONFIG);
  vi.mocked(api.getLatestScan).mockResolvedValue(RUN);
  vi.mocked(api.listScans).mockResolvedValue([{ ...RUN, results: null }]);
});

describe("StocksResearchEnginePage", () => {
  it("shows the latest ranked results with price, P/E, volume ratio and RSI", async () => {
    renderWithProviders(<StocksResearchEnginePage />);
    expect(screen.getByText("Stocks Research Engine")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("BEL")).toBeInTheDocument());
    expect(screen.getByText("47.9")).toBeInTheDocument();
    expect(screen.getByText("2.50×")).toBeInTheDocument();
    expect(screen.getByText("61.2")).toBeInTheDocument();
    expect(screen.getByText(/Nifty 500 daily at 16:15 IST/)).toBeInTheDocument();
  });

  it("expands the score breakdown", async () => {
    renderWithProviders(<StocksResearchEnginePage />);
    await waitFor(() => screen.getByText("BEL"));
    fireEvent.click(screen.getByText("BEL"));
    expect(screen.getByText("Valuation (PEG)")).toBeInTheDocument();
  });

  it("shows band tiles, the metric grid and filters", async () => {
    renderWithProviders(<StocksResearchEnginePage />);
    await waitFor(() => screen.getByText("BEL"));
    expect(screen.getByText("Average score")).toBeInTheDocument();
    expect(screen.getByText("Exceptional (≥ 8.5)")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Filter results"), { target: { value: "zzz" } });
    expect(screen.getByText("No stock matches this filter.")).toBeInTheDocument();
  });

  it("searches NSE stocks by name and sends the picked tickers", async () => {
    vi.mocked(api.getLatestScan).mockResolvedValue(null);
    vi.mocked(api.searchSymbols).mockResolvedValue([
      { ticker: "RELIANCE", yahoo_symbol: "RELIANCE.NS", name: "Reliance Industries Limited", exchange: "NSE", type: "EQUITY" },
    ]);
    vi.mocked(api.submitScan).mockResolvedValue({ created: true, run: { ...RUN, scan_id: "s2", status: "QUEUED", results: null } });
    vi.mocked(api.getScan).mockResolvedValue({ ...RUN, scan_id: "s2", status: "RUNNING", stage: "PRICES" });
    renderWithProviders(<StocksResearchEnginePage />);
    fireEvent.click(screen.getByRole("button", { name: "Search stocks" }));
    fireEvent.click(screen.getByRole("button", { name: "Run scan" }));
    expect(await screen.findByText(/add at least one NSE stock/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search NSE stocks"), { target: { value: "relian" } });
    const option = await screen.findByText("Reliance Industries Limited", {}, { timeout: 2000 });
    fireEvent.mouseDown(option);
    fireEvent.change(screen.getByLabelText("Search NSE stocks"), { target: { value: "tcs" } });
    fireEvent.keyDown(screen.getByLabelText("Search NSE stocks"), { key: "Enter" });
    fireEvent.click(screen.getByRole("button", { name: "Run scan" }));
    await waitFor(() =>
      expect(api.submitScan).toHaveBeenCalledWith(
        expect.objectContaining({ market: "NSE", universe: "CUSTOM", tickers: ["RELIANCE", "TCS"], show_all: true }),
      ),
    );
    expect(await screen.findByText("Price, volume & RSI")).toBeInTheDocument();
  });
});
