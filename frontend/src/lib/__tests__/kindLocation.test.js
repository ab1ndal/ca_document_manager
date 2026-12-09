// Which document kind a project page shows (submittals plan Task 11): `?kind=`, the remembered
// kind, old `?submittal=` links, the switch's links and when it shows.
import { describe, it, expect } from "vitest";
import {
  enabledKinds,
  firstReadState,
  kindHref,
  kindOffText,
  knowsKinds,
  landingKind,
  needsEnabledKinds,
  requestedKind,
  resolveKind,
  searchForKindSwitch,
  searchWithKind,
  switchKinds,
} from "../kindLocation.js";

const BOTH = ["rfi", "submittal"];

describe("requestedKind", () => {
  it("reads ?kind=, else an old ?submittal= link, else nothing", () => {
    expect(requestedKind("?project=p&kind=submittal")).toBe("submittal");
    expect(requestedKind("?kind=bogus")).toBe("bogus");
    expect(requestedKind("?project=p&submittal=033100-01")).toBe("submittal");
    expect(requestedKind("?project=p")).toBeNull();
    expect(requestedKind("")).toBeNull();
  });

  it("an RFI link (?rfi= without ?kind=) asks for RFIs, whatever kind was remembered", () => {
    expect(requestedKind("?project=p&rfi=123")).toBe("rfi");
    expect(resolveKind({ requested: requestedKind("?project=p&rfi=123"), remembered: "submittal", enabled: BOTH }))
      .toEqual({ kind: "rfi", refused: null });
  });

  it("with both ?rfi= and ?submittal= lets ?kind= decide (RFIs without it)", () => {
    expect(requestedKind("?rfi=05887&submittal=033100-01")).toBe("rfi");
    expect(requestedKind("?rfi=05887&submittal=033100-01&kind=submittal")).toBe("submittal");
    expect(requestedKind("?rfi=05887&submittal=033100-01&kind=rfi")).toBe("rfi");
  });
});

describe("resolveKind", () => {
  it("shows a requested kind only when it is switched on", () => {
    expect(resolveKind({ requested: "submittal", enabled: BOTH })).toEqual({ kind: "submittal", refused: null });
    expect(resolveKind({ requested: "submittal", enabled: ["rfi"] })).toEqual({ kind: "rfi", refused: "submittal" });
    expect(resolveKind({ requested: "bogus", enabled: BOTH })).toEqual({ kind: "rfi", refused: "unknown" });
    expect(resolveKind({ requested: "rfi", remembered: "submittal", enabled: BOTH })).toEqual({ kind: "rfi", refused: null });
  });

  it("falls back to the remembered kind, then RFIs", () => {
    expect(resolveKind({ remembered: "submittal", enabled: BOTH }).kind).toBe("submittal");
    expect(resolveKind({ remembered: "submittal", enabled: ["rfi"] })).toEqual({ kind: "rfi", refused: null });
    expect(resolveKind({}).kind).toBe("rfi");
  });

  it("falls back to the landing kind (the first enabled) when RFIs are off", () => {
    expect(resolveKind({ enabled: ["submittal"] })).toEqual({ kind: "submittal", refused: null });
    expect(resolveKind({ remembered: "rfi", enabled: ["submittal"] })).toEqual({ kind: "submittal", refused: null });
    // an old ?rfi= link to a project with RFIs off: refused (the toast), Submittals shown
    expect(resolveKind({ requested: requestedKind("?project=p&rfi=05887"), enabled: ["submittal"] }))
      .toEqual({ kind: "submittal", refused: "rfi" });
    expect(resolveKind({ requested: "bogus", enabled: ["submittal"] })).toEqual({ kind: "submittal", refused: "unknown" });
    expect(resolveKind({ enabled: [] }).kind).toBe("rfi");
  });

  it("waits for the project's kinds unless RFIs are asked or remembered", () => {
    // a first visit: the landing kind depends on the project
    expect(needsEnabledKinds(null, null)).toBe(true);
    expect(needsEnabledKinds(null, "rfi")).toBe(false);
    expect(needsEnabledKinds("rfi", "submittal")).toBe(false);
    expect(needsEnabledKinds(null, "submittal")).toBe(true);
    expect(needsEnabledKinds("submittal", null)).toBe(true);
    expect(needsEnabledKinds("bogus", null)).toBe(true);
  });

  it("never waits when the list entry already carries the project's kinds", () => {
    const entry = { id: "p", itemKinds: ["submittal"] };
    expect(knowsKinds(entry)).toBe(true);
    expect(needsEnabledKinds(null, null, entry)).toBe(false);
    expect(needsEnabledKinds("submittal", null, entry)).toBe(false);
    expect(needsEnabledKinds(null, "submittal", { itemKinds: BOTH })).toBe(false);
    // and the entry's kinds decide the landing kind on a first visit
    expect(resolveKind({ enabled: enabledKinds(entry) })).toEqual({ kind: "submittal", refused: null });
    // an older server's entry (no list, or nothing known in it): wait as before
    expect(knowsKinds({ id: "p" })).toBe(false);
    expect(needsEnabledKinds(null, null, { id: "p" })).toBe(true);
    expect(needsEnabledKinds(null, null, { itemKinds: [] })).toBe(true);
    expect(needsEnabledKinds(null, null, { itemKinds: ["bogus"] })).toBe(true);
  });

  it("says an old link's kind is off in words", () => {
    expect(kindOffText("submittal")).toBe(
      "Submittals aren't turned on for this project. An Admin can turn them on in Project setup."
    );
  });
});

