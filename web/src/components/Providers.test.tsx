import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { useQueryClient } from "@tanstack/react-query";
import Providers from "@/components/Providers";
import { getQueryClient } from "@/lib/queryClient";

function Probe({ onClient }: { onClient: (c: unknown) => void }) {
  onClient(useQueryClient());
  return <p>child</p>;
}

describe("Providers", () => {
  it("gives every render the same QueryClient", () => {
    const seen: unknown[] = [];
    const { rerender } = render(<Providers><Probe onClient={(c) => seen.push(c)} /></Providers>);
    rerender(<Providers><Probe onClient={(c) => seen.push(c)} /></Providers>);
    expect(screen.getByText("child")).toBeInTheDocument();
    expect(new Set(seen).size).toBe(1);
    expect(seen[0]).toBe(getQueryClient());
  });
});
