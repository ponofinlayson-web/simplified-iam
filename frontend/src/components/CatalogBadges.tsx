import type { CatalogLinkSummary } from '../api/types';
import { PrivilegedExplained } from './catalog/CatalogRoleDrawer';

/** The catalog role attached to an entitlement: vendor badge + role name + explained flag. */
export function CatalogRoleChip({ catalog, className = '' }: { catalog: CatalogLinkSummary; className?: string }) {
  return (
    <span className={`inline-flex flex-wrap items-center gap-1.5 ${className}`} data-testid="catalog-role-chip">
      <span className="rounded-md bg-sky-50 px-2 py-0.5 text-xs font-medium text-sky-700 ring-1 ring-inset ring-sky-200 dark:bg-sky-500/10 dark:text-sky-300 dark:ring-sky-500/30">
        {catalog.vendor ?? catalog.vendor_code}
        {catalog.product ? ` · ${catalog.product}` : ''}
      </span>
      <span className="text-sm text-slate-700 dark:text-slate-200">{catalog.role_name}</span>
      {catalog.privileged ? (
        <PrivilegedExplained basis={catalog.privileged_basis} detail={catalog.description} />
      ) : (
        <span className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-600 ring-1 ring-inset ring-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:ring-slate-700">
          Not privileged
        </span>
      )}
    </span>
  );
}
