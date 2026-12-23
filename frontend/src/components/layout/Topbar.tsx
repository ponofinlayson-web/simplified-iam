import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ChevronDown, KeyRound, LogOut, Menu, Moon, PanelLeftClose, Search, Sun, UserRound } from 'lucide-react';
import { useAuth } from '../../auth/AuthContext';
import { Badge } from '../ui/Badge';

function titleFromPath(pathname: string): { title: string; section?: string } {
  if (pathname === '/' || pathname === '') return { title: 'Dashboard' };
  const segments = pathname.split('/').filter(Boolean);
  if (segments[0] === 'sources') {
    if (segments[1] === 'new') return { title: 'New source', section: 'Sources' };
    if (segments[1]) return { title: 'Source detail', section: 'Sources' };
    return { title: 'Sources' };
  }
  if (segments[0] === 'identities') {
    if (segments[1] === 'profiles') return { title: 'Identity profiles', section: 'Identity' };
    if (segments[1]) return { title: 'Identity detail', section: 'Identity' };
    return { title: 'Identities' };
  }
  const names: Record<string, string> = {
    entitlements: 'Entitlements',
    'access-profiles': 'Access profiles',
    audit: 'Audit log',
    users: 'Users & roles',
    settings: 'Settings',
    syncs: 'Sync runs',
    uncorrelated: 'Uncorrelated accounts',
  };
  return { title: names[segments[0]] ?? segments[0] };
}

export function Topbar({ onToggleSidebar }: { onToggleSidebar: () => void }) {
  const { user, logout, theme, setTheme } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const { title, section } = titleFromPath(location.pathname);

  useEffect(() => setMenuOpen(false), [location.pathname]);

  useEffect(() => {
    if (!menuOpen) return;
    const onClick = (event: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(event.target as Node)) setMenuOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [menuOpen]);

  const role = user?.role ?? 'auditor';

  return (
    <header className="flex h-16 shrink-0 items-center gap-4 border-b border-slate-200 bg-white px-4 dark:border-slate-800 dark:bg-slate-900 sm:px-6">
      <button
        type="button"
        onClick={onToggleSidebar}
        className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
        aria-label="Toggle sidebar"
      >
        <PanelLeftClose className="h-5 w-5" />
      </button>
      <div className="min-w-0 flex-1">
        {section ? <p className="truncate text-xs text-slate-500 dark:text-slate-400">{section}</p> : null}
        <h1 className="truncate text-base font-semibold text-slate-900 dark:text-slate-50">{title}</h1>
      </div>
      <div className="relative hidden w-72 md:block">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
        <input
          type="search"
          placeholder="Search… (stub)"
          className="input pl-9"
          aria-label="Global search"
        />
      </div>
      <button
        type="button"
        onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
        className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
        aria-label="Toggle theme"
        title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
      >
        {theme === 'dark' ? <Sun className="h-5 w-5" /> : <Moon className="h-5 w-5" />}
      </button>
      <div className="relative" ref={menuRef}>
        <button
          type="button"
          onClick={() => setMenuOpen((open) => !open)}
          className="flex items-center gap-2 rounded-lg p-1.5 pr-2 hover:bg-slate-100 dark:hover:bg-slate-800"
          aria-haspopup="menu"
          aria-expanded={menuOpen}
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-full bg-indigo-600 text-sm font-semibold text-white">
            {(user?.username ?? '?').slice(0, 2).toUpperCase()}
          </span>
          <span className="hidden text-left sm:block">
            <span className="block text-sm font-medium text-slate-900 dark:text-slate-100">{user?.username}</span>
            <span className="block text-[11px] capitalize text-slate-500 dark:text-slate-400">{role}</span>
          </span>
          <ChevronDown className="h-4 w-4 text-slate-400" />
        </button>
        {menuOpen ? (
          <div
            role="menu"
            className="absolute right-0 z-30 mt-2 w-56 animate-fade-in overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-pop dark:border-slate-800 dark:bg-slate-900"
          >
            <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
              <p className="text-sm font-medium text-slate-900 dark:text-slate-100">{user?.username}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                <Badge tone={role === 'admin' ? 'indigo' : 'slate'}>{role}</Badge>
              </p>
            </div>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                navigate('/settings');
              }}
              className="flex w-full items-center gap-2 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <UserRound className="h-4 w-4" /> Profile
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                navigate('/change-password');
              }}
              className="flex w-full items-center gap-2 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <KeyRound className="h-4 w-4" /> Change password
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setMenuOpen(false);
                navigate('/profile');
              }}
              className="flex w-full items-center gap-2 px-4 py-2 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <UserRound className="h-4 w-4" /> My access
            </button>
            <div className="my-1 border-t border-slate-200 dark:border-slate-800" />
            <button
              type="button"
              role="menuitem"
              onClick={() => void logout()}
              className="flex w-full items-center gap-2 px-4 py-2 text-sm text-rose-600 hover:bg-rose-50 dark:text-rose-400 dark:hover:bg-rose-500/10"
            >
              <LogOut className="h-4 w-4" /> Sign out
            </button>
          </div>
        ) : null}
      </div>
    </header>
  );
}

export function MobileMenu({ onClick }: { onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="rounded-lg p-2 text-slate-500 hover:bg-slate-100 md:hidden dark:text-slate-400 dark:hover:bg-slate-800"
      aria-label="Open menu"
    >
      <Menu className="h-5 w-5" />
    </button>
  );
}
