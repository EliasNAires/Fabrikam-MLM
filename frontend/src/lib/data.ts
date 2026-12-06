// The frontend's data seam: every screen reads and writes through these functions.
//
// Auth and Positions are wired to the live FastAPI backend via the typed `api` client.
// CV processing, live SSE, and Template governance remain on the in-memory sample stubs
// until tasks 05–07 wire their endpoints.
import { api } from "./api";
import type { components } from "./api-types";
import { sampleActiveFields, sampleDraftFields, samplePositions, sampleTemplates, sampleUsers, type SamplePosition } from "./sample-data";
import type {
  CandidateRow,
  JobState,
  PositionDetail,
  PositionSummary,
  ReportStatus,
  TemplateDraft,
  TemplateVersion,
  User,
} from "./types";

/** The API answered 401: the session cookie expired. Screens show the Sign in again prompt. */
export class SessionExpiredError extends Error {
  constructor() {
    super("Session expired");
  }
}

export type TemplateParseErrorCode = "not_docx" | "unreadable" | "no_fields";

/** The uploaded .docx could not be parsed; the active template is unchanged. */
export class TemplateParseError extends Error {
  constructor(
    readonly code: TemplateParseErrorCode,
    message: string,
  ) {
    super(message);
  }
}

/** Events pushed on a Position's live channel (SSE). */
export type PositionEvent =
  | { type: "job"; clientId: string; job: JobState; candidateName?: string }
  | { type: "report"; candidateId: string; status: ReportStatus };

// ---------------------------------------------------------------------------------------
// Live API mappers & error handling
// ---------------------------------------------------------------------------------------

type ApiUser = components["schemas"]["UserResponse"];
type ApiPositionSummary = components["schemas"]["PositionSummaryResponse"];
type ApiPositionDetail = components["schemas"]["PositionDetailResponse"];
type ApiCandidateRow = components["schemas"]["CandidateRowResponse"];

let cachedUser: User | null = null;

function mapUser(u: ApiUser): User {
  return { id: u.id, email: u.email, name: u.name, role: u.role };
}

function mapPositionSummary(p: ApiPositionSummary): PositionSummary {
  return {
    id: p.id,
    jobTitle: p.job_title,
    hiringCompany: p.hiring_company,
    createdAt: p.created_at,
    createdByName: p.created_by_name,
    candidateCount: p.candidate_count,
    readyCount: p.ready_count,
  };
}

function mapCandidateRow(c: ApiCandidateRow): CandidateRow {
  return {
    id: c.id,
    fullName: c.full_name,
    headline: c.headline,
    status: c.status,
    templateVersion: c.template_version,
    preparedByEmail: c.prepared_by_email,
    generatedAt: c.generated_at,
    reportFileName: c.report_file_name,
    blankFields: c.blank_fields,
    duplicateOf: c.duplicate_of,
  };
}

function mapPositionDetail(p: ApiPositionDetail): PositionDetail {
  return {
    ...mapPositionSummary(p),
    activeTemplateVersion: p.active_template_version,
    candidates: p.candidates.map(mapCandidateRow),
  };
}

function extractErrorMessage(error: unknown, fallback: string): string {
  if (error && typeof error === "object" && "detail" in error) {
    const detail = (error as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) return detail;
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      if (first && typeof first === "object" && "msg" in first && typeof first.msg === "string") {
        return first.msg;
      }
    }
  }
  return fallback;
}

function assertOk(response: Response, error: unknown, fallback: string): void {
  if (response.status === 401) {
    cachedUser = null;
    throw new SessionExpiredError();
  }
  if (!response.ok) {
    throw new Error(extractErrorMessage(error, fallback));
  }
}

// ---------------------------------------------------------------------------------------
// Session (live API)
// ---------------------------------------------------------------------------------------

export async function getSession(): Promise<User | null> {
  const { data, response } = await api.GET("/api/auth/me");
  if (response.status === 401 || !response.ok || !data) {
    cachedUser = null;
    return null;
  }
  cachedUser = mapUser(data);
  return cachedUser;
}

/** Returns null when the email or password is incorrect. */
export async function signIn(email: string, password: string): Promise<User | null> {
  const { data, response, error } = await api.POST("/api/auth/login", {
    body: { email, password },
  });
  if (response.status === 401) {
    cachedUser = null;
    return null;
  }
  assertOk(response, error, "Unable to sign in.");
  cachedUser = mapUser(data!);
  return cachedUser;
}

export async function signOut(): Promise<void> {
  cachedUser = null;
  await api.POST("/api/auth/logout");
}

// ---------------------------------------------------------------------------------------
// Positions (live API)
// ---------------------------------------------------------------------------------------

