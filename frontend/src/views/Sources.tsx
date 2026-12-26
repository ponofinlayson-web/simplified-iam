import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Cloud, Database, FileSpreadsheet, Fingerprint, Globe, LayoutGrid, List, Network, Plus } from 'lucide-react';
import { sourcesApi } from '../api';
import type { Source } from '../api/types';
import { EntraBadge } from '../components/entra/EntraConnection';
import { ldapStateFromConfig, LdapEncryptionBadge } from '../components/ldap/LdapConnection';
import { useAsync } from '../hooks/useAsync';
import { Badge, Button, DataTable, EmptyState, PageSkeleton } from '../components/ui';
import type { Column } from '../components/ui';

function sourceStatus(source: Source): { label: string; tone: 'slate' | 'emerald' | 'rose' | 'amber' } {
  if (!source.last_sync_at) return { label: 'Never synced', tone: 'slate' };
  if (!source.is_active) return { label: 'Inactive', tone: 'amber' };
  return { label: 'OK', tone: 'emerald' };
}

function TypeIcon({ type }: { type: string }) {
  const icon =
    type === 'delimited_file'
      ? FileSpreadsheet
      : type === 'ldap'
        ? Network
        : type === 'entra'
          ? Globe
          : type === 'scim'
            ? Fingerprint
            : type === 'google_workspace'
              ? Cloud
              : Database;
  return (
    <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400">
      {(() => {
        const Icon = icon;
        return <Icon className="h-5 w-5" />;
      })()}
    </div>
  );
}

function LdapBadge({ source }: { source: Source }) {
  if (source.source_type !== 'ldap') return null;
  return <LdapEncryptionBadge encryption={ldapStateFromConfig(source.connector_config as Record<string, unknown>).encryption} />;
}

const COLUMNS: Column<Source>[] = [
  {
    key: 'name',
    header: 'Name',
    sortValue: (row) => row.name,
    render: (row) => (
      <div className="flex items-center gap-3">
        <TypeIcon type={row.source_type} />
        <div>
          <Link to={`/sources/${row.id}`} className="font-medium text-slate-900 hover:text-indigo-600 dark:text-slate-100 dark:hover:text-indigo-400">
            {row.name}
          </Link>
          {row.description ? <p className="truncate text-xs text-slate-500 dark:text-slate-400">{row.description}</p> : null}
        </div>
      </div>
    ),
  },
  {
    key: 'type',
    header: 'Type',
    sortValue: (row) => row.source_type,
    render: (row) => <span className="capitalize">{row.source_type.replace('google_workspace', 'Google Workspace').replace('_', ' ')}</span>,
  },
  {
    key: 'encryption',
    header: 'Encryption',
    render: (row) =>
      row.source_type === 'ldap' ? (
        <LdapBadge source={row} />
      ) : row.source_type === 'entra' ? (
        <EntraBadge source={row} />
      ) : (
        <span className="text-slate-400">—</span>
      ),
  },
  {
    key: 'status',
    header: 'Status',
    render: (row) => {
      const status = sourceStatus(row);
      return (
        <Badge tone={status.tone} dot>
          {status.label}
        </Badge>
      );
    },
  },
  { key: 'accounts', header: 'Accounts', sortValue: (row) => row.account_count, render: (row) => row.account_count },
  { key: 'entitlements', header: 'Entitlements', sortValue: (row) => row.entitlement_count, render: (row) => row.entitlement_count },
  {
    key: 'schedule',
    header: 'Schedule',
    sortValue: (row) => row.sync_interval_minutes ?? -1,
    render: (row) => (row.sync_interval_minutes ? `Every ${row.sync_interval_minutes} min` : <span className="text-slate-400">Manual</span>),
  },
];

