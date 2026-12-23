import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { authApi } from '../api';
import { ApiError } from '../api/client';
import type { User } from '../api/types';

type Theme = 'light' | 'dark';

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  needsSetup: boolean | null;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  theme: Theme;
  setTheme: (theme: Theme) => void;
  setNeedsSetup: (value: boolean) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function initialTheme(): Theme {
  const stored = localStorage.getItem('sia-theme');
  if (stored === 'light' || stored === 'dark') return stored;
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [needsSetup, setNeedsSetupState] = useState<boolean | null>(null);
  const [theme, setThemeState] = useState<Theme>(initialTheme);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    localStorage.setItem('sia-theme', theme);
  }, [theme]);

  const setTheme = useCallback((next: Theme) => setThemeState(next), []);

  const refresh = useCallback(async () => {
    try {
      const me = await authApi.me();
      setUser(me);
      setNeedsSetupState(false);
    } catch (error) {
      setUser(null);
      if (error instanceof ApiError && error.status === 401) {
        try {
          const status = await (await fetch('/api/setup/status')).json();
          setNeedsSetupState(Boolean(status.needs_setup));
        } catch {
          setNeedsSetupState(false);
        }
      } else {
        setNeedsSetupState(false);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const login = useCallback(async (username: string, password: string) => {
    const me = await authApi.login(username, password);
    setUser(me);
  }, []);

  const logout = useCallback(async () => {
    try {
      await authApi.logout();
    } finally {
      setUser(null);
    }
  }, []);

  const setNeedsSetup = useCallback((value: boolean) => setNeedsSetupState(value), []);

  const value = useMemo(
    () => ({
      user,
      loading,
      needsSetup,
      login,
      logout,
      refresh,
      theme,
      setTheme,
      setNeedsSetup,
    }),
    [user, loading, needsSetup, login, logout, refresh, theme, setTheme],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside AuthProvider');
  return context;
}
