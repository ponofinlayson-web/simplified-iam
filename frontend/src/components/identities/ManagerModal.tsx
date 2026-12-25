import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Lock, Unlock } from 'lucide-react';
import { identitiesApi } from '../../api';
import type { Identity } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Badge, Button, Field, Input, Modal, useToast } from '../ui';

interface Props {
  identity: Identity | null;
  open: boolean;
  onClose: () => void;
  onSaved: (identity: Identity) => void;
}

/** A username that is already an address (alice@contoso.example) is shown as is. */
function handleOf(username: string): string {
  return /^[^@\s]+@[^@\s]+$/.test(username) ? username : `@${username}`;
}

/**
 * Manual manager with an explicit lock. A locked manager is never overwritten by sync;
 * unlocking returns the identity to the authoritative (precedence) value on the next sync.
 */
export function ManagerModal({ identity, open, onClose, onSaved }: Props) {
  const { toast } = useToast();
  const [identities, setIdentities] = useState<Identity[]>([]);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<number | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !identity) return;
    setSelected(identity.manager_identity_id);
    setQuery('');
    setError(null);
    identitiesApi
      .list({ limit: 200 })
      .then((list) => setIdentities(list.items))
      .catch(() => setIdentities([]));
  }, [open, identity]);

  const options = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return identities
      .filter((row) => row.id !== identity?.id)
      .filter((row) => {
        if (!needle) return true;
        return (
          row.username.toLowerCase().includes(needle) ||
          (row.display_name ?? '').toLowerCase().includes(needle) ||
          (row.email ?? '').toLowerCase().includes(needle)
        );
      })
      .slice(0, 12);
  }, [identities, query, identity?.id]);

  if (!identity) return null;

  const save = async (locked: boolean) => {
    setSaving(true);
    setError(null);
    try {
      const updated = await identitiesApi.setManager(identity.id, selected, locked);
      onSaved(updated);
      toast('success', locked ? 'Manager locked' : 'Manager unlocked', locked ? 'Sync will keep this manager.' : 'Sync may replace this manager from the authoritative source.');
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const current = identities.find((row) => row.id === identity.manager_identity_id);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Manager"
      description={`${identity.display_name ?? identity.username} · ${
        identity.attribute_source_name ? `attributes from ${identity.attribute_source_name}` : 'no authoritative source'
      }`}
      footer={
        <>
          {error ? <span className="mr-auto text-sm text-rose-600 dark:text-rose-400">{error}</span> : null}
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          {identity.manager_locked ? (
            <Button
              variant="secondary"
              onClick={() => void save(false)}
              loading={saving}
              disabled={!identity.manager_identity_id}
              icon={<Unlock className="h-4 w-4" />}
              data-testid="manager-unlock"
            >
              Unlock (use authoritative)
            </Button>
          ) : null}
          <Button onClick={() => void save(true)} loading={saving} disabled={selected === null} icon={<Lock className="h-4 w-4" />} data-testid="manager-save">
            Save and lock
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
          {identity.manager_locked ? (
            <Badge tone="amber" testId="manager-locked-badge">
              <Lock className="mr-1 h-3 w-3" /> Locked — sync keeps this manager
            </Badge>
          ) : identity.manager_identity_id ? (
            <Badge tone="indigo" testId="manager-locked-badge">
              <Unlock className="mr-1 h-3 w-3" /> Authoritative — sync may replace it
            </Badge>
          ) : (
            <Badge tone="slate" testId="manager-locked-badge">
              No manager
            </Badge>
          )}
        </div>
        <div className="text-sm text-slate-600 dark:text-slate-300">
          Current:{' '}
          {current ? (
            <Link to={`/identities/${current.id}`} className="font-medium text-indigo-600 hover:underline dark:text-indigo-400" onClick={onClose}>
              {current.display_name ?? current.username}
            </Link>
          ) : (
            <span className="text-slate-400">none</span>
          )}
        </div>
        <Field label="Search identities" hint="Pick a manager, then save and lock so sync keeps it.">
          <Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Name, username or email" autoFocus />
        </Field>
        <ul className="max-h-56 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
          {options.length === 0 ? (
            <li className="px-3 py-2 text-sm text-slate-400">No matches.</li>
          ) : (
            options.map((row) => (
              <li key={row.id}>
                <button
                  type="button"
                  onClick={() => setSelected(row.id)}
                  className={`flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-slate-50 dark:hover:bg-slate-800 ${
                    selected === row.id ? 'bg-indigo-50 dark:bg-indigo-500/10' : ''
                  }`}
                  data-testid="manager-option"
                >
                  <span className="font-medium text-slate-800 dark:text-slate-100">{row.display_name ?? row.username}</span>
                  <span className="text-xs text-slate-400">
                    {[row.title ?? row.department, handleOf(row.username)].filter(Boolean).join(' · ')}
                  </span>
                </button>
              </li>
            ))
          )}
        </ul>
        {selected !== null ? (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Selected:{' '}
            {(() => {
              const row = identities.find((item) => item.id === selected);
              return row ? row.display_name ?? row.username : `#${selected}`;
            })()}
          </p>
        ) : null}
      </div>
    </Modal>
  );
}
