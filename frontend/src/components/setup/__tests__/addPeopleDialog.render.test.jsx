// @vitest-environment jsdom
// "Add people" (people-directory Task 8): NYA staff from the NYA list (project-only initials
// only when the server says the NYA-wide ones are taken; "Make active again" for an inactive
// assignment), outside people (proposed initials, "Add anyway" on a duplicate) and companies.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import AddPeopleDialog from "../AddPeopleDialog.jsx";
import { ApiError } from "@/lib/api";

afterEach(cleanup);

const ES = { firmPersonId: "f1", name: "Eleanor Siow", initials: "ES", email: "es@nya.com", jobTitle: "Engineer", onProject: null };
const AZ = { firmPersonId: "f2", name: "Ana Zhou", initials: "AZ", email: "az@nya.com", jobTitle: null, onProject: "inactive" };

function makeApi(candidates, post) {
  return {
    get: vi.fn(async () => candidates),
    post: vi.fn(post),
  };
}

const renderDialog = (api, props = {}) =>
  render(<AddPeopleDialog open onOpenChange={() => {}} api={api} taken={["AB"]} onAdded={vi.fn()} {...props} />);

async function pickFirst() {
  const box = screen.getByRole("combobox", { name: "Search the NYA list" });
  await waitFor(() => expect(screen.getByRole("status").textContent).toMatch(/NYA staff|new in the NYA list/));
  fireEvent.keyDown(box, { key: "ArrowDown" });
  fireEvent.keyDown(box, { key: "Enter" });
}

