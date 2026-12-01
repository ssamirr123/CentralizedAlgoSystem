import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { PnlCalendar } from "./PnlCalendar";
import { presetRange, rangeError, weekdayGrid } from "@/lib/pnlCalendar";
import { formatINR } from "@/lib/format";

const entries = [
  { date: "2026-11-30", pnl: -900, trade_count: 4 },
  { date: "2026-11-02", pnl: 300, trade_count: 2 },
  { date: "2026-09-01", pnl: 1000, trade_count: 1 },
  { date: "2026-08-31", pnl: 5000, trade_count: 1 },
];

describe("pnlCalendar maths", () => {
  it("builds the preset windows, including paging back", () => {
    expect(presetRange("3m", "2026-11-30")).toEqual({ start: "2026-09-01", end: "2026-11-30" });
    expect(presetRange("3m", "2026-11-30", -1)).toEqual({ start: "2026-06-01", end: "2026-08-31" });
    expect(presetRange("week", "2026-12-01")).toEqual({ start: "2026-11-25", end: "2026-12-01" });
    expect(presetRange("year", "2026-12-01")).toEqual({ start: "2026-01-01", end: "2026-12-01" });
    expect(presetRange("month", "2026-12-01", -1)).toEqual({ start: "2026-11-01", end: "2026-11-30" });
  });

  it("lays a month out Monday to Friday", () => {
    const sep = weekdayGrid("2026-09-01");
    expect(sep[0]).toEqual([null, "2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"]);
    expect(sep.at(-1)).toEqual(["2026-09-28", "2026-09-29", "2026-09-30", null, null]);
  });
});

describe("PnlCalendar", () => {
  it("totals only the selected range and pages to the previous one", () => {
    const { container } = render(<PnlCalendar entries={entries} today="2026-11-30" name="a_s" />);
    expect(screen.getByTestId("pnl-range").textContent).toBe("01 Sep 2026 - 30 Nov 2026");
    expect(screen.getByTestId("pnl-realized").textContent).toBe(formatINR(400));
    expect(container.querySelector('[data-date="2026-11-30"]')?.className).toContain("loss l3");
    expect(screen.getByRole("button", { name: "Next period" })).toHaveProperty("disabled", true);

    fireEvent.click(screen.getByRole("button", { name: "Previous period" }));
    expect(screen.getByTestId("pnl-realized").textContent).toBe(formatINR(5000));
  });

  it("ignores a half-typed or reversed custom date", () => {
    const { container } = render(<PnlCalendar entries={entries} today="2026-11-30" name="a_s" />);
    fireEvent.click(screen.getByRole("button", { name: "Custom" }));
    for (const bad of ["0202-09-01", "2027-01-01", ""]) {
      fireEvent.change(screen.getByLabelText("From"), { target: { value: bad } });
      expect(screen.getByRole("alert")).toBeTruthy();
      expect(container.querySelectorAll(".pnl-month")).toHaveLength(9);
      expect(screen.getByTestId("pnl-range").textContent).toBe("01 Sep 2026 - 30 Nov 2026");
    }
    fireEvent.change(screen.getByLabelText("From"), { target: { value: "2026-11-01" } });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByTestId("pnl-realized").textContent).toBe(formatINR(-600));
  });

  it("limits a custom range to five years", () => {
    expect(rangeError({ start: "2021-12-01", end: "2026-11-30" })).toBeNull();
    expect(rangeError({ start: "2021-11-30", end: "2026-11-30" })).toMatch(/5 years/);
  });

  it("hides the previous strategy's figures while the next one loads", () => {
    const { container } = render(<PnlCalendar entries={entries} today="2026-11-30" name="b_s" loading />);
    expect(screen.getByTestId("pnl-realized").textContent).toBe("Loading…");
    expect(container.querySelectorAll("[data-date].gain, [data-date].loss")).toHaveLength(0);
    expect(screen.getByRole("button", { name: "Download P/L statement" })).toHaveProperty("disabled", true);
  });

  it("shows that day's P&L on hover and hides it on leaving", () => {
    const { container } = render(<PnlCalendar entries={entries} today="2026-11-30" name="a_s" />);
    const dot = (day: string) => container.querySelector(`[data-date="${day}"]`) as HTMLElement;

    fireEvent.mouseEnter(dot("2026-11-30"));
    const card = screen.getByRole("tooltip");
    expect(card.textContent).toContain("30 Nov 2026");
    expect(card.textContent).toContain(formatINR(-900));
    expect(card.textContent).toContain("4 trades");
    fireEvent.mouseLeave(dot("2026-11-30"));
    expect(screen.queryByRole("tooltip")).toBeNull();

    fireEvent.focus(dot("2026-09-01"));
    expect(screen.getByRole("tooltip").textContent).toContain("1 trade");
    fireEvent.scroll(window);
    expect(screen.queryByRole("tooltip")).toBeNull();

    fireEvent.click(dot("2026-11-03"));
    expect(screen.getByRole("tooltip").textContent).toContain("No P&L recorded");
  });

  it("renders with no history", () => {
    render(<PnlCalendar entries={[]} today="2026-11-30" name="a_s" />);
    expect(screen.getByTestId("pnl-realized").textContent).toBe(formatINR(0));
  });
});