export function Sources() {
  const navigate = useNavigate();
  const [view, setView] = useState<'cards' | 'table'>('cards');
  const { data, loading } = useAsync(() => sourcesApi.list({ limit: 200 }), []);
  const [query, setQuery] = useState('');
  const items = (data?.items ?? []).filter((item) =>
    query ? `${item.name} ${item.description ?? ''}`.toLowerCase().includes(query.toLowerCase()) : true,
  );

  return (
    <div className="space-y-5 animate-fade-in">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-50">Sources</h2>
          <p className="text-sm text-slate-500 dark:text-slate-400">Connectors that feed accounts, entitlements and identities.</p>
        </div>
        <div className="flex items-center gap-2">
          <input
            type="search"
            placeholder="Filter sources…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="input w-56"
            aria-label="Filter sources"
          />
          <div className="flex rounded-lg border border-slate-300 p-0.5 dark:border-slate-700">
            {(['cards', 'table'] as const).map((mode) => (
              <button
                key={mode}
                type="button"
                onClick={() => setView(mode)}
                className={`rounded-md px-2.5 py-1.5 ${
                  view === mode ? 'bg-indigo-600 text-white' : 'text-slate-500 hover:text-slate-700 dark:hover:text-slate-200'
                }`}
                aria-label={mode === 'cards' ? 'Card view' : 'Table view'}
              >
                {mode === 'cards' ? <LayoutGrid className="h-4 w-4" /> : <List className="h-4 w-4" />}
              </button>
            ))}
          </div>
          <Button icon={<Plus className="h-4 w-4" />} onClick={() => navigate('/sources/new')}>
            New source
          </Button>
        </div>
      </div>

      {loading ? (
        <PageSkeleton />
      ) : items.length === 0 ? (
        <EmptyState
          icon={<Database className="h-5 w-5" />}
          title={query ? 'No sources match your filter' : 'No sources yet'}
          description={
            query
              ? 'Try a different search.'
              : 'Create a file source and upload a CSV to start aggregating accounts into identities.'
          }
          action={
            query ? undefined : (
              <Button icon={<Plus className="h-4 w-4" />} onClick={() => navigate('/sources/new')}>
                Create your first source
              </Button>
            )
          }
        />
      ) : view === 'cards' ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((source) => {
            const status = sourceStatus(source);
            return (
              <Link key={source.id} to={`/sources/${source.id}`} className="card group p-5 transition-shadow hover:shadow-pop">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-3">
                    <TypeIcon type={source.source_type} />
                    <div className="min-w-0">
                      <h3 className="truncate font-semibold text-slate-900 group-hover:text-indigo-600 dark:text-slate-50 dark:group-hover:text-indigo-400">
                        {source.name}
                      </h3>
                      <p className="text-xs capitalize text-slate-500 dark:text-slate-400">
                        {source.source_type.replace('_', ' ')}
                        {source.is_authoritative ? ' · authoritative' : ''}
                      </p>
                    </div>
                  </div>
                  <Badge tone={status.tone} dot>
                    {status.label}
                  </Badge>
                </div>
                {source.description ? <p className="mt-3 line-clamp-2 text-sm text-slate-500 dark:text-slate-400">{source.description}</p> : null}
                {source.source_type === 'ldap' ? (
                  <div className="mt-3">
                    <LdapBadge source={source} />
                  </div>
                ) : null}
                <dl className="mt-4 grid grid-cols-3 gap-2 border-t border-slate-200 pt-4 text-sm dark:border-slate-800">
                  <div>
                    <dt className="text-xs text-slate-500 dark:text-slate-400">Accounts</dt>
                    <dd className="font-medium text-slate-900 dark:text-slate-100">{source.account_count}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500 dark:text-slate-400">Entitlements</dt>
                    <dd className="font-medium text-slate-900 dark:text-slate-100">{source.entitlement_count}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-slate-500 dark:text-slate-400">Schedule</dt>
                    <dd className="font-medium text-slate-900 dark:text-slate-100">
                      {source.sync_interval_minutes ? `${source.sync_interval_minutes} min` : 'Manual'}
                    </dd>
                  </div>
                </dl>
              </Link>
            );
          })}
        </div>
      ) : (
        <DataTable columns={COLUMNS} rows={items} rowKey={(row) => row.id} onRowClick={(row) => navigate(`/sources/${row.id}`)} />
      )}
    </div>
  );
}
