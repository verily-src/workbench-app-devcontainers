import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import type { CriteriaLine } from "./omopRules";
import userEvent from "@testing-library/user-event";
import App from "./App";

vi.mock("./api", () => ({
  fetchReady: vi.fn(),
  connectResource: vi.fn(),
  fetchActiveSchema: vi.fn(),
  fetchCounts: vi.fn(),
  fetchFilters: vi.fn(),
  fetchSamples: vi.fn(),
  getCohort: vi.fn(),
  inferSchema: vi.fn(),
  seedData: vi.fn(),
}));
import { connectResource, fetchActiveSchema, fetchCounts, fetchFilters, fetchReady, fetchSamples } from "./api";

type OpenCohort = (id: string, schema: string, folder: string, criteria: CriteriaLine[]) => Promise<void>;

const CRITERIA: CriteriaLine[] = [
  { heading: "Has Condition", names: ["Type 2 diabetes mellitus"] },
  { heading: "Does not have Drug", names: ["Metformin 500 MG Oral Tablet"] },
];

// Stand-ins for the screens, so the test checks only what App hands to them.
vi.mock("./components/ResourceSelector", () => ({
  default: (props: { onOmopCohortReady: OpenCohort }) => (
    <StubSelector onOpen={props.onOmopCohortReady} />
  ),
}));
vi.mock("./components/FilterPanel", () => ({
  default: (props: { mappings: { column: string }[] }) => (
    <div data-testid="filter-panel">{props.mappings.map((m) => m.column).join(",")}</div>
  ),
}));
vi.mock("./components/DataGrid", () => ({ default: () => <div /> }));
vi.mock("./components/SummaryBar", () => ({
  default: (props: { datasource: string; onDisconnect: () => void; hasOmopCohort: boolean }) => (
    <div>
      <div data-testid="datasource">{props.datasource}</div>
      <div data-testid="has-omop-cohort">{String(props.hasOmopCohort)}</div>
      <button onClick={props.onDisconnect}>Disconnect</button>
    </div>
  ),
}));
vi.mock("./components/charts/ChartDashboard", () => ({
  default: (props: { chartConfigs: { fieldKey: string }[] }) => (
    <div data-testid="charts">{props.chartConfigs.map((c) => c.fieldKey).join(",")}</div>
  ),
}));
vi.mock("allotment", () => {
  const Allotment = ({ children }: { children: React.ReactNode }) => <div>{children}</div>;
  Allotment.Pane = ({ children }: { children: React.ReactNode }) => <div>{children}</div>;
  return { Allotment };
});

import { useState } from "react";
function StubSelector({ onOpen }: { onOpen: OpenCohort }) {
  const [message, setMessage] = useState("");
  return (
    <div>
      <button onClick={() => onOpen("my-db", "omop", "folder-1", CRITERIA).catch((e) => setMessage(e.message))}>
        open with folder
      </button>
      <button onClick={() => onOpen("my-db", "cdm", "", CRITERIA).catch((e) => setMessage(e.message))}>open without folder</button>
      <div data-testid="selector-message">{message}</div>
    </div>
  );
}

const OMOP_MAPPINGS = [
  { column: "person_id", type: "integer", filter: "none", label: "Person" },
  { column: "gender", type: "text", filter: "categorical", label: "Gender" },
  { column: "year_of_birth", type: "integer", filter: "range", label: "Year of birth" },
];

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  vi.mocked(fetchReady).mockResolvedValue({ workspace: true, tables: true });
  vi.mocked(connectResource).mockResolvedValue({ connected: "my-db" });
  vi.mocked(fetchActiveSchema).mockResolvedValue({ mappings: OMOP_MAPPINGS });
  vi.mocked(fetchCounts).mockResolvedValue({ samples: 2 } as never);
  vi.mocked(fetchFilters).mockResolvedValue({} as never);
  vi.mocked(fetchSamples).mockResolvedValue([]);
});

async function clickOpen(name: string) {
  await userEvent.click(await screen.findByRole("button", { name }));
}

