import { useCallback, useEffect, useState } from "react";
import { Button } from "../ui/button";
import {
  Ban,
  CircleAlert,
  Loader2,
  Plus,
  RefreshCw,
  ShieldCheck,
  Users,
} from "lucide-react";
import { localFetch } from "../../utils/api";

export const MANDATE_CAPABILITIES = [
  "navigate",
  "click",
  "type",
  "upload",
  "download",
  "evaluate",
  "api",
  "webmcp",
] as const;

interface Mandate {
  id: number;
  name: string;
  team_id?: number | null;
  created_by?: string;
  origins: string[];
  capabilities: string[];
  max_actions: number;
  used_actions: number;
  remaining_actions: number;
  require_approval: boolean;
  active: boolean;
  expires_at?: number | null;
  note?: string;
  created_at?: number | null;
  revoked_at?: number | null;
  status: string;
}

export interface MandatePanelProps {
  adminKey: string;
  onAdminKeyChange: (key: string) => void;
  selectedMandateId: number | null;
  onSelectMandate: (id: number | null) => void;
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

function splitList(raw: string): string[] {
  return raw
    .split(/[,\n]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

/**
 * Team mandates / browser policy management.
 *
 * Mandates are operator-created capability-scoped grants: origin allowlist,
 * capability list, action budget, expiry and approval requirement. Selecting
 * one applies it when the next Agent Browser session is opened; revoking it
 * immediately refuses further actions in bound sessions.
 */
export function MandatePanel({
  adminKey,
  onAdminKeyChange,
  selectedMandateId,
  onSelectMandate,
}: MandatePanelProps) {
  const [mandates, setMandates] = useState<Mandate[]>([]);
  const [name, setName] = useState("");
  const [origins, setOrigins] = useState("");
  const [capabilities, setCapabilities] = useState<string[]>([
    "navigate",
    "click",
    "type",
  ]);
  const [maxActions, setMaxActions] = useState("25");
  const [ttlSeconds, setTtlSeconds] = useState("3600");
  const [teamId, setTeamId] = useState("");
  const [requireApproval, setRequireApproval] = useState(true);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setBusy("loading");
    try {
      const res = await localFetch("/browser/mandates?include_revoked=true&limit=100");
      if (!res.ok) throw new Error(await apiError(res));
      const body = (await res.json()) as { mandates?: Mandate[] };
      setMandates(body.mandates ?? []);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (!quiet) setBusy("");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const toggleCapability = useCallback((cap: string) => {
    setCapabilities((prev) =>
      prev.includes(cap) ? prev.filter((c) => c !== cap) : [...prev, cap],
    );
  }, []);

  const createMandate = useCallback(async () => {
    setError("");
    setNotice("");
    if (!adminKey.trim()) {
      setError("Enter the operator admin key to create a mandate.");
      return;
    }
    const originList = splitList(origins);
    if (!name.trim() || originList.length === 0 || capabilities.length === 0) {
      setError("Name, at least one origin and one capability are required.");
      return;
    }
    setBusy("creating");
    try {
      const payload: Record<string, unknown> = {
        name: name.trim(),
        origins: originList,
        capabilities,
        max_actions: Number(maxActions),
        require_approval: requireApproval,
        note: note.trim(),
      };
      if (ttlSeconds.trim()) payload.ttl_seconds = Number(ttlSeconds);
      if (teamId.trim()) payload.team_id = Number(teamId);
      const res = await localFetch("/browser/mandates", {
        method: "POST",
        headers: { "X-Admin-Api-Key": adminKey.trim() },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(await apiError(res));
      const body = (await res.json()) as Mandate;
      setNotice(
        `Created mandate #${body.id} ${body.name} ` +
        `(${body.origins?.join(", ")} · ${body.remaining_actions} actions)`,
      );
      setName("");
      setOrigins("");
      setNote("");
      onSelectMandate(body.id);
      await load(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }, [
    adminKey, capabilities, load, maxActions, name, note, onSelectMandate,
    origins, requireApproval, teamId, ttlSeconds,
  ]);

  const revokeMandate = useCallback(async (id: number) => {
    setError("");
    setNotice("");
    if (!adminKey.trim()) {
      setError("Enter the operator admin key to revoke a mandate.");
      return;
    }
    setBusy(`revoke-${id}`);
    try {
      const res = await localFetch(`/browser/mandates/${id}/revoke`, {
        method: "POST",
        headers: { "X-Admin-Api-Key": adminKey.trim() },
      });
      if (!res.ok) throw new Error(await apiError(res));
      setNotice(`Revoked mandate #${id}; bound sessions will refuse further actions.`);
      if (selectedMandateId === id) onSelectMandate(null);
      await load(true);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy("");
    }
  }, [adminKey, load, onSelectMandate, selectedMandateId]);

  const activeCount = mandates.filter((m) => m.status === "active").length;

  return (
    <div className="flex flex-col gap-2 p-2 text-[11px]">
      <div className="flex flex-wrap items-center gap-1.5">
        <ShieldCheck size={12} className="text-primary" />
        <span className="font-semibold uppercase tracking-wider text-muted-foreground">
          Team mandates
        </span>
        <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
          {activeCount} active / {mandates.length} total
        </span>
        <Button
          size="sm"
          variant="outline"
          className="ml-auto"
          disabled={busy !== ""}
          onClick={() => void load()}
          aria-label="Refresh browser mandates"
          title="Reload mandates"
        >
          {busy === "loading" ? (
            <Loader2 size={11} className="animate-spin" />
          ) : (
            <RefreshCw size={11} />
          )}
        </Button>
      </div>

      <label className="flex flex-col gap-0.5 text-[10px] text-muted-foreground">
        Operator admin key
        <input
          type="password"
          value={adminKey}
          onChange={(e) => onAdminKeyChange(e.target.value)}
          placeholder="X-Admin-Api-Key (create / revoke)"
          autoComplete="off"
          spellCheck={false}
          className="rounded border border-border bg-background px-1.5 py-1 text-[11px] text-foreground outline-none"
        />
      </label>

      {selectedMandateId !== null && (
        <div className="flex items-center justify-between gap-1.5 rounded bg-primary/10 px-1.5 py-1 text-[10px] text-primary">
          <span>Next session will use mandate #{selectedMandateId}</span>
          <button
            type="button"
            onClick={() => onSelectMandate(null)}
            className="underline hover:no-underline"
            aria-label="Clear selected mandate"
          >
            Clear
          </button>
        </div>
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

      <div className="rounded border border-border bg-card/30 p-1.5">
        <p className="mb-1 font-semibold uppercase tracking-wider text-[10px] text-muted-foreground">
          Create mandate
        </p>
        <div className="flex flex-col gap-1.5">
          <label className="flex flex-col gap-0.5 text-[10px] text-muted-foreground">
            Mandate name
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Checkout research — Friday"
              className="rounded border border-border bg-background px-1.5 py-1 text-[11px] text-foreground outline-none"
            />
          </label>
          <label className="flex flex-col gap-0.5 text-[10px] text-muted-foreground">
            Origins (comma separated, no wildcards)
            <input
              value={origins}
              onChange={(e) => setOrigins(e.target.value)}
              placeholder="example.com, shop.example.com"
              className="rounded border border-border bg-background px-1.5 py-1 font-mono text-[11px] text-foreground outline-none"
            />
          </label>
          <div className="flex flex-wrap gap-1">
            {MANDATE_CAPABILITIES.map((cap) => {
              const checked = capabilities.includes(cap);
              return (
                <label
                  key={cap}
                  className={`flex cursor-pointer items-center gap-1 rounded border px-1 py-0.5 text-[10px] ${
                    checked
                      ? "border-primary/40 bg-primary/10 text-primary"
                      : "border-border text-muted-foreground"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={checked}
                    onChange={() => toggleCapability(cap)}
                    aria-label={`Capability ${cap}`}
                    className="h-3 w-3"
                  />
                  {cap}
                </label>
              );
            })}
          </div>
          <div className="flex gap-1.5">
            <label className="flex flex-1 flex-col gap-0.5 text-[10px] text-muted-foreground">
              Max actions
              <input
                type="number"
                min={1}
                value={maxActions}
                onChange={(e) => setMaxActions(e.target.value)}
                className="rounded border border-border bg-background px-1.5 py-1 text-[11px] text-foreground outline-none"
              />
            </label>
            <label className="flex flex-1 flex-col gap-0.5 text-[10px] text-muted-foreground">
              TTL seconds
              <input
                type="number"
                min={1}
                value={ttlSeconds}
                onChange={(e) => setTtlSeconds(e.target.value)}
                className="rounded border border-border bg-background px-1.5 py-1 text-[11px] text-foreground outline-none"
              />
            </label>
            <label className="flex flex-1 flex-col gap-0.5 text-[10px] text-muted-foreground">
              Team ID (optional)
              <input
                type="number"
                min={1}
                value={teamId}
                onChange={(e) => setTeamId(e.target.value)}
                className="rounded border border-border bg-background px-1.5 py-1 text-[11px] text-foreground outline-none"
              />
            </label>
          </div>
          <label className="flex items-center gap-1.5 text-[10px] text-muted-foreground">
            <input
              type="checkbox"
              checked={requireApproval}
              onChange={(e) => setRequireApproval(e.target.checked)}
              aria-label="Require approval on mandate"
              className="h-3 w-3"
            />
            Require approval on sessions bound to this mandate
          </label>
          <label className="flex flex-col gap-0.5 text-[10px] text-muted-foreground">
            Note (optional)
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Why this grant exists / task id"
              className="rounded border border-border bg-background px-1.5 py-1 text-[11px] text-foreground outline-none"
            />
          </label>
          <Button
            size="sm"
            disabled={busy !== ""}
            onClick={() => void createMandate()}
            aria-label="Create browser mandate"
          >
            {busy === "creating" ? (
              <Loader2 size={11} className="animate-spin" />
            ) : (
              <Plus size={11} />
            )}
            Create mandate
          </Button>
        </div>
      </div>

      <div>
        <p className="mb-1 flex items-center gap-1 font-semibold uppercase tracking-wider text-[10px] text-muted-foreground">
          <Users size={10} /> Mandates
        </p>
        {mandates.length === 0 ? (
          <p className="text-muted-foreground">No browser mandates created yet.</p>
        ) : (
          mandates.map((m) => {
            const selected = selectedMandateId === m.id;
            const active = m.status === "active";
            return (
              <div
                key={m.id}
                className={`mb-1.5 rounded border p-1.5 ${
                  selected
                    ? "border-primary/50 bg-primary/5"
                    : "border-border bg-card/30"
                }`}
              >
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-mono font-semibold">#{m.id}</span>
                  <span className="min-w-0 flex-1 truncate font-medium" title={m.name}>
                    {m.name}
                  </span>
                  <span
                    className={`rounded px-1 text-[9px] font-semibold ${
                      active
                        ? "bg-emerald-500/10 text-emerald-500"
                        : m.status === "revoked"
                          ? "bg-destructive/10 text-destructive"
                          : "bg-amber-500/10 text-amber-600"
                    }`}
                  >
                    {m.status}
                  </span>
                </div>
                <div className="mt-0.5 font-mono text-[10px] text-muted-foreground">
                  origins: {m.origins.join(", ")}
                </div>
                <div className="font-mono text-[10px] text-muted-foreground">
                  caps: {m.capabilities.join(", ")}
                </div>
                <div className="mt-0.5 flex flex-wrap gap-2 text-[10px] text-muted-foreground">
                  <span>
                    actions: {m.used_actions}/{m.max_actions} ({m.remaining_actions} left)
                  </span>
                  <span>
                    expires: {m.expires_at ? new Date(m.expires_at * 1000).toLocaleString() : "never"}
                  </span>
                  {m.team_id != null && <span>team #{m.team_id}</span>}
                  {m.require_approval && <span>approval required</span>}
                </div>
                {m.note && (
                  <p className="mt-0.5 truncate text-[10px] text-muted-foreground" title={m.note}>
                    {m.note}
                  </p>
                )}
                <div className="mt-1 flex flex-wrap gap-1.5">
                  <Button
                    size="sm"
                    variant={selected ? "default" : "outline"}
                    disabled={!active || busy !== ""}
                    onClick={() => onSelectMandate(selected ? null : m.id)}
                    aria-label={`Use mandate ${m.id} for new session`}
                    title="Bind the next Agent Browser session to this mandate"
                  >
                    {selected ? "Selected" : "Use for new session"}
                  </Button>
                  {m.status !== "revoked" && (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={busy !== ""}
                      onClick={() => void revokeMandate(m.id)}
                      aria-label={`Revoke mandate ${m.id}`}
                      title="Revoke immediately; bound sessions refuse further actions"
                    >
                      {busy === `revoke-${m.id}` ? (
                        <Loader2 size={11} className="animate-spin" />
                      ) : (
                        <Ban size={11} />
                      )}
                      Revoke
                    </Button>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
