import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Bell, ClipboardCheck } from 'lucide-react';
import { notificationsApi, requestsApi, reviewsApi } from '../../api';
import type { NotificationItem } from '../../api/types';
import { formatDate } from '../../utils/format';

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
  return formatDate(value);
}

// The inbox is read unread-only, with one page large enough for every unread row (the API caps
// `limit` at 200): the badge counts the rows the panel lists, so nothing counted can be left
// off the list, and a read row never takes a slot from an unread one.
const UNREAD_PAGE = 200;

/**
 * The notification bell. The badge is the sum of what the panel lists: one row per pending
 * kind (reviews, approvals) plus every unread notification, each a row; a read notification
 * leaves the bell (the panel is what needs attention, not a history). Every number comes from
 * the same reads the panel renders from, refreshed together when the panel opens and on
 * navigation, so the badge cannot disagree with the rows under it.
 */
export function NotificationBell() {
  const navigate = useNavigate();
  const location = useLocation();
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [pending, setPending] = useState({ reviews: 0, approvals: 0 });
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  // The fade at the list's bottom edge (more rows below) is applied only when it scrolls: on a
  // short list it would fade the last row's own bottom.
  const [listOverflows, setListOverflows] = useState(false);
  const unread = items.filter((item) => !item.read_at).length;

  useEffect(() => {
    if (!open) return;
    const list = listRef.current;
    if (!list) return;
    const measure = () => setListOverflows(list.scrollHeight > list.clientHeight + 1);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(list);
    return () => observer.disconnect();
  }, [open, items, pending]);

  const refresh = useCallback(() => {
    notificationsApi
      .inbox({ unread_only: true, limit: UNREAD_PAGE, offset: 0 })
      .then((result) => setItems(result.items))
      .catch(() => setItems([]));
    Promise.all([reviewsApi.counts(), requestsApi.pendingApprovals({ count_only: true })])
      .then(([counts, approvals]) =>
        setPending({ reviews: counts.pending, approvals: approvals.total }),
      )
      .catch(() => setPending({ reviews: 0, approvals: 0 }));
  }, []);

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
  }, [refresh, location.pathname]);

  useEffect(() => {
    if (!open) return;
    // Decisions and approvals made on the current page do not navigate, so the counts the badge
    // shows may predate them: read everything again when the panel opens.
    refresh();
    const onClick = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onClick);
    return () => document.removeEventListener('mousedown', onClick);
  }, [open, refresh]);

  const markAll = async () => {
    try {
      await notificationsApi.markRead();
      const now = new Date().toISOString();
      setItems((current) => current.map((item) => ({ ...item, read_at: item.read_at ?? now })));
    } catch {
      /* the count simply stays stale */
    }
  };

  const openItem = (item: NotificationItem) => {
    setOpen(false);
    if (item.link) navigate(item.link);
  };

  const pendingRows = [
    {
      count: pending.reviews,
      singular: 'review',
      plural: 'reviews',
      hint: 'Open My reviews',
      to: '/reviews',
      icon: Bell,
      testId: 'notification-pending-reviews',
    },
    {
      count: pending.approvals,
      singular: 'approval',
      plural: 'approvals',
      hint: 'Open Approvals',
      to: '/approvals',
      icon: ClipboardCheck,
      testId: 'notification-pending-approvals',
    },
  ];
  const unreadItems = items.filter((item) => !item.read_at);

  const total = pending.reviews + pending.approvals + unread;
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
          <div
            className={`max-h-[min(60vh,40rem)] overflow-y-auto ${
              listOverflows ? '[mask-image:linear-gradient(to_bottom,black_calc(100%-1.25rem),transparent)]' : ''
            }`}
            data-testid="notification-bell-list"
            ref={listRef}
          >
            {pendingRows.map(
              (row) =>
                row.count > 0 && (
                  <button
                    type="button"
                    role="menuitem"
                    key={row.to}
                    onClick={() => {
                      setOpen(false);
                      navigate(row.to);
                    }}
                    className="flex w-full items-start gap-3 px-4 py-2.5 text-left hover:bg-slate-50 dark:hover:bg-slate-800"
                    data-testid={row.testId}
                  >
                    <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-indigo-50 text-indigo-600 dark:bg-indigo-500/10 dark:text-indigo-400">
                      <row.icon className="h-3.5 w-3.5" />
                    </span>
                    <span>
                      <span className="block text-sm text-slate-800 dark:text-slate-200">
                        {row.count} {row.count === 1 ? row.singular : row.plural} pending
                      </span>
                      <span className="block text-xs text-slate-500 dark:text-slate-400">{row.hint}</span>
                    </span>
                  </button>
                ),
            )}
            {unreadItems.map((item) => (
              <button
                type="button"
                role="menuitem"
                key={item.id}
                onClick={() => openItem(item)}
                className="flex w-full items-start gap-3 px-4 py-2.5 text-left hover:bg-slate-50 dark:hover:bg-slate-800"
                data-testid={`notification-item-${item.id}`}
                data-unread={item.read_at ? undefined : 'true'}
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
            {unreadItems.length === 0 && total === 0 ? (
              <p className="px-4 py-6 text-center text-sm text-slate-500 dark:text-slate-400">You are all caught up.</p>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}
