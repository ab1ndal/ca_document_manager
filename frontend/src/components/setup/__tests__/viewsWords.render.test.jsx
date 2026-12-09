// @vitest-environment jsdom
// General words (#19, task 10): screens say "label", never "increment". The only "Increment" a
// rendered Edit views / starter text may carry is a project's own name (a field called
// "Increment", a view or tag set the project named so), which the checks strip first.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import ViewsSection from "../ViewsSection.jsx";
import ViewsConfig from "../../ViewsConfig.jsx";
import {
  LEGACY_MODE_NOTE,
  NO_LABEL_FIELD_TEXT,
  USE_FIELD_LABEL,
  WITHOUT_FIELD_LABEL,
  WITH_ALL_LABEL,
  WITH_ALL_WARNING,
  describeRebuildError,
  describeStarterError,
  incrementRulesNotice,
  rebuiltToast,
  starterCards,
  starterNotices,
  tooManyPhasesNotice,
} from "@/lib/starterViews";

afterEach(cleanup);

const INCREMENT = /increment/i;
// a project's own names that may say "Increment"
const OWN_NAMES = ["Increment field of the project", "Increment"];
const withoutOwnNames = (text) => OWN_NAMES.reduce((t, name) => t.split(name).join(" "), String(text));

const SERVER_FIELD_WARNING = 'The Increment field isn\'t used to place RFIs: no field named "Increment" in this project';
const SERVER_TOO_MANY = "7 increment views have more phases than a rule with the Increment field can hold (up to 6): they keep placing RFIs by title and type.";
// a card's words (its `key` is a code, never shown)
const shown = (cards) => cards.map((card) => ({ ...card, key: undefined }));
const err = (body, status = 409) => Object.assign(new Error("x"), { status, body });

const flaggedListing = {
  mode: "conditions",
  notices: ["2 increment views don't use the Increment field yet.", SERVER_TOO_MANY],
  views: [
    { id: "inc-1", name: "INC 1", visibility: "shared", position: 0, version: 1, hasReview: true, rulesWithoutIncrementField: true, decisionsToRecheck: 2 },
    { id: "inc-2", name: "INC 2", visibility: "shared", position: 1, version: 1, hasReview: true, incrementFieldTooMany: true },
  ],
};

describe("starter and Edit views words never say increment", () => {
  it("every word the starter helpers give", () => {
    const words = [
      LEGACY_MODE_NOTE, NO_LABEL_FIELD_TEXT, USE_FIELD_LABEL, WITHOUT_FIELD_LABEL, WITH_ALL_LABEL, WITH_ALL_WARNING,
      ...shown(starterCards({ canEditSettings: true, syncDone: true, withAll: false })),
      ...shown(starterCards({ canEditSettings: true, syncDone: false, hasViews: true, tagSets: [{ id: "inc", name: "INC" }] })),
      incrementRulesNotice(flaggedListing, true),
      tooManyPhasesNotice(flaggedListing),
      rebuiltToast(6, 3),
      describeStarterError(err({ error: "increment_field_missing", message: SERVER_FIELD_WARNING })),
      describeStarterError(err({ error: "invalid_tag_set", messages: ["Up to 6 increments.", "An increment needs a number."] }, 422)),
      describeRebuildError(err({ error: "too_many_increments", message: SERVER_TOO_MANY }, 422)),
      starterNotices({ notices: [SERVER_FIELD_WARNING] }),
    ];
    const text = JSON.stringify(words);
    expect(text).not.toMatch(INCREMENT);
    expect(text).toContain("No label field found");
    expect(text).toContain("(up to 6 labels)");
  });

  it("the setup Views section: starter cards, notices and the add form", async () => {
    const api = { get: vi.fn().mockResolvedValue({ value: [] }), post: vi.fn() };
    const project = { sync: { lastIncrementalSuccessAt: "2026-12-01T00:00:00Z" } };
    const props = { api, project, canEditSettings: true, canEditRules: true, onChanged: vi.fn(), onEditViews: () => {}, onToast: vi.fn() };
    const { unmount } = render(<ViewsSection {...props} listingState={{ state: "ready", listing: { mode: "conditions", views: [] } }} />);
    await act(() => Promise.resolve());
    expect(document.body.textContent).toContain("One view per label");
    expect(document.body.textContent).not.toMatch(INCREMENT);
    unmount();

    render(<ViewsSection {...props} listingState={{ state: "ready", listing: flaggedListing }} />);
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Add project views" }));
    await act(() => Promise.resolve());
    expect(document.body.textContent).toContain("use the label field yet");
    expect(document.body.textContent).not.toMatch(INCREMENT);
  });

  it("Edit views: only the project's own field name says Increment", async () => {
    const field = "743dfa2d-1111-4222-8333-944455556666";
    const schema = {
      fields: [
        { key: "status", name: "Status", valueKind: "status", operators: ["in"] },
        { key: field, name: "Increment", valueKind: "options", operators: ["in", "has_tag"], options: [] },
        { key: "title", name: "Title", valueKind: "text", operators: ["contains", "has_tag"] },
      ],
      statusGroups: [{ name: "Open", statuses: [{ id: "open", name: "Open" }] }],
      tagSets: [{ id: "inc", name: "INC", from: 1, to: 6 }],
      people: [],
    };
    const view = {
      id: "v1", name: "INC 3", visibility: "shared", version: 1, canEdit: true, canEditBase: true, query: "",
      columns: [{ key: "status", label: "Status", enabled: true, order: 1, type: "string" }],
      filter: { v: 1, kind: "rfi", root: { all: [{ field, op: "has_tag", tag: "inc", match: "clean", values: [3] }] } },
      baseFilter: {
        include: { v: 1, kind: "rfi", root: { any: [{ field: "title", op: "has_tag", tag: "inc", match: "clean", values: [3] }] } },
        review: null,
      },
    };
    const api = { get: vi.fn(async (path) => (path.startsWith("/conditions/schema") ? schema : {})), put: vi.fn(), post: vi.fn(() => new Promise(() => {})) };
    render(
      <ViewsConfig api={api} initialListing={{ views: [view] }} initialViewId="v1"
        fieldSource={{ catalog: { projectId: "p", version: 1, fields: [{ key: "status", name: "Status", origin: "builtin" }] } }}
        onReloadFields={vi.fn()} onCancel={vi.fn()} onSaved={vi.fn()} onOpenSetupFields={vi.fn()} />
    );
    await act(() => Promise.resolve());
    await act(() => Promise.resolve());
    const text = document.body.textContent;
    expect(text).toContain("Show RFIs that match");
    expect(withoutOwnNames(text)).not.toMatch(INCREMENT);
  });
});
