// No hard-coded document kind in shared screens (submittals plan Task 11): requests and
// condition bodies take the page's kind, and nouns / number keys come from `useItemKind()` /
// lib/itemKinds.js. A file listed below is RFI-only (or still to be made kind-aware by a later
// step of the plan, named with it); comments are not checked.
import { describe, it, expect } from "vitest";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function sourceFiles(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
    const full = path.join(dir, e.name);
    if (e.isDirectory()) return e.name === "__tests__" ? [] : sourceFiles(full);
    return /\.(js|jsx)$/.test(e.name) ? [full] : [];
  });
}

const rel = (f) => path.relative(SRC, f).split(path.sep).join("/");

/** The code without comments (block comments, JSX comments and // line comments). */
function code(text) {
  return text
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .split(/\r?\n/)
    .map((line) => line.replace(/(^|[\s;{}(),])\/\/.*$/, "$1"))
    .join("\n");
}

const files = sourceFiles(SRC).map((f) => ({ name: rel(f), text: code(fs.readFileSync(f, "utf8")) }));

// Where a literal RFI kind is the point: the kind list itself and the RFI-only dashboard.
const KIND_LITERAL_OK = new Set(["lib/itemKinds.js", "pages/DashboardPage.jsx"]);

// RFI-only files (their screens or data exist for RFIs only), and files a later plan step makes
// kind-aware (Task 12: the detail panel, the table's number / attachments cells; Task 13: the
// export). Everything else is shared and says its nouns through the kind.
const RFI_WORDS_OK = new Set([
  // Text -> Person convert of NYA columns: RFI columns only (people-directory Task 5b)
  "components/columns/ConvertToPersonDialog.jsx",
  "lib/convertToPerson.js",
  "lib/itemKinds.js",
  "lib/findRfi.js",
  "components/FindRfi.jsx",
  // the RFI detail panel and what only it reads (Task 12 splits it into a shell + bodies)
  "components/RFIDetailPanel.jsx",
  "lib/rfiDetail.js",
  "hooks/useDetailPrefetch.js",
  // exports (Task 13) and the INC 3 log (RFI sheet)
  "lib/inc3LogExport.js",
  "lib/exportSheets.js",
  // RFI-only screens: dashboard (later), firm admin portal, RFI starter views / increments,
  // the RFI scope / received settings, the RFI field catalog defaults and ACC export import
  "pages/DashboardPage.jsx",
  "lib/dashboard.js",
  "components/dashboard/AgingBars.jsx",
  "components/dashboard/AssigneeTable.jsx",
  "components/dashboard/EngineerTable.jsx",
  // the "Engr" tally strip: RFI views only ("With NYA now" ball rules; the server refuses others)
  "components/internal/PersonTally.jsx",
  "lib/personTally.js",
  "components/dashboard/DataQuality.jsx",
  "components/dashboard/KpiTiles.jsx",
  "components/dashboard/RfiListSheet.jsx",
  "pages/AdminPage.jsx",
  "lib/admin.js",
  "components/admin/FirmResponses.jsx",
  "components/admin/ProjectStatusSheet.jsx",
  "components/admin/ProjectsHealth.jsx",
  "components/admin/RecentSyncs.jsx",
  "lib/starterViews.js",
  "components/setup/ViewsSection.jsx",
  "components/setup/ScopeSection.jsx",
  "components/setup/ReceivedSection.jsx",
  // the source picker speaks of the project's RFIs and submittals
  "lib/sources.js",
  "lib/fieldsSetup.js",
  "components/setup/FieldsSection.jsx",
  "lib/fieldDefaults.js",
  "lib/labels.js",
  "lib/viewState.js",
  // project-level screens that speak of the project's RFIs (connection, people,
  // project picker, sign-in), not of the page's kind
  "pages/LoginPage.jsx",
  "pages/ProjectPickerPage.jsx",
  "lib/projectPicker.js",
  "components/setup/ConnectionSection.jsx",
  "components/setup/PeopleSection.jsx",
  "components/setup/LegacyMembersSection.jsx",
  "components/setup/PlatformProjectSection.jsx",
  "components/setup/ProjectStatusSection.jsx",
  "lib/setup.js",
  "lib/dates.js",
  "lib/focus.js",
  "lib/api.js",
  // the RFI words kept as the default of a kind-aware helper (their RFI constants stay for the
  // RFI callers and tests)
  "lib/viewGroups.js",
  "lib/views.js",
  "lib/viewRule.js",
  // the tag set save preview: the server lists RFI moves only (RFI views)
  "lib/tagMoves.js",
  "lib/notices.js",
  "lib/internalEditing.js",
  "lib/columnsPanel.js",
  "lib/conditions.js",
  "lib/fieldCatalog.js",
  "lib/fieldNames.js",
  "lib/internalColumns.js",
  "lib/internalColumnsPanel.js",
  "lib/archivedColumns.js",
  "lib/viewsConfig.js",
  "lib/findItem.js",
  "components/FindItem.jsx",
  "components/filters/FiltersSheet.jsx",
  "components/conditions/ConditionEditor.jsx",
  "components/internal/InternalFields.jsx",
  // the Files type and auto-fill rules exist on RFI columns only, and say so
  "components/columns/InternalColumnDialog.jsx",
  // "What counts as NYA" is one setting for both kinds and names them both
  "lib/nyaParties.js",
  "components/setup/NyaPartiesSection.jsx",
  "components/setup/NyaPartiesPreviewSheet.jsx",
]);

describe("no hard-coded document kind", () => {
  it("asks no request and builds no condition with a literal RFI kind", () => {
    const bad = files
      .filter((f) => !KIND_LITERAL_OK.has(f.name))
      .filter((f) => /kind:\s*["']rfi["']|kind=rfi\b/.test(f.text))
      .map((f) => f.name);
    expect(bad).toEqual([]);
  });

  it("reads no RFI number key and writes no RFI noun in shared screens", () => {
    const bad = files
      .filter((f) => !RFI_WORDS_OK.has(f.name))
      .filter((f) => /\bRFIs?\b|customIdentifier/.test(f.text))
      .map((f) => f.name);
    expect(bad).toEqual([]);
  });

  it("lists no file that is gone", () => {
    const names = new Set(files.map((f) => f.name));
    expect([...RFI_WORDS_OK, ...KIND_LITERAL_OK].filter((n) => !names.has(n))).toEqual([]);
  });
});