describe("App opening an OMOP cohort", () => {
  it("shows the cohort's columns in the filter panel and charts after Open in Explorer", async () => {
    render(<App />);
    await clickOpen("open with folder");

    expect((await screen.findByTestId("filter-panel")).textContent).toBe("person_id,gender,year_of_birth");
    expect(screen.getByTestId("charts").textContent).toBe("gender");
  });

  it("names the data source with the database and the schema", async () => {
    render(<App />);
    await clickOpen("open with folder");

    expect((await screen.findByTestId("datasource")).textContent).toBe("my-db:omop:omop");
  });

  it("loads the counts and rows of the new cohort", async () => {
    render(<App />);
    await clickOpen("open with folder");

    await screen.findByTestId("filter-panel");
    expect(fetchCounts).toHaveBeenCalled();
    expect(fetchSamples).toHaveBeenCalled();
  });

  it("starts the cohort folder when one is chosen", async () => {
    render(<App />);
    await clickOpen("open with folder");

    await screen.findByTestId("filter-panel");
    expect(connectResource).toHaveBeenCalledWith("my-db", "folder-1");
  });

  it("skips the connect call when no cohort folder is chosen", async () => {
    render(<App />);
    await clickOpen("open without folder");

    await screen.findByTestId("filter-panel");
    expect(connectResource).not.toHaveBeenCalled();
  });

  it("saves the connection so a reload restores it", async () => {
    render(<App />);
    await clickOpen("open with folder");
    await screen.findByTestId("filter-panel");

    const saved = JSON.parse(localStorage.getItem("cohort-explorer-state") ?? "{}");
    expect(saved.resourceId).toBe("my-db");
    expect(saved.tableName).toBe("omop:omop");
  });

  it("stays on the selector and shows the message when the cohort cannot be read", async () => {
    vi.mocked(fetchActiveSchema).mockResolvedValue({ mappings: [] });
    render(<App />);
    await clickOpen("open with folder");

    expect((await screen.findByTestId("selector-message")).textContent).toBe(
      "The cohort was not found. Click Find people again.",
    );
    expect(screen.queryByTestId("filter-panel")).toBeNull();
  });
});

describe("App showing the criteria of an OMOP cohort", () => {
  function criteriaLines() {
    return screen.getAllByRole("listitem").map((item) => item.textContent);
  }

  it("shows each rule in plain words after Open in Explorer", async () => {
    render(<App />);
    await clickOpen("open with folder");

    await screen.findByTestId("filter-panel");
    expect(criteriaLines()).toEqual([
      "Has Condition: Type 2 diabetes mellitus",
      "Does not have Drug: Metformin 500 MG Oral Tablet",
    ]);
  });

  it("shows the criteria again after a reload", async () => {
    const firstScreen = render(<App />);
    await clickOpen("open with folder");
    await screen.findByTestId("filter-panel");
    firstScreen.unmount();

    render(<App />);

    await screen.findByTestId("filter-panel");
    expect(criteriaLines()).toHaveLength(2);
  });

  it("forgets the saved criteria when the user disconnects", async () => {
    render(<App />);
    await clickOpen("open with folder");
    await screen.findByTestId("filter-panel");

    await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));

    expect(localStorage.getItem("cohort-explorer-criteria")).toBeNull();
  });

  it("tells the summary bar that an OMOP cohort is active, so the SQL download shows", async () => {
    render(<App />);
    await clickOpen("open with folder");

    await screen.findByTestId("filter-panel");
    expect(screen.getByTestId("has-omop-cohort").textContent).toBe("true");
  });

  it("tells the summary bar no OMOP cohort is active when the saved connection is not one", async () => {
    localStorage.setItem(
      "cohort-explorer-state",
      JSON.stringify({ resourceId: "my-db", filters: {}, tableName: "orders" }),
    );
    render(<App />);

    await screen.findByTestId("filter-panel");
    expect(screen.getByTestId("has-omop-cohort").textContent).toBe("false");
  });

  it("shows no criteria when the saved connection is not an OMOP cohort", async () => {
    localStorage.setItem("cohort-explorer-criteria", JSON.stringify(CRITERIA));
    localStorage.setItem(
      "cohort-explorer-state",
      JSON.stringify({ resourceId: "my-db", filters: {}, tableName: "orders" }),
    );
    render(<App />);

    await screen.findByTestId("filter-panel");
    expect(screen.queryByText("Cohort criteria")).toBeNull();
  });
});
