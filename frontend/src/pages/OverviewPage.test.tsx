import { screen } from "@testing-library/react";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { renderWithProviders } from "@/test/utils";
import { OverviewPage } from "./OverviewPage";
import { compactINR } from "@/components/overview/OverviewCharts";
import * as endpoints from "@/api/endpoints";
import type { OverviewResponse } from "@/api/overviewTypes";

const recent = new Date(Date.now() - 20_000).toISOString();

const data: OverviewResponse = {
  as_of: new Date().toISOString(), day: "2026-12-31", mode: ["PAPER"],
  totals: { day_realised: 18420, live_open: -3150, day_total: 15270, mtd: 112800, ytd: 412000,
            from_peak: -22400, worst_fall: -78000, win_days_mtd: 14, days_mtd: 22 },
  algos: [
    { algo: "NiftyEdgePortfolio", server: "samir_linux", status: "RUNNING", enabled: true, trading_mode: "PAPER",
      running_lots: 14, last_heartbeat: recent, stale: false, live_open: -2100, day_realised: 14900, mtd: 80000,
      open_legs: 5, strategies: 2, risk: { daily_loss_limit: 25000, day_pnl: 12800, dd_stop: 170000, dd_now: -22400 },
      health: { position_check: "MISMATCH", pending_orders: 0, blocked: false } },
    { algo: "ETF_Momentum", server: "samir_linux", status: "STOPPED", enabled: true, trading_mode: "LIVE",
      running_lots: null, last_heartbeat: null, stale: true, live_open: null, day_realised: 0, mtd: 4000,
      open_legs: 0, strategies: 0, risk: null, health: null },
  ],
  strategies: [
    { algo: "NiftyEdgePortfolio", server: "samir_linux", strategy: "st10", today: 7084, open_mtm: -1200, open_legs: 1,
      mtd: 31200, ytd: 90000, last30: Array(29).fill(0).concat([7084]), last_entry: "2026-12-31 13:20:00",
      expected_month: 8781, expected_to_date: 8941 },
    { algo: "NiftyEdgePortfolio", server: "samir_linux", strategy: "ema_rocket", today: -680, open_mtm: null, open_legs: 0,
      mtd: -12100, ytd: -12100, last30: Array(30).fill(-400), last_entry: null, expected_month: 4692, expected_to_date: 4778 },
    { algo: "ETF_Momentum", server: "samir_linux", strategy: null, today: 0, open_mtm: null, open_legs: null,
      mtd: 4000, ytd: 30000, last30: Array(30).fill(0), last_entry: null, expected_month: null, expected_to_date: null },
  ],
  intraday: [{ t: "09:16", total: 0 }, { t: "11:30", total: 6000 }, { t: "14:40", total: 15270 }],
  equity: [{ date: "2026-12-29", cum: 100000, dd: 0 }, { date: "2026-12-30", cum: 90000, dd: -10000 },
           { date: "2026-12-31", cum: 112000, dd: 0 }],
  months: ["2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12"],
  month_grid: [{ algo: "NiftyEdgePortfolio", server: "samir_linux", months: { "2026-12": 80000, "2026-11": -21000 } }],
  share_mtd: [{ algo: "NiftyEdgePortfolio", mtd: 80000 }, { algo: "ETF_Momentum", mtd: 4000 }],
};

describe("compactINR", () => {
  it("formats lakhs, thousands and signs", () => {
    expect(compactINR(112800)).toBe("+₹1.13L");
    expect(compactINR(-3150)).toBe("−₹3.1k");
    expect(compactINR(0)).toBe("₹0");
    expect(compactINR(null)).toBe("—");
  });
});

describe("OverviewPage", () => {
  beforeEach(() => {
    vi.spyOn(endpoints, "getOverview").mockResolvedValue(data);
  });

  it("shows the account cards, algo cards, strategy rows, charts and alerts", async () => {
    renderWithProviders(<OverviewPage />);
    expect(await screen.findByText("Portfolio Overview")).toBeTruthy();
    expect(screen.getByText("+₹18.4k")).toBeTruthy();                 // day booked
    expect(screen.getByText("14 of 22 days positive")).toBeTruthy();
    expect(screen.getAllByText("NEP").length).toBeGreaterThan(0);
    expect(screen.getByText("(whole algo)")).toBeTruthy();             // ETF has no breakdown
    expect(screen.getByText("ema_rocket")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("broker positions do not match");
    expect(screen.getByRole("img", { name: /Combined P&L today, now \+₹15.3k at 14:40/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /NEP daily loss limit: 0%/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /NEP drawdown stop: 13%/ })).toBeTruthy();
    expect(screen.getByRole("img", { name: /Share of this month's profit: NEP 95%, ETF Momentum 5%/ })).toBeTruthy();
  });

  it("links the three day cards to the Fleet board", async () => {
    renderWithProviders(<OverviewPage />);
    await screen.findByText("Portfolio Overview");
    const links = screen.getAllByRole("link", { name: /Day P&L \(booked\)|Live P&L \(open\)|Day total/ });
    expect(links).toHaveLength(3);
    links.forEach((l) => expect(l.getAttribute("href")).toBe("/fleet"));
    expect(screen.queryByRole("link", { name: /Month to date/ })).toBeNull();
  });
});
