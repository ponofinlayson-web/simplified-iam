import { useState } from 'react';
import { emailApi } from '../api';
import type { EmailMessage, EmailMessageDetail } from '../api/types';
import { useAsync } from '../hooks/useAsync';
import { errorMessage } from '../hooks/useAsync';
import { Badge, Button, Card, Drawer, Select, Skeleton, useToast } from '../components/ui';
import { formatDateTime } from '../utils/format';

const PAGE_SIZE = 25;

const STATUS_TONES: Record<string, 'slate' | 'emerald' | 'amber' | 'rose' | 'sky'> = {
  pending: 'amber',
  sending: 'amber',
  sent: 'emerald',
  failed: 'rose',
  cancelled: 'slate',
  skipped: 'sky',
};

const TEMPLATE_LABELS: Record<string, string> = {
  campaign_launched: 'Campaign launched',
  campaign_reminder: 'Campaign reminder',
  campaign_overdue: 'Campaign overdue',
  campaign_completed: 'Campaign completed',
  campaign_cancelled: 'Campaign cancelled',
  test_message: 'Test message',
  sync_failed: 'Sync failed',
};

function formatWhen(value: string | null) {
  if (!value) return '—';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : formatDateTime(parsed);
}

function templateLabel(key: string | null) {
  if (!key) return '—';
  return TEMPLATE_LABELS[key] ?? key;
}

const PREVIEW_FALLBACK_HEIGHT = 448;
const PREVIEW_MAX_HEIGHT = 640;

function HtmlPreview({ html, messageId }: { html: string; messageId: number }) {
  // Sized to its document so the mail's button is never cut off. Measuring needs same-origin;
  // with no `allow-scripts` the framed document cannot run anything, so it stays inert.
  const [height, setHeight] = useState(PREVIEW_FALLBACK_HEIGHT);
  return (
    <iframe
      key={messageId}
      title="HTML preview"
      sandbox="allow-same-origin"
      srcDoc={html}
      onLoad={(event) => {
        const doc = event.currentTarget.contentDocument;
        if (doc) setHeight(Math.min(doc.documentElement.scrollHeight, PREVIEW_MAX_HEIGHT));
      }}
      style={{ height: `${height}px` }}
      className="w-full rounded border border-slate-200 dark:border-slate-800"
      data-testid="email-html-preview"
    />
  );
}

