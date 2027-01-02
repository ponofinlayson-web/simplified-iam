import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Hand, UserPlus } from 'lucide-react';
import { accessProfilesApi, identitiesApi } from '../../api';
import type { AccessProfile, Identity } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Badge, Button, Drawer, EmptyState, Field, Input, Modal, useToast } from '../ui';
import { WhoHasPanel } from '../governance/WhoHasPanel';
import { roleLabel } from '../requests/parts';

interface Holder {
  id: number;
  username: string | null;
  display_name: string | null;
  email: string | null;
  assigned_at: string | null;
}

export function ProfileDetailDrawer({
  profile,
  onClose,
  onChanged,
  onRequest,
}: {
  profile: AccessProfile | null;
  onClose: () => void;
  onChanged: () => void;
  /** Opens the request modal for this profile (hidden when it is not requestable). */
  onRequest?: (profile: AccessProfile) => void;
}) {
  const { toast } = useToast();
  const [holders, setHolders] = useState<Holder[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [assignOpen, setAssignOpen] = useState(false);

  useEffect(() => {
    if (!profile) return;
    setLoading(true);
    setError(null);
    accessProfilesApi
      .holders(profile.id)
      .then(setHolders)
      .catch((err) => setError(errorMessage(err)))
      .finally(() => setLoading(false));
  }, [profile]);

  async function unassign(identityId: number) {
    if (!profile) return;
    try {
      await accessProfilesApi.unassign(profile.id, identityId);
      toast('success', 'Access removed from identity');
      setHolders(await accessProfilesApi.holders(profile.id));
      onChanged();
    } catch (err) {
      toast('error', 'Could not unassign', errorMessage(err));
    }
  }

  return (
    <>
      <Drawer
        open={Boolean(profile)}
        onClose={onClose}
        title={profile?.name ?? ''}
        subtitle={profile?.description || undefined}
        width="max-w-2xl"
      >
        {profile ? (
          <div className="space-y-6">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={profile.is_active ? 'emerald' : 'slate'}>
                {profile.is_active ? 'Active' : 'Inactive'}
              </Badge>
              <Badge tone="slate">{profile.entitlements.length} entitlements</Badge>
              <Badge tone="indigo">{holders.length} holders</Badge>
              {(profile.privileged_via_catalog?.length ?? 0) > 0 ? (
                <Badge tone="rose" title={(profile.privileged_via_catalog ?? []).map((role) => `${role.role_name} (${role.vendor ?? role.vendor_code})`).join(', ')}>
                  Privileged via catalog · {(profile.privileged_via_catalog ?? []).length} role{(profile.privileged_via_catalog ?? []).length === 1 ? '' : 's'}
                </Badge>
              ) : null}
              {profile.requestable === false ? <Badge tone="slate">Not requestable</Badge> : null}
              {profile.approval_route ? (
                <Badge tone="indigo" title={profile.approval_route.map(roleLabel).join(' → ')} testId="profile-route-badge">
                  {profile.approval_route.length === 0 ? 'Empty route' : `Route: ${profile.approval_route.map(roleLabel).join(', ')}`}
                </Badge>
              ) : (
                <Badge tone="indigo">Default route</Badge>
              )}
              <Button
                className="ml-auto"
                icon={<UserPlus className="h-4 w-4" />}
                onClick={() => setAssignOpen(true)}
              >
                Assign
              </Button>
              {onRequest && profile.requestable !== false && profile.is_active ? (
                <Button variant="secondary" icon={<Hand className="h-4 w-4" />} onClick={() => onRequest(profile)} data-testid="drawer-request">
                  Request
                </Button>
              ) : null}
            </div>

            <WhoHasPanel selector={{ access_profile_id: profile.id }} kind="access profile" />

            <section>
              <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">Entitlements</h3>
              <ul className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                {profile.entitlements.map((entitlement) => (
                  <li
                    key={entitlement.id}
                    className="flex items-center justify-between px-3 py-2 text-sm"
                  >
                    <span className="text-slate-800 dark:text-slate-200">{entitlement.name}</span>
                    <span className="flex items-center gap-2">
                      <Badge tone="slate" className="capitalize">
                        {entitlement.entitlement_type.replace('_', ' ')}
                      </Badge>
                      {entitlement.is_privileged ? <Badge tone="rose">Privileged</Badge> : null}
                    </span>
                  </li>
                ))}
              </ul>
            </section>

            <section>
              <h3 className="text-sm font-medium text-slate-700 dark:text-slate-300">Holders</h3>
              {error ? (
                <p className="mt-2 text-sm text-rose-600 dark:text-rose-400">{error}</p>
              ) : loading ? (
                <div className="mt-2 space-y-2">
                  {Array.from({ length: 3 }).map((_, index) => (
                    <div
                      key={index}
                      className="h-10 animate-pulse rounded-lg bg-slate-100 dark:bg-slate-800"
                    />
                  ))}
                </div>
              ) : holders.length === 0 ? (
                <EmptyState
                  icon={<UserPlus className="h-5 w-5" />}
                  title="No holders yet"
                  description="Assign this profile to an identity to grant the whole bundle."
                  action={
                    <Button
                      icon={<UserPlus className="h-4 w-4" />}
                      onClick={() => setAssignOpen(true)}
                    >
                      Assign identity
                    </Button>
                  }
                />
              ) : (
                <ul className="mt-2 divide-y divide-slate-100 rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
                  {holders.map((holder) => (
                    <li
                      key={holder.id}
                      className="flex items-center justify-between gap-3 px-3 py-2 text-sm"
                    >
                      <div className="min-w-0">
                        <Link
                          to={`/identities/${holder.id}`}
                          className="font-medium text-indigo-600 hover:underline dark:text-indigo-400"
                        >
                          {holder.display_name || holder.username || `#${holder.id}`}
                        </Link>
                        {holder.email ? (
                          <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                            {holder.email}
                          </p>
                        ) : null}
                      </div>
                      <Button
                        variant="ghost"
                        className="text-xs text-rose-600 dark:text-rose-400"
                        onClick={() => void unassign(holder.id)}
                      >
                        Remove
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>
        ) : null}
      </Drawer>

      <AssignModal
        open={assignOpen}
        profile={profile}
        onClose={() => setAssignOpen(false)}
        onAssigned={async () => {
          setAssignOpen(false);
          if (profile) setHolders(await accessProfilesApi.holders(profile.id));
          onChanged();
        }}
      />
    </>
  );
}

function AssignModal({
  open,
  profile,
  onClose,
  onAssigned,
}: {
  open: boolean;
  profile: AccessProfile | null;
  onClose: () => void;
  onAssigned: () => void;
}) {
  const { toast } = useToast();
  const [identities, setIdentities] = useState<Identity[]>([]);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<Identity | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setSelected(null);
    setQuery('');
    identitiesApi
      .list({ limit: 200 })
      .then((result) => setIdentities(result.items))
      .catch((err) => toast('error', 'Could not load identities', errorMessage(err)));
  }, [open, toast]);

  const needle = query.trim().toLowerCase();
  const matches = (needle
    ? identities.filter((identity) =>
        [identity.username, identity.display_name, identity.email]
          .filter(Boolean)
          .some((value) => value!.toLowerCase().includes(needle)),
      )
    : identities.slice(0, 8)
  ).slice(0, 8);

  async function assign() {
    if (!profile || !selected) return;
    setSaving(true);
    try {
      await accessProfilesApi.assign(profile.id, selected.id);
      toast(
        'success',
        'Profile assigned',
        `${selected.display_name || selected.username} now holds ${profile.name}.`,
      );
      onAssigned();
    } catch (err) {
      toast('error', 'Could not assign', errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`Assign ${profile?.name ?? 'profile'}`}
      description="Grant every entitlement in the profile to one identity."
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button loading={saving} disabled={!selected} onClick={() => void assign()}>
            Assign
          </Button>
        </>
      }
    >
      <Field label="Identity">
        <Input
          value={selected ? selected.display_name || selected.username : query}
          onChange={(event) => {
            setQuery(event.target.value);
            setSelected(null);
          }}
          placeholder="Search by name, username or email…"
          autoFocus
        />
      </Field>
      <ul className="mt-3 max-h-56 space-y-0.5 overflow-y-auto rounded-lg border border-slate-200 dark:border-slate-800">
        {matches.length === 0 ? (
          <li className="px-3 py-2 text-xs text-slate-500">No matching identities.</li>
        ) : (
          matches.map((identity) => (
            <li key={identity.id}>
              <button
                type="button"
                onClick={() => setSelected(identity)}
                className={`flex w-full items-center justify-between rounded px-3 py-2 text-left text-sm hover:bg-slate-100 dark:hover:bg-slate-800 ${
                  selected?.id === identity.id
                    ? 'bg-indigo-50 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300'
                    : 'text-slate-700 dark:text-slate-300'
                }`}
              >
                <span className="truncate">{identity.display_name || identity.username}</span>
                <span className="ml-2 truncate text-xs text-slate-400">{identity.email}</span>
              </button>
            </li>
          ))
        )}
      </ul>
    </Modal>
  );
}
