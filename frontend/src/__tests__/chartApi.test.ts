import { describe, expect, it } from "vitest";
import { chartDataQueryKey, instrumentTimeframesQueryKey } from "../api/chart";

describe("chart query keys", () => {
  it("separates query caches by instrument, timeframe and limit", () => {
    expect(chartDataQueryKey(1, "1d", 500)).not.toEqual(chartDataQueryKey(1, "1h", 500));
    expect(chartDataQueryKey(1, "1d", 500)).not.toEqual(chartDataQueryKey(2, "1d", 500));
    expect(chartDataQueryKey(1, "1d", 500)).not.toEqual(chartDataQueryKey(1, "1d", 100));
    expect(chartDataQueryKey(1, "1d", 500)).toEqual(["chart-data", 1, "1d", 500]);
  });

  it("separates timeframe metadata caches by instrument", () => {
    expect(instrumentTimeframesQueryKey(1)).toEqual(["instrument-timeframes", 1]);
    expect(instrumentTimeframesQueryKey(1)).not.toEqual(instrumentTimeframesQueryKey(2));
    expect(instrumentTimeframesQueryKey(1)).not.toEqual(chartDataQueryKey(1, "1d", 500));
  });
});
