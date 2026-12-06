// @vitest-environment jsdom
// The setup page's one "ACC" section holds two blocks, "Connection" then "Project", each still
// a link target for the setup checklist (#connection, #acc-project).
import React from "react";
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { Block, Section } from "../parts.jsx";

afterEach(cleanup);

describe("ACC section blocks", () => {
  it("names each block as a group under the section heading, with its anchor", () => {
    render(
      <Section id="acc" title="ACC">
        <Block id="connection" title="Connection" description="The Autodesk account.">x</Block>
        <Block id="acc-project" title="Project">y</Block>
      </Section>
    );
    expect(screen.getByRole("heading", { level: 3, name: "ACC" })).toBeTruthy();
    const groups = screen.getAllByRole("group");
    expect(groups.map((g) => g.getAttribute("aria-label") ?? g.textContent.slice(0, 10))).toHaveLength(2);
    expect(screen.getByRole("group", { name: "Connection" }).id).toBe("connection");
    expect(screen.getByRole("group", { name: "Project" }).id).toBe("acc-project");
    expect(screen.getByRole("heading", { level: 4, name: "Connection" })).toBeTruthy();
  });
});
