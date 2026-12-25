import { useState } from 'react';
import { Link } from 'react-router-dom';
import { BookOpen, ExternalLink, Unlink } from 'lucide-react';
import { catalogApi } from '../../api';
import type { CatalogLinkSummary, CatalogSuggestion, Entitlement } from '../../api/types';
import { useAsync } from '../../hooks/useAsync';
import { PrivilegedExplained } from './CatalogRoleDrawer';
import { Badge, Button, useToast } from '../ui';

/**
 * Catalog card for an entitlement: vendor badge, role name, privileged + basis, description excerpt,
 * "View in catalog", link/unlink and suggestions when unlinked (writes admin-only).
 */
export function EntitlementCatalogCard({ entitlement, canWrite, onChanged }: { entitlement: Entitlement; canWrite: boolean; onChanged: () => void }) {
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);
  const catalog = entitlement.catalog;
  const suggestions = useAsync(() => (catalog || !canWrite ? Promise.resolve([] as CatalogSuggestion[]) : catalogApi.suggest(entitlement.id)), [entitlement.id, catalog?.catalog_role_id, canWrite]);

  const link = async (roleId: number) => {
    setBusy(true);
    try {
      await catalogApi.link(entitlement.id, roleId);
      toast('success', 'Linked to catalog role');
      onChanged();
    } catch (err) {
      toast('error', 'Link failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
    }
  };

  const unlink = async () => {
    setBusy(true);
    try {
      await catalogApi.unlink(entitlement.id);
      toast('success', 'Unlinked', 'The privileged flag is kept; unlinking never downgrades.');
      onChanged();
    } catch (err) {
      toast('error', 'Unlink failed', err instanceof Error ? err.message : 'Unexpected error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-lg border border-sky-200 bg-sky-50 p-3 dark:border-sky-500/30 dark:bg-sky-500/10" aria-label="Catalog role">
      <p className="text-xs font-semibold uppercase tracking-wider text-sky-700 dark:text-sky-300">Vendor role</p>
      {catalog ? (
        <div className="mt-1 space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone="sky">
              {catalog.vendor ?? catalog.vendor_code}
              {catalog.product ? ` · ${catalog.product}` : ''}
            </Badge>
            <Link to={`/catalog?vendor=${catalog.vendor_code}`} className="text-sm font-medium text-slate-800 hover:underline dark:text-slate-100">
              {catalog.role_name}
            </Link>
            <Badge tone={catalog.link_method === 'manual' ? 'violet' : 'slate'}>{catalog.link_method}</Badge>
          </div>
          {catalog.privileged ? <PrivilegedExplained basis={catalog.privileged_basis} detail={catalog.description} /> : <Badge tone="slate">Not privileged</Badge>}
          {catalog.description ? <p className="line-clamp-3 text-sm text-slate-700 dark:text-slate-200">{catalog.description}</p> : null}
          <div className="flex flex-wrap items-center gap-3 text-xs">
            {catalog.source_url ? (
              <a href={catalog.source_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sky-700 hover:underline dark:text-sky-300">
                Vendor documentation <ExternalLink className="h-3 w-3" />
              </a>
            ) : null}
            <Link to={`/catalog?vendor=${catalog.vendor_code}`} className="inline-flex items-center gap-1 text-sky-700 hover:underline dark:text-sky-300">
              <BookOpen className="h-3.5 w-3.5" /> View in catalog
            </Link>
            {canWrite ? (
              <Button variant="ghost" className="!px-2 !py-1 text-xs text-rose-600 dark:text-rose-400" disabled={busy} onClick={() => void unlink()}>
                <Unlink className="h-3.5 w-3.5" /> Unlink
              </Button>
            ) : null}
          </div>
        </div>
      ) : (
        <div className="mt-1 space-y-2">
          <p className="text-sm text-slate-600 dark:text-slate-300">Not linked to a catalog role.</p>
          {canWrite ? (
            suggestions.data && suggestions.data.length > 0 ? (
              <ul className="space-y-1.5">
                {suggestions.data.slice(0, 5).map((item) => (
                  <li key={item.role_id} className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-white/70 px-2.5 py-1.5 text-sm dark:bg-slate-900/40">
                    <div className="min-w-0">
                      <p className="truncate font-medium text-slate-800 dark:text-slate-100">
                        {item.role_name} <span className="font-normal text-slate-500">{item.vendor ?? item.vendor_code}</span>
                      </p>
                      <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                        {item.reason} · {Math.round(item.confidence * 100)}%{item.privileged ? ' · privileged' : ''}
                      </p>
                    </div>
                    <Button variant="secondary" className="!px-2 !py-1 text-xs" disabled={busy} onClick={() => void link(item.role_id)}>
                      Link
                    </Button>
                  </li>
                ))}
              </ul>
            ) : suggestions.loading ? (
              <p className="text-xs text-slate-500">Looking for catalog candidates…</p>
            ) : (
              <p className="text-xs text-slate-500">No catalog suggestions for this entitlement.</p>
            )
          ) : null}
        </div>
      )}
      {entitlement.is_privileged && entitlement.effective_privileged === false ? (
        <p className="mt-2 text-xs text-amber-800 dark:text-amber-300" data-testid="dormant-note">
          Privileged flag dormant: the catalog role that raised it belongs to a disabled vendor. It returns when the vendor is enabled again.
        </p>
      ) : entitlement.is_privileged ? (
        <p className="mt-2 text-xs text-slate-600 dark:text-slate-300">
          {entitlement.privileged_source === 'catalog' ? 'Privileged flag raised by the catalog role.' : 'Privileged flag set manually.'}
        </p>
      ) : null}
      {catalog ? <CatalogLinkSummaryNote catalog={catalog} /> : null}
    </section>
  );
}

function CatalogLinkSummaryNote({ catalog }: { catalog: CatalogLinkSummary }) {
  return <span className="sr-only">Linked catalog role {catalog.role_name}</span>;
}
