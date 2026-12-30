import { useState } from 'react';
import { Link } from 'react-router-dom';
import { lifecycleApi, sourcesApi } from '../api';
import type { LifecycleEvent } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { Badge, Card, DataTable, Select } from '../components/ui';
import type { Column } from '../components/ui';
import type { BadgeTone } from '../components/ui';
import { formatDateTime } from '../utils/format';

const EVENT_LABEL: Record<string, string> = {
  joiner: 'Joiner',
  mover: 'Mover',
  leaver: 'Leaver',
  access_granted: 'Access granted',
  access_removed: 'Access removed',
};

const EVENT_TONE: Record<string, BadgeTone> = {
  joiner: 'emerald',
  mover: 'indigo',
  leaver: 'rose',
  access_granted: 'sky',
  access_removed: 'amber',
};

export function LifecycleEvents() {
  const [eventType, setEventType] = useState('');
  const [sourceId, setSourceId] = useState('');

  const sources = useAsync(() => sourcesApi.list({ limit: 200 }), []);

  const list = useAsync(
    () =>
      lifecycleApi.events({
        event_type: eventType || undefined,
        source_id: sourceId === '' ? undefined : Number(sourceId),
        limit: 200,
      }),
    [eventType, sourceId],
  );

  const columns: Column<LifecycleEvent>[] = [
    {
      key: 'when',
      header: 'When',
      sortValue: (row) => row.occurred_at ?? '',
      render: (row) => (row.occurred_at ? formatDateTime(row.occurred_at) : '—'),
    },
    {
      key: 'type',
      header: 'Event',
      sortValue: (row) => row.event_type,
      render: (row) => <Badge tone={EVENT_TONE[row.event_type] ?? 'slate'}>{EVENT_LABEL[row.event_type] ?? row.event_type}</Badge>,
    },
    {
      key: 'identity',
      header: 'Identity',
      sortValue: (row) => row.identity_name ?? row.username ?? '',
      render: (row) => (
        <Link to={`/identities/${row.identity_id}`} className="link">
          {row.identity_name ?? row.username ?? `#${row.identity_id}`}
        </Link>
      ),
    },
    {
      key: 'source',
      header: 'Source',
      sortValue: (row) => row.source_name ?? '',
      render: (row) =>
        row.source_name ? (
          <Link to={`/sources/${row.source_id}`} className="link">
            {row.source_name}
          </Link>
        ) : (
          '—'
        ),
    },
    {
      key: 'privileged',
      header: 'Privileged',
      sortValue: (row) => (row.privileged ? 1 : 0),
      render: (row) => (row.privileged ? <Badge tone="rose">Privileged</Badge> : '—'),
    },
  ];

  return (
    <div className="space-y-5 animate-fade-in">
      <div>
        <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Lifecycle events</h2>
        <p className="text-sm text-slate-500 dark:text-slate-400">
          Joiner, mover, leaver and access changes derived from source sync diffs.
        </p>
      </div>

      <Card>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="label">Event type</label>
            <Select value={eventType} onChange={(event) => setEventType(event.target.value)} aria-label="Event type">
              <option value="">All types</option>
              {Object.entries(EVENT_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </div>
          <div>
            <label className="label">Source</label>
            <Select value={sourceId} onChange={(event) => setSourceId(event.target.value)} aria-label="Source">
              <option value="">All sources</option>
              {(sources.data?.items ?? []).map((source) => (
                <option key={source.id} value={source.id}>
                  {source.name}
                </option>
              ))}
            </Select>
          </div>
        </div>
      </Card>

      <div data-testid="lifecycle-events-list">
        <DataTable
          columns={columns}
          rows={list.data?.items ?? []}
          loading={list.loading}
          rowKey={(row) => row.id}
          emptyTitle="No lifecycle events match"
          emptyDescription="Events appear after a source sync changes an identity's state or access."
        />
      </div>
    </div>
  );
}
