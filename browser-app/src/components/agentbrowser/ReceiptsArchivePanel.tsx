import { useCallback, useEffect, useState } from "react";
import { Button } from "../ui/button";
import {
  Archive,
  CircleAlert,
  Loader2,
  RefreshCw,
  RotateCcw,
  Trash2,
  Upload,
} from "lucide-react";
import { engineOrigin, localFetch } from "../../utils/api";

interface ArchiveRow {
  id: number;
  session_id: string;
  created_at?: number | null;
  step_count?: number;
  chain_valid?: boolean;
  evidence_bundle_id?: number | null;
  webhook_status?: string;
  webhook_attempts?: number;
  webhook_error?: string | null;
  webhook_delivered_at?: number | null;
  anchored?: boolean;
  anchor_transport?: string | null;
}

interface QueueStats {
  queued: number;
  retrying: number;
  dead_letter: number;
  delivered: number;
  leased?: number;
  open: number;
  total: number;
}

interface WebhookJob {
  id: number;
  archive_id: number;
  status: string;
  attempts: number;
  max_attempts: number;
  next_attempt_at?: number | null;
  last_error?: string | null;
  last_http_status?: number | null;
  updated_at?: number | null;
  delivered_at?: number | null;
  lease_owner?: string | null;
  lease_expires_at?: number | null;
}

interface WebhookAttempt {
  id: number;
  job_id?: number | null;
  archive_id: number;
  attempt_no: number;
  status: string;
  http_status?: number | null;
  error?: string | null;
  signature?: string | null;
  duration_ms?: number | null;
  worker_id?: string | null;
  started_at?: number | null;
  finished_at?: number | null;
}

interface WormStatus {
  enabled: boolean;
  backend?: string | null;
  bucket?: string;
  prefix?: string;
  object_lock_mode?: string;
  retention_days?: number;
  error?: string | null;
  required?: boolean;
  ready?: boolean;
  records?: number;
  archives?: number;
  attempts?: number;
  valid?: number;
  invalid?: number;
  writable_files?: number;
  verified?: boolean;
  errors?: Array<{ filename?: string; error?: string }>;
}

interface WebhookStatus {
  configured: boolean;
  error?: string | null;
  policy?: {
    max_attempts?: number;
    base_delay_seconds?: number;
    max_delay_seconds?: number;
    interval_seconds?: number;
    worker_enabled?: boolean;
  };
  queue?: QueueStats;
}

const EMPTY_QUEUE: QueueStats = {
  queued: 0,
  retrying: 0,
  dead_letter: 0,
  delivered: 0,
  leased: 0,
  open: 0,
  total: 0,
};

function formatTime(seconds?: number | null): string {
  if (!seconds) return "—";
  try {
    return new Date(seconds * 1000).toLocaleString();
  } catch {
    return String(seconds);
  }
}

async function apiError(res: Response): Promise<string> {
  const body = (await res.json().catch(() => null)) as { detail?: unknown } | null;
  const detail = body?.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    const d = detail as { message?: string; error?: string; reason?: string };
    return d.message || d.error || d.reason || `HTTP ${res.status}`;
  }
  return `HTTP ${res.status}`;
}

/**
 * Global receipts archive + webhook delivery dashboard.
 *
 * Lists every archived receipt snapshot across sessions (not just the open
 * one), exposes NDJSON/CEF/JSON export links, prune/retention controls and the
 * durable webhook retry/dead-letter queue for operator inspection/requeue.
 */
