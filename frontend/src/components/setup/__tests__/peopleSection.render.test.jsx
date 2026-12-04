// @vitest-environment jsdom
// People → the setup checklist: the section reports the members only after a load that
// succeeded; while it reloads it reports "checking" (null), after a failed reload "couldn't
// check" (false), never the list from before the change.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import PeopleSection from "../PeopleSection.jsx";

afterEach(cleanup);

const pm = { email: "pm@example.com", role: "pm", name: "Pat Lee", initials: "PL", status: "active" };

describe("PeopleSection report", () => {
  it("after removing the last PM a failed reload reports couldn't check, not the old list", async () => {
    let reload;
    const api = {
      get: vi
        .fn()
        .mockResolvedValueOnce({ members: [pm] })
        .mockImplementationOnce(() => new Promise((_res, rej) => { reload = rej; })),
      del: vi.fn().mockResolvedValue({}),
      post: vi.fn(),
      patch: vi.fn(),
    };
    const onMembers = vi.fn();
    render(
      <PeopleSection api={api} me={{ upn: "admin@example.com" }} canManage onChanged={vi.fn()} onToast={vi.fn()} onMembers={onMembers} />
    );
    await waitFor(() => expect(onMembers).toHaveBeenLastCalledWith([pm]));

    fireEvent.click(await screen.findByRole("button", { name: "Remove Pat Lee" }));
    const dialog = await screen.findByRole("alertdialog").catch(() => screen.findByRole("dialog"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(onMembers).toHaveBeenLastCalledWith(null));

    reload(new Error("down"));
    await waitFor(() => expect(onMembers).toHaveBeenLastCalledWith(false));
  });
});
