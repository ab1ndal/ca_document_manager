// @vitest-environment jsdom
// Project setup → People (people-directory Task 8): one list from GET /people with Active /
// Inactive & former / All filters, "Mark inactive" instead of "Remove", focus after a row leaves
// the filter, the old-API fallback, and what the section reports to the setup checklist.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import PeopleSection, { OLD_API_NOTE } from "../PeopleSection.jsx";
import { ApiError, NotFoundError } from "@/lib/api";

afterEach(cleanup);

const staff = (id, name, initials, extra = {}) => ({
  id, kind: "staff", name, initials, role: "staff", status: "active", signIn: "signed_in", email: `${initials.toLowerCase()}@nya.com`,
  memberEmail: `${initials.toLowerCase()}@nya.com`, initialsOverride: false, initialsHistory: [], version: 1, firmPersonId: `f-${id}`, ...extra,
});
const ES = staff("aaaaaaaaaaa1", "Eleanor Siow", "ES", { role: "pm" });
const AZ = staff("aaaaaaaaaaa2", "Ana Zhou", "AZ");
const JB = staff("aaaaaaaaaaa3", "Jay Bell", "JB", { status: "former" });
const OLD_PM = staff("aaaaaaaaaaa4", "Olive Pratt", "OP", { role: "pm", status: "inactive" });
const ARUP = { id: "aaaaaaaaaaa5", kind: "outside_person", name: "Ann Brown", initials: "AB", company: "Arup", status: "active", version: 3, initialsHistory: [] };
const HDR = { id: "aaaaaaaaaaa6", kind: "company", name: "HDR", initials: "HDR", company: null, status: "active", version: 1, initialsHistory: [] };

function makeApi(list, extra = {}) {
  let people = list;
  const api = {
    get: vi.fn(async (path) => {
      if (path === "/people") {
        if (people instanceof Error) throw people;
        return { people, canSeeInactive: true, canManage: true };
      }
      if (extra.get) return extra.get(path);
      throw new NotFoundError({ error: "not_found" });
    }),
    post: vi.fn(async (path, body) => {
      if (extra.post) return extra.post(path, body);
      return {};
    }),
    patch: vi.fn(async () => ({})),
    del: vi.fn(),
    setPeople: (next) => {
      people = next;
    },
  };
  return api;
}

const renderSection = (api, props = {}) =>
  render(
    <PeopleSection api={api} me={{ upn: "boss@nya.com", isAdmin: false }} canManage onChanged={vi.fn()} onToast={vi.fn()} onMembers={vi.fn()} {...props} />
  );

const openMenu = (name) => {
  const trigger = screen.getByRole("button", { name: `Actions for ${name}` });
  fireEvent.keyDown(trigger, { key: "Enter" });
  return screen.findByRole("menu");
};

