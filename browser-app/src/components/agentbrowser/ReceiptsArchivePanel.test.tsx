import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ReceiptsArchivePanel } from "./ReceiptsArchivePanel";
import { localFetch } from "../../utils/api";

vi.mock("../../utils/api", () => ({
  localFetch: vi.fn(),
  engineOrigin: () => "http://127.0.0.1:8001",
}));

const mockFetch = vi.mocked(localFetch);

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const archiveRow = {
  id: 1,
  session_id: "bs-archive-demo",
  created_at: 1_700_000_000,
  step_count: 2,
  chain_valid: true,
  webhook_status: "failed",
  webhook_attempts: 2,
  webhook_error: "HTTP 500: receiver down",
  anchored: true,
  anchor_transport: "mock",
};

const statusBody = {
  configured: true,
  error: null,
  policy: {
    max_attempts: 6,
    base_delay_seconds: 30,
    max_delay_seconds: 3600,
    interval_seconds: 30,
    worker_enabled: true,
  },
  queue: {
    queued: 0,
    retrying: 1,
    dead_letter: 1,
    delivered: 2,
    leased: 1,
    open: 1,
    total: 4,
  },
};

const jobRow = {
  id: 9,
  archive_id: 1,
  status: "dead_letter",
  attempts: 3,
  max_attempts: 3,
  next_attempt_at: 1_700_000_200,
  last_error: "HTTP 500: receiver down",
  last_http_status: 500,
  updated_at: 1_700_000_100,
  lease_owner: "worker-a:abc123",
  lease_expires_at: 1_700_000_120,
};

const attemptRow = {
  id: 4,
  job_id: 9,
  archive_id: 1,
  attempt_no: 2,
  status: "failed",
  http_status: 500,
  error: "HTTP 500: receiver down",
  signature: null,
  duration_ms: 45,
  worker_id: "worker-a:abc123",
  started_at: 1_700_000_099,
  finished_at: 1_700_000_100,
};

describe("ReceiptsArchivePanel", () => {
  beforeEach(() => {
    mockFetch.mockReset();
  });

  it("lists archives + retry jobs and drives prune/process/push/retry/delete", async () => {
    let archives = [archiveRow];
    mockFetch.mockImplementation(async (path: string, options?: RequestInit) => {
      const p = String(path);
      const method = (options?.method || "GET").toUpperCase();
      if (p.startsWith("/browser/receipts/archives?")) {
        return jsonResponse({ archives, count: archives.length });
      }
      if (p === "/browser/receipts/webhook/status") {
        return jsonResponse(statusBody);
      }
      if (p.startsWith("/browser/receipts/webhook/jobs?")) {
        return jsonResponse({ jobs: [jobRow], count: 1 });
      }
      if (p.startsWith("/browser/receipts/webhook/attempts?")) {
        return jsonResponse({
          attempts: [attemptRow], count: 1,
          stats: { delivered: 0, failed: 1, total: 1 },
        });
      }
      if (p === "/browser/receipts/worm/status") {
        return jsonResponse({
          enabled: true, backend: "s3", bucket: "worm-bucket",
          object_lock_mode: "COMPLIANCE", retention_days: 30,
          required: false, ready: true, records: 2,
          archives: 1, attempts: 1, valid: 2, invalid: 0, verified: true,
          errors: [],
        });
      }
      if (p === "/browser/receipts/archives/prune" && method === "POST") {
        return jsonResponse({
          removed: 1,
          removed_expired: 1,
          removed_over_limit: 0,
          removed_orphan_jobs: 0,
        });
      }
      if (p === "/browser/receipts/webhook/process" && method === "POST") {
        return jsonResponse({
          processed: 1, delivered: 1, failed: 0, dead_lettered: 0,
          configured: true,
        });
      }
      if (p === "/browser/receipts/archives/1/push" && method === "POST") {
        return jsonResponse({
          archive_id: 1, delivered: true, status: "delivered",
          signature: "abcdef1234567890",
        });
      }
      if (p === "/browser/receipts/webhook/jobs/9/retry" && method === "POST") {
        return jsonResponse({
          archive_id: 1, delivered: true, status: "delivered",
          signature: "abcdef1234567890",
          job: { ...jobRow, status: "delivered", attempts: 0 },
        });
      }
      if (p === "/browser/receipts/archives/1" && method === "DELETE") {
        archives = [];
        return jsonResponse({ deleted: true, archive_id: 1 });
      }
      throw new Error(`unexpected ${method} ${p}`);
    });

    render(<ReceiptsArchivePanel />);
    await waitFor(() => expect(screen.getByText("bs-archive-demo")).toBeInTheDocument());
    expect(screen.getByText("#1")).toBeInTheDocument();
    expect(screen.getByText("Webhook configured")).toBeInTheDocument();
    expect(screen.getByText(/webhook: failed \(2 attempt\(s\)\)/)).toBeInTheDocument();
    expect(screen.getAllByText(/HTTP 500: receiver down/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/job #9/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/attempts 3\/3/)).toBeInTheDocument();
    expect(screen.getByText(/dead-letter: 1/)).toBeInTheDocument();
    expect(screen.getByText(/leased: 1/)).toBeInTheDocument();
    expect(screen.getByText(/leased by worker-a:abc123/)).toBeInTheDocument();
    expect(screen.getByText("attempt #2")).toBeInTheDocument();
    expect(screen.getByText(/worker worker-a:abc123/)).toBeInTheDocument();
    expect(screen.getByText("45ms")).toBeInTheDocument();
    expect(
      screen.getByText(
        /WORM ledger: verified · 1 archive\(s\) · 1 attempt\(s\) · s3 \(worm-bucket · COMPLIANCE · 30d\)/,
      ),
    ).toBeInTheDocument();

    const exportLink = screen.getByLabelText("Export archive 1 as NDJSON");
    expect(exportLink.getAttribute("href")).toBe(
      "http://127.0.0.1:8001/browser/receipts/archives/1/export?format=ndjson",
    );
    expect(screen.getByLabelText("Export archive 1 as CEF")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Prune$/i }));
    await waitFor(() =>
      expect(screen.getByText(/Pruned 1 archive\(s\) \(1 expired, 0 over limit, 0 orphan jobs\)/))
        .toBeInTheDocument(),
    );

    fireEvent.click(screen.getByRole("button", { name: /Process due/i }));
    await waitFor(() =>
      expect(screen.getByText(/Processed 1 due job\(s\): 1 delivered, 0 failed, 0 dead-lettered/))
        .toBeInTheDocument(),
    );

    fireEvent.click(screen.getByLabelText("Push webhook archive 1"));
    await waitFor(() =>
      expect(screen.getByText(/Webhook delivered archive #1 \(hmac abcdef123456…\)/))
        .toBeInTheDocument(),
    );

    fireEvent.click(screen.getByLabelText("Retry webhook job 9"));
    await waitFor(() =>
      expect(screen.getByText(/Retried webhook job #9: delivered\./)).toBeInTheDocument(),
    );

    fireEvent.click(screen.getByLabelText("Delete archive 1"));
    await waitFor(() =>
      expect(screen.getByText(/Deleted archive snapshot #1\./)).toBeInTheDocument(),
    );
    await waitFor(() =>
      expect(screen.getByText(/No receipt archives yet\./)).toBeInTheDocument(),
    );
  });
});
