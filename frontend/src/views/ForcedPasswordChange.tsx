import { useState } from 'react';
import type { FormEvent } from 'react';
import { useNavigate } from 'react-router-dom';
import { KeyRound } from 'lucide-react';
import { authApi } from '../api';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Button, Field, Input } from '../components/ui';

export function ForcedPasswordChange() {
  const { refresh } = useAuth();
  const navigate = useNavigate();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (next !== confirm) {
      setError('New passwords do not match');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await authApi.changePassword(current, next);
      await refresh();
      navigate('/', { replace: true });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-full items-center justify-center p-6">
      <div className="w-full max-w-md animate-fade-in">
        <div className="mb-6 flex justify-center">
          <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-600 text-white shadow-card">
            <KeyRound className="h-7 w-7" />
          </div>
        </div>
        <h1 className="text-center text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">
          Change your password
        </h1>
        <p className="mt-2 text-center text-sm text-slate-500 dark:text-slate-400">
          Your account requires a new password before you can continue.
        </p>
        <form onSubmit={submit} className="card mt-8 space-y-4 p-6">
          <Field label="Current password">
            <Input type="password" value={current} onChange={(event) => setCurrent(event.target.value)} required autoFocus />
          </Field>
          <Field label="New password" hint="At least 8 characters">
            <Input type="password" value={next} onChange={(event) => setNext(event.target.value)} required />
          </Field>
          <Field label="Confirm new password">
            <Input type="password" value={confirm} onChange={(event) => setConfirm(event.target.value)} required />
          </Field>
          {error ? (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300" role="alert">
              {error}
            </div>
          ) : null}
          <Button type="submit" loading={submitting} className="w-full">
            Update password
          </Button>
        </form>
      </div>
    </div>
  );
}
