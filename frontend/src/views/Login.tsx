import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { KeyRound, Shield } from 'lucide-react';
import { authApi } from '../api';
import { useAuth } from '../auth/AuthContext';
import { ApiError } from '../api/client';
import { Button, Field, Input } from '../components/ui';

const SSO_ERROR_MESSAGES: Record<string, string> = {
  not_configured: 'Single sign-on is not configured for this instance.',
  state_missing: 'Your sign-in attempt expired or the browser blocked cookies. Please try again.',
  state_mismatch: 'Your sign-in attempt could not be verified. Please try again.',
  state_replayed: 'This sign-in link was already used. Please start a new sign-in.',
  invalid_nonce: 'The identity provider response could not be verified. Please try again.',
  token_exchange_failed: 'The identity provider rejected the sign-in request.',
  discovery_failed: 'The identity provider could not be reached.',
  invalid_id_token: 'The identity provider response could not be verified.',
  invalid_audience: 'The identity provider response was not intended for this application.',
  invalid_issuer: 'The identity provider response came from an unexpected issuer.',
  expired_token: 'The identity provider response has expired. Please try again.',
  unknown_user: 'This account is not provisioned in Simplified-IAM. Ask an administrator to sync it first.',
  account_disabled: 'This account is disabled.',
};

export function Login() {
  const { user, login, needsSetup } = useAuth();
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [shake, setShake] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [directoryHint, setDirectoryHint] = useState(false);
  const [ssoEnabled, setSsoEnabled] = useState(false);
  const [ssoError, setSsoError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    authApi
      .options()
      .then((options) => {
        if (cancelled) return;
        setDirectoryHint(Boolean(options.pta_enabled));
        setSsoEnabled(Boolean(options.entra_enabled));
      })
      .catch(() => undefined);
    const code = new URLSearchParams(window.location.search).get('error');
    if (code === 'entra') {
      const reason = new URLSearchParams(window.location.search).get('code') ?? '';
      setSsoError(SSO_ERROR_MESSAGES[reason] ?? 'Single sign-on did not complete. Please try again.');
      window.history.replaceState({}, '', window.location.pathname);
    }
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
              <li className="flex items-center gap-2"><span className="h-1.5 w-1.5 rounded-full bg-emerald-300" /> Delimited-file, LDAP, Entra ID and web API sources</li>
              <li className="flex items-center gap-2"><span className="h-1.5 w-1.5 rounded-full bg-emerald-300" /> Entra ID single sign-on with PKCE and verified ID tokens</li>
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
          {ssoError ? (
            <div className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:border-rose-500/30 dark:bg-rose-500/10 dark:text-rose-300" role="alert">
              {ssoError}
            </div>
          ) : null}
          <form onSubmit={submit} className="mt-8 space-y-4">
            {ssoEnabled ? (
              <>
                <a
                  href="/api/auth/entra/login"
                  className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 transition-colors hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800"
                >
                  <svg className="h-4 w-4" viewBox="0 0 23 23" aria-hidden="true">
                    <title>Microsoft</title>
                    <rect x="1" y="1" width="10" height="10" fill="#f25022" />
                    <rect x="12" y="1" width="10" height="10" fill="#7fba00" />
                    <rect x="1" y="12" width="10" height="10" fill="#00a4ef" />
                    <rect x="12" y="12" width="10" height="10" fill="#ffb900" />
                  </svg>
                  Sign in with Microsoft
                </a>
                <div className="flex items-center gap-3 text-xs text-slate-400 dark:text-slate-500">
                  <span className="h-px flex-1 bg-slate-200 dark:bg-slate-800" />
                  or sign in with a local account
                  <span className="h-px flex-1 bg-slate-200 dark:bg-slate-800" />
                </div>
              </>
            ) : null}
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