export async function listPositions(): Promise<PositionSummary[]> {
  const { data, response, error } = await api.GET("/api/positions");
  assertOk(response, error, "Unable to load positions.");
  return data!.map(mapPositionSummary);
}

export async function createPosition(input: { jobTitle: string; hiringCompany: string }): Promise<PositionSummary> {
  const { data, response, error } = await api.POST("/api/positions", {
    body: {
      job_title: input.jobTitle,
      hiring_company: input.hiringCompany,
    },
  });
  assertOk(response, error, "Unable to create position.");
  return mapPositionSummary(data!);
}

export async function getPosition(id: string): Promise<PositionDetail> {
  const { data, response, error } = await api.GET("/api/positions/{position_id}", {
    params: { path: { position_id: id } },
  });
  assertOk(response, error, "Unable to load position.");
  return mapPositionDetail(data!);
}

export async function updatePosition(
  id: string,
  input: { jobTitle?: string; hiringCompany?: string },
): Promise<PositionSummary> {
  const { data, response, error } = await api.PATCH("/api/positions/{position_id}", {
    params: { path: { position_id: id } },
    body: {
      ...(input.jobTitle !== undefined ? { job_title: input.jobTitle } : {}),
      ...(input.hiringCompany !== undefined ? { hiring_company: input.hiringCompany } : {}),
    },
  });
  assertOk(response, error, "Unable to update position.");
  return mapPositionSummary(data!);
}

/** Manager only. Deletes the Position, its candidates, CVs and reports. */
export async function deletePosition(id: string): Promise<void> {
  const { response, error } = await api.DELETE("/api/positions/{position_id}", {
    params: { path: { position_id: id } },
  });
  assertOk(response, error, "Unable to delete position.");
}

export const reportDownloadUrl = (positionId: string, candidateId: string) =>
  `/api/positions/${positionId}/candidates/${candidateId}/report`;
export const positionZipUrl = (positionId: string) => `/api/positions/${positionId}/reports.zip`;

// ---------------------------------------------------------------------------------------
// In-memory sample stubs for Tasks 05–07 (CV pipeline, SSE, Templates)
// ---------------------------------------------------------------------------------------

const store = {
  positions: structuredClone(samplePositions),
  templates: structuredClone(sampleTemplates),
};
const listeners = new Map<string, Set<(event: PositionEvent) => void>>();

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function emit(positionId: string, event: PositionEvent) {
  listeners.get(positionId)?.forEach((listener) => listener(event));
}

function findSamplePosition(id: string): SamplePosition {
  const position = store.positions.find((p) => p.id === id);
  if (!position) throw new Error("Position not found");
  return position;
}

function activeTemplate(): TemplateVersion {
  return store.templates.find((t) => t.status === "active")!;
}

function currentStubUser(): User {
  if (cachedUser) return cachedUser;
  return sampleUsers[0]!;
}

/** "Lindqvist_Maja_CV.pdf" → "Maja Lindqvist" (stand-in for the extracted full name). */
function nameFromFileName(fileName: string): string {
  const words = fileName
    .replace(/\.pdf$/i, "")
    .split(/[_\s-]+/)
    .filter((w) => /^[a-z]{2,}$/i.test(w) && !/^(cv|resume|scanned|final)$/i.test(w));
  const [last = "Unknown", first = "Candidate"] = words;
  return `${first} ${last}`;
}

/** Manager only. Deletes the candidate's CV and report. */
export async function deleteCandidate(positionId: string, candidateId: string): Promise<void> {
  await pause(200);
  const position = findSamplePosition(positionId);
  position.candidates = position.candidates.filter((c) => c.id !== candidateId);
}

/** Opens the Position's live channel. Returns a function that closes it. */
export function subscribeToPosition(positionId: string, onEvent: (event: PositionEvent) => void): () => void {
  if (!listeners.has(positionId)) listeners.set(positionId, new Set());
  listeners.get(positionId)!.add(onEvent);
  return () => listeners.get(positionId)?.delete(onEvent);
}

let running = 0;
const waiting: (() => void)[] = [];
async function withCapacity<T>(work: () => Promise<T>): Promise<T> {
  if (running >= 2) await new Promise<void>((resolve) => waiting.push(resolve));
  running++;
  try {
    return await work();
  } finally {
    running--;
    waiting.shift()?.();
  }
}

const failedOnce = new Set<string>();

