import { describe, it, expect, vi } from "vitest";
import { ApiError, ConflictError, ForbiddenError, NotFoundError, TimeoutError } from "../api.js";
import {
  addMemberIntent,
  checkRefusalText,
  describeItemKindCheckError,
  describeItemKindsError,
  canCheckAcc,
  isKindsChanged,
  normalizeReviewTime,
  projectKinds,
  reviewTimeSavedText,
  runItemKindChecks,
  describeSetupError,
  describeSyncError,
  isLastPm,
  isTransientError,
  isPlatformLocked,
  normalizeInitials,
  patchProjectStatus,
  roleChangeWarnings,
  suggestProjectId,
  validateEmail,
  validateInitials,
  validateProjectId,
} from "../setup.js";

describe("validateProjectId", () => {
  it("accepts lowercase letters, digits and hyphens", () => {
    expect(validateProjectId("ucsf-hdh")).toBeNull();
    expect(validateProjectId("p1")).toBeNull();
    expect(validateProjectId("a".repeat(40))).toBeNull();
  });

  it("rejects uppercase, too short, a leading hyphen and other characters", () => {
    expect(validateProjectId("UCSF")).toEqual(expect.any(String));
    expect(validateProjectId("a")).toEqual(expect.any(String));
    expect(validateProjectId("-x")).toEqual(expect.any(String));
    expect(validateProjectId("a b")).toEqual(expect.any(String));
    expect(validateProjectId("a_b")).toEqual(expect.any(String));
    expect(validateProjectId("a".repeat(41))).toEqual(expect.any(String));
  });

  it("asks for an id when blank", () => {
    expect(validateProjectId("")).toMatch(/required|enter/i);
    expect(validateProjectId(null)).toMatch(/required|enter/i);
    expect(validateProjectId("   ")).toMatch(/required|enter/i);
  });

  it("reserves 'global'", () => {
    expect(validateProjectId("global")).toEqual(expect.any(String));
  });
});

describe("validateEmail", () => {
  it("accepts a plain address, trimmed and any case", () => {
    expect(validateEmail("pat@example.com")).toBeNull();
    expect(validateEmail("  Pat.Lee@Example.co.uk ")).toBeNull();
  });

  it("asks for an email when blank", () => {
    expect(validateEmail("")).toMatch(/required|enter/i);
    expect(validateEmail(undefined)).toMatch(/required|enter/i);
  });

  it("rejects malformed addresses", () => {
    for (const bad of ["pat", "pat@", "@example.com", "pat@example", "pat @example.com", "pat@example.", "a@b@c.com"]) {
      expect(validateEmail(bad)).toEqual(expect.any(String));
    }
  });

  it("rejects over-long addresses", () => {
    expect(validateEmail(`${"a".repeat(250)}@x.com`)).toEqual(expect.any(String));
  });
});

describe("suggestProjectId", () => {
  it("slugs a name into a valid id", () => {
    expect(suggestProjectId("Main Hospital — Phase 2")).toBe("main-hospital-phase-2");
    expect(validateProjectId(suggestProjectId("Main Hospital — Phase 2"))).toBeNull();
  });

  it("trims to 40 characters without a trailing hyphen", () => {
    const id = suggestProjectId(`${"word ".repeat(20)}`);
    expect(id.length).toBeLessThanOrEqual(40);
    expect(id.endsWith("-")).toBe(false);
  });

  it("is empty when nothing usable remains", () => {
    expect(suggestProjectId("!!!")).toBe("");
    expect(suggestProjectId("")).toBe("");
  });
});

describe("isLastPm", () => {
  const members = [
    { email: "a@x.com", role: "pm" },
    { email: "b@x.com", role: "staff" },
  ];

  it("is true for the only PM", () => {
    expect(isLastPm(members, "a@x.com")).toBe(true);
    expect(isLastPm(members, "A@X.com")).toBe(true);
  });

  it("is false for staff or when another PM exists", () => {
    expect(isLastPm(members, "b@x.com")).toBe(false);
    expect(isLastPm([...members, { email: "c@x.com", role: "pm" }], "a@x.com")).toBe(false);
    expect(isLastPm([], "a@x.com")).toBe(false);
  });
});

