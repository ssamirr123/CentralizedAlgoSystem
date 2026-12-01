import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { PnlCalendar } from "./PnlCalendar";
import { presetRange, weekdayGrid } from "@/lib/pnlCalendar";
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

  it("renders with no history", () => {
    render(<PnlCalendar entries={[]} today="2026-11-30" name="a_s" />);
    expect(screen.getByTestId("pnl-realized").textContent).toBe(formatINR(0));
  });
});
