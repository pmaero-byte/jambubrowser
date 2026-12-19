import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SessionReceiptsPanel } from "./SessionReceiptsPanel";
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

const receipts = {
  count: 2,
  steps: [
    { seq: 1, action: "navigate", outcome: "ok", url: "https://example.com/" },
    { seq: 2, action: "click", outcome: "blocked", ref: "@e3", detail: "approval required" },
  ],
  chain_valid: true,
  verified_from_genesis: true,
  chain_genesis: "a".repeat(64),
  chain_head: "b".repeat(64),
  merkle_root: "c".repeat(64),
};

const evidence = {
  id: 7,
  kind: "browser_session",
  payload_hash: "d".repeat(64),
  public_key: "e".repeat(64),
  signature: "f".repeat(128),
  anchored: false,
  verification: { valid: true, reason: null },
  subject: { steps: 2, session_id: "bs-1", chain_valid: true },
};

describe("SessionReceiptsPanel", () => {
  beforeEach(() => {
    mockFetch.mockReset();
  });

  it("shows chain status + steps and signs then anchors evidence", async () => {
    let evidenceSigned = false;
    mockFetch.mockImplementation(async (path: string, options?: RequestInit) => {
      if (path.endsWith("/receipts")) return jsonResponse(receipts);
      if (path.endsWith("/evidence") && !options?.method) {
        return jsonResponse(
          evidenceSigned ? { ...evidence, id: 8 } : { detail: "none" },
          evidenceSigned ? 200 : 404,
        );
      }
      if (path.endsWith("/evidence") && options?.method === "POST") {
        evidenceSigned = true;
        return jsonResponse(evidence);
      }
      if (path.endsWith("/receipts/archive")) {
        return jsonResponse({ id: 11, step_count: 2, chain_valid: true });
      }
      if (path.endsWith("/archives/11/push")) {
        return jsonResponse({
          archive_id: 11, delivered: true, status: "delivered",
          signature: "abcdef1234567890",
        });
      }
      if (path.endsWith("/evidence/anchor")) {
        return jsonResponse({
          bundle_id: 7,
          payload_hash: evidence.payload_hash,
          signature: "mock:" + "1".repeat(32),
          cluster: "mock",
          transport: "mock",
          explorer_url: "",
          anchored: true,
          bundle: { ...evidence, anchored: true, anchor_signature: "mock:" + "1".repeat(32),
            anchor_cluster: "mock", anchor_transport: "mock" },
        });
      }
      throw new Error(`unexpected path ${path}`);
    });

    render(<SessionReceiptsPanel sessionId="bs-1" />);
    await waitFor(() => expect(screen.getByText("Chain valid")).toBeInTheDocument());
    expect(screen.getByText("2 step(s) · from genesis true")).toBeInTheDocument();
    expect(screen.getByText("navigate")).toBeInTheDocument();
    expect(screen.getByText("blocked")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Sign evidence bundle/i }));
    await waitFor(() => expect(screen.getByText(/Signed evidence bundle #7/)).toBeInTheDocument());
    expect(screen.getByText(/bundle #7 · signature\+chain VALID/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Anchor hash/i }));
    await waitFor(() =>
      expect(screen.getByText(/Offline mock anchor recorded/)).toBeInTheDocument(),
    );
    expect(screen.getByText(/Mock anchor only/)).toBeInTheDocument();
    expect(screen.getByText(/anchor: mock/)).toBeInTheDocument();

    const anchorCall = mockFetch.mock.calls.find(([p]) => String(p).endsWith("/evidence/anchor"));
    expect(anchorCall?.[1]).toMatchObject({ method: "POST" });
    expect(String(anchorCall?.[1]?.body)).toContain('"bundle_id":7');

    expect(screen.getByRole("link", { name: "ndjson" }).getAttribute("href")).toBe(
      "http://127.0.0.1:8001/browser/sessions/bs-1/receipts/export?format=ndjson",
    );
    expect(screen.getByRole("link", { name: "cef" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Archive snapshot/i }));
    await waitFor(() =>
      expect(screen.getByText(/Archived receipt snapshot #11 \(2 step\(s\)\)/)).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole("button", { name: /Push SIEM webhook/i }));
    await waitFor(() =>
      expect(screen.getByText(/Webhook delivered archive #11/)).toBeInTheDocument(),
    );
  });

  it("renders an external Solana explorer link when anchored on a chain", async () => {
    mockFetch.mockImplementation(async (path: string) => {
      if (path.endsWith("/receipts")) return jsonResponse(receipts);
      if (path.endsWith("/evidence")) {
        return jsonResponse({
          ...evidence,
          anchored: true,
          anchor_signature: "solSig",
          anchor_cluster: "devnet",
          anchor_transport: "solana",
        });
      }
      throw new Error(`unexpected path ${path}`);
    });
    render(<SessionReceiptsPanel sessionId="bs-1" />);
    await waitFor(() => expect(screen.getByText("Chain valid")).toBeInTheDocument());
    expect(screen.getByText(/anchor: solana/)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /explorer/i });
    expect(link.getAttribute("href")).toContain("explorer.solana.com/tx/solSig");
  });
});
