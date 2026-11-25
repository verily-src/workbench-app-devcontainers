import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import SummaryBar from "./SummaryBar";

vi.mock("../api", () => ({
  deleteCohort: vi.fn(),
  exportUrl: () => "/export.tsv",
  omopSqlUrl: () => "/omop.sql",
  listCohorts: vi.fn().mockResolvedValue([]),
}));
vi.mock("./RunWorkflowDialog", () => ({ default: () => null }));
vi.mock("./SaveCohortDialog", () => ({ default: () => null }));

function showSummaryBar(hasOmopCohort: boolean) {
  render(
    <SummaryBar
      counts={{ samples: 2 } as never}
      filters={{} as never}
      loading={false}
      onDisconnect={() => {}}
      filterPaneVisible
      gridPaneVisible
      onToggleFilterPane={() => {}}
      onToggleGridPane={() => {}}
      activeCohort={null}
      datasource="my-db:omop:omop"
      mappings={[]}
      onLoadCohort={() => {}}
      onCohortSaved={() => {}}
      hasOmopCohort={hasOmopCohort}
    />,
  );
}

beforeEach(() => vi.clearAllMocks());

describe("SummaryBar SQL download", () => {
  it("shows a Download SQL link next to Export TSV for an OMOP cohort", () => {
    showSummaryBar(true);
    expect(screen.getByRole("link", { name: "Download SQL" }).getAttribute("href")).toBe("/omop.sql");
    expect(screen.getByRole("link", { name: "Export TSV" })).toBeTruthy();
  });

  it("shows no Download SQL link for any other data", () => {
    showSummaryBar(false);
    expect(screen.queryByRole("link", { name: "Download SQL" })).toBeNull();
    expect(screen.getByRole("link", { name: "Export TSV" })).toBeTruthy();
  });
});
