// @vitest-environment jsdom
// The users-file import (people-directory Task 8b): check (preview, writes nothing) then import,
// the raw body both times, errors in words, the "list changed meanwhile" note.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import FirmImportDialog from "../FirmImportDialog.jsx";
import { ApiError } from "../../../lib/api.js";

const OID = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"; // never shown

const preview = (adds = 3) => ({
  users: 212, counts: { adds, disabled: 2, back: 1, skipped: {} }, warnings: [], skippedLines: [],
  ignoredColumns: ["Phone", "Street address"], adds: ["Cara Csv", "Dan Csv", "Eve Csv"].slice(0, adds), disabled: ["Old One", "Old Two"],
});

function makeApi(answers) {
  const calls = [];
  return {
    calls,
    postRaw: vi.fn((path, body, type) => {
      calls.push({ path, body, type });
      const next = answers.shift();
      return next instanceof Error ? Promise.reject(next) : Promise.resolve(next);
    }),
  };
}

const file = () => new File([`id,userPrincipalName\n${OID},a@nyase.com\n`], "users.csv", { type: "text/csv" });

afterEach(() => cleanup());

describe("users file import", () => {
  it("checks the file, shows the preview, then imports the same file", async () => {
    const api = makeApi([{ status: "preview", preview: preview(3) }, { status: "ok", preview: preview(2), applied: { adds: 2, disabled: 2 }, error: null }]);
    const onImported = vi.fn();
    const onOpenChange = vi.fn();
    render(<FirmImportDialog open onOpenChange={onOpenChange} api={api} onImported={onImported} />);
    const f = file();
    fireEvent.change(screen.getByLabelText("Users file (.csv)"), { target: { files: [f] } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Check the file" })));
    expect(api.calls[0]).toMatchObject({ path: "/api/firm/people/import-csv?confirm=0", body: f, type: "text/csv" });
    const box = screen.getByTestId("csv-preview");
    expect(box.textContent).toMatch(/212 people in the file\. 3 new, 2 now disabled, 1 back in Entra\./);
    expect(box.textContent).toMatch(/2 other columns were ignored/);
    expect(box.textContent).toMatch(/Cara Csv, Dan Csv, Eve Csv/);
    expect(document.body.textContent).not.toContain(OID);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Import" })));
    expect(api.calls[1]).toMatchObject({ path: "/api/firm/people/import-csv?confirm=1", body: f });
    expect(onImported).toHaveBeenCalledWith(
      "Imported the users file: 2 new people to review, 2 updated. The list changed since you checked the file: 2 new instead of 3."
    );
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("words a wrong file", async () => {
    const api = makeApi([new ApiError(400, { error: "missing_columns", columns: [["object id"]], found: ["name"] })]);
    render(<FirmImportDialog open onOpenChange={vi.fn()} api={api} onImported={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Users file (.csv)"), { target: { files: [file()] } });
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Check the file" })));
    expect(screen.getByRole("alert").textContent).toMatch(/^The file has no Object ID column\. In Microsoft Entra: Users > All users/);
  });
});