describe("isPlatformLocked", () => {
  it("follows the server's flag", () => {
    expect(isPlatformLocked({ platformProject: { name: "Tower" }, platformProjectLocked: true })).toBe(true);
    expect(isPlatformLocked({ platformProject: null, platformProjectLocked: true })).toBe(true);
    expect(isPlatformLocked({ platformProject: { name: "Tower" }, platformProjectLocked: false })).toBe(false);
  });

  it("does not guess from sync health when the flag is absent", () => {
    expect(isPlatformLocked({ platformProject: { name: "Tower" }, sync: { lastFullSuccessAt: "x", running: true } })).toBe(false);
    expect(isPlatformLocked(null)).toBe(false);
  });
});

describe("roleChangeWarnings", () => {
  const members = [
    { email: "pm1@x.com", role: "pm" },
    { email: "pm2@x.com", role: "pm" },
    { email: "st@x.com", role: "staff" },
  ];
  const me = { upn: "PM1@x.com", isAdmin: false };

  it("warns a non-Admin PM who demotes themselves even when other PMs exist", () => {
    expect(roleChangeWarnings(members, members[0], "staff", me)).toEqual({ lastPm: false, self: true });
  });

  it("warns when the last PM is demoted", () => {
    const one = [members[0], members[2]];
    expect(roleChangeWarnings(one, members[0], "staff", { upn: "admin@x.com", isAdmin: true })).toEqual({ lastPm: true, self: false });
  });

  it("needs no confirmation otherwise", () => {
    expect(roleChangeWarnings(members, members[1], "staff", me)).toBeNull();
    expect(roleChangeWarnings(members, members[2], "pm", me)).toBeNull();
    expect(roleChangeWarnings(members, members[0], "staff", { ...me, isAdmin: true })).toBeNull();
    expect(roleChangeWarnings(members, members[0], "pm", me)).toBeNull();
  });
});

