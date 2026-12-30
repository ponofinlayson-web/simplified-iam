import { useState } from 'react';
import type { ReactNode } from 'react';
import { Outlet } from 'react-router-dom';
import { Sidebar } from './Sidebar';
import { Topbar } from './Topbar';
import { ShortcutsProvider } from '../../shortcuts/ShortcutsContext';
import { ShortcutsOverlay } from '../ShortcutsOverlay';

export function AppShell({ children }: { children?: ReactNode }) {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem('sia-sidebar') === 'collapsed');

  const toggle = () =>
    setCollapsed((current) => {
      localStorage.setItem('sia-sidebar', current ? 'expanded' : 'collapsed');
      return !current;
    });

  return (
    <ShortcutsProvider>
      <div className="flex h-full overflow-hidden bg-slate-50 dark:bg-slate-950">
        <a
          href="#main-content"
          className="sr-only z-50 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white focus:not-sr-only focus:absolute focus:left-4 focus:top-4"
        >
          Skip to content
        </a>
        <Sidebar collapsed={collapsed} />
        <div className="flex min-w-0 flex-1 flex-col">
          <Topbar onToggleSidebar={toggle} />
          <main id="main-content" tabIndex={-1} className="flex-1 overflow-y-auto outline-none">
            <div className="mx-auto w-full max-w-[1400px] px-4 py-6 sm:px-6 lg:px-8">
              {children ?? <Outlet />}
            </div>
          </main>
        </div>
        <ShortcutsOverlay />
      </div>
    </ShortcutsProvider>
  );
}
