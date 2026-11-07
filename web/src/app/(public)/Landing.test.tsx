import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import Landing from "./Landing";
import Masthead from "@/components/Masthead";

describe("Landing", () => {
  it("states the claim and offers sign-in and registration", () => {
    render(<Landing />);

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
      "Analysis you can check, not analysis you have to trust.",
    );
    expect(screen.getByRole("link", { name: /Sign in/ })).toHaveAttribute("href", "/login");
    expect(screen.getByRole("link", { name: "Create an account" })).toHaveAttribute("href", "/register");
    expect(screen.getByRole("link", { name: "API status" })).toHaveAttribute("href", "/status");
  });

  it("lists the four pipeline stages in order, the frozen one marked held", () => {
    render(<Landing />);

    const board = screen.getByRole("region", { name: "How a claim earns its place" });
    const rows = within(board).getAllByRole("listitem");
    expect(rows.map((row) => row.querySelectorAll("span")[1].textContent)).toEqual(["Ingest", "Cluster", "Freeze", "Cite"]);
    expect(rows[2]).toHaveAttribute("data-held", "true");
    expect(rows[0]).not.toHaveAttribute("data-held");
  });

  it("keeps agreement, contradiction and implication apart, and names the three roles", () => {
    render(<Landing />);

    const shapes = screen.getByRole("region", { name: "Agreement and disagreement stay separate" });
    expect(within(shapes).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual([
      "Consensus",
      "Contradiction",
      "Implication",
    ]);
    const roles = screen.getByRole("region", { name: "Three roles, three different products" });
    expect(within(roles).getAllByRole("term").map((t) => t.textContent)).toEqual(["Student", "Investor", "Admin"]);
  });

  it("shows two sample citation chips that open the sign-in page, labelled with publisher and day", () => {
    render(<Landing />);

    const chips = document.querySelectorAll("a[data-evidence-id]");
    expect([...chips].map((c) => c.getAttribute("data-evidence-id"))).toEqual(["A1", "A2"]);
    expect(screen.getByRole("link", { name: /Reuters · 4 Sept?$/ })).toHaveAttribute("href", "/login");
    expect(screen.getByRole("link", { name: /BBC News · 3 Sept?$/ })).toHaveAttribute("href", "/login");
  });

  it("does not redirect a signed-in visitor yet (S01-06)", () => {
    localStorage.setItem("tessera_token", "x.y.z");
    render(<Landing />);
    expect(screen.getByRole("heading", { level: 1 })).toBeInTheDocument();
  });
});

describe("Masthead", () => {
  it("wears the wordmark, which links to /login, above the page", () => {
    render(<Masthead><p>page</p></Masthead>);

    expect(screen.getByRole("link", { name: "Tessera home" })).toHaveAttribute("href", "/login");
    expect(screen.getByText("page").parentElement).toHaveClass("page-ground");
  });
});
