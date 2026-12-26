import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Bell } from 'lucide-react';
import { notificationsApi } from '../../api';
import type { NotificationItem } from '../../api/types';

function relativeTime(value: string | null): string {
  if (!value) return '';
  const delta = Date.now() - new Date(value).getTime();
  const minutes = Math.round(delta / 60000);
  if (minutes < 1) return 'now';
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days}d ago`;
  return new Date(value).toLocaleDateString();
}

export function NotificationBell({ pending }: { pending: number }) {
  const navigate = useNavigate();
  const location = useLocation();
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  const refresh = () => {
    notificationsApi
      .unreadCount()
      .then((result) => setUnread(result.unread))
      .catch(() => setUnread(0));
  };

  useEffect(() => {
    refresh();
    const onVisibility = () => {
      if (document.visibilityState === 'visible') refresh();
    };
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') refresh();
    }, 60000);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [location.pathname]);

  useEffect(() => {
    if (!open) return;
    notificationsApi
      .inbox({ limit: 10, offset: 0 })
      .then((result) => setItems(result.items))
      .catch(() => setItems([]));
    const onClick = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [open]);

  const markAll = async () => {
    try {
      await notificationsApi.markRead();
      setUnread(0);
      setItems((current) => current.map((item) => ({ ...item, read_at: item.read_at ?? new Date().toISOString() })));
    } catch {
      /* the count simply stays stale */
    }
  };

  const openItem = (item: NotificationItem) => {
    setOpen(false);
    if (item.link) navigate(item.link);
  };

  const total = unread + pending;
  return (
    <div className="relative" ref={wrapRef} data-testid="notification-bell">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="relative rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-700 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
        aria-label={total > 0 ? `${total} notifications` : 'Notifications'}
        aria-haspopup="menu"
        aria-expanded={open}
        title="Notifications"
        data-testid="notification-bell-button"
      >
        <Bell className="h-5 w-5" />
        {total > 0 ? (
          <span
            className="absolute -right-0.5 -top-0.5 flex h-5 min-w-5 items-center justify-center rounded-full bg-indigo-600 px-1 text-[11px] font-semibold text-white"
            data-testid="notification-bell-count"
          >
            {total}
          </span>
        ) : null}
      </button>
      {open ? (
        <div
          role="menu"
          className="absolute right-0 z-30 mt-2 w-80 animate-fade-in overflow-hidden rounded-xl border border-slate-200 bg-white shadow-pop dark:border-slate-800 dark:bg-slate-900"
          data-testid="notification-bell-dropdown"
        >
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2.5 dark:border-slate-800">
            <p className="text-sm font-medium text-slate-900 dark:text-slate-100">Notifications</p>
            <button
              type="button"
              onClick={() => void markAll()}
              className="text-xs text-indigo-600 hover:underline dark:text-indigo-400"
              data-testid="notification-mark-all-read"
            >
              Mark all read
            </button>
          </div>
          <div className="max-h-80 overflow-y-auto">
            {pending > 0 ? (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  navigate('/reviews');
                }}
                className="flex w-full items-start gap-3 px-4 py-2.5 text-left hover:bg-slate-50 dark:hover:bg-slate-800"
              >
                <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400">
                  <Bell className="h-3.5 w-3.5" />
                </span>
                <span>
                  <span className="block text-sm text-slate-800 dark:text-slate-200">
                    {pending} review{pending === 1 ? '' : 's'} pending
                  </span>
                  <span className="block text-xs text-slate-500 dark:text-slate-400">Open My reviews and approvals</span>
                </span>
              </button>
            ) : null}
            {items.length === 0 && pending === 0 ? (
              <p className="px-4 py-6 text-center text-sm text-slate-500 dark:text-slate-400">You are all caught up.</p>
            ) : null}
            {items.map((item) => (
              <button
                type="button"
                role="menuitem"
                key={item.id}
                onClick={() => openItem(item)}
                className="flex w-full items-start gap-3 px-4 py-2.5 text-left hover:bg-slate-50 dark:hover:bg-slate-800"
                data-testid={`notification-item-${item.id}`}
              >
                <span
                  className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${item.read_at ? 'bg-transparent' : 'bg-indigo-500'}`}
                />
                <span className="min-w-0 flex-1">
                  <span className="line-clamp-2 text-sm leading-5 text-slate-800 dark:text-slate-200">{item.title}</span>
                  <span className="line-clamp-2 text-xs leading-4 text-slate-500 dark:text-slate-400">{item.body}</span>
                  <span className="block text-[11px] text-slate-400">{relativeTime(item.created_at)}</span>
                </span>
              </button>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