export function ReceiptsArchivePanel() {
  const [archives, setArchives] = useState<ArchiveRow[]>([]);
  const [jobs, setJobs] = useState<WebhookJob[]>([]);
  const [attempts, setAttempts] = useState<WebhookAttempt[]>([]);
  const [wormStatus, setWormStatus] = useState<WormStatus | null>(null);
  const [status, setStatus] = useState<WebhookStatus | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setBusy("loading");
    setError("");
    try {
      const [archivesRes, statusRes, jobsRes, attemptsRes, wormRes] =
        await Promise.all([
          localFetch("/browser/receipts/archives?limit=100"),
          localFetch("/browser/receipts/webhook/status"),
          localFetch("/browser/receipts/webhook/jobs?limit=50"),
          localFetch("/browser/receipts/webhook/attempts?limit=20"),
          localFetch("/browser/receipts/worm/status"),
        ]);
      if (!archivesRes.ok) throw new Error(await apiError(archivesRes));
      const archiveBody = (await archivesRes.json()) as {
        archives?: ArchiveRow[];
      };
      setArchives(archiveBody.archives ?? []);
      if (statusRes.ok) {
        setStatus((await statusRes.json()) as WebhookStatus);
      } else {
        setStatus(null);
      }
      if (jobsRes.ok) {
        const jobBody = (await jobsRes.json()) as { jobs?: WebhookJob[] };
        setJobs(jobBody.jobs ?? []);
      } else {
        setJobs([]);
      }
      if (attemptsRes.ok) {
        const attemptBody = (await attemptsRes.json()) as {
          attempts?: WebhookAttempt[];
        };
        setAttempts(attemptBody.attempts ?? []);
      } else {
        setAttempts([]);
      }
      if (wormRes.ok) {
        setWormStatus((await wormRes.json()) as WormStatus);
      } else {
        setWormStatus(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (!quiet) setBusy("");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const runAction = useCallback(
    async (
      kind: "prune" | "process" | "delete" | "push" | "retry",
      label: string,
      fn: () => Promise<void>,
    ) => {
      setBusy(kind === "prune" ? "prune" : kind === "process" ? "process" : `${kind}-${label}`);
      setError("");
      setNotice("");
      try {
        await fn();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy("");
      }
    },
    [],
  );

  const prune = useCallback(
    () =>
      runAction("prune", "prune", async () => {
        const res = await localFetch("/browser/receipts/archives/prune", {
          method: "POST",
        });
        if (!res.ok) throw new Error(await apiError(res));
        const body = (await res.json()) as {
          removed?: number;
          removed_expired?: number;
          removed_over_limit?: number;
          removed_orphan_jobs?: number;
        };
        setNotice(
          `Pruned ${body.removed ?? 0} archive(s) ` +
          `(${body.removed_expired ?? 0} expired, ${body.removed_over_limit ?? 0} over limit, ` +
          `${body.removed_orphan_jobs ?? 0} orphan jobs).`,
        );
        await load(true);
      }),
    [load, runAction],
  );

  const processDue = useCallback(
    () =>
      runAction("process", "process", async () => {
        const res = await localFetch("/browser/receipts/webhook/process", {
          method: "POST",
        });
        if (!res.ok) throw new Error(await apiError(res));
        const body = (await res.json()) as {
          processed?: number;
          delivered?: number;
          failed?: number;
          dead_lettered?: number;
          configured?: boolean;
        };
        setNotice(
          `Processed ${body.processed ?? 0} due job(s): ` +
          `${body.delivered ?? 0} delivered, ${body.failed ?? 0} failed, ` +
          `${body.dead_lettered ?? 0} dead-lettered` +
          (body.configured === false ? " (webhook not configured)." : "."),
        );
        await load(true);
      }),
    [load, runAction],
  );

  const pushArchive = useCallback(
    (id: number) =>
      runAction("push", String(id), async () => {
        const res = await localFetch(`/browser/receipts/archives/${id}/push`, {
          method: "POST",
        });
        if (!res.ok) throw new Error(await apiError(res));
        const body = (await res.json()) as { signature?: string };
        setNotice(
          `Webhook delivered archive #${id}` +
          (body.signature ? ` (hmac ${body.signature.slice(0, 12)}…)` : ""),
        );
        await load(true);
      }),
    [load, runAction],
  );

  const deleteArchive = useCallback(
    (id: number) =>
      runAction("delete", String(id), async () => {
        const res = await localFetch(`/browser/receipts/archives/${id}`, {
          method: "DELETE",
        });
        if (!res.ok) throw new Error(await apiError(res));
        setNotice(`Deleted archive snapshot #${id}.`);
        await load(true);
      }),
    [load, runAction],
  );

  const retryJob = useCallback(
    (id: number) =>
      runAction("retry", String(id), async () => {
        const res = await localFetch(`/browser/receipts/webhook/jobs/${id}/retry`, {
          method: "POST",
        });
        if (!res.ok) throw new Error(await apiError(res));
        const body = (await res.json()) as { delivered?: boolean };
        setNotice(
          `Retried webhook job #${id}: ${body.delivered ? "delivered" : "queued"}.`,
        );
        await load(true);
      }),
    [load, runAction],
  );

  const queue = status?.queue ?? EMPTY_QUEUE;
  const exportUrl = (id: number, fmt: string) =>
    `${engineOrigin()}/browser/receipts/archives/${id}/export?format=${fmt}`;

  return (
    <div className="flex flex-col gap-2 p-2 text-[11px]">
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="font-semibold uppercase tracking-wider text-muted-foreground">
          Receipts archive
        </span>
        <span
          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
            status?.configured
              ? "bg-emerald-500/10 text-emerald-500"
              : "bg-amber-500/10 text-amber-600"
          }`}
        >
          {status?.configured ? "Webhook configured" : "Webhook not configured"}
        </span>
        <span className="ml-auto flex gap-1">
          <Button
            size="sm"
            variant="outline"
            disabled={busy !== ""}
            onClick={() => void load()}
            aria-label="Refresh receipt archive dashboard"
            title="Reload archives, webhook status and retry queue"
          >
            {busy === "loading" ? (
              <Loader2 size={11} className="animate-spin" />
            ) : (
              <RefreshCw size={11} />
            )}
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy !== ""}
            onClick={() => void prune()}
            title="Apply archive retention days and max-row rotation"
          >
            {busy === "prune" ? (
              <Loader2 size={11} className="animate-spin" />
            ) : (
              <Trash2 size={11} />
            )}
            Prune
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy !== ""}
            onClick={() => void processDue()}
            title="Deliver due webhook retry jobs now"
          >
            {busy === "process" ? (
              <Loader2 size={11} className="animate-spin" />
            ) : (
              <RotateCcw size={11} />
            )}
            Process due
          </Button>
        </span>
      </div>

      {status?.error && (
        <p className="rounded bg-destructive/10 p-1.5 text-destructive">
          Webhook config error: {status.error}
        </p>
      )}

      <div className="grid grid-cols-2 gap-1 rounded border border-border bg-background/50 p-1.5 font-mono text-[10px] text-muted-foreground">
        <span>archives: {archives.length}</span>
        <span>retrying: {queue.retrying}</span>
        <span>dead-letter: {queue.dead_letter}</span>
        <span>delivered: {queue.delivered}</span>
        <span>leased: {queue.leased ?? 0}</span>
        <span>jobs: {queue.total}</span>
        <span className="col-span-2">
          policy: max {status?.policy?.max_attempts ?? 6} attempts · backoff{" "}
          {status?.policy?.base_delay_seconds ?? 30}s →{" "}
          {status?.policy?.max_delay_seconds ?? 3600}s · worker{" "}
          {status?.policy?.worker_enabled === false ? "off" : "on"}
        </span>
        <span className="col-span-2">
          WORM ledger:{" "}
          {wormStatus?.enabled
            ? `${wormStatus.verified ? "verified" : "INVALID"} · ${wormStatus.archives ?? 0} archive(s) · ${wormStatus.attempts ?? 0} attempt(s)` +
              (wormStatus.backend ? ` · ${wormStatus.backend}` : "") +
              (wormStatus.backend === "s3" && wormStatus.bucket
                ? ` (${wormStatus.bucket}${wormStatus.object_lock_mode ? ` · ${wormStatus.object_lock_mode}` : ""}${wormStatus.retention_days ? ` · ${wormStatus.retention_days}d` : ""})`
                : "") +
              (wormStatus.required ? " · required" : "")
            : "disabled"}
        </span>
      </div>
      {wormStatus?.error && (
        <p className="rounded bg-destructive/10 p-1.5 text-destructive">
          WORM config: {wormStatus.error}
        </p>
      )}
      {wormStatus?.enabled && (wormStatus.errors?.length ?? 0) > 0 && (
        <p className="rounded bg-destructive/10 p-1.5 text-destructive">
          WORM error: {wormStatus.errors?.[0]?.filename}: {wormStatus.errors?.[0]?.error}
        </p>
      )}

      {error && (
        <div role="alert" className="flex items-start gap-1.5 rounded bg-destructive/10 p-1.5 text-destructive">
          <CircleAlert size={12} className="mt-0.5 shrink-0" />
          <span className="min-w-0 break-words">{error}</span>
        </div>
      )}
      {notice && (
        <div className="rounded bg-emerald-500/10 p-1.5 text-emerald-600 dark:text-emerald-400">
          {notice}
        </div>
      )}

      <div>
        <p className="mb-1 font-semibold uppercase tracking-wider text-[10px] text-muted-foreground">
          Archived snapshots
        </p>
        {archives.length === 0 ? (
          <p className="text-muted-foreground">No receipt archives yet.</p>
        ) : (
          archives.map((a) => (
            <div
              key={a.id}
              className="mb-1.5 rounded border border-border bg-card/30 p-1.5"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <Archive size={11} className="text-primary" />
                <span className="font-mono font-semibold">#{a.id}</span>
                <span className="truncate font-mono text-muted-foreground" title={a.session_id}>
                  {a.session_id}
                </span>
                <span
                  className={`rounded px-1 text-[9px] font-semibold ${
                    a.chain_valid
                      ? "bg-emerald-500/10 text-emerald-500"
                      : "bg-destructive/10 text-destructive"
                  }`}
                >
                  {a.chain_valid ? "chain valid" : "chain invalid"}
                </span>
                <span className="ml-auto text-[9px] text-muted-foreground">
                  {formatTime(a.created_at)}
                </span>
              </div>
              <div className="mt-0.5 flex flex-wrap gap-2 font-mono text-[10px] text-muted-foreground">
                <span>{a.step_count ?? 0} step(s)</span>
                <span>
                  webhook: {a.webhook_status || "not pushed"}
                  {a.webhook_attempts ? ` (${a.webhook_attempts} attempt(s))` : ""}
                </span>
                {a.anchored && <span>anchored: {a.anchor_transport || "yes"}</span>}
              </div>
              {a.webhook_error && (
                <p className="mt-0.5 truncate text-[10px] text-destructive" title={a.webhook_error}>
                  {a.webhook_error}
                </p>
              )}
              <div className="mt-1 flex flex-wrap items-center gap-1.5">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy !== ""}
                  onClick={() => void pushArchive(a.id)}
                  aria-label={`Push webhook archive ${a.id}`}
                  title="Push this archived snapshot to the configured signed webhook"
                >
                  {busy === `push-${a.id}` ? (
                    <Loader2 size={11} className="animate-spin" />
                  ) : (
                    <Upload size={11} />
                  )}
                  Push webhook
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={busy !== ""}
                  onClick={() => void deleteArchive(a.id)}
                  aria-label={`Delete archive ${a.id}`}
                  title="Delete this archived snapshot and its webhook jobs"
                >
                  {busy === `delete-${a.id}` ? (
                    <Loader2 size={11} className="animate-spin" />
                  ) : (
                    <Trash2 size={11} />
                  )}
                  Delete
                </Button>
                <span className="flex items-center gap-1 text-[10px] text-muted-foreground">
                  export:
                  {(["ndjson", "cef", "json"] as const).map((fmt) => (
                    <a
                      key={fmt}
                      href={exportUrl(a.id, fmt)}
                      download={`browser-receipts-archive-${a.id}.${fmt}`}
                      aria-label={`Export archive ${a.id} as ${fmt.toUpperCase()}`}
                      className="rounded border border-border px-1 py-0.5 font-mono uppercase text-primary hover:bg-muted"
                    >
                      {fmt}
                    </a>
                  ))}
                </span>
              </div>
            </div>
          ))
        )}
      </div>

      <div>
        <p className="mb-1 font-semibold uppercase tracking-wider text-[10px] text-muted-foreground">
          Webhook retry queue ({jobs.length})
        </p>
        {jobs.length === 0 ? (
          <p className="text-muted-foreground">No webhook retry/dead-letter jobs.</p>
        ) : (
          jobs.map((job) => (
            <div
              key={job.id}
              className="mb-1 rounded border border-border bg-card/30 p-1.5 font-mono text-[10px]"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-semibold">job #{job.id}</span>
                <span className="text-muted-foreground">archive #{job.archive_id}</span>
                <span
                  className={`rounded px-1 font-semibold ${
                    job.status === "delivered"
                      ? "bg-emerald-500/10 text-emerald-500"
                      : job.status === "dead_letter"
                        ? "bg-destructive/10 text-destructive"
                        : "bg-amber-500/10 text-amber-600"
                  }`}
                >
                  {job.status}
                </span>
                <span className="text-muted-foreground">
                  attempts {job.attempts}/{job.max_attempts}
                </span>
                {job.status !== "delivered" && (
                  <Button
                    size="sm"
                    variant="outline"
                    className="ml-auto h-6 px-1.5"
                    disabled={busy !== ""}
                    onClick={() => void retryJob(job.id)}
                    aria-label={`Retry webhook job ${job.id}`}
                    title="Reset attempts and retry this webhook delivery now"
                  >
                    {busy === `retry-${job.id}` ? (
                      <Loader2 size={10} className="animate-spin" />
                    ) : (
                      <RotateCcw size={10} />
                    )}
                    Retry
                  </Button>
                )}
              </div>
              <div className="mt-0.5 text-muted-foreground">
                next: {formatTime(job.next_attempt_at)} · updated:{" "}
                {formatTime(job.updated_at)}
                {job.last_http_status ? ` · HTTP ${job.last_http_status}` : ""}
              </div>
              {job.lease_owner && (
                <div className="mt-0.5 text-[10px] text-amber-600 dark:text-amber-400">
                  leased by {job.lease_owner} until {formatTime(job.lease_expires_at)}
                </div>
              )}
              {job.last_error && (
                <p className="mt-0.5 break-words text-destructive" title={job.last_error}>
                  {job.last_error}
                </p>
              )}
            </div>
          ))
        )}
      </div>

      <div>
        <p className="mb-1 font-semibold uppercase tracking-wider text-[10px] text-muted-foreground">
          Webhook delivery attempts ({attempts.length})
        </p>
        {attempts.length === 0 ? (
          <p className="text-muted-foreground">No delivery attempts recorded yet.</p>
        ) : (
          attempts.map((att) => (
            <div
              key={att.id}
              className="mb-1 rounded border border-border bg-card/30 p-1.5 font-mono text-[10px]"
            >
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-semibold">attempt #{att.attempt_no}</span>
                <span className="text-muted-foreground">archive #{att.archive_id}</span>
                {att.job_id != null && (
                  <span className="text-muted-foreground">job #{att.job_id}</span>
                )}
                <span
                  className={`rounded px-1 font-semibold ${
                    att.status === "delivered"
                      ? "bg-emerald-500/10 text-emerald-500"
                      : "bg-destructive/10 text-destructive"
                  }`}
                >
                  {att.status}
                </span>
                {att.http_status != null && <span>HTTP {att.http_status}</span>}
                <span className="ml-auto text-muted-foreground">
                  {formatTime(att.finished_at)}
                </span>
              </div>
              <div className="mt-0.5 flex flex-wrap gap-2 text-muted-foreground">
                {att.duration_ms != null && <span>{att.duration_ms}ms</span>}
                {att.worker_id && <span>worker {att.worker_id}</span>}
                {att.signature && <span>sig {att.signature.slice(0, 12)}…</span>}
              </div>
              {att.error && (
                <p className="mt-0.5 break-words text-destructive" title={att.error}>
                  {att.error}
                </p>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
}
