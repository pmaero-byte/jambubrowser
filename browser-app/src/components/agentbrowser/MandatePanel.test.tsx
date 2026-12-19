import { useState } from "react";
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

  it("lists mandates + members, selects, creates, manages members and revokes", async () => {
    let mandates = [activeMandate, revokedMandate];
    const membersByMandate: Record<number, Array<Record<string, string>>> = {
      3: [
        { mandate_id: "3", email: "alice@example.com", role: "owner" },
        { mandate_id: "3", email: "bob@example.com", role: "operator" },
      ],
      4: [],
      5: [{ mandate_id: "5", email: "alice@example.com", role: "owner" }],
    };
    const onSelectMandate = vi.fn();
    const onAdminKeyChange = vi.fn();
    const onActorChange = vi.fn();
    mockFetch.mockImplementation(async (path: string, options?: RequestInit) => {
      const p = String(path);
      const method = (options?.method || "GET").toUpperCase();
      if (p === "/browser/mandates/actor-auth/status") {
        return jsonResponse({
          mode: "ed25519", configured: true, issuer: "https://idp.example.test",
          key_count: 2, mintable_count: 1,
        });
      }
      if (p.startsWith("/browser/mandates?") && method === "GET") {
        return jsonResponse({ mandates, count: mandates.length });
      }
      const memberList = /^\/browser\/mandates\/(\d+)\/members$/.exec(p);
      if (memberList && method === "GET") {
        const id = Number(memberList[1]);
        const members = membersByMandate[id] ?? [];
        return jsonResponse({ mandate_id: id, members, count: members.length });
      }
      if (memberList && method === "POST") {
        const id = Number(memberList[1]);
        const body = JSON.parse(String(options?.body || "{}"));
        const member = { mandate_id: String(id), email: body.email, role: body.role };
        membersByMandate[id] = [
          ...(membersByMandate[id] ?? []).filter((m) => m.email !== body.email),
          member,
        ];
        return jsonResponse({ mandate_id: id, member });
      }
      const memberDelete = /^\/browser\/mandates\/(\d+)\/members\/(.+)$/.exec(p);
      if (memberDelete && method === "DELETE") {
        const id = Number(memberDelete[1]);
        const email = decodeURIComponent(memberDelete[2]);
        membersByMandate[id] = (membersByMandate[id] ?? []).filter(
          (m) => m.email !== email,
        );
        return jsonResponse({ removed: true, mandate_id: id, email });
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
        actor="alice@example.com"
        onActorChange={onActorChange}
        actorToken=""
        onActorTokenChange={vi.fn()}
        selectedMandateId={null}
        onSelectMandate={onSelectMandate}
      />,
    );
    await waitFor(() =>
      expect(screen.getByText("Checkout research")).toBeInTheDocument(),
    );
    expect(screen.getByText("1 active / 2 total")).toBeInTheDocument();
    expect(
      screen.getByText(/Actor auth: ed25519 · configured · 2 key\(s\) · issuer https:\/\/idp\.example\.test/),
    ).toBeInTheDocument();
    expect(
      screen.getAllByText(/origins: example.com, shop.example.com/).length,
    ).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/caps: navigate, click/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/actions: 1\/5 \(4 left\)/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/team #7/).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("revoked")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getByText(/alice@example\.com \(owner\)/)).toBeInTheDocument(),
    );
    expect(screen.getByText(/bob@example\.com \(operator\)/)).toBeInTheDocument();
    expect(screen.getByText(/legacy open \(no member roles\)/)).toBeInTheDocument();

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
      "X-Jambu-Actor": "alice@example.com",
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
      created_by: "alice@example.com",
    });
    expect(body.capabilities).toEqual(
      expect.arrayContaining(["navigate", "click", "type", "upload"]),
    );
    expect(onSelectMandate).toHaveBeenCalledWith(5);

    // Add + remove a member with the shared actor/admin headers.
    fireEvent.change(screen.getByLabelText("New member email for mandate 3"), {
      target: { value: "carol@example.com" },
    });
    fireEvent.change(screen.getByLabelText("New member role for mandate 3"), {
      target: { value: "viewer" },
    });
    fireEvent.click(screen.getByLabelText("Add member to mandate 3"));
    await waitFor(() =>
      expect(screen.getByText(/Added carol@example\.com to mandate #3 as viewer\./))
        .toBeInTheDocument(),
    );
    const addMemberCall = mockFetch.mock.calls.find(
      ([p, opts]) => String(p) === "/browser/mandates/3/members" && opts?.method === "POST",
    );
    expect(addMemberCall?.[1]?.headers).toMatchObject({
      "X-Admin-Api-Key": "admin-secret",
      "X-Jambu-Actor": "alice@example.com",
    });
    expect(JSON.parse(String(addMemberCall?.[1]?.body))).toEqual({
      email: "carol@example.com", role: "viewer",
    });

    fireEvent.click(screen.getByLabelText("Remove member bob@example.com from mandate 3"));
    await waitFor(() =>
      expect(screen.getByText(/Removed bob@example\.com from mandate #3\./))
        .toBeInTheDocument(),
    );
    const removeMemberCall = mockFetch.mock.calls.find(
      ([p, opts]) =>
        String(p) === "/browser/mandates/3/members/bob%40example.com" &&
        opts?.method === "DELETE",
    );
    expect(removeMemberCall?.[1]?.headers).toMatchObject({
      "X-Admin-Api-Key": "admin-secret",
      "X-Jambu-Actor": "alice@example.com",
    });

    fireEvent.click(screen.getByLabelText("Revoke mandate 3"));
    await waitFor(() =>
      expect(screen.getByText(/Revoked mandate #3/)).toBeInTheDocument(),
    );
    const revokeCall = mockFetch.mock.calls.find(
      ([p]) => String(p) === "/browser/mandates/3/revoke",
    );
    expect(revokeCall?.[1]?.headers).toMatchObject({
      "X-Admin-Api-Key": "admin-secret",
      "X-Jambu-Actor": "alice@example.com",
    });
  });

  it("requires an admin key or actor for mutations and lets the operator clear selection", async () => {
    const onSelectMandate = vi.fn();
    mockFetch.mockImplementation(async (path: string) => {
      if (String(path).endsWith("/members")) {
        return jsonResponse({ mandate_id: 3, members: [], count: 0 });
      }
      if (String(path) === "/browser/mandates/actor-auth/status") {
        return jsonResponse({ mode: "signed", configured: false });
      }
      return jsonResponse({ mandates: [activeMandate], count: 1 });
    });
    render(
      <MandatePanel
        adminKey=""
        onAdminKeyChange={vi.fn()}
        actor=""
        onActorChange={vi.fn()}
        actorToken=""
        onActorTokenChange={vi.fn()}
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
      screen.getByText("Enter the operator admin key or actor email to revoke a mandate."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Mint mandate actor token"));
    expect(
      screen.getByText("Enter the operator admin key to mint an actor token."),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Clear selected mandate"));
    expect(onSelectMandate).toHaveBeenCalledWith(null);
    const mutationCalls = mockFetch.mock.calls.filter(
      ([, opts]) => opts?.method && opts.method !== "GET",
    );
    expect(mutationCalls).toHaveLength(0);
  });

  it("allows a per-member actor to revoke without an admin key", async () => {
    mockFetch.mockImplementation(async (path: string, options?: RequestInit) => {
      const p = String(path);
      if (p === "/browser/mandates/actor-auth/status") {
        return jsonResponse({ mode: "signed", configured: true });
      }
      if (p.endsWith("/members")) {
        return jsonResponse({
          mandate_id: 3,
          members: [{ mandate_id: 3, email: "alice@example.com", role: "owner" }],
          count: 1,
        });
      }
      if (p === "/browser/mandates/3/revoke" && options?.method === "POST") {
        return jsonResponse({ ...activeMandate, active: false, status: "revoked" });
      }
      return jsonResponse({ mandates: [activeMandate], count: 1 });
    });
    render(
      <MandatePanel
        adminKey=""
        onAdminKeyChange={vi.fn()}
        actor="alice@example.com"
        onActorChange={vi.fn()}
        actorToken=""
        onActorTokenChange={vi.fn()}
        selectedMandateId={null}
        onSelectMandate={vi.fn()}
      />,
    );
    await waitFor(() =>
      expect(screen.getByText("Checkout research")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByLabelText("Revoke mandate 3"));
    await waitFor(() =>
      expect(screen.getByText(/Revoked mandate #3/)).toBeInTheDocument(),
    );
    const revokeCall = mockFetch.mock.calls.find(
      ([p, opts]) =>
        String(p) === "/browser/mandates/3/revoke" && opts?.method === "POST",
    );
    expect(revokeCall?.[1]?.headers).toEqual({
      "X-Jambu-Actor": "alice@example.com",
    });
  });

  it("mints a signed actor token and sends it as X-Jambu-Actor-Token", async () => {
    mockFetch.mockImplementation(async (path: string, options?: RequestInit) => {
      const p = String(path);
      const method = (options?.method || "GET").toUpperCase();
      if (p === "/browser/mandates/actor-auth/status") {
        return jsonResponse({ mode: "signed", configured: true });
      }
      if (p.endsWith("/members")) {
        return jsonResponse({ mandate_id: 3, members: [], count: 0 });
      }
      if (p === "/browser/mandates/actor-tokens" && method === "POST") {
        return jsonResponse({
          token: "v1.signed-payload.signature",
          email: "alice@example.com",
          expires_at: 1_900_000_000,
          mode: "signed",
        });
      }
      if (p === "/browser/mandates/3/revoke" && method === "POST") {
        return jsonResponse({ ...activeMandate, active: false, status: "revoked" });
      }
      return jsonResponse({ mandates: [activeMandate], count: 1 });
    });
    function Harness() {
      const [token, setToken] = useState("");
      return (
        <MandatePanel
          adminKey="admin-secret"
          onAdminKeyChange={vi.fn()}
          actor="alice@example.com"
          onActorChange={vi.fn()}
          actorToken={token}
          onActorTokenChange={setToken}
          selectedMandateId={null}
          onSelectMandate={vi.fn()}
        />
      );
    }
    render(<Harness />);
    await waitFor(() =>
      expect(screen.getByText("Checkout research")).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByLabelText("Mint mandate actor token"));
    await waitFor(() =>
      expect(screen.getByText(/Minted actor token for alice@example\.com/))
        .toBeInTheDocument(),
    );
    const mintCall = mockFetch.mock.calls.find(
      ([p, opts]) =>
        String(p) === "/browser/mandates/actor-tokens" && opts?.method === "POST",
    );
    expect(mintCall?.[1]?.headers).toMatchObject({
      "X-Admin-Api-Key": "admin-secret",
    });
    expect(JSON.parse(String(mintCall?.[1]?.body))).toEqual({
      email: "alice@example.com", ttl_seconds: 900,
    });
    expect(
      (screen.getByPlaceholderText(/v1…/) as HTMLInputElement).value,
    ).toBe("v1.signed-payload.signature");

    fireEvent.click(screen.getByLabelText("Revoke mandate 3"));
    await waitFor(() =>
      expect(screen.getByText(/Revoked mandate #3/)).toBeInTheDocument(),
    );
    const revokeCall = mockFetch.mock.calls.find(
      ([p, opts]) =>
        String(p) === "/browser/mandates/3/revoke" && opts?.method === "POST",
    );
    expect(revokeCall?.[1]?.headers).toMatchObject({
      "X-Admin-Api-Key": "admin-secret",
      "X-Jambu-Actor": "alice@example.com",
      "X-Jambu-Actor-Token": "v1.signed-payload.signature",
    });
  });
});