describe("kind in the URL", () => {
  it("RFIs carry no ?kind=", () => {
    expect(searchWithKind("?project=p&kind=submittal", "rfi")).toBe("?project=p");
    expect(searchWithKind("?project=p", "submittal")).toBe("?project=p&kind=submittal");
  });

  it("a switch drops the old kind's view, group and item links", () => {
    expect(searchForKindSwitch("?project=p&view=inc-3&show=all&rfi=05887&page=highlights", "submittal")).toBe(
      "?project=p&page=highlights&kind=submittal"
    );
  });

  it("links name the project and the kind, never a group", () => {
    expect(kindHref("ucsf", "submittal")).toBe("?project=ucsf&kind=submittal");
    expect(kindHref("ucsf", "rfi")).toBe("?project=ucsf&kind=rfi");
  });
});

describe("switchKinds", () => {
  const project = (kinds, itemKinds = BOTH) => ({ id: "p", itemKinds, ...(kinds === undefined ? {} : { kinds }) });

  it("offers a kind only once its first full read is done", () => {
    expect(switchKinds(project({ submittal: { detailCompleteAt: null, sourceName: "ACC" } }))).toEqual(["rfi"]);
    expect(switchKinds(project({ submittal: { detailCompleteAt: "2026-12-06T10:00:00Z", lastError: "warning" } }))).toEqual(BOTH);
    expect(switchKinds(project(undefined))).toEqual(["rfi"]);
    expect(switchKinds(project({ submittal: { detailCompleteAt: "x" } }, ["rfi"]))).toEqual(["rfi"]);
    expect(switchKinds(null)).toEqual(["rfi"]);
  });

  it("always offers the way back while another kind is shown (first read running, no kinds yet)", () => {
    expect(switchKinds(project({ submittal: { detailCompleteAt: null, sourceName: "ACC" } }), "submittal")).toEqual(BOTH);
    expect(switchKinds(project(undefined), "submittal")).toEqual(BOTH);
    expect(switchKinds(project({ submittal: { detailCompleteAt: null } }), "rfi")).toEqual(["rfi"]);
    expect(switchKinds(project({}, ["rfi"]), "submittal")).toEqual(["rfi"]);
  });

  it("lists the enabled kinds in the app's order; RFIs can be off", () => {
    expect(enabledKinds({ itemKinds: ["submittal"] })).toEqual(["submittal"]);
    expect(enabledKinds({ itemKinds: ["submittal", "rfi"] })).toEqual(BOTH);
    expect(enabledKinds({ itemKinds: ["bogus"] })).toEqual(["rfi"]);
    expect(enabledKinds({ itemKinds: [] })).toEqual(["rfi"]);
    expect(enabledKinds({})).toEqual(["rfi"]);
  });

  it("opens a project on its first enabled kind", () => {
    expect(landingKind({ itemKinds: BOTH })).toBe("rfi");
    expect(landingKind({ itemKinds: ["submittal"] })).toBe("submittal");
    expect(landingKind(null)).toBe("rfi");
  });

  it("offers no switch for a project with Submittals only", () => {
    const only = { id: "p", itemKinds: ["submittal"], kinds: { submittal: { detailCompleteAt: null } } };
    expect(switchKinds(only)).toEqual(["submittal"]);
    expect(switchKinds(only, "submittal")).toEqual(["submittal"]);
    expect(switchKinds({ ...only, kinds: { submittal: { detailCompleteAt: "x" } } }, "submittal")).toEqual(["submittal"]);
  });

  it("knows a kind's first read and source name", () => {
    expect(firstReadState(project({ submittal: { detailCompleteAt: null, sourceName: "ACC" } }), "submittal")).toEqual({ reading: true, sourceName: "ACC" });
    expect(firstReadState(project({ submittal: { detailCompleteAt: "x", sourceName: "ACC" } }), "submittal").reading).toBe(false);
    expect(firstReadState(project({}), "rfi").reading).toBe(false);
  });
});
