/**
 * Central keyboard-shortcut registry + provider. Frontend-only and always on unless the user
 * turns shortcuts off in Settings (persisted in localStorage).
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';

export interface ShortcutDef {
  id: string;
  keys: string[];
  group: 'search' | 'goto' | 'overlay';
  /** i18n key for the description. */
  description: string;
}

export const SHORTCUTS: ShortcutDef[] = [
  { id: 'search', keys: ['Ctrl+K'], group: 'search', description: 'shortcuts.focusSearch' },
  { id: 'search-slash', keys: ['/'], group: 'search', description: 'shortcuts.focusSearch' },
  { id: 'goto-dashboard', keys: ['g d'], group: 'goto', description: 'nav.dashboard' },
  { id: 'goto-identities', keys: ['g i'], group: 'goto', description: 'nav.identities' },
  { id: 'goto-sources', keys: ['g s'], group: 'goto', description: 'nav.sources' },
  { id: 'goto-campaigns', keys: ['g c'], group: 'goto', description: 'nav.campaigns' },
  { id: 'goto-audit', keys: ['g a'], group: 'goto', description: 'nav.auditLog' },
  { id: 'overlay', keys: ['?'], group: 'overlay', description: 'shortcuts.openShortcuts' },
];

const STORAGE_KEY = 'sia-shortcuts-enabled';

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName.toLowerCase();
  if (tag === 'input' || tag === 'textarea' || tag === 'select') return true;
  return target.isContentEditable;
}

const GOTO_TARGETS: Record<string, string> = {
  'g d': '/',
  'g i': '/identities',
  'g s': '/sources',
  'g c': '/campaigns',
  'g a': '/audit',
};

interface ShortcutsContextValue {
  enabled: boolean;
  setEnabled: (value: boolean) => void;
  overlayOpen: boolean;
  openOverlay: () => void;
  closeOverlay: () => void;
  /** Topbar registers its search input here so Cmd/Ctrl+K and "/" can focus it. */
  registerSearchFocus: (fn: (() => void) | null) => void;
}

const ShortcutsContext = createContext<ShortcutsContextValue | null>(null);

export function ShortcutsProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate();
  const [enabled, setEnabledState] = useState<boolean>(
    () => localStorage.getItem(STORAGE_KEY) !== 'off',
  );
  const [overlayOpen, setOverlayOpen] = useState(false);
  const searchFocusRef = useRef<(() => void) | null>(null);
  const pendingG = useRef<{ key: string; timer: ReturnType<typeof setTimeout> } | null>(null);

  const setEnabled = useCallback((value: boolean) => {
    localStorage.setItem(STORAGE_KEY, value ? 'on' : 'off');
    setEnabledState(value);
  }, []);

  const registerSearchFocus = useCallback((fn: (() => void) | null) => {
    searchFocusRef.current = fn;
  }, []);

  const closeOverlay = useCallback(() => setOverlayOpen(false), []);
  const openOverlay = useCallback(() => setOverlayOpen(true), []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!enabled) return;
      const target = event.target as EventTarget | null;

      // Esc closes any shortcut-managed overlay.
      if (event.key === 'Escape') {
        setOverlayOpen(false);
        return;
      }

      // Cmd/Ctrl+K — focus search, never open the browser's own bar.
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        searchFocusRef.current?.();
        return;
      }

      if (isTyping(target)) return;

      // "/" focuses search; "?" opens the overlay.
      if (event.key === '/') {
        event.preventDefault();
        searchFocusRef.current?.();
        return;
      }
      if (event.key === '?') {
        event.preventDefault();
        setOverlayOpen((open) => !open);
        return;
      }

      // "g <key>" navigation sequences.
      if (event.key === 'g' && !pendingG.current) {
        const timer = setTimeout(() => {
          pendingG.current = null;
        }, 1200);
        pendingG.current = { key: 'g', timer };
        return;
      }
      if (pendingG.current) {
        clearTimeout(pendingG.current.timer);
        const combo = `g ${event.key.toLowerCase()}`;
        pendingG.current = null;
        const target = GOTO_TARGETS[combo];
        if (target) {
          event.preventDefault();
          navigate(target);
        }
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      if (pendingG.current) clearTimeout(pendingG.current.timer);
    };
  }, [enabled, navigate]);

  const value = useMemo<ShortcutsContextValue>(
    () => ({
      enabled,
      setEnabled,
      overlayOpen,
      openOverlay,
      closeOverlay,
      registerSearchFocus,
    }),
    [enabled, setEnabled, overlayOpen, openOverlay, closeOverlay, registerSearchFocus],
  );

  return <ShortcutsContext.Provider value={value}>{children}</ShortcutsContext.Provider>;
}

export function useShortcuts(): ShortcutsContextValue {
  const value = useContext(ShortcutsContext);
  if (!value) throw new Error('useShortcuts must be used within ShortcutsProvider');
  return value;
}
