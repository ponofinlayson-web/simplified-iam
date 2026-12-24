import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { KeyRound, Shield } from 'lucide-react';
import { authApi } from '../api';
import { useAuth } from '../auth/AuthContext';
import { ApiError } from '../api/client';
import { Button, Field, Input } from '../components/ui';

export function Login() {
  const { user, login, needsSetup } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [shake, setShake] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [directoryHint, setDirectoryHint] = useState(false);

  useEffect(() => {
    let cancelled = false;
    authApi
      .options()
      .then((options) => {
        if (!cancelled) setDirectoryHint(Boolean(options.pta_enabled));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  if (user) return <Navigate to="/" replace />;
  if (needsSetup) return <Navigate to="/setup" replace />;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      await login(username.trim(), password);
      navigate('/', { replace: true });
    } catch (err) {
      const message =
        err instanceof ApiError
          ? err.status === 423
            ? 'Account temporarily locked. Try again later.'
            : err.message
          : 'Unable to sign in';
      setError(message);
      setShake(true);
      window.setTimeout(() => setShake(false), 450);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="grid min-h-full grid-cols-1 lg:grid-cols-[1.1fr_1fr]">
      <div className="relative hidden overflow-hidden bg-gradient-to-br from-indigo-600 via-indigo-700 to-slate-900 lg:block">
        <div
          className="absolute inset-0 opacity-[0.12]"
          style={{
            backgroundImage:
              'linear-gradient(to right, white 1px, transparent 1px), linear-gradient(to bottom, white 1px, transparent 1px)',
            backgroundSize: '44px 44px',
          }}
        />
        <div className="absolute -left-24 top-1/3 h-96 w-96 rounded-full bg-indigo-400/30 blur-3xl" />
        <div className="absolute -bottom-24 -right-12 h-96 w-96 rounded-full bg-violet-400/20 blur-3xl" />
        <div className="relative z-10 flex h-full flex-col justify-between p-12 text-white">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white/15 backdrop-blur">
              <Shield className="h-5 w-5" />
            </div>
            <span className="text-lg font-semibold tracking-tight">Simplified-IAM</span>
          </div>
          <div>
            <h1 className="max-w-md text-4xl font-semibold leading-tight tracking-tight">
              Connect. Correlate. Govern.
            </h1>
            <p className="mt-4 max-w-md text-base text-indigo-100/90">
              Open-source, self-hosted identity governance that runs on a laptop and reads like a
              well-written app. No appliances. No six-figure license.
            </p>
            <ul className="mt-8 space-y-3 text-sm text-indigo-100/80">
              <li className="flex items-center gap-2"><span className="h-1.5 w-1.5 rounded-full bg-emerald-300" /> Delimited-file, LDAP, Entra and API sources</li>
              <li className="flex items-center gap-2"><span className="h-1.5 w-1.5 rounded-full bg-emerald-300" /> Ordered correlation with a clear worklist</li>
              <li className="flex items-center gap-2"><span className="h-1.5 w-1.5 rounded-full bg-emerald-300" /> Tamper-evident audit chain</li>
            </ul>
          </div>
          <p className="text-xs text-indigo-200/70">MIT licensed · clean-room alternative to enterprise IGA</p>
        </div>
      </div>

      <div className="flex items-center justify-center p-6 sm:p-12">
        <div className={`w-full max-w-sm ${shake ? 'animate-shake' : ''}`}>
          <div className="mb-8 flex items-center gap-3 lg:hidden">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 text-white">
              <Shield className="h-5 w-5" />
            </div>
            <span className="text-lg font-semibold tracking-tight text-slate-900 dark:text-slate-50">Simplified-IAM</span>
          </div>
          <h2 className="text-2xl font-semibold tracking-tight text-slate-900 dark:text-slate-50">Sign in</h2>
          <p className="mt-1.5 text-sm text-slate-500 dark:text-slate-400">Use your local administrator account.</p>
          {directoryHint ? (
            <p className="mt-3 flex items-start gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs text-indigo-700 dark:border-indigo-500/30 dark:bg-indigo-500/10 dark:text-indigo-300">
              <KeyRound className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <span>
                Directory sign-in is enabled — use your <span className="font-medium">directory password</span> for accounts synced from LDAP or
                Active Directory.
              </span>
            </p>
          ) : null}
          <form onSubmit={submit} className="mt-8 space-y-4">
            <Field label="Username">
              <Input
                autoComplete="username"
                autoFocus
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                placeholder="admin"
                required
              />
            </Field>
            <Field label="Password">
              <Input
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="••••••••"
                required
              />
            </Field>
            {error ? (
              <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300" role="alert">
                {error}
              </div>
            ) : null}
            <Button type="submit" loading={submitting} className="w-full">
              Sign in
            </Button>
          </form>
        </div>
      </div>
    </div>
  );
}
