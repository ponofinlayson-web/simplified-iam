import type { WebApiAuth, WebApiConfig } from '../../api/types';
import { Card } from '../../components/ui';

const AUTH_LABELS: Record<WebApiAuth['type'], string> = {
  none: 'None',
  basic: 'Basic',
  bearer: 'Bearer token',
  api_key: 'API key header',
  oauth2_client_credentials: 'OAuth2 client credentials',
};

/** Read-only summary of a Web API source's connector configuration. */
export function WebApiConfigCard({
  config,
  hasSecret,
}: {
  config: WebApiConfig;
  hasSecret: boolean;
}) {
  const pagination = config.pagination;
  const entitlements = config.entitlements;
  const accounts = config.accounts;
  const auth = config.auth;

  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: 'Base URL', value: config.base_url, mono: true },
    {
      label: 'Accounts',
      value: `${accounts.method ?? 'GET'} ${accounts.endpoint}`,
      mono: true,
    },
    {
      label: 'Record path',
      value: accounts.record_path || '(whole payload)',
      mono: true,
    },
    { label: 'Authentication', value: AUTH_LABELS[auth.type] },
    { label: 'Pagination', value: pagination?.type === 'none' || !pagination ? 'single page' : pagination.type.replace('_', ' ') },
    { label: 'Timeout', value: `${config.timeout_seconds ?? 20}s` },
    { label: 'Max pages', value: String(config.max_pages ?? 200) },
  ];
  if (pagination?.type === 'limit_offset') {
    rows.push({
      label: 'Paging params',
      value: `${pagination.limit_param ?? 'limit'} + ${pagination.offset_param ?? 'offset'} (${pagination.offset_unit ?? 'records'})`,
      mono: true,
    });
  } else if (pagination?.type === 'cursor') {
    rows.push({
      label: 'Paging params',
      value: `${pagination.cursor_param ?? 'cursor'} ← ${pagination.cursor_path ?? ''}`,
      mono: true,
    });
  } else if (pagination?.type === 'next_link') {
    rows.push({
      label: 'Next link',
      value: pagination.next_link_path ?? '',
      mono: true,
    });
  }
  if (entitlements) {
    rows.push({
      label: 'Entitlements',
      value:
        `${entitlements.field}` +
        (entitlements.mode === 'endpoint' ? ` + catalog ${entitlements.endpoint}` : '') +
        ` (${entitlements.type ?? 'role'})`,
      mono: true,
    });
  }
  rows.push({ label: 'Secret', value: hasSecret ? '•••••••• (stored, write-only)' : 'not set' });

  const mappedFields = Object.entries(accounts.field_map ?? {}).filter(([, path]) => path);

  return (
    <Card title="Web API" description="How this source calls the API and maps its records">
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
        {rows.map((row) => (
          <div key={row.label}>
            <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{row.label}</dt>
            <dd className={`mt-0.5 break-all text-slate-800 dark:text-slate-200 ${row.mono ? 'font-mono text-xs' : ''}`}>
              {row.value || '—'}
            </dd>
          </div>
        ))}
      </dl>
      {mappedFields.length > 0 ? (
        <div className="mt-4">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-400">Field map</p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {mappedFields.map(([target, path]) => (
              <span
                key={target}
                className="rounded border border-slate-200 px-2 py-1 font-mono text-xs text-slate-700 dark:border-slate-800 dark:text-slate-300"
              >
                {target} ← {path}
              </span>
            ))}
          </div>
        </div>
      ) : null}
    </Card>
  );
}
