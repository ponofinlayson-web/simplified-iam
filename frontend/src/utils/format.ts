/**
 * Shared date/time/number formatting helpers. Every timestamp in the UI goes through
 * ``formatDateTime`` so it renders in the user's IANA time zone (UTC storage, per-user display).
 * Nothing may call ``.toLocaleString()`` / ``.toLocaleDateString()`` directly any more.
 */

export type Zone = string | null | undefined;

// The active user's zone/locale, kept in sync by AuthContext. Formatting helpers fall back to
// these when the caller does not pass an explicit override, so every timestamp in the UI renders
// in the user's zone without threading props through the tree.
let currentZone: string = 'UTC';
let currentLocale: string = 'en';

export function setFormatLocaleContext({ zone, locale }: { zone?: string | null; locale?: string | null }): void {
  currentZone = zone || 'UTC';
  currentLocale = locale || 'en';
}

function optionsFor(zone: Zone): Intl.DateTimeFormatOptions {
  return {
    timeZone: zone || 'UTC',
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  };
}

/** "12 Feb 2026, 14:05" in the given zone (or the user's zone when none). */
export function formatDateTime(value: string | Date | null | undefined, zone?: Zone, locale?: string): string {
  if (!value) return '—';
  const date = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return '—';
  const effectiveZone = zone ?? currentZone;
  const effectiveLocale = locale || currentLocale;
  try {
    return new Intl.DateTimeFormat(effectiveLocale, optionsFor(effectiveZone)).format(date);
  } catch {
    return new Intl.DateTimeFormat('en', optionsFor('UTC')).format(date);
  }
}

/** "12 Feb 2026" — date only, no time. */
export function formatDate(value: string | Date | null | undefined, zone?: Zone, locale?: string): string {
  if (!value) return '—';
  const date = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return '—';
  const effectiveZone = zone ?? currentZone;
  const effectiveLocale = locale || currentLocale;
  try {
    return new Intl.DateTimeFormat(effectiveLocale, {
      timeZone: effectiveZone,
      year: 'numeric',
      month: 'short',
      day: 'numeric',
    }).format(date);
  } catch {
    return new Intl.DateTimeFormat('en', { timeZone: 'UTC', year: 'numeric', month: 'short', day: 'numeric' }).format(date);
  }
}

/** "14:05" — time only, no date. */
export function formatTime(value: string | Date | null | undefined, zone?: Zone, locale?: string): string {
  if (!value) return '—';
  const date = typeof value === 'string' ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return '—';
  const effectiveZone = zone ?? currentZone;
  const effectiveLocale = locale || currentLocale;
  try {
    return new Intl.DateTimeFormat(effectiveLocale, {
      timeZone: effectiveZone,
      hour: '2-digit',
      minute: '2-digit',
    }).format(date);
  } catch {
    return new Intl.DateTimeFormat('en', { timeZone: 'UTC', hour: '2-digit', minute: '2-digit' }).format(date);
  }
}

/** Compact number ("12.3k") following the locale. */
export function formatNumber(value: number | null | undefined, locale?: string): string {
  if (value === null || value === undefined) return '—';
  return new Intl.NumberFormat(locale || 'en', { notation: 'compact', maximumFractionDigits: 1 }).format(value);
}

/** The time-zone name the UI should use for the current user (fallback "UTC"). */
export function resolveZone(timezone: string | null | undefined, defaultZone?: string | null): string {
  return timezone || defaultZone || 'UTC';
}
