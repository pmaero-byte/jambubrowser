import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MandatePanel } from "./MandatePanel";
import { localFetch } from "../../utils/api";

vi.mock("../../utils/api", () => ({
  localFetch: vi.fn(),
}));

const mockFetch = vi.mocked(localFetch);

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const activeMandate = {
  id: 3,
  name: "Checkout research",
  team_id: 7,
  created_by: "lead",
  origins: ["example.com", "shop.example.com"],
  capabilities: ["navigate", "click"],
  max_actions: 5,
  used_actions: 1,
  remaining_actions: 4,
  require_approval: true,
  active: true,
  expires_at: 1_900_000_000,
  note: "ticket 42",
  status: "active",
};

const revokedMandate = {
  ...activeMandate,
  id: 4,
  name: "Old run",
  active: false,
  status: "revoked",
};

describe("MandatePanel", () => {
  beforeEach(() => {
    mockFetch.mockReset();
  });

  it("lists mandates, selects for next session, creates and revokes with admin key", async () => {
    let mandates = [activeMandate, revokedMandate];
    const onSelectMandate = vi.fn();
    const onAdminKeyChange = vi.fn();
    mockFetch.mockImplementation(async (path: string, options?: RequestInit) => {
      const p = String(path);
      const method = (options?.method || "GET").toUpperCase();
      if (p.startsWith("/browser/mandates?") && method === "GET") {
        return jsonResponse({ mandates, count: mandates.length });
      }
      if (p === "/browser/mandates" && method === "POST") {
        const body = JSON.parse(String(options?.body || "{}"));
        const created = {
          ...activeMandate,
          id: 5,
          name: body.name,
          team_id: body.team_id,
          origins: body.origins,
          capabilities: body.capabilities,
          max_actions: body.max_actions,
          remaining_actions: body.max_actions,
          note: body.note,
        };
        mandates = [created, ...mandates];
        return jsonResponse(created);
      }
      if (p === "/browser/mandates/3/revoke" && method === "POST") {
        mandates = mandates.map((m) =>
          m.id === 3 ? { ...m, active: false, status: "revoked" } : m,
        );
        return jsonResponse(mandates.find((m) => m.id === 3));
      }
      throw new Error(`unexpected ${method} ${p}`);
    });

    render(
      <MandatePanel
        adminKey="admin-secret"
        onAdminKeyChange={onAdminKeyChange}
        selectedMandateId={null}
        onSelectMandate={onSelectMandate}
      />,
    );
    await waitFor(() =>
      expect(screen.getByText("Checkout research")).toBeInTheDocument(),
    );
    expect(screen.getByText("1 active / 2 total")).toBeInTheDocument();
    expect(
      screen.getAllByText(/origins: example.com, shop.example.com/).length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/caps: navigate, click/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/actions: 1\/5 \(4 left\)/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/team #7/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("revoked")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Use mandate 3 for new session"));
    expect(onSelectMandate).toHaveBeenCalledWith(3);
    expect(
      screen.getByLabelText("Use mandate 4 for new session"),
    ).toBeDisabled();

    fireEvent.change(screen.getByPlaceholderText(/Checkout research/), {
      target: { value: "Ops run" },
    });
    fireEvent.change(screen.getByPlaceholderText(/shop\.example\.com/), {
      target: { value: "ops.example.com, example.com" },
    });
    fireEvent.click(screen.getByLabelText("Capability upload"));
    fireEvent.change(screen.getByLabelText("Max actions"), {
      target: { value: "7" },
    });
    fireEvent.change(screen.getByLabelText("Team ID (optional)"), {
      target: { value: "12" },
    });
    fireEvent.change(screen.getByPlaceholderText(/Why this grant exists/), {
      target: { value: "weekly ops" },
    });
    fireEvent.click(screen.getByLabelText("Create browser mandate"));

    await waitFor(() =>
      expect(screen.getByText(/Created mandate #5 Ops run/)).toBeInTheDocument(),
    );
    const createCall = mockFetch.mock.calls.find(
      ([p, opts]) => String(p) === "/browser/mandates" && opts?.method === "POST",
    );
    expect(createCall).toBeTruthy();
    expect(createCall?.[1]?.headers).toMatchObject({
      "X-Admin-Api-Key": "admin-secret",
    });
    const body = JSON.parse(String(createCall?.[1]?.body));
    expect(body).toMatchObject({
      name: "Ops run",
      origins: ["ops.example.com", "example.com"],
      max_actions: 7,
      ttl_seconds: 3600,
      team_id: 12,
      require_approval: true,
      note: "weekly ops",
    });
    expect(body.capabilities).toEqual(
      expect.arrayContaining(["navigate", "click", "type", "upload"]),
    );
    expect(onSelectMandate).toHaveBeenCalledWith(5);

    fireEvent.click(screen.getByLabelText("Revoke mandate 3"));
    await waitFor(() =>
      expect(screen.getByText(/Revoked mandate #3/)).toBeInTheDocument(),
    );
    const revokeCall = mockFetch.mock.calls.find(
      ([p]) => String(p) === "/browser/mandates/3/revoke",
    );
    expect(revokeCall?.[1]?.headers).toMatchObject({
      "X-Admin-Api-Key": "admin-secret",
    });
  });

  it("requires an admin key for mutations and lets the operator clear selection", async () => {
    const onSelectMandate = vi.fn();
    mockFetch.mockResolvedValue(
      jsonResponse({ mandates: [activeMandate], count: 1 }),
    );
    render(
      <MandatePanel
        adminKey=""
        onAdminKeyChange={vi.fn()}
        selectedMandateId={3}
        onSelectMandate={onSelectMandate}
      />,
    );
    await waitFor(() =>
      expect(screen.getByText("Checkout research")).toBeInTheDocument(),
    );
    expect(screen.getByText(/Next session will use mandate #3/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Create browser mandate"));
    expect(
      screen.getByText("Enter the operator admin key to create a mandate."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Revoke mandate 3"));
    expect(
      screen.getByText("Enter the operator admin key to revoke a mandate."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Clear selected mandate"));
    expect(onSelectMandate).toHaveBeenCalledWith(null);
    const mutationCalls = mockFetch.mock.calls.filter(
      ([, opts]) => opts?.method && opts.method !== "GET",
    );
    expect(mutationCalls).toHaveLength(0);
  });
});
