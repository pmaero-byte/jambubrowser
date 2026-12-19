import { useCallback, useEffect, useState } from "react";
import { Button } from "../ui/button";
import {
  Anchor,
  CircleAlert,
  ExternalLink,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { engineOrigin, localFetch } from "../../utils/api";
import { parseApiError } from "./sessionUtils";

interface ReceiptStep {
  seq: number;
  action: string;
  outcome: string;
  url?: string;
  ref?: string | null;
  detail?: string;
  step_hash?: string;
  ts?: number;
}

interface ReceiptsView {
  count?: number;
  steps?: ReceiptStep[];
  chain_valid?: boolean;
  verified_from_genesis?: boolean;
  chain_genesis?: string | null;
  chain_head?: string | null;
  merkle_root?: string | null;
}

interface EvidenceView {
  id?: number;
  kind?: string;
  payload_hash?: string;
  public_key?: string;
  signature?: string;
  anchored?: boolean;
  anchor_signature?: string;
  anchor_cluster?: string;
  anchor_transport?: string;
  anchored_at?: number;
  verification?: { valid?: boolean; reason?: string | null };
  subject?: { steps?: number; session_id?: string; chain_valid?: boolean };
  archive?: { id?: number };
}

interface AnchorView {
  bundle_id?: number;
  payload_hash?: string;
  signature?: string;
  cluster?: string;
  transport?: string;
  explorer_url?: string;
  anchored?: boolean;
}

function shortHash(value?: string | null): string {
  if (!value) return "—";
  return value.length > 18 ? `${value.slice(0, 18)}…` : value;
}

/**
 * Receipts, signed evidence and payload-hash anchoring for one live browser
 * session. The chain is fetched directly from the engine; signing and
 * anchoring are explicit operator actions so nothing is claimed by the model.
 */
export function SessionReceiptsPanel({ sessionId }: { sessionId: string }) {
  const [receipts, setReceipts] = useState<ReceiptsView | null>(null);
  const [evidence, setEvidence] = useState<EvidenceView | null>(null);
  const [anchor, setAnchor] = useState<AnchorView | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [archiveId, setArchiveId] = useState<number | null>(null);
  const [busy, setBusy] = useState<
    "" | "loading" | "signing" | "anchoring" | "archiving" | "pushing"
  >("");

  const load = useCallback(async () => {
    if (!sessionId) return;
    setBusy("loading");
    setError("");
    try {
      const res = await localFetch(
        `/browser/sessions/${encodeURIComponent(sessionId)}/receipts`,
      );
      if (!res.ok) {
        throw new Error(parseApiError(await res.json().catch(() => null), res.status).message);
      }
      setReceipts((await res.json()) as ReceiptsView);
      const ev = await localFetch(
        `/browser/sessions/${encodeURIComponent(sessionId)}/evidence`,
      );
      if (ev.ok) {
        const body = (await ev.json()) as EvidenceView;
        setEvidence(body);
        if (body.anchored) {
          setAnchor({
            bundle_id: body.id,
            payload_hash: body.payload_hash,
            signature: body.anchor_signature,
            cluster: body.anchor_cluster,
            transport: body.anchor_transport,
            explorer_url: body.anchor_cluster === "devnet"
              ? `https://explorer.solana.com/tx/${body.anchor_signature}?cluster=devnet`
              : "",
          });
        }
      } else if (ev.status === 404) {
        setEvidence(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }, [sessionId]);

  useEffect(() => {
    setEvidence(null);
    setAnchor(null);
    setNotice("");
    void load();
  }, [load]);

  const signEvidence = useCallback(async () => {
    if (!sessionId) return;
    setBusy("signing");
    setError("");
    setNotice("");
    try {
      const res = await localFetch(
        `/browser/sessions/${encodeURIComponent(sessionId)}/evidence`,
        { method: "POST" },
      );
      if (!res.ok) {
        throw new Error(parseApiError(await res.json().catch(() => null), res.status).message);
      }
      const body = (await res.json()) as EvidenceView;
      setEvidence(body);
      if (body.archive?.id) setArchiveId(body.archive.id);
      setAnchor(null);
      setNotice(
        `Signed evidence bundle #${body.id ?? "?"} (${body.verification?.valid ? "verified" : "invalid"})`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }, [sessionId]);

  const anchorEvidence = useCallback(async () => {
    if (!sessionId || !evidence?.id) return;
    setBusy("anchoring");
    setError("");
    setNotice("");
    try {
      const res = await localFetch(
        `/browser/sessions/${encodeURIComponent(sessionId)}/evidence/anchor`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ bundle_id: evidence.id }),
        },
      );
      if (!res.ok) {
        throw new Error(parseApiError(await res.json().catch(() => null), res.status).message);
      }
      const body = (await res.json()) as AnchorView & { bundle?: EvidenceView };
      setAnchor(body);
      if (body.bundle) setEvidence(body.bundle);
      setNotice(
        body.transport === "solana"
          ? `Anchored payload hash on ${body.cluster}`
          : "Offline mock anchor recorded (not an external chain transaction)",
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }, [sessionId, evidence]);

  const archiveSnapshot = useCallback(async () => {
    if (!sessionId) return;
    setBusy("archiving");
    setError("");
    setNotice("");
    try {
      const res = await localFetch(
        `/browser/sessions/${encodeURIComponent(sessionId)}/receipts/archive`,
        { method: "POST" },
      );
      if (!res.ok) {
        throw new Error(parseApiError(await res.json().catch(() => null), res.status).message);
      }
      const body = (await res.json()) as { id?: number; step_count?: number };
      const steps = body.step_count ?? receipts?.steps?.length ?? receipts?.count ?? 0;
      if (body.id) setArchiveId(body.id);
      setNotice(
        `Archived receipt snapshot #${body.id ?? "?"} (${steps} step(s))`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }, [sessionId, receipts]);

  const pushWebhook = useCallback(async () => {
    if (!archiveId) return;
    setBusy("pushing");
    setError("");
    setNotice("");
    try {
      const res = await localFetch(
        `/browser/receipts/archives/${archiveId}/push`,
        { method: "POST" },
      );
      if (!res.ok) {
        const parsed = parseApiError(await res.json().catch(() => null), res.status);
        throw new Error(parsed.message);
      }
      const body = (await res.json()) as { delivered?: boolean; signature?: string };
      setNotice(
        `Webhook delivered archive #${archiveId}` +
        (body.signature ? ` (hmac ${body.signature.slice(0, 12)}…)` : ""),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }, [archiveId]);

  const exportUrl = (format: string) =>
    `${engineOrigin()}/browser/sessions/${encodeURIComponent(sessionId)}/receipts/export?format=${format}`;

  if (!sessionId) {
    return (
      <p className="px-3 py-4 text-[11px] text-muted-foreground">
        Open a browser session to inspect its receipt chain and evidence.
      </p>
    );
  }

  const steps = receipts?.steps ?? [];
  const latestSteps = [...steps].slice(-20).reverse();
  const chainValid = receipts?.chain_valid;
  const anchored = Boolean(evidence?.anchored || anchor?.signature);

  return (
    <div className="flex flex-col gap-2 p-2 text-[11px]">
      <div className="flex items-center justify-between gap-2">
        <span
          className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
            chainValid
              ? "bg-emerald-500/10 text-emerald-500"
              : "bg-destructive/10 text-destructive"
          }`}
        >
          <ShieldCheck size={10} className="mr-1 inline" />
          {chainValid ? "Chain valid" : "Chain invalid"}
        </span>
        <span className="text-[10px] text-muted-foreground">
          {receipts?.count ?? 0} step(s) · from genesis {String(receipts?.verified_from_genesis ?? false)}
        </span>
        <Button
          size="sm"
          variant="outline"
          disabled={busy !== ""}
          onClick={() => void load()}
          aria-label="Refresh receipts"
          title="Refresh receipt chain and evidence status"
        >
          {busy === "loading" ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />}
        </Button>
      </div>

      <div className="rounded border border-border bg-background/50 p-1.5 font-mono text-[10px] text-muted-foreground">
        <div title={receipts?.chain_genesis ?? ""}>genesis: {shortHash(receipts?.chain_genesis)}</div>
        <div title={receipts?.chain_head ?? ""}>head: {shortHash(receipts?.chain_head)}</div>
        <div title={receipts?.merkle_root ?? ""}>merkle: {shortHash(receipts?.merkle_root)}</div>
      </div>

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

      <div className="flex flex-wrap gap-1.5">
        <Button
          size="sm"
          variant="outline"
          disabled={busy !== ""}
          onClick={() => void signEvidence()}
        >
          {busy === "signing" ? <Loader2 size={11} className="mr-1 animate-spin" /> : null}
          Sign evidence bundle
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy !== "" || !evidence?.id || anchored}
          onClick={() => void anchorEvidence()}
          title={anchored ? "This bundle is already anchored" : "Anchor payload_hash through MeshPay"}
        >
          {busy === "anchoring" ? <Loader2 size={11} className="mr-1 animate-spin" /> : <Anchor size={11} className="mr-1" />}
          Anchor hash
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy !== ""}
          onClick={() => void archiveSnapshot()}
          title="Persist an immutable receipt snapshot in SQLite"
        >
          {busy === "archiving" ? <Loader2 size={11} className="mr-1 animate-spin" /> : null}
          Archive snapshot
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={busy !== "" || !archiveId}
          onClick={() => void pushWebhook()}
          title="Push the latest archive to the configured signed SIEM webhook"
        >
          {busy === "pushing" ? <Loader2 size={11} className="mr-1 animate-spin" /> : null}
          Push SIEM webhook
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted-foreground">
        <span>SIEM export:</span>
        {(["ndjson", "cef", "json"] as const).map((fmt) => (
          <a
            key={fmt}
            href={exportUrl(fmt)}
            download={`browser-receipts-${sessionId}.${fmt}`}
            className="rounded border border-border px-1.5 py-0.5 font-mono uppercase text-primary hover:bg-muted"
          >
            {fmt}
          </a>
        ))}
      </div>

      {evidence && (
        <div className="rounded border border-border bg-card/30 p-1.5 font-mono text-[10px] text-muted-foreground">
          <div>
            bundle #{evidence.id} · {evidence.verification?.valid ? "signature+chain VALID" : "INVALID"}
          </div>
          <div title={evidence.payload_hash ?? ""}>payload: {shortHash(evidence.payload_hash)}</div>
          <div title={evidence.signature ?? ""}>signature: {shortHash(evidence.signature)}</div>
          {anchored && (
            <div className="mt-1">
              anchor: {anchor?.transport || evidence.anchor_transport || "?"} ·
              {" "}{anchor?.cluster || evidence.anchor_cluster || "?"} ·
              {" "}{shortHash(anchor?.signature || evidence.anchor_signature)}
            </div>
          )}
          {anchor?.transport === "solana" && anchor.explorer_url && (
            <a
              href={anchor.explorer_url}
              target="_blank"
              rel="noreferrer"
              className="mt-0.5 inline-flex items-center gap-1 text-primary hover:underline"
            >
              explorer <ExternalLink size={10} />
            </a>
          )}
          {anchored && (anchor?.transport || evidence.anchor_transport) === "mock" && (
            <p className="mt-0.5 font-sans text-[10px] text-amber-600 dark:text-amber-400">
              Mock anchor only (offline label; no external chain transaction). Configure
              JAMBU_MESHPAY_CLUSTER + keypair for Solana.
            </p>
          )}
        </div>
      )}

      <div className="min-h-0 flex-1">
        <p className="mb-1 font-semibold uppercase tracking-wider text-[10px] text-muted-foreground">
          Receipt steps {steps.length > 20 ? `(latest 20 of ${steps.length})` : ""}
        </p>
        {latestSteps.length === 0 ? (
          <p className="text-muted-foreground">No receipts recorded yet.</p>
        ) : (
          latestSteps.map((step) => (
            <div
              key={step.seq}
              className="flex gap-1.5 border-b border-border/40 py-1 font-mono text-[10px]"
            >
              <span className="shrink-0 text-muted-foreground">#{step.seq}</span>
              <span className="shrink-0 text-primary">{step.action}</span>
              <span
                className={`shrink-0 ${
                  step.outcome === "ok"
                    ? "text-emerald-500"
                    : step.outcome === "blocked" || step.outcome === "reverted"
                      ? "text-amber-600"
                      : "text-destructive"
                }`}
              >
                {step.outcome}
              </span>
              <span className="min-w-0 truncate text-muted-foreground" title={step.detail || step.url || ""}>
                {step.ref ? `${step.ref} ` : ""}
                {step.detail || step.url || ""}
              </span>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