async function processSampleFile(positionId: string, clientId: string, file: File, skipCheck: boolean) {
  const user = currentStubUser();
  const send = (job: JobState, candidateName?: string) => emit(positionId, { type: "job", clientId, job, candidateName });
  await withCapacity(async () => {
    send({ kind: "validating" });
    await pause(900);
    if (!skipCheck && /cover/i.test(file.name)) return send({ kind: "flagged", reason: "not_cv" });
    if (!skipCheck && /lebenslauf|curriculum/i.test(file.name)) return send({ kind: "flagged", reason: "not_english" });
    send({ kind: "extracting" });
    await pause(1800);
    if (/scanned/i.test(file.name) && !failedOnce.has(file.name)) {
      failedOnce.add(file.name);
      return send({ kind: "failed", message: "Stopped while reading the CV · the scan may be unreadable" });
    }
    send({ kind: "generating" });
    await pause(1100);
    const position = store.positions.find((p) => p.id === positionId);
    if (!position) return;
    const fullName = nameFromFileName(file.name);
    const candidateId = `c-${crypto.randomUUID()}`;
    position.candidates.push({
      id: candidateId,
      fullName,
      headline: null,
      status: "ready",
      templateVersion: activeTemplate().versionNumber,
      preparedByEmail: user.email,
      generatedAt: new Date().toISOString(),
      reportFileName: `${fullName.replace(/\s+/g, "_")}.docx`,
      blankFields: [],
    });
    send({ kind: "ready", candidateId }, fullName);
  });
}

export async function uploadCvs(
  positionId: string,
  files: { clientId: string; file: File; skipCheck: boolean }[],
): Promise<void> {
  for (const { clientId, file, skipCheck } of files) {
    void processSampleFile(positionId, clientId, file, skipCheck);
  }
}

export async function replaceCv(positionId: string, candidateId: string, file: File): Promise<void> {
  void file;
  await regenerateReports(positionId, [candidateId]);
}

export async function regenerateReports(positionId: string, candidateIds: string[]): Promise<void> {
  const user = currentStubUser();
  const position = findSamplePosition(positionId);
  const targets = position.candidates.filter((c) => candidateIds.includes(c.id));
  const setStatus = (candidate: (typeof targets)[number], status: ReportStatus) => {
    candidate.status = status;
    emit(positionId, { type: "report", candidateId: candidate.id, status });
  };
  targets.forEach((c) => setStatus(c, "queued"));
  for (const candidate of targets) {
    void withCapacity(async () => {
      for (const [status, ms] of [["validating", 700], ["extracting", 1600], ["generating", 900]] as const) {
        setStatus(candidate, status);
        await pause(ms);
      }
      candidate.templateVersion = activeTemplate().versionNumber;
      candidate.preparedByEmail = user.email;
      candidate.generatedAt = new Date().toISOString();
      setStatus(candidate, "ready");
    });
  }
}

export async function listTemplates(): Promise<TemplateVersion[]> {
  await pause(150);
  const reports = store.positions.flatMap((p) => p.candidates);
  return [...store.templates]
    .map((t) => ({ ...t, reportCount: reports.filter((r) => r.templateVersion === t.versionNumber).length }))
    .sort((a, b) => b.versionNumber - a.versionNumber);
}

export async function uploadTemplate(file: File): Promise<TemplateDraft> {
  await pause(1600);
  if (!/\.docx$/i.test(file.name)) {
    throw new TemplateParseError("not_docx", `"${file.name}" isn't a Word .docx file.`);
  }
  if (/draft/i.test(file.name)) {
    throw new TemplateParseError(
      "no_fields",
      `We couldn't find any fields in "${file.name}". Is it the candidate report template?`,
    );
  }
  const fields = structuredClone(sampleDraftFields);
  const matched = new Set(fields.map((f) => f.matchedKey));
  return {
    draftId: crypto.randomUUID(),
    versionNumber: Math.max(...store.templates.map((t) => t.versionNumber)) + 1,
    fileName: file.name,
    activeVersionNumber: activeTemplate().versionNumber,
    dateFormat: "D MMMM YYYY",
    instructions: [],
    fields,
    activeFields: sampleActiveFields,
    droppedLabels: sampleActiveFields.filter((f) => !matched.has(f.key)).map((f) => f.label),
  };
}

export async function confirmTemplateDraft(draft: TemplateDraft): Promise<TemplateVersion> {
  const user = currentStubUser();
  await pause(400);
  store.templates.forEach((t) => (t.status = "archived"));
  const version: TemplateVersion = {
    id: `t-${draft.versionNumber}`,
    versionNumber: draft.versionNumber,
    status: "active",
    fileName: draft.fileName,
    fieldCount: draft.fields.length,
    reportCount: 0,
    uploadedByName: user.name,
    createdAt: new Date().toISOString(),
  };
  store.templates.push(version);
  return version;
}

export async function reactivateTemplate(templateId: string): Promise<void> {
  await pause(300);
  store.templates.forEach((t) => (t.status = t.id === templateId ? "active" : "archived"));
}
