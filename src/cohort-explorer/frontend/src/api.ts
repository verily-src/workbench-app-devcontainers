import type { Counts, FilterState, FiltersResponse, SampleRow } from "./types";

const BASE = import.meta.env.BASE_URL.replace(/\/+$/, "");

const DEFAULT_TIMEOUT_MS = 30_000;

async function fetchWithTimeout(
  input: RequestInfo | URL,
  init?: RequestInit & { timeoutMs?: number },
): Promise<Response> {
  const { timeoutMs = DEFAULT_TIMEOUT_MS, ...fetchInit } = init ?? {};
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(input, { ...fetchInit, signal: controller.signal });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new Error(
        `Request timed out after ${timeoutMs / 1000} seconds. The datasource may be unreachable.`,
      );
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

async function extractError(res: Response, fallback: string): Promise<never> {
  const body = await res.json().catch(() => null);
  throw new Error(body?.detail ?? `${fallback} (HTTP ${res.status})`);
}

function buildParams(filters: FilterState): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, val] of Object.entries(filters)) {
    if (Array.isArray(val)) {
      for (const v of val) params.append(key, v);
    } else if (val !== null) {
      params.append(key, String(val));
    }
  }
  return params;
}

export async function fetchSamples(filters: FilterState): Promise<SampleRow[]> {
  const res = await fetchWithTimeout(`${BASE}/api/samples?${buildParams(filters)}`);
  if (!res.ok) await extractError(res, "Failed to fetch samples");
  return res.json();
}

export async function fetchFilters(
  filters: FilterState,
): Promise<FiltersResponse> {
  const res = await fetchWithTimeout(`${BASE}/api/filters?${buildParams(filters)}`);
  if (!res.ok) await extractError(res, "Failed to fetch filters");
  return res.json();
}

export async function fetchCounts(filters: FilterState): Promise<Counts> {
  const res = await fetchWithTimeout(`${BASE}/api/counts?${buildParams(filters)}`);
  if (!res.ok) await extractError(res, "Failed to fetch counts");
  return res.json();
}

export async function seedData(): Promise<{ seeded: number }> {
  const res = await fetchWithTimeout(`${BASE}/api/seed`, {
    method: "POST",
    timeoutMs: 120_000,
  });
  if (!res.ok) await extractError(res, "Failed to seed data");
  return res.json();
}

export function exportUrl(filters: FilterState): string {
  return `${BASE}/api/export?${buildParams(filters)}`;
}

// The SQL of the active OMOP cohort, as a file the browser downloads.
export function omopSqlUrl(): string {
  return `${BASE}/api/omop/cohort/sql`;
}

export interface ColumnMapping {
  column: string;
  type: string;
  filter: string;
  label: string;
  storage_type?: string | null;
}

export interface AuroraTable {
  name: string;
  type: string;
}

export interface JoinStep {
  table: string;
  schema?: string;
  join_to?: string;
  left_key?: string;
  right_key?: string;
  join_type?: "inner" | "left" | "full";
}

export interface JoinConfig {
  resource_id: string;
  steps: JoinStep[];
}

export interface JoinPreviewStep {
  table: string;
  row_count: number | null;
  timed_out: boolean;
}

export interface AuroraColumn {
  column: string;
  type: string;
}

export async function fetchTableColumns(resourceId: string, table: string, schemaName = "public"): Promise<AuroraColumn[]> {
  const res = await fetchWithTimeout(
    `${BASE}/api/aurora/${encodeURIComponent(resourceId)}/tables/${encodeURIComponent(table)}/columns?schema=${encodeURIComponent(schemaName)}`,
    { timeoutMs: 60_000 },
  );
  if (!res.ok) await extractError(res, "Failed to fetch table columns");
  return res.json();
}

export async function validateJoin(resourceId: string, steps: JoinStep[]): Promise<{ valid: boolean; error?: string }> {
  const res = await fetchWithTimeout(`${BASE}/api/joins/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ resource_id: resourceId, steps }),
    timeoutMs: 60_000,
  });
  if (!res.ok) await extractError(res, "Join validation failed");
  return res.json();
}

export async function previewJoinGrowth(resourceId: string, steps: JoinStep[]): Promise<JoinPreviewStep[]> {
  const res = await fetchWithTimeout(`${BASE}/api/joins/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ resource_id: resourceId, steps }),
    timeoutMs: 60_000,
  });
  if (!res.ok) await extractError(res, "Join preview failed");
  return res.json();
}