describe("describeSyncError", () => {
  it("is null without an error", () => {
    expect(describeSyncError(null)).toBeNull();
    expect(describeSyncError("")).toBeNull();
  });

  it("words known codes and never echoes raw text", () => {
    expect(describeSyncError("acc_disconnected")).toMatch(/reconnect/i);
    const raw = describeSyncError("GET https://developer.api.autodesk.com/x/b.123 failed: 500");
    expect(raw).not.toMatch(/autodesk|b\.123|500/);
    expect(raw).toMatch(/didn't finish/);
  });
});

describe("describeSetupError", () => {
  it("names known server codes without exposing them", () => {
    const exists = describeSetupError(new ConflictError(null, { error: "project_exists" }));
    expect(exists).toMatch(/already/i);
    expect(exists).not.toMatch(/project_exists/);
    expect(describeSetupError(new ConflictError(null, { error: "platform_project_locked" }))).toMatch(/Locked/);
    expect(describeSetupError(new ConflictError(null, { error: "integration_required" }))).toMatch(/Custom Integrations/);
    const changed = describeSetupError(new ConflictError(null, { error: "connection_changed" }));
    expect(changed).toMatch(/changed while/i);
    expect(changed).not.toMatch(/connection_changed/);
    const taken = describeSetupError(new ConflictError(null, { error: "initials_taken" }));
    expect(taken).toMatch(/already uses those initials/);
    expect(taken).not.toMatch(/initials_taken/);
  });

  it("says a rule save waited on a running sync, without the code", () => {
    const busy = describeSetupError(new ConflictError(null, { error: "sync_running" }));
    expect(busy).toBe("A sync is running — try again in a minute.");
  });

  it("covers access, network, timeout and unknown errors with neutral text", () => {
    expect(describeSetupError(new ForbiddenError(null))).toMatch(/permission|access/i);
    expect(describeSetupError(new ApiError(0, null))).toMatch(/reach the server/i);
    expect(describeSetupError(new TimeoutError(8000))).toMatch(/too long/i);
    const unknown = describeSetupError(new ApiError(502, { error: "acc_error", status: 500 }), "Couldn't save.");
    expect(unknown).toMatch(/ACC|Couldn't save/);
    expect(unknown).not.toMatch(/acc_error/);
    expect(describeSetupError(new ApiError(500, null), "Couldn't save.")).toBe("Couldn't save.");
  });
});

describe("validateInitials", () => {
  it("accepts 1 to 4 letters in any case, trimmed", () => {
    for (const ok of ["a", "es", " Esi ", "ABCD"]) expect(validateInitials(ok)).toBeNull();
    expect(normalizeInitials(" esi ")).toBe("ESI");
  });

  it("rejects blanks, digits, punctuation, accents and more than 4 letters", () => {
    expect(validateInitials("  ")).toMatch(/Enter initials/);
    for (const bad of ["ABCDE", "E2", "E.S", "É", "E S"]) {
      expect(validateInitials(bad)).toMatch(/1 to 4 letters/);
    }
  });
});

describe("addMemberIntent", () => {
  const unnamed = { email: "a@x.com", role: "staff", name: "" };
  const named = { email: "b@x.com", role: "staff", name: "Ann Bee" };

  it("adds a new person", () => {
    expect(addMemberIntent(undefined, "staff", "")).toBe("add");
  });

  it("fills a missing name for an existing member, even with the same role", () => {
    expect(addMemberIntent(unnamed, "staff", " Ann Bee ")).toBe("name");
    expect(addMemberIntent(unnamed, "pm", "Ann Bee")).toBe("role+name");
  });

  it("never refills a name that is already set", () => {
    expect(addMemberIntent(named, "staff", "Other")).toBe("duplicate");
    expect(addMemberIntent(named, "pm", "Other")).toBe("role");
    expect(addMemberIntent(unnamed, "staff", "  ")).toBe("duplicate");
  });
});

describe("isTransientError", () => {
  it("retries offline, timeouts, rate limits and server errors", () => {
    expect(isTransientError(new ApiError(0, null))).toBe(true);
    expect(isTransientError(new TimeoutError(8000))).toBe(true);
    expect(isTransientError(new ApiError(429, null))).toBe(true);
    expect(isTransientError(new ApiError(500, null))).toBe(true);
    expect(isTransientError(new ApiError(503, { error: "db_unavailable" }))).toBe(true);
    expect(isTransientError(new Error("token"))).toBe(true);
  });

  it("keeps validation, conflict and permission answers until the input changes", () => {
    expect(isTransientError(new ApiError(400, { error: "invalid_initials" }))).toBe(false);
    expect(isTransientError(new ApiError(422, null))).toBe(false);
    expect(isTransientError(new ConflictError(null, { error: "initials_taken" }))).toBe(false);
    expect(isTransientError(new ForbiddenError(null))).toBe(false);
    expect(isTransientError(new NotFoundError(null))).toBe(false);
  });
});

describe("condition settings on the setup page", () => {
  it("shows them to member managers, whatever the mode", async () => {
    const { showConditionSettings } = await import("../setup.js");
    expect(showConditionSettings(true)).toBe(true);
    expect(showConditionSettings(false)).toBe(false);
  });

  it("setup: non-conditions listing shows the switch note", async () => {
    const { showConditionSettings } = await import("../setup.js");
    const { LEGACY_MODE_NOTE, legacyModeNote } = await import("../starterViews.js");
    for (const mode of ["legacy", "shadow"]) {
      const listing = { mode, canCreateShared: false, views: [] };
      expect(legacyModeNote(listing)).toBe(LEGACY_MODE_NOTE);
      expect(showConditionSettings(true)).toBe(true); // settings stay reachable, never hidden
    }
    expect(legacyModeNote({ mode: "conditions", views: [] })).toBe(null);
    expect(legacyModeNote(null)).toBe(null); // not loaded yet: no note
  });
});

describe("patchProjectStatus", () => {
  it("sends only the status with the project PATCH (the server audits it)", async () => {
    const api = { patch: vi.fn().mockResolvedValue({ status: "active" }) };
    await patchProjectStatus(api, "active");
    expect(api.patch).toHaveBeenCalledWith("", { status: "active" }, { timeoutMs: 8000 });
  });
});

describe("NYA-parties counts", () => {
  it("name the table's revision rows when the server counts them, else submittals", async () => {
    const { nyaPartiesConfirmText, nyaPartiesSavedText } = await import("../setup.js");
    expect(nyaPartiesConfirmText({ marked: 0, unmarked: 0, revisionsMarked: 2, revisionsUnmarked: 1 })).toBe(
      "This marks 2 submittal revisions as NYA's (1 unmarked). Save?"
    );
    expect(nyaPartiesSavedText({ revisionsMarked: 1, revisionsUnmarked: 0 })).toBe(
      "Saved. 1 submittal revision newly marked as NYA's, 0 unmarked."
    );
    expect(nyaPartiesConfirmText({ marked: 3, unmarked: 0 })).toBe("This marks 3 submittals as NYA's (0 unmarked). Save?");
  });
});

describe("document types and review times (setup flow Task 7)", () => {
  const CODE = /_forbidden|_unavailable|_check_failed|no_kind_on|not_syncable|source_not_available/;

  it("projectKinds: the stored types in the app's order, RFIs when none", () => {
    expect(projectKinds({ itemKinds: ["submittal", "rfi"] })).toEqual(["rfi", "submittal"]);
    expect(projectKinds({ itemKinds: ["submittal"] })).toEqual(["submittal"]);
    expect(projectKinds({ itemKinds: ["bogus"] })).toEqual(["rfi"]);
    expect(projectKinds({})).toEqual(["rfi"]);
  });

  it("says every switch / check refusal in words, never the code", () => {
    const codes = [
      "rfis_forbidden",
      "rfis_unavailable",
      "rfis_check_failed",
      "submittals_forbidden",
      "submittals_unavailable",
      "submittals_check_failed",
      "no_kind_on",
      "not_syncable",
    ];
    for (const code of codes) {
      const text = describeItemKindsError(new ConflictError(null, { error: code }));
      expect(text).not.toMatch(CODE);
      expect(text).not.toBe("Couldn't change the document types. Try again.");
    }
    expect(describeItemKindsError(new ConflictError(null, { error: "no_kind_on" }))).toBe("At least one document type stays on.");
    expect(describeSetupError(new ApiError(400, { error: "source_not_available" }))).not.toMatch(CODE);
    expect(describeItemKindCheckError(new ConflictError(null, { error: "not_syncable" }))).toBe(
      "Connect ACC and pick the ACC project first, then check again."
    );
    const changed = new ConflictError(null, { error: "kinds_changed" });
    expect(describeItemKindsError(changed)).toBe(
      "Someone else changed the document types. The page has been refreshed; try again."
    );
    expect(isKindsChanged(changed)).toBe(true);
    expect(isKindsChanged(new ConflictError(null, { error: "no_kind_on" }))).toBe(false);
  });

  it("turning a type on checks ACC only when the project can sync", () => {
    const can = { status: "setup", connection: { connected: true, accountEmail: "jo@example.com" }, platformProject: { name: "X" } };
    expect(canCheckAcc(can)).toBe(true);
    expect(canCheckAcc({ ...can, status: "archived" })).toBe(false);
    expect(canCheckAcc({ ...can, platformProject: null })).toBe(false);
    expect(canCheckAcc({ ...can, connection: { connected: true } })).toBe(false); // account not confirmed
    expect(canCheckAcc({ ...can, connection: { connected: false, accountEmail: "jo@example.com" } })).toBe(false);
    expect(canCheckAcc(null)).toBe(false);
  });

  it("a kept refusal in words per type", () => {
    expect(checkRefusalText("submittal", "submittals_forbidden")).toBe(
      "ACC doesn't allow the connected account to read submittals on this project."
    );
    expect(checkRefusalText("rfi", "rfis_forbidden")).toBe("ACC doesn't allow the connected account to read RFIs on this project.");
    expect(checkRefusalText("submittal", "submittals_unavailable")).toMatch(/BIM 360/);
    expect(checkRefusalText("rfi", "something_new")).not.toMatch(/something_new/);
  });

  it("normalizeReviewTime: the new shape, an older submittal answer, nothing usable", () => {
    expect(normalizeReviewTime({ days: 7, unit: "calendar", saved: false })).toEqual({ days: 7, unit: "calendar", saved: false });
    expect(normalizeReviewTime({ days: 10, unit: "business", saved: true, reviewBusinessDays: 10 })).toEqual({
      days: 10,
      unit: "business",
      saved: true,
    });
    expect(normalizeReviewTime({ reviewBusinessDays: 21 })).toEqual({ days: 21, unit: "business", saved: true });
    expect(normalizeReviewTime({})).toBeNull();
    expect(normalizeReviewTime(null)).toBeNull();
  });

  it("reviewTimeSavedText names the type and the unit", () => {
    expect(reviewTimeSavedText(1, "rfi")).toBe(
      "NYA review time for RFIs saved: 1 business day. Everyone on this project sees the new due dates."
    );
  });

  it("runItemKindChecks: one POST per type, a failure is null, never rejects", async () => {
    const api = {
      post: vi.fn((path) =>
        path.endsWith("rfi") ? Promise.resolve({ kind: "rfi", ok: true }) : Promise.reject(new ConflictError(null, { error: "not_syncable" }))
      ),
    };
    await expect(runItemKindChecks(api, ["rfi", "submittal"])).resolves.toEqual([{ kind: "rfi", ok: true }, null]);
    expect(api.post).toHaveBeenCalledWith("/item-kinds/check?kind=rfi", undefined, { timeoutMs: 60000 });
    expect(api.post).toHaveBeenCalledWith("/item-kinds/check?kind=submittal", undefined, { timeoutMs: 60000 });
  });
});
