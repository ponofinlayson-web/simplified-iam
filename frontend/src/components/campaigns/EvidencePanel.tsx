import { useRef, useState } from 'react';
import { Check, CloudUpload, Copy, Download, FileAudio, FileVideo, Image, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { campaignsApi } from '../../api';
import { ApiError } from '../../api/client';
import type { EvidenceItem, EvidenceList } from '../../api/types';
import { errorMessage } from '../../hooks/useAsync';
import { Badge, Button, Card, EmptyState, Input, useToast } from '../ui';
import { formatDateTime } from '../../utils/format';

const ACCEPTED_MIMES = [
  'image/png',
  'image/jpeg',
  'image/webp',
  'video/mp4',
  'video/webm',
  'audio/wav',
  'audio/mpeg',
  'audio/mp4',
];

const MAX_FILE_MB = 200;

function iconFor(mime: string) {
  if (mime.startsWith('image/')) return <Image className="h-4 w-4" aria-hidden />;
  if (mime.startsWith('video/')) return <FileVideo className="h-4 w-4" aria-hidden />;
  return <FileAudio className="h-4 w-4" aria-hidden />;
}

function sizeLabel(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

function HashCell({ sha256 }: { sha256: string }) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(sha256);
      setCopied(true);
      toast('success', t('phaseP.evidenceHashCopied'));
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast('error', t('phaseP.evidenceCopyHash'));
    }
  };
  return (
    <div className="flex items-center gap-1.5">
      <code className="font-mono text-xs text-slate-600 dark:text-slate-300" title={sha256} data-testid="evidence-hash">
        {sha256.slice(0, 12)}…
      </code>
      <Button
        variant="ghost"
        className="px-1.5 py-1"
        onClick={() => void copy()}
        title={t('phaseP.evidenceCopyHash')}
        aria-label={t('phaseP.evidenceCopyHash')}
        data-testid="evidence-copy-hash"
      >
        {copied ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
      </Button>
    </div>
  );
}

