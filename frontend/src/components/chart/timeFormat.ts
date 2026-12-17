import type { TickMarkFormatter, Time, TimeFormatterFn } from "lightweight-charts";

const TICK_YEAR = 0;
const TICK_MONTH = 1;
const TICK_DAY = 2;
const TICK_TIME_SECONDS = 4;

function resolveTimeZone(timezone: string | null | undefined): string {
  if (!timezone) {
    return "UTC";
  }
  try {
    new Intl.DateTimeFormat("tr-TR", { timeZone: timezone });
    return timezone;
  } catch {
    return "UTC";
  }
}

function zonedParts(epochSeconds: number, timezone: string | null | undefined) {
  const formatter = new Intl.DateTimeFormat("tr-TR", {
    timeZone: resolveTimeZone(timezone),
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
  const parts = formatter.formatToParts(new Date(epochSeconds * 1000));
  const values: Record<string, string> = {};
  for (const part of parts) {
    if (part.type !== "literal") {
      values[part.type] = part.value;
    }
  }
  return {
    year: values.year ?? "",
    month: values.month ?? "",
    day: values.day ?? "",
    hour: values.hour ?? "",
    minute: values.minute ?? "",
    second: values.second ?? "",
  };
}

function formatBusinessDay(day: { year: number; month: number; day: number }): string {
  const mm = String(day.month).padStart(2, "0");
  const dd = String(day.day).padStart(2, "0");
  return `${dd}.${mm}.${day.year}`;
}

/**
 * Format a chart time value in the exchange timezone for the crosshair.
 * Numeric (UTCTimestamp) values are intraday epoch seconds; string/business
 * day values are calendar bars and keep their provider calendar date.
 */
export function formatChartTime(time: Time, timezone: string | null | undefined): string {
  if (typeof time === "number") {
    const parts = zonedParts(time, timezone);
    return `${parts.day}.${parts.month}.${parts.year} ${parts.hour}:${parts.minute}`;
  }
  if (typeof time === "string") {
    return formatIsoDateTime(time) ?? time;
  }
  return formatBusinessDay(time);
}

/** Format a Lightweight Charts axis tick in the exchange timezone. */
export function formatChartTick(
  time: Time,
  tickMarkType: number,
  timezone: string | null | undefined,
): string | null {
  if (typeof time === "number") {
    const parts = zonedParts(time, timezone);
    if (tickMarkType === TICK_YEAR) {
      return parts.year;
    }
    if (tickMarkType === TICK_MONTH) {
      return `${parts.month}/${parts.year}`;
    }
    if (tickMarkType === TICK_DAY) {
      return `${parts.day}.${parts.month}`;
    }
    if (tickMarkType === TICK_TIME_SECONDS) {
      return `${parts.hour}:${parts.minute}:${parts.second}`;
    }
    return `${parts.hour}:${parts.minute}`;
  }
  if (typeof time === "string") {
    if (tickMarkType === TICK_YEAR) {
      return time.slice(0, 4);
    }
    return formatIsoDateTime(time) ?? time;
  }
  return formatBusinessDay(time);
}

/**
 * Build chart localization/timeScale options for the active timeframe.
 * Intraday axes show exchange-local time; calendar views stay date-only.
 */
export function buildChartTimeOptions(
  isIntraday: boolean,
  timezone: string | null | undefined,
) {
  const timeFormatter: TimeFormatterFn<Time> = (time) => formatChartTime(time, timezone);
  const tickMarkFormatter: TickMarkFormatter = (time, tickMarkType) =>
    formatChartTick(time, tickMarkType, timezone);
  return {
    localization: {
      locale: "tr-TR",
      timeFormatter: isIntraday ? timeFormatter : null,
    },
    timeScale: {
      timeVisible: isIntraday,
      secondsVisible: false,
      tickMarkFormatter,
    },
  };
}

/**
 * Format a backend ISO date/timestamp without browser timezone conversion.
 * The provider timestamp already carries the exchange-local wall clock and
 * offset, so slicing its date/time fields preserves the provider's bar time.
 */
export function formatIsoDateTime(iso: string | null | undefined): string | null {
  if (!iso) {
    return null;
  }
  const match = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(iso);
  if (!match) {
    return null;
  }
  const [, year, month, day, hour, minute] = match;
  if (!year || !month || !day) {
    return null;
  }
  const datePart = `${day}.${month}.${year}`;
  if (hour != null && minute != null) {
    return `${datePart} ${hour}:${minute}`;
  }
  return datePart;
}