describe("PeopleSection", () => {
  it("filters with counts; Active is the default and lists status words elsewhere", async () => {
    renderSection(makeApi([ES, AZ, JB, OLD_PM, ARUP, HDR]));
    const group = await screen.findByRole("group", { name: "Show" });
    const active = within(group).getByRole("button", { name: /Active 4/ });
    expect(active.getAttribute("aria-pressed")).toBe("true");
    expect(within(group).getByRole("button", { name: /Inactive & former 2/ })).toBeTruthy();
    expect(within(group).getByRole("button", { name: /All 6/ })).toBeTruthy();
    expect(screen.queryByText("Jay Bell")).toBeNull();
    expect(screen.getByText("NYA · PM")).toBeTruthy();
    expect(screen.getByText("Outside · Arup")).toBeTruthy();
    expect(screen.getByText("Company")).toBeTruthy();
    fireEvent.click(within(group).getByRole("button", { name: /Inactive & former/ }));
    expect(screen.getByText("Jay Bell")).toBeTruthy();
    expect(screen.getByText("Left NYA")).toBeTruthy();
    expect(screen.getByText("Inactive on this project")).toBeTruthy();
    expect(screen.queryByText("Ana Zhou")).toBeNull();
  });

  it("has no Remove button; the menu offers Mark inactive (Edit for outside people)", async () => {
    renderSection(makeApi([ES, AZ, ARUP]));
    await screen.findByText("Ana Zhou");
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    const menu = await openMenu("Ana Zhou");
    expect(within(menu).getByRole("menuitem", { name: "Mark inactive on this project" })).toBeTruthy();
    expect(within(menu).getByRole("menuitem", { name: "Project-only initials…" })).toBeTruthy();
    expect(within(menu).queryByRole("menuitem", { name: /NYA list/ })).toBeNull(); // Admins only
    expect(within(menu).queryByRole("menuitem", { name: /Remove|Delete/ })).toBeNull();
    fireEvent.keyDown(menu, { key: "Escape" });
    const outside = await openMenu("Ann Brown");
    expect(within(outside).getByRole("menuitem", { name: "Edit…" })).toBeTruthy();
  });

  it("staff rows show initials as a read-only chip; no initials input", async () => {
    renderSection(makeApi([ES, AZ]));
    await screen.findByText("Ana Zhou");
    expect(screen.queryByRole("textbox", { name: /Initials/ })).toBeNull();
    expect(screen.getByText("Initials AZ, NYA-wide")).toBeTruthy();
  });

  it("mark inactive posts the version, the row moves out and focus goes to the next row", async () => {
    const onToast = vi.fn();
    const api = makeApi([ES, AZ, ARUP], {
      post: async (path, body) => {
        expect(path).toBe(`/people/${AZ.id}/inactive`);
        expect(body).toEqual({ version: 1 });
        api.setPeople([ES, { ...AZ, status: "inactive", version: 2 }, ARUP]);
        return { ...AZ, status: "inactive", version: 2 };
      },
    });
    renderSection(api, { onToast });
    await screen.findByText("Ana Zhou");
    const menu = await openMenu("Ana Zhou");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Mark inactive on this project" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Ana Zhou loses access to this project now.");
    expect(dialog.textContent).toContain("Initials AZ stay reserved for them.");
    fireEvent.click(within(dialog).getByRole("button", { name: "Mark inactive" }));
    await waitFor(() => expect(screen.queryByText("Ana Zhou")).toBeNull());
    expect(api.post).toHaveBeenCalledTimes(1);
    const [message, kind, opts] = onToast.mock.calls.at(-1);
    expect(message).toBe("Ana Zhou marked inactive. Make them active again any time under Inactive & former.");
    expect(kind).toBe("success");
    expect(opts.action.label).toBe("Undo");
    // the next row (Ana Zhou sorts first: Eleanor Siow follows)
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Actions for Eleanor Siow" })));
    expect(screen.getByRole("button", { name: /Inactive & former 1/ })).toBeTruthy();
  });

  it("the last-active-PM warning ignores inactive PMs", async () => {
    renderSection(makeApi([ES, OLD_PM, AZ]));
    await screen.findByText("Eleanor Siow");
    const menu = await openMenu("Eleanor Siow");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Mark inactive on this project" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("only active PM");
  });

  it("Admins see Open in the NYA list", async () => {
    const onOpenFirmList = vi.fn();
    renderSection(makeApi([ES, AZ]), { me: { upn: "boss@nya.com", isAdmin: true }, onOpenFirmList });
    await screen.findByText("Ana Zhou");
    const menu = await openMenu("Ana Zhou");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Open in the NYA list" }));
    expect(onOpenFirmList).toHaveBeenCalledWith(expect.objectContaining({ id: AZ.id }));
  });

  it("flags staff whose initials are taken under Initials needed", async () => {
    renderSection(makeApi([ES, { ...AZ, initials: "", initialsConflict: true }]));
    await screen.findByText("Initials needed");
    expect(screen.getByRole("button", { name: "Pick project-only initials" })).toBeTruthy();
  });

  it("old API: members shown with the note, no menu, no error box", async () => {
    const api = {
      get: vi.fn(async (path) => {
        if (path === "/people") throw new NotFoundError({ detail: "Not Found" });
        if (path === "/members") return { members: [{ email: "es@nya.com", name: "Eleanor Siow", initials: "ES", role: "pm", status: "Active" }] };
        throw new Error(path);
      }),
      post: vi.fn(),
      patch: vi.fn(),
      del: vi.fn(),
    };
    const onMembers = vi.fn();
    renderSection(api, { onMembers });
    expect(await screen.findByText(OLD_API_NOTE)).toBeTruthy();
    expect(await screen.findByText("Eleanor Siow")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Actions for/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove/ })).toBeNull();
    expect(screen.queryByRole("group", { name: "Show" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    // today's add form still works against the old route
    expect(screen.getByRole("button", { name: "Add person" })).toBeTruthy();
    await waitFor(() => expect(onMembers).toHaveBeenLastCalledWith([expect.objectContaining({ role: "pm" })]));
  });

  it("reports active staff to the checklist, null while reading, false when the read failed", async () => {
    let fail;
    const api = makeApi([ES, AZ, OLD_PM, ARUP]);
    const onMembers = vi.fn();
    renderSection(api, { onMembers });
    await waitFor(() => expect(onMembers).toHaveBeenLastCalledWith([
      { email: "es@nya.com", role: "pm" },
      { email: "az@nya.com", role: "staff" },
    ]));
    api.get.mockImplementationOnce(() => new Promise((_res, rej) => { fail = rej; }));
    const menu = await openMenu("Ann Brown");
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Mark inactive on this project" }));
    fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Mark inactive" }));
    await waitFor(() => expect(onMembers).toHaveBeenLastCalledWith(null));
    await act(async () => fail(new ApiError(500, null)));
    await waitFor(() => expect(onMembers).toHaveBeenLastCalledWith(false));
  });
});