export async function inferSchema(body: {
  source_type: "file" | "aurora" | "join";
  s3_path?: string;
  folder_id?: string;
  resource_id?: string;
  table?: string;
  join?: JoinConfig;
}): Promise<{ mappings: ColumnMapping[] }> {
  const res = await fetchWithTimeout(`${BASE}/api/schema/infer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    timeoutMs: 120_000,
  });
  if (!res.ok) await extractError(res, "Failed to infer schema");
  return res.json();
}

export async function confirmSchema(body: {
  mappings: ColumnMapping[];
  folder_id?: string;
  source_name?: string;
  table_name?: string;
  file_path?: string;
  entity_column?: string;
  join?: JoinConfig;
}): Promise<{ confirmed: boolean; columns: number; seeded?: number }> {
  const res = await fetchWithTimeout(`${BASE}/api/schema/confirm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) await extractError(res, "Failed to confirm schema");
  return res.json();
}

export async function fetchActiveSchema(): Promise<{ mappings: ColumnMapping[] }> {
  const res = await fetchWithTimeout(`${BASE}/api/schema/active`);
  if (!res.ok) await extractError(res, "Failed to fetch active schema");
  return res.json();
}

export interface OmopConcept {
  concept_id: number;
  name: string;
  vocabulary: string;
  persons: number;
  // Only for a measurement: the lowest and highest number in the data. null when it has no numbers.
  value_min?: number | null;
  value_max?: number | null;
}

export interface OmopRule {
  domain: string;
  concept_ids: number[];
  exclude: boolean;
  // Only for a measurement rule with exactly one item. A missing bound means no limit on that side.
  value_min?: number;
  value_max?: number;
}

export interface OmopSpec {
  schema: string;
  criteria: OmopRule[];
}

// The backend limits the search itself to 15 seconds, so the default 30 second wait is enough.
export async function searchOmopConcepts(
  resourceId: string,
  schema: string,
  domain: string,
  searchText: string,
): Promise<OmopConcept[]> {
  const params = new URLSearchParams({
    resource_id: resourceId,
    schema,
    domain,
    q: searchText,
  });
  const res = await fetchWithTimeout(`${BASE}/api/omop/concepts?${params}`);
  if (!res.ok) await extractError(res, "Concept search failed");
  return res.json();
}

// Returns how many people match. The backend also makes this cohort the active one.
export async function createOmopCohort(resourceId: string, spec: OmopSpec): Promise<{ count: number }> {
  const res = await fetchWithTimeout(`${BASE}/api/omop/cohort`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ resource_id: resourceId, spec }),
  });
  if (!res.ok) await extractError(res, "Could not build the cohort");
  return res.json();
}

export interface CohortSummary {
  name: string;
  description: string;
  sampleCount: number;
  createdAt: string;
  updatedAt: string;
}

export interface CohortFull extends CohortSummary {
  filters: FilterState;
}

export async function listCohorts(datasource?: string): Promise<CohortSummary[]> {
  const params = datasource ? `?datasource=${encodeURIComponent(datasource)}` : "";
  const res = await fetchWithTimeout(`${BASE}/api/cohorts${params}`);
  if (!res.ok) await extractError(res, "Failed to list cohorts");
  return res.json();
}

export async function getCohort(name: string): Promise<CohortFull> {
  const res = await fetchWithTimeout(`${BASE}/api/cohorts/${encodeURIComponent(name)}`);
  if (!res.ok) await extractError(res, "Failed to load cohort");
  return res.json();
}

export async function saveCohort(
  name: string, description: string, filters: FilterState, sampleCount: number, datasource?: string,
): Promise<CohortFull> {
  const res = await fetchWithTimeout(`${BASE}/api/cohorts`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, description, filters, sampleCount, datasource }),
  });
  if (!res.ok) await extractError(res, "Failed to save cohort");
  return res.json();
}

