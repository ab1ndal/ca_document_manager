// @vitest-environment jsdom
// The RFI-only rule settings (scope / received / tags) speak of RFIs even when setup is opened
// from the Submittals log (the page's kind is Submittals): their requests are the RFIs', so
// Try it's words must be too.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { ItemKindProvider, useItemKind } from "@/hooks/useItemKind";
import ProjectSetupPage from "../ProjectSetupPage.jsx";

vi.mock("@/components/setup/ConditionSettings", () => ({
  default: function ConditionSettingsStub() {
    const ui = useItemKind();
    return <p data-testid="rule-kind">{ui.countMany}</p>;
  },
}));

const ADMIN = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings", "connect", "manage_project"];
const p = {
  id: "p1",
  name: "Main Hospital",
  status: "active",
  permissions: ADMIN,
  itemKinds: ["rfi", "submittal"],
  connection: { connected: true, accountName: "Jo Doe", accountEmail: "jo@example.com" },
  platformProject: { name: "Main Hospital ACC" },
  sync: { lastIncrementalSuccessAt: "2026-12-03T18:00:00+00:00", lastFullSuccessAt: null },
};

const api = {
  get: vi.fn(async () => new Promise(() => {})), // never answers: the sections stay loading
  patch: vi.fn(),
  post: vi.fn(),
};

afterEach(cleanup);

describe("ProjectSetupPage rule settings kind", () => {
  it("renders the scope / received / tags settings in the RFI context from the Submittals log", async () => {
    render(
      <ItemKindProvider kind="submittal">
        <ProjectSetupPage
          api={api}
          me={{ name: "Jo", upn: "jo@example.com", isAdmin: true }}
          project={p}
          projects={[p]}
          kind="submittal"
          onSelectProject={() => {}}
          onShowProjects={() => {}}
          onBack={() => {}}
          onProjectChanged={vi.fn().mockResolvedValue(p)}
          onLogout={() => {}}
        />
      </ItemKindProvider>
    );
    expect((await screen.findByTestId("rule-kind")).textContent).toBe("RFIs");
  });
});