/** The Evidence tab of a campaign: dropzone upload, the audited index, download + delete. */
export function EvidencePanel({ campaignId }: { campaignId: number }) {
  const { t } = useTranslation();
  const { toast } = useToast();
  const [listing, setListing] = useState<EvidenceList | null>(null);
  const [uploading, setUploading] = useState<{ name: string; percent: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  const [description, setDescription] = useState('');
  const [busyId, setBusyId] = useState<number | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const load = async () => {
    try {
      setListing(await campaignsApi.evidence(campaignId));
    } catch (err) {
      toast('error', 'Could not load evidence', errorMessage(err));
    }
  };

  const upload = async (file: File) => {
    setUploading({ name: file.name, percent: 100 });
    try {
      await campaignsApi.uploadEvidence(campaignId, file, description.trim() || undefined);
      toast('success', t('phaseP.evidenceUploaded'), file.name);
      setDescription('');
      await load();
    } catch (err) {
      const code = err instanceof ApiError ? err.status : 0;
      toast(
        'error',
        code === 415 ? 'Unsupported file type' : code === 413 ? 'File too large or quota exceeded' : 'Upload failed',
        errorMessage(err),
      );
    } finally {
      setUploading(null);
    }
  };

  const remove = async (row: EvidenceItem) => {
    setBusyId(row.id);
    try {
      await campaignsApi.deleteEvidence(campaignId, row.id);
      toast('success', t('phaseP.evidenceDeleted'), row.filename);
      await load();
    } catch (err) {
      toast('error', 'Delete failed', errorMessage(err));
    } finally {
      setBusyId(null);
    }
  };

  const usedMb = Math.round((listing?.total_bytes ?? 0) / (1024 * 1024));

  return (
    <div className="space-y-4" data-testid="evidence-panel">
      <Card
        title={t('phaseP.evidenceTitle')}
        description={t('phaseP.evidenceHint')}
        actions={
          listing ? (
            <Badge tone="slate" testId="evidence-quota">
              {t('phaseP.evidenceQuota', { used: usedMb, total: 2048 })}
            </Badge>
          ) : null
        }
      >
        <div
          onDragOver={(event) => {
            event.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(event) => {
            event.preventDefault();
            setDragging(false);
            const file = event.dataTransfer.files?.[0];
            if (file) void upload(file);
          }}
          className={`rounded-lg border-2 border-dashed px-4 py-8 text-center transition-colors ${
            dragging
              ? 'border-indigo-400 bg-indigo-50 dark:bg-indigo-500/10'
              : 'border-slate-300 dark:border-slate-700'
          }`}
          data-testid="evidence-dropzone"
        >
          <CloudUpload className="mx-auto h-6 w-6 text-slate-400" aria-hidden />
          <button
            type="button"
            className="mt-2 text-sm font-medium text-indigo-600 hover:underline dark:text-indigo-400"
            onClick={() => inputRef.current?.click()}
            data-testid="evidence-choose"
          >
            {t('phaseP.evidenceDropzone')}
          </button>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            {t('phaseP.evidenceDropzoneHint', { maxFileMb: MAX_FILE_MB })}
          </p>
          <input
            ref={inputRef}
            type="file"
            className="sr-only"
            accept={ACCEPTED_MIMES.join(',')}
            aria-label={t('phaseP.evidenceDropzone')}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) void upload(file);
              event.target.value = '';
            }}
          />
          <div className="mx-auto mt-3 max-w-md">
            <Input
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              placeholder={t('phaseP.evidenceDescription')}
              aria-label={t('phaseP.evidenceDescription')}
            />
          </div>
          {uploading ? (
            <p className="mt-3 text-sm text-indigo-600 dark:text-indigo-400" data-testid="evidence-uploading">
              {t('phaseP.evidenceUploading', { name: uploading.name, percent: uploading.percent })}
            </p>
          ) : null}
        </div>
      </Card>

      <Card title={t('phaseP.evidenceTab')} padded={false}>
        {listing && listing.items.length > 0 ? (
          <div className="divide-y divide-slate-200 dark:divide-slate-800">
            {listing.items.map((row) => (
              <div key={row.id} className="flex flex-wrap items-center gap-3 px-5 py-3" data-testid={`evidence-row-${row.id}`}>
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-2 text-sm font-medium text-slate-800 dark:text-slate-200">
                    {iconFor(row.mime)}
                    <span className="truncate">{row.filename}</span>
                  </p>
                  <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                    {[row.description, t('phaseP.evidenceTableUploadedAt') + ' ' + formatDateTime(row.uploaded_at)]
                      .filter(Boolean)
                      .join(' · ')}
                  </p>
                </div>
                <HashCell sha256={row.sha256} />
                <span className="w-20 text-right text-xs text-slate-500 dark:text-slate-400">{sizeLabel(row.size_bytes)}</span>
                <span className="w-36 truncate text-xs text-slate-500 dark:text-slate-400">{row.uploaded_by}</span>
                <div className="flex items-center gap-1.5">
                  <Button
                    variant="secondary"
                    icon={<Download className="h-4 w-4" />}
                    onClick={() => campaignsApi.downloadEvidence(campaignId, row.id)}
                    data-testid="evidence-download"
                  >
                    {t('phaseP.evidenceDownload')}
                  </Button>
                  <Button
                    variant="danger"
                    loading={busyId === row.id}
                    icon={<Trash2 className="h-4 w-4" />}
                    onClick={() => void remove(row)}
                    data-testid="evidence-delete"
                  >
                    {t('phaseP.evidenceDelete')}
                  </Button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="p-5">
            <EmptyState icon={<CloudUpload className="h-5 w-5" />} title={t('phaseP.evidenceEmpty')} />
          </div>
        )}
      </Card>
    </div>
  );
}
