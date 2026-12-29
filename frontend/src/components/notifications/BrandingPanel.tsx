import { useEffect, useState } from 'react';
import { policiesApi } from '../../api';
import type { EmailBranding, EmailBrandingPayload } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Button, Card, Field, Input, Skeleton, Textarea, useToast } from '../ui';

const COLOR_RE = /^#[0-9a-fA-F]{6}$/;

function emptyForm(branding: EmailBranding | null): EmailBrandingPayload {
  return {
    signature: branding?.signature ?? '',
    logo_url: branding?.logo_url ?? '',
    logo_alt: branding?.logo_alt ?? '',
    brand_color: branding?.brand_color ?? '',
  };
}

export function BrandingPanel() {
  const { toast } = useToast();
  const [branding, setBranding] = useState<EmailBranding | null>(null);
  const [form, setForm] = useState<EmailBrandingPayload>(emptyForm(null));
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setError(null);
    try {
      const loaded = await policiesApi.branding();
      setBranding(loaded);
      setForm(emptyForm(loaded));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const patch = (changes: Partial<EmailBrandingPayload>) => setForm((current) => ({ ...current, ...changes }));

  const save = async () => {
    setError(null);
    const color = form.brand_color?.trim();
    if (color && !COLOR_RE.test(color)) {
      setError('The brand colour must be a #rrggbb hex value (for example #4F46E5).');
      return;
    }
    const logo = form.logo_url?.trim();
    if (logo && !/^https?:\/\//i.test(logo)) {
      setError('The logo URL must start with http:// or https://.');
      return;
    }
    if (logo && /[\r\n]/.test(logo)) {
      setError('The logo URL must not contain a line break.');
      return;
    }
    setSaving(true);
    try {
      const payload: EmailBrandingPayload = {
        signature: form.signature?.trim() || null,
        logo_url: logo || null,
        logo_alt: form.logo_alt?.trim() || null,
        brand_color: color || null,
      };
      const saved = await policiesApi.updateBranding(payload);
      setBranding(saved);
      setForm(emptyForm(saved));
      toast('success', 'Branding saved', 'The email branding was recorded in the audit log.');
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSaving(false);
    }
  };

  const dirty =
    form.signature !== (branding?.signature ?? '') ||
    form.logo_url !== (branding?.logo_url ?? '') ||
    form.logo_alt !== (branding?.logo_alt ?? '') ||
    form.brand_color !== (branding?.brand_color ?? '');

  const color = (form.brand_color?.trim() && COLOR_RE.test(form.brand_color.trim())
    ? form.brand_color.trim()
    : '#4F46E5');
  const hasLogo = Boolean(form.logo_url?.trim() && /^https?:\/\//i.test(form.logo_url.trim()));
  const signature = form.signature?.trim() || '— no signature —';

  return (
    <div className="space-y-4" data-testid="branding-panel">
      <div>
        <p className="text-sm font-medium text-slate-800 dark:text-slate-200">Email branding</p>
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Optional colour, logo and signature applied to every outbound message. Blank fields keep the
          default look.
        </p>
      </div>

      {error ? <p className="text-sm text-rose-600 dark:text-rose-400">{error}</p> : null}

      {loading ? (
        <Skeleton className="h-32" />
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <Card className="space-y-3 p-3">
            <Field label="Brand colour" hint="#rrggbb hex — used for the header and accent links.">
              <div className="flex items-center gap-2">
                <Input
                  value={form.brand_color ?? ''}
                  onChange={(event) => patch({ brand_color: event.target.value })}
                  placeholder="#4F46E5"
                  maxLength={7}
                  data-testid="branding-color"
                />
                <span
                  className="inline-block h-9 w-9 shrink-0 rounded-md border border-slate-200 dark:border-slate-700"
                  style={{ backgroundColor: color }}
                  aria-hidden="true"
                />
              </div>
            </Field>
            <Field label="Logo URL" hint="http(s) only; leave blank for the plain text header.">
              <Input
                value={form.logo_url ?? ''}
                onChange={(event) => patch({ logo_url: event.target.value })}
                placeholder="https://example.com/logo.png"
                data-testid="branding-logo-url"
              />
            </Field>
            <Field label="Logo alt text">
              <Input
                value={form.logo_alt ?? ''}
                onChange={(event) => patch({ logo_alt: event.target.value })}
                placeholder="Company logo"
                data-testid="branding-logo-alt"
              />
            </Field>
            <Field label="Signature" hint="Plain text, appended after the message body.">
              <Textarea
                rows={3}
                value={form.signature ?? ''}
                onChange={(event) => patch({ signature: event.target.value })}
                placeholder="— The IAM team"
                data-testid="branding-signature"
              />
            </Field>
            <div className="flex justify-end">
              <Button variant="primary" onClick={() => void save()} loading={saving} disabled={!dirty} data-testid="branding-save">
                Save branding
              </Button>
            </div>
          </Card>

          <Card className="overflow-hidden p-0" data-testid="branding-preview">
            <div className="border-b border-slate-200 px-4 py-3 dark:border-slate-800">
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">Preview</p>
            </div>
            <div className="border border-slate-100 dark:border-slate-800">
              <div className="flex items-center gap-3 px-4 py-3" style={{ backgroundColor: color }}>
                {hasLogo ? (
                  <img
                    src={form.logo_url!.trim()}
                    alt={form.logo_alt?.trim() || 'logo'}
                    className="h-8 w-8 rounded object-contain"
                    style={{ backgroundColor: '#ffffff' }}
                  />
                ) : (
                  <span className="text-sm font-semibold text-white">Simplified-IAM</span>
                )}
                <span className="text-xs text-white/80">Notification</span>
              </div>
              <div className="space-y-2 bg-white px-4 py-4 text-sm text-slate-700 dark:bg-slate-900 dark:text-slate-300">
                <p className="font-medium" style={{ color }}>
                  Action needed: Q1 access review
                </p>
                <p>
                  Hello Alex, 3 item(s) in Q1 access review are waiting for a decision. Due 31 March
                  2026.
                </p>
                <p className="whitespace-pre-wrap pt-2 text-slate-500 dark:text-slate-400">{signature}</p>
              </div>
            </div>
            <p className="px-4 py-2 text-[11px] text-slate-400">
              {hasLogo ? 'Logo rendered at 32 px in the header.' : 'No logo — the header shows the app name.'}
            </p>
          </Card>
        </div>
      )}
    </div>
  );
}
