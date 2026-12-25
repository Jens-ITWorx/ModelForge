/** Dutch (Belgian) formatting for every date, time and number the console shows. */
const LOCALE = "nl-BE";
const TIME_ZONE = "Europe/Brussels";

const timeFormat = new Intl.DateTimeFormat(LOCALE, { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TIME_ZONE });
const dateTimeFormat = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TIME_ZONE });
const dateTimeYearFormat = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: TIME_ZONE });
const dateFormat = new Intl.DateTimeFormat(LOCALE, { day: "numeric", month: "short", year: "numeric", timeZone: TIME_ZONE });
const yearFormat = new Intl.DateTimeFormat(LOCALE, { year: "numeric", timeZone: TIME_ZONE });
const numberFormat = new Intl.NumberFormat(LOCALE);

function parse(value: string | number | Date | null | undefined): Date | null {
  if (value === null || value === undefined) return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isFinite(date.getTime()) ? date : null;
}

export function formatTime(value: string | number | Date | null | undefined): string {
  const date = parse(value);
  return date ? timeFormat.format(date) : "onbekend";
}

/** "11 dec. 14:32"; the year is added only when it is not the current year. */
export function formatDateTime(value: string | number | Date | null | undefined): string {
  const date = parse(value);
  if (!date) return "onbekend";
  return yearFormat.format(date) === yearFormat.format(new Date()) ? dateTimeFormat.format(date) : dateTimeYearFormat.format(date);
}

export function formatDate(value: string | number | Date | null | undefined): string {
  const date = parse(value);
  return date ? dateFormat.format(date) : "onbekend";
}

export function formatNumber(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) ? numberFormat.format(value) : "—";
}

/** "zojuist", "4 min geleden", "2 u geleden", else the date and time. */
export function formatRelative(value: string | number | Date | null | undefined, now = Date.now()): string {
  const date = parse(value);
  if (!date) return "onbekend";
  const seconds = Math.round((now - date.getTime()) / 1000);
  if (seconds < 0) return formatDateTime(date);
  if (seconds < 45) return "zojuist";
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min geleden`;
  if (seconds < 6 * 3600) return `${Math.round(seconds / 3600)} u geleden`;
  return formatDateTime(date);
}

export function formatGiB(bytes: number | null | undefined): string {
  if (typeof bytes !== "number" || !Number.isFinite(bytes) || bytes < 0) return "—";
  return `${new Intl.NumberFormat(LOCALE, { maximumFractionDigits: bytes >= 10 * 1024 ** 3 ? 1 : 2 }).format(bytes / 1024 ** 3)} GiB`;
}

/** A decimal with a fixed number of digits, so columns of figures line up. */
export function formatDecimal(value: number, digits: number): string {
  return new Intl.NumberFormat(LOCALE, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);
}
