import { useState } from 'react';
import type { FormEvent } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { ShieldCheck } from 'lucide-react';
import { setupApi, authApi } from '../api';
import { useAuth } from '../auth/AuthContext';
import { errorMessage } from '../hooks/useAsync';
import { Button, Field, Input } from '../components/ui';

export function Setup() {
  const { user, setNeedsSetup } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('admin');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (user) return <Navigate to="/" replace />;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (password !== confirm) {
      setError('Passwords do not match');
      return;
    }
    if (password.length < 8) {
      setError('Password must be at least 8 characters');
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await setupApi.create(username.trim(), password, email.trim() || undefined);
      setNeedsSetup(false);
      await authApi.login(username.trim(), password);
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
            <ShieldCheck className="h-7 w-7" />
          </div>
        </div>
        <h1 className="text-center text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">
          Create the first administrator
        </h1>
        <p className="mt-2 text-center text-sm text-slate-500 dark:text-slate-400">
          This instance has no users yet. The account you create here has full administrative access.
        </p>
        <form onSubmit={submit} className="card mt-8 space-y-4 p-6">
          <Field label="Username" hint="Letters, numbers and . _ @ - only">
            <Input value={username} onChange={(event) => setUsername(event.target.value)} required autoFocus />
          </Field>
          <Field label="Email (optional)">
            <Input type="email" value={email} onChange={(event) => setEmail(event.target.value)} />
          </Field>
          <Field label="Password" hint="At least 8 characters">
            <Input type="password" value={password} onChange={(event) => setPassword(event.target.value)} required />
          </Field>
          <Field label="Confirm password">
            <Input type="password" value={confirm} onChange={(event) => setConfirm(event.target.value)} required />
          </Field>
          {error ? (
            <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300" role="alert">
              {error}
            </div>
          ) : null}
          <Button type="submit" loading={submitting} className="w-full">
            Create administrator
          </Button>
        </form>
        <p className="mt-4 text-center text-xs text-slate-500 dark:text-slate-400">
          After signing in, configure Microsoft Entra single sign-on under{' '}
          <span className="font-medium">Settings → Single sign-on</span>. Until then, only the
          local administrator account can sign in.
        </p>
      </div>
    </div>
  );
}
