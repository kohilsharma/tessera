import { describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useQuery } from "@tanstack/react-query";
import { ApiError } from "@/api/client";
import { IndexState, queryState } from "@/components/queryState";
import { renderWithProviders } from "@/test/renderWithProviders";

// The ladder the Record and Index pages share. Each page's own tests keep one case of its own
// words; the order, the refusal, the retry and the not-found branch are held here.

type Thing = { name: string } | null;

function Record({ load, enabled = true, failure = "Could not load this thing" }: {
  load: () => Promise<Thing>;
  enabled?: boolean;
  failure?: string;
}) {
  const query = useQuery({ queryKey: ["thing"], queryFn: load, enabled });
  const record = queryState(query, {
    pending: "Loading this thing…",
    failure,
    notFound: <p>This thing is gone.</p>,
  });
  if (!record.ready) return record.state;
  return <h1>{record.data.name}</h1>;
}

const never = () => new Promise<Thing>(() => {});

describe("queryState — the record ladder", () => {
  it("states pending first, while the record is in flight", () => {
    renderWithProviders(<Record load={never} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading this thing…");
  });

  it("reads a disabled query as pending, so a page with nothing to ask must gate it itself", () => {
    renderWithProviders(<Record load={never} enabled={false} />);
    expect(screen.getByRole("status")).toHaveTextContent("Loading this thing…");
  });

  it("prefixes a failure with the page's words and recovers through Retry", async () => {
    let fail = true;
    const load = async () => {
      if (fail) throw new ApiError("Database is down", 500);
      return { name: "Recovered" };
    };
    renderWithProviders(<Record load={load} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load this thing: Database is down");
    fail = false;
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: "Recovered" })).toBeInTheDocument();
  });

  it("says a failure once when the message is the page's own words, as an unreadable error body leaves it", async () => {
    const load = async (): Promise<Thing> => {
      throw new ApiError("Could not load this thing", 500);
    };
    renderWithProviders(<Record load={load} />);
    const alert = await screen.findByRole("alert");
    expect(alert.querySelector("p")).toHaveTextContent(/^Could not load this thing$/);
  });

  it("states a 403 as a refusal without Retry", async () => {
    const load = async (): Promise<Thing> => {
      throw new ApiError("Not yours", 403);
    };
    renderWithProviders(<Record load={load} />);
    expect(await screen.findByRole("alert", { name: "Restricted to your role" })).toHaveTextContent("Not yours");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("states a 404's null as not found, which is not a failure", async () => {
    renderWithProviders(<Record load={async () => null} />);
    expect(await screen.findByText("This thing is gone.")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

function Index({ items }: { items: string[] }) {
  const query = useQuery({ queryKey: ["things", items], queryFn: async () => ({ items }) });
  return (
    <>
      <IndexState query={query} pending="Loading things…" failure="Could not load things" empty={<p>No things yet.</p>} />
      {query.data?.items.map((item) => <p key={item}>{item}</p>)}
    </>
  );
}

describe("IndexState — the index ladder", () => {
  it("states an empty page in the page's words and draws nothing once there are rows", async () => {
    const { unmount } = renderWithProviders(<Index items={[]} />);
    expect(await screen.findByText("No things yet.")).toBeInTheDocument();
    unmount();

    renderWithProviders(<Index items={["first"]} />);
    expect(await screen.findByText("first")).toBeInTheDocument();
    expect(screen.queryByText("No things yet.")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("states a 403 as a refusal, which an owner-only index reaches when another role opens it", async () => {
    function Refused() {
      const query = useQuery<{ items: string[] }>({
        queryKey: ["refused-things"],
        queryFn: async () => {
          throw new ApiError("Not yours", 403);
        },
      });
      return <IndexState query={query} pending="Loading things…" failure="Could not load things" empty={<p>No things yet.</p>} />;
    }
    renderWithProviders(<Refused />);
    expect(await screen.findByRole("alert", { name: "Restricted to your role" })).toHaveTextContent("Not yours");
    expect(screen.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });
});
