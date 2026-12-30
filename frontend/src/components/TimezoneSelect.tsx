import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';

interface TimezoneSelectProps {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  /** A friendly label for "no override / use default". */
  clearLabel?: string;
  allowClear?: boolean;
}

interface ZoneEntry {
  zone: string;
  offset: number;
}

function offsetLabel(offset: number): string {
  const sign = offset >= 0 ? '+' : '−';
  const abs = Math.abs(offset);
  const hours = Math.floor(abs / 60);
  const minutes = abs % 60;
  return `UTC${sign}${hours}${minutes ? `:${String(minutes).padStart(2, '0')}` : ''}`;
}

function zoneEntries(): ZoneEntry[] {
  let zones: string[];
  try {
    zones = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf?.('timeZone') ?? [];
  } catch {
    zones = [];
  }
  if (zones.length === 0) zones = ['UTC'];
  // Chromium's supportedValuesOf('timeZone') omits "UTC", but it is the default timezone and
  // must stay selectable so a user who switched zones can switch back.
  if (!zones.includes('UTC')) zones = ['UTC', ...zones];
  const reference = new Date();
  return zones
    .map((zone) => {
      try {
        const parts = new Intl.DateTimeFormat('en', { timeZone: zone, timeZoneName: 'shortOffset' }).formatToParts(reference);
        const part = parts.find((item) => item.type === 'timeZoneName');
        const match = part?.value.match(/GMT([+-])(\d{1,2})(?::(\d{2}))?/);
        if (!match) return { zone, offset: 0 };
        const sign = match[1] === '-' ? -1 : 1;
        const hours = Number(match[2]);
        const minutes = match[3] ? Number(match[3]) : 0;
        return { zone, offset: sign * (hours * 60 + minutes) };
      } catch {
        return { zone, offset: 0 };
      }
    })
    .sort((a, b) => a.offset - b.offset || a.zone.localeCompare(b.zone));
}

export function TimezoneSelect({ value, onChange, disabled, clearLabel, allowClear = false }: TimezoneSelectProps) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const entries = useMemo(zoneEntries, []);

  const filtered = useMemo(() => {
    const term = search.trim().toLowerCase();
    if (!term) return entries;
    return entries.filter((entry) => entry.zone.toLowerCase().includes(term));
  }, [entries, search]);

  const groups = useMemo(() => {
    const map = new Map<number, ZoneEntry[]>();
    for (const entry of filtered) {
      const list = map.get(entry.offset) ?? [];
      list.push(entry);
      map.set(entry.offset, list);
    }
    return [...map.entries()].sort((a, b) => a[0] - b[0]);
  }, [filtered]);

  return (
    <div>
      <input
        type="search"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        placeholder={t('settings.searchTimezone')}
        className="input mb-2 w-full"
        aria-label={t('settings.searchTimezone')}
        disabled={disabled}
      />
      <select
        value={value}
        onChange={(event) => onChange(event.target.value)}
        className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900 dark:text-slate-100"
        disabled={disabled}
        data-testid="timezone-select"
        aria-label={t('settings.timezone')}
      >
        {allowClear ? <option value="">{clearLabel ?? t('settings.timezone')}</option> : null}
        {groups.map(([offset, zones]) => (
          <optgroup key={offset} label={offsetLabel(offset)}>
            {zones.map((entry) => (
              <option key={entry.zone} value={entry.zone}>
                {entry.zone.replace(/_/g, ' ')}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
    </div>
  );
}
