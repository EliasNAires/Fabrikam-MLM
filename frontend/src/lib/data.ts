// The frontend's data seam: every screen reads and writes through these functions.
//
// Until the backend endpoints land (auth & positions, then CVs, templates and reports), they
// resolve against an in-memory copy of lib/sample-data.ts, and live events are simulated
// on the same per-Position channel the real SSE stream will use. Wiring the API keeps each
// signature and replaces only the body (typed `api` client + one EventSource per Position).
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
// In-memory sample backend
// ---------------------------------------------------------------------------------------

const SESSION_KEY = "fabrikam.sample-session";
const store = {
  positions: structuredClone(samplePositions),
  templates: structuredClone(sampleTemplates),
};
const listeners = new Map<string, Set<(event: PositionEvent) => void>>();

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

function emit(positionId: string, event: PositionEvent) {
  listeners.get(positionId)?.forEach((listener) => listener(event));
}

function findPosition(id: string): SamplePosition {
  const position = store.positions.find((p) => p.id === id);
  if (!position) throw new Error("Position not found");
  return position;
}

function activeTemplate(): TemplateVersion {
  return store.templates.find((t) => t.status === "active")!;
}

function currentUser(): User {
  const user = sampleUsers.find((u) => u.id === sessionStorage.getItem(SESSION_KEY));
  if (!user) throw new SessionExpiredError();
  return user;
}

function toSummary(p: SamplePosition): PositionSummary {
  return {
    id: p.id,
    jobTitle: p.jobTitle,
    hiringCompany: p.hiringCompany,
    createdAt: p.createdAt,
    createdByName: p.createdByName,
    candidateCount: p.candidates.length,
    readyCount: p.candidates.filter((c) => c.status === "ready").length,
  };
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

// ---------------------------------------------------------------------------------------
// Session
// ---------------------------------------------------------------------------------------

export async function getSession(): Promise<User | null> {
  return sampleUsers.find((u) => u.id === sessionStorage.getItem(SESSION_KEY)) ?? null;
}

/** Returns null when the email or password is incorrect. */
export async function signIn(email: string, password: string): Promise<User | null> {
  await pause(300);
  const user = sampleUsers.find((u) => u.email === email.trim().toLowerCase());
  if (!user || password.length === 0) return null;
  sessionStorage.setItem(SESSION_KEY, user.id);
  return user;
}

export async function signOut(): Promise<void> {
  sessionStorage.removeItem(SESSION_KEY);
}

// ---------------------------------------------------------------------------------------
// Positions & candidates
// ---------------------------------------------------------------------------------------

export async function listPositions(): Promise<PositionSummary[]> {
  currentUser();
  await pause(150);
  return store.positions.map(toSummary).sort((a, b) => b.createdAt.localeCompare(a.createdAt));
}

export async function createPosition(input: { jobTitle: string; hiringCompany: string }): Promise<PositionSummary> {
  const user = currentUser();
  const position: SamplePosition = {
    id: `p-${crypto.randomUUID()}`,
    jobTitle: input.jobTitle.trim(),
    hiringCompany: input.hiringCompany.trim(),
    createdAt: new Date().toISOString(),
    createdByName: user.name,
    candidates: [],
  };
  store.positions.push(position);
  return toSummary(position);
}

export async function getPosition(id: string): Promise<PositionDetail> {
  currentUser();
  await pause(150);
  const position = findPosition(id);
  // duplicate_of[] is computed on demand: same full name within the Position.
  const candidates: CandidateRow[] = position.candidates.map((c) => ({
    ...c,
    duplicateOf: position.candidates
      .filter((other) => other.id !== c.id && other.fullName === c.fullName)
      .map((other) => other.preparedByEmail),
  }));
  return { ...toSummary(position), activeTemplateVersion: activeTemplate().versionNumber, candidates };
}

/** Manager only. Deletes the Position, its candidates, CVs and reports. */
export async function deletePosition(id: string): Promise<void> {
  currentUser();
  await pause(300);
  store.positions = store.positions.filter((p) => p.id !== id);
}

/** Manager only. Deletes the candidate's CV and report. */
export async function deleteCandidate(positionId: string, candidateId: string): Promise<void> {
  currentUser();
  await pause(200);
  const position = findPosition(positionId);
  position.candidates = position.candidates.filter((c) => c.id !== candidateId);
}

export const reportDownloadUrl = (positionId: string, candidateId: string) =>
  `/api/positions/${positionId}/candidates/${candidateId}/report`;
export const positionZipUrl = (positionId: string) => `/api/positions/${positionId}/reports.zip`;

// ---------------------------------------------------------------------------------------
// Live processing
// ---------------------------------------------------------------------------------------

/** Opens the Position's live channel. Returns a function that closes it. */
export function subscribeToPosition(positionId: string, onEvent: (event: PositionEvent) => void): () => void {
  if (!listeners.has(positionId)) listeners.set(positionId, new Set());
  listeners.get(positionId)!.add(onEvent);
  return () => listeners.get(positionId)?.delete(onEvent);
}

// The sample pipeline: two files at a time, the rest wait for "AI capacity".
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
  const user = currentUser();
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

/**
 * Sends CVs to a Position. Each file keeps its client id so live events match it back.
 * `skipCheck` is set by Process anyway (skip the CV / language check).
 */
export async function uploadCvs(
  positionId: string,
  files: { clientId: string; file: File; skipCheck: boolean }[],
): Promise<void> {
  currentUser();
  for (const { clientId, file, skipCheck } of files) {
    void processSampleFile(positionId, clientId, file, skipCheck);
  }
}

/** Replaces a candidate's CV (the newer CV is the sole source of truth) and rebuilds the report. */
export async function replaceCv(positionId: string, candidateId: string, file: File): Promise<void> {
  void file;
  await regenerateReports(positionId, [candidateId]);
}

/** Rebuilds reports from the stored CVs with the active template. The old .docx stays until success. */
export async function regenerateReports(positionId: string, candidateIds: string[]): Promise<void> {
  const user = currentUser();
  const position = findPosition(positionId);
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

// ---------------------------------------------------------------------------------------
// Templates (Manager only)
// ---------------------------------------------------------------------------------------

export async function listTemplates(): Promise<TemplateVersion[]> {
  currentUser();
  await pause(150);
  // report_count is computed on demand from the reports that used each version.
  const reports = store.positions.flatMap((p) => p.candidates);
  return [...store.templates]
    .map((t) => ({ ...t, reportCount: reports.filter((r) => r.templateVersion === t.versionNumber).length }))
    .sort((a, b) => b.versionNumber - a.versionNumber);
}

/** Parses an uploaded .docx into a draft held in the browser. Nothing is saved yet. */
export async function uploadTemplate(file: File): Promise<TemplateDraft> {
  currentUser();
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

/** Saves the reviewed draft as the new active version and archives the previous one. */
export async function confirmTemplateDraft(draft: TemplateDraft): Promise<TemplateVersion> {
  const user = currentUser();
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
  currentUser();
  await pause(300);
  store.templates.forEach((t) => (t.status = t.id === templateId ? "active" : "archived"));
}
