import { useEffect, useState } from 'react';
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { ShieldCheck } from 'lucide-react';
import { useAuth } from '../auth/AuthContext';

/**
 * Landing page for the OIDC callback. The backend has already set the session cookie and
 * redirected here with `?result=success`, or back to /login with `?error=entra&code=...`.
 */
export function EntraCallback() {
  const { user, refresh } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    refresh()
      .then(() => {
        if (!cancelled) navigate('/', { replace: true });
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [refresh, navigate]);

  if (user) return <Navigate to="/" replace />;

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
      <div className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-sm dark:border-slate-800 dark:bg-slate-900">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400">
          <ShieldCheck className="h-6 w-6" />
        </div>
        <h1 className="mt-4 text-lg font-semibold text-slate-900 dark:text-slate-50">
          {failed ? 'Sign-in could not be completed' : 'Finishing sign-in…'}
        </h1>
        <p className="mt-2 text-sm text-slate-500 dark:text-slate-400">
          {failed
            ? params.get('code')
              ? 'The identity provider response was rejected. Ask an administrator to check the Entra ID configuration.'
              : 'No session was returned. Please try signing in again.'
            : 'Verifying the response from Microsoft Entra ID and opening your session.'}
        </p>
        <button
          type="button"
          onClick={() => navigate('/login', { replace: true })}
          className="mt-6 text-sm font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400"
        >
          Back to sign in
        </button>
      </div>
    </div>
  );
}