export function EmailLog() {
  const { toast } = useToast();
  const [status, setStatus] = useState('');
  const [template, setTemplate] = useState('');
  const [offset, setOffset] = useState(0);
  const [reload, setReload] = useState(0);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [detail, setDetail] = useState<EmailMessageDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const { data, loading, error } = useAsync(
    () =>
      emailApi.messages({
        status: status || undefined,
        template: template || undefined,
        limit: PAGE_SIZE,
        offset,
      }),
    [status, template, offset, reload],
  );

  const openDetail = async (id: number) => {
    setDetailId(id);
    setDetail(null);
    setDetailError(null);
    try {
      setDetail(await emailApi.message(id));
    } catch (err) {
      setDetailError(errorMessage(err));
    }
  };

  const resend = async (row: EmailMessage) => {
    try {
      await emailApi.resend(row.id);
      toast('success', 'Message re-queued', `Message #${row.id} will be retried.`);
      setReload((value) => value + 1);
      if (detailId === row.id) await openDetail(row.id);
    } catch (err) {
      toast('error', 'Resend failed', errorMessage(err));
    }
  };

  const items = data?.items ?? [];
  const total = data?.total ?? 0;

  return (
    <div className="space-y-4">
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <label className="block">
            <span className="label">Status</span>
            <Select
              value={status}
              onChange={(event) => {
                setStatus(event.target.value);
                setOffset(0);
              }}
              data-testid="email-log-status"
            >
              <option value="">All</option>
              <option value="pending">Pending</option>
              <option value="sent">Sent</option>
              <option value="failed">Failed</option>
              <option value="skipped">Skipped</option>
              <option value="cancelled">Cancelled</option>
            </Select>
          </label>
          <label className="block">
            <span className="label">Template</span>
            <Select
              value={template}
              onChange={(event) => {
                setTemplate(event.target.value);
                setOffset(0);
              }}
              data-testid="email-log-template"
            >
              <option value="">All</option>
              {Object.entries(TEMPLATE_LABELS).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </Select>
          </label>
          <span className="pb-2 text-sm text-slate-500 dark:text-slate-400">
            {total} message{total === 1 ? '' : 's'}
          </span>
        </div>
      </Card>

      <Card>
        {loading && !data ? (
          <Skeleton className="h-40" />
        ) : error ? (
          <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p>
        ) : (
          <>
            <div className="overflow-x-auto" role="region" aria-label="Email delivery log" tabIndex={0}>
              <table className="w-full text-left text-sm" data-testid="email-log-table">
                <thead>
                  <tr className="border-b border-slate-200 text-xs uppercase tracking-wider text-slate-500 dark:text-slate-400 dark:border-slate-800">
                    <th className="pb-2 pr-4 font-medium">Recipient</th>
                    <th className="pb-2 pr-4 font-medium">Subject</th>
                    <th className="pb-2 pr-4 font-medium">Template</th>
                    <th className="pb-2 pr-4 font-medium">Status</th>
                    <th className="pb-2 pr-4 font-medium">Attempts</th>
                    <th className="pb-2 pr-4 font-medium">Last error</th>
                    <th className="pb-2 font-medium">Sent at</th>
                    <th className="pb-2">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {items.length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-6 text-center text-slate-500 dark:text-slate-400">
                        No messages match these filters.
                      </td>
                    </tr>
                  ) : (
                    items.map((row) => (
                      <tr
                        key={row.id}
                        className="border-b border-slate-100 last:border-0 dark:border-slate-800/60"
                      >
                        <td className="py-2 pr-4 text-slate-700 dark:text-slate-300">
                          {row.to.join(', ') || '—'}
                        </td>
                        <td className="max-w-xs truncate py-2 pr-4 text-slate-700 dark:text-slate-300">
                          {row.subject || '—'}
                        </td>
                        <td className="py-2 pr-4 text-slate-500 dark:text-slate-400">
                          {templateLabel(row.template_key)}
                        </td>
                        <td className="py-2 pr-4">
                          <Badge
                            tone={STATUS_TONES[row.status] ?? 'slate'}
                            title={row.skip_reason ?? undefined}
                          >
                            {row.status}
                          </Badge>
                        </td>
                        <td className="py-2 pr-4 text-slate-500 dark:text-slate-400">
                          {row.attempts}
                        </td>
                        <td className="max-w-xs truncate py-2 pr-4 text-slate-500 dark:text-slate-400">
                          {row.last_error ?? '—'}
                        </td>
                        <td className="py-2 pr-4 text-slate-500 dark:text-slate-400">
                          {formatWhen(row.sent_at ?? row.created_at)}
                        </td>
                        <td className="py-2 text-right">
                          <Button variant="ghost" onClick={() => openDetail(row.id)}>
                            View
                          </Button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            {total > PAGE_SIZE ? (
              <div className="mt-3 flex items-center justify-between text-sm text-slate-500 dark:text-slate-400">
                <Button
                  variant="ghost"
                  disabled={offset === 0}
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                  aria-label="Previous page"
                >
                  Previous
                </Button>
                <span>
                  {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
                </span>
                <Button
                  variant="ghost"
                  disabled={offset + PAGE_SIZE >= total}
                  onClick={() => setOffset(offset + PAGE_SIZE)}
                  aria-label="Next page"
                >
                  Next
                </Button>
              </div>
            ) : null}
          </>
        )}
      </Card>

      <Drawer
        open={detailId !== null}
        title={detail ? `Message #${detail.id}` : 'Message'}
        subtitle={detail ? detail.subject : undefined}
        onClose={() => setDetailId(null)}
        width="max-w-2xl"
      >
        {detailError ? (
          <p className="text-sm text-rose-600 dark:text-rose-400">{detailError}</p>
        ) : !detail ? (
          <Skeleton className="h-40" />
        ) : (
          <div className="space-y-4 text-sm">
            <dl className="grid grid-cols-2 gap-2">
              <dt className="text-slate-500 dark:text-slate-400">To</dt>
              <dd>{detail.to.join(', ') || '—'}</dd>
              <dt className="text-slate-500 dark:text-slate-400">Status</dt>
              <dd>
                <Badge tone={STATUS_TONES[detail.status] ?? 'slate'}>{detail.status}</Badge>
                {detail.skip_reason ? (
                  <span className="ml-2 text-xs text-slate-500 dark:text-slate-400">
                    {detail.skip_reason}
                  </span>
                ) : null}
              </dd>
              <dt className="text-slate-500 dark:text-slate-400">Attempts</dt>
              <dd>{detail.attempts}</dd>
              <dt className="text-slate-500 dark:text-slate-400">Message-ID</dt>
              <dd className="break-all">{detail.message_id ?? '—'}</dd>
              {detail.last_error ? (
                <>
                  <dt className="text-slate-500 dark:text-slate-400">Last error</dt>
                  <dd className="text-rose-600 dark:text-rose-400">{detail.last_error}</dd>
                </>
              ) : null}
            </dl>
            {detail.body_html ? (
              <HtmlPreview html={detail.body_html} messageId={detail.id} />
            ) : null}
            <div>
              <p className="label">Text version</p>
              <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded bg-slate-50 p-3 text-xs dark:bg-slate-800">
                {detail.body_text}
              </pre>
            </div>
            <div>
              <p className="label">Context (secrets redacted)</p>
              <pre className="max-h-40 overflow-auto rounded bg-slate-50 p-3 text-xs dark:bg-slate-800">
                {JSON.stringify(detail.context, null, 2)}
              </pre>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="secondary" onClick={() => resend(detail)}>
                Resend
              </Button>
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
