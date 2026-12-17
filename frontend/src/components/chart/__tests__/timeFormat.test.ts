import type { UTCTimestamp } from "lightweight-charts";
import { describe, expect, it } from "vitest";
import {
  buildChartTimeOptions,
  formatChartTick,
  formatChartTime,
  formatIsoDateTime,
} from "../timeFormat";

describe("chart time formatting", () => {
  it("keeps provider-local ISO wall-clock time when formatting metadata", () => {
    expect(formatIsoDateTime("2024-01-03T09:30:00-05:00")).toBe("03.01.2024 09:30");
    expect(formatIsoDateTime("2024-01-03T09:30:00+00:00")).toBe("03.01.2024 09:30");
    expect(formatIsoDateTime("2024-01-03")).toBe("03.01.2024");
    expect(formatIsoDateTime(null)).toBeNull();
  });

  it("formats intraday epoch seconds in the exchange timezone", () => {
    const newYorkOpen = Math.floor(Date.parse("2024-01-03T14:30:00Z") / 1000) as UTCTimestamp;
    const newYorkClose = Math.floor(Date.parse("2024-01-03T21:00:00Z") / 1000) as UTCTimestamp;

    expect(formatChartTime(newYorkOpen, "America/New_York")).toBe("03.01.2024 09:30");
    expect(formatChartTime(newYorkOpen, "Europe/London")).toBe("03.01.2024 14:30");
    expect(formatChartTick(newYorkOpen, 3, "America/New_York")).toBe("09:30");
    expect(formatChartTick(newYorkClose, 2, "America/New_York")).toBe("03.01");
  });

  it("formats calendar bars without timezone shifting", () => {
    expect(formatChartTime({ year: 2024, month: 1, day: 3 }, "America/New_York")).toBe(
      "03.01.2024",
    );
    expect(formatChartTick({ year: 2024, month: 1, day: 3 }, 1, "America/New_York")).toBe(
      "03.01.2024",
    );
    expect(formatChartTick("2024-01-03", 2, "America/New_York")).toBe("03.01.2024");
    expect(formatChartTick("2024-01-03", 0, "America/New_York")).toBe("2024");
  });

  it("enables visible time axis and formatter only for intraday charts", () => {
    const intraday = buildChartTimeOptions(true, "America/New_York");
    const daily = buildChartTimeOptions(false, "America/New_York");

    expect(intraday.timeScale.timeVisible).toBe(true);
    expect(intraday.localization.timeFormatter).not.toBeNull();
    expect(daily.timeScale.timeVisible).toBe(false);
    expect(daily.localization.timeFormatter).toBeNull();
  });
});