export async function deleteCohort(name: string): Promise<void> {
  const res = await fetchWithTimeout(`${BASE}/api/cohorts/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
  if (!res.ok) await extractError(res, "Failed to delete cohort");
}

export async function cohortExists(name: string): Promise<boolean> {
  const res = await fetchWithTimeout(`${BASE}/api/cohorts/${encodeURIComponent(name)}/exists`);
  if (!res.ok) return false;
  const data = await res.json();
  return data.exists;
}

export interface Datasource {
  id: string;
  name: string;
  database: string | null;
  rw_endpoint: string | null;
  resource_type: string;
  tables?: AuroraTable[];
}

export interface S3Folder {
  id: string;
  name: string;
  resource_type: string;
}

export interface DatasourcesResponse {
  resources: Datasource[];
  s3_folders: S3Folder[];
  active: string | null;
  has_local: boolean;
  ready: boolean;
}

export interface ReadyResponse {
  workspace: boolean;
  tables: boolean;
}

export async function fetchReady(): Promise<ReadyResponse> {
  const res = await fetchWithTimeout(`${BASE}/api/ready`, { timeoutMs: 15_000 });
  if (!res.ok) await extractError(res, "Failed to fetch readiness");
  return res.json();
}

export async function fetchDatasources(): Promise<DatasourcesResponse> {
  const res = await fetchWithTimeout(`${BASE}/api/datasources`, { timeoutMs: 120_000 });
  if (!res.ok) await extractError(res, "Failed to fetch datasources");
  return res.json();
}

export async function refreshDatasources(): Promise<DatasourcesResponse> {
  const res = await fetchWithTimeout(`${BASE}/api/datasources/refresh`, { method: "POST" });
  if (!res.ok) await extractError(res, "Failed to refresh datasources");
  return res.json();
}

export interface S3File {
  key: string;
  name: string;
  size: number;
  s3_path: string;
}

export async function listS3Files(folderId: string): Promise<S3File[]> {
  const res = await fetchWithTimeout(
    `${BASE}/api/s3/files?folder_id=${encodeURIComponent(folderId)}`,
    { timeoutMs: 120_000 },
  );
  if (!res.ok) await extractError(res, "Failed to list S3 files");
  return res.json();
}

export async function connectResource(
  resourceId: string, cohortFolder?: string, seedFrom?: string,
): Promise<{ connected: string; seeded?: number }> {
  const params = new URLSearchParams({ resource_id: resourceId });
  if (cohortFolder) params.set("cohort_folder", cohortFolder);
  if (seedFrom) params.set("seed_from", seedFrom);
  const res = await fetchWithTimeout(
    `${BASE}/api/connect?${params}`,
    { method: "POST", timeoutMs: 15_000 },
  );
  if (!res.ok) await extractError(res, "Failed to connect");
  return res.json();
}

export interface WdlInput {
  name: string;
  short_name: string;
  type: string;
  description: string | null;
  defaultValue: string | null;
  isRequired: boolean;
}

export interface Workflow {
  id: string;
  name: string;
  description: string | null;
}

export interface WorkflowsResponse {
  workflows: Workflow[];
  s3_folders: S3Folder[];
}

export interface WorkflowInputBinding {
  mode: "cohort" | "static";
  value: string;
}

export interface WorkflowPrepareResponse {
  sample_count: number;
  row_count: number;
  skipped: number;
  csv_columns: string[];
  preview: Record<string, string>[];
}

export interface WorkflowSubmitResponse {
  job_id: string;
  rows_submitted: number;
  status: string;
}

export interface WorkflowJobStatusResponse {
  job_id: string;
  status: string;
  output?: string;
  error?: string;
}

export async function listWorkflows(): Promise<WorkflowsResponse> {
  const res = await fetchWithTimeout(`${BASE}/api/workflows`, { timeoutMs: 120_000 });
  if (!res.ok) await extractError(res, "Failed to list workflows");
  return res.json();
}

export async function getWorkflowInputs(name: string): Promise<{ inputs: WdlInput[] }> {
  const res = await fetchWithTimeout(
    `${BASE}/api/workflows/${encodeURIComponent(name)}/inputs`,
    { timeoutMs: 120_000 },
  );
  if (!res.ok) await extractError(res, "Failed to fetch workflow inputs");
  return res.json();
}

export async function prepareWorkflow(
  name: string,
  filters: FilterState,
  bindings: Record<string, WorkflowInputBinding>,
): Promise<WorkflowPrepareResponse> {
  const res = await fetchWithTimeout(
    `${BASE}/api/workflows/${encodeURIComponent(name)}/prepare?${buildParams(filters)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bindings }),
    },
  );
  if (!res.ok) await extractError(res, "Failed to prepare workflow");
  return res.json();
}

export async function submitWorkflow(
  name: string,
  filters: FilterState,
  bindings: Record<string, WorkflowInputBinding>,
  input_bucket_id: string,
  output_bucket_id: string,
  output_path?: string,
): Promise<WorkflowSubmitResponse> {
  const res = await fetchWithTimeout(
    `${BASE}/api/workflows/${encodeURIComponent(name)}/submit?${buildParams(filters)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bindings, input_bucket_id, output_bucket_id, output_path }),
    },
  );
  if (!res.ok) await extractError(res, "Failed to submit workflow");
  return res.json();
}

export async function checkWorkflowJobStatus(jobId: string): Promise<WorkflowJobStatusResponse> {
  const res = await fetchWithTimeout(`${BASE}/api/workflows/jobs/${encodeURIComponent(jobId)}`);
  if (!res.ok) await extractError(res, "Failed to check job status");
  return res.json();
}