describe("AddPeopleDialog", () => {
  it("adds NYA staff with the role picked; NYA-wide initials shown, no initials input", async () => {
    const onAdded = vi.fn();
    const api = makeApi({ kept: [ES], new: [], truncated: false }, async () => ({ id: "p1", name: "Eleanor Siow" }));
    renderDialog(api, { onAdded });
    await pickFirst();
    expect(screen.getByText("Initials ES (NYA-wide) · Engineer")).toBeTruthy();
    expect(screen.queryByLabelText("Project-only initials")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Add as Staff" }));
    await waitFor(() => expect(onAdded).toHaveBeenCalledWith({ id: "p1", name: "Eleanor Siow" }, "added"));
    expect(api.post).toHaveBeenCalledWith("/people", { kind: "staff", firmPersonId: "f1", role: "staff", reactivate: false }, expect.anything());
  });

  it("initials taken: explains who holds them, asks for project-only initials and retries with them", async () => {
    const onAdded = vi.fn();
    let calls = 0;
    const api = makeApi({ kept: [ES], new: [], truncated: false }, async (_path, body) => {
      calls += 1;
      if (calls === 1) throw new ApiError(409, { error: "initials_taken", holder: "Ed Stone" });
      return { id: "p1", initials: body.initials };
    });
    renderDialog(api, { onAdded });
    await pickFirst();
    fireEvent.click(screen.getByRole("button", { name: "Add as Staff" }));
    const input = await screen.findByLabelText("Project-only initials");
    expect(screen.getByText(/ES is used on this project by Ed Stone\. Give Eleanor project-only initials/)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull(); // the explanation is enough the first time
    fireEvent.click(screen.getByRole("button", { name: "Add as Staff" }));
    expect((await screen.findByRole("alert")).textContent).toBeTruthy(); // empty initials refused locally
    expect(calls).toBe(1);
    fireEvent.change(input, { target: { value: "esw" } });
    fireEvent.click(screen.getByRole("button", { name: "Add as Staff" }));
    await waitFor(() => expect(onAdded).toHaveBeenCalled());
    expect(api.post.mock.calls[1][1]).toEqual({ kind: "staff", firmPersonId: "f1", role: "staff", reactivate: false, initials: "ESW" });
  });

  it("someone inactive on the project: Make active again sends reactivate", async () => {
    const onAdded = vi.fn();
    const api = makeApi({ kept: [AZ], new: [], truncated: false }, async () => ({ id: "p2" }));
    renderDialog(api, { onAdded });
    await pickFirst();
    expect(screen.getByText("They're inactive on this project. Adding them makes them active again.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Make active again" }));
    await waitFor(() => expect(onAdded).toHaveBeenCalledWith({ id: "p2" }, "reactivated"));
    expect(api.post.mock.calls[0][1].reactivate).toBe(true);
  });

  it("new (not reviewed) people say an Admin confirms them", async () => {
    const api = makeApi({ kept: [], new: [ES], truncated: false }, async () => ({}));
    renderDialog(api);
    await pickFirst();
    expect(screen.getByText(/An Admin confirms new people\. Adding them confirms they work on this project/)).toBeTruthy();
  });

  it("nobody matches: the link to the NYA list is for Admins only", async () => {
    const onOpenFirmList = vi.fn();
    const api = makeApi({ kept: [], new: [], truncated: false }, async () => ({}));
    const { unmount } = renderDialog(api);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "zed" } });
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/people/candidates?q=zed", expect.anything()));
    expect(screen.queryByRole("button", { name: "Add someone to the NYA list" })).toBeNull();
    expect(screen.getByText("Not in the list? Ask an Admin to add them to the NYA list.")).toBeTruthy();
    unmount();
    renderDialog(api, { onOpenFirmList });
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "zed" } });
    fireEvent.click(await screen.findByRole("button", { name: "Add someone to the NYA list" }));
    expect(onOpenFirmList).toHaveBeenCalled();
  });

  it("outside person: initials proposed (skipping taken ones), company and email sent; duplicate offers Add anyway", async () => {
    const onAdded = vi.fn();
    let calls = 0;
    const api = makeApi({ kept: [], new: [], truncated: false }, async () => {
      calls += 1;
      if (calls === 1) throw new ApiError(409, { error: "person_exists", person: { label: "Ann Brown (Arup)", status: "active" } });
      return { id: "p3" };
    });
    renderDialog(api, { onAdded });
    fireEvent.click(screen.getByRole("radio", { name: /Outside person/ }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Ann Brown" } });
    const initials = screen.getByLabelText("Initials");
    expect(initials.value).not.toBe("AB"); // AB is taken on the project
    expect(initials.value).toMatch(/^A[A-Z]{1,3}$/);
    fireEvent.change(screen.getByLabelText(/^Company/, { selector: "input" }), { target: { value: "Arup" } });
    fireEvent.click(screen.getByRole("button", { name: "Add person" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Ann Brown (Arup) is already on this project.");
    fireEvent.click(within(alert).getByRole("button", { name: "Add anyway" }));
    await waitFor(() => expect(onAdded).toHaveBeenCalledWith({ id: "p3" }, "added"));
    expect(api.post.mock.calls[1][1]).toMatchObject({ kind: "outside_person", name: "Ann Brown", company: "Arup", confirmDuplicate: true });
  });

  it("company: up to 8 letters of initials, no company or email fields", async () => {
    const onAdded = vi.fn();
    const api = makeApi({ kept: [], new: [], truncated: false }, async () => ({ id: "p4" }));
    renderDialog(api, { onAdded });
    fireEvent.click(screen.getByRole("radio", { name: /Company or group/ }));
    expect(screen.queryByLabelText(/Email/)).toBeNull();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Hennebery Eddy" } });
    fireEvent.change(screen.getByLabelText("Initials"), { target: { value: "hennebry" } });
    fireEvent.click(screen.getByRole("button", { name: "Add company" }));
    await waitFor(() => expect(onAdded).toHaveBeenCalled());
    expect(api.post.mock.calls[0][1]).toEqual({ kind: "company", name: "Hennebery Eddy", initials: "HENNEBRY" });
  });

  it("names are required", async () => {
    const api = makeApi({ kept: [], new: [], truncated: false }, async () => ({}));
    renderDialog(api);
    fireEvent.click(screen.getByRole("radio", { name: /Outside person/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add person" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Enter their name.");
    expect(api.post).not.toHaveBeenCalled();
  });
});
