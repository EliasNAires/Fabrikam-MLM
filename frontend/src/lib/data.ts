// The frontend's data seam: every screen reads and writes through these functions
// against the live FastAPI backend via the typed `api` client and native EventSource (SSE).
import { api } from "./api";
import type { components } from "./api-types";
import type {
  CandidateRow,
  DraftField,
  DraftInstruction,
  JobState,
  PositionDetail,
  PositionSummary,
  ReportStatus,
  TemplateDraft,
  TemplateEditField,
  TemplateEditSchema,
  TemplateRevisionPayload,
  TemplateVersion,
  User,
} from "./types";

/** The API answered 401: the session cookie expired. Screens show the Sign in again prompt. */
export class SessionExpiredError extends Error {
  constructor() {
    super("Session expired");
  }
}

/** The requested resource does not exist (404 or invalid resource ID). */
export class NotFoundError extends Error {
  constructor(message = "Resource not found.") {
    super(message);
  }
}

/** The API answered 409 Conflict (e.g. a regeneration is already running). */
export class ConflictError extends Error {
  constructor(message = "Action conflicted with an in-progress operation.") {
    super(message);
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

/** The in-memory template draft expired (30m TTL) or was already evicted. */
export class DraftExpiredError extends Error {
  constructor(message = "This template draft expired. Please upload the .docx again.") {
    super(message);
  }
}

/** Another template version became active while reviewing or editing rules (409). */
export class TemplateVersionConflictError extends Error {
  constructor(
    readonly activeVersionNumber: number,
    message: string,
  ) {
    super(message);
  }
}

/** Result of enqueueing a batch of CV PDFs (pre-AI rejected files are isolated per clientId). */
export interface UploadBatchResult {
  accepted: string[];
  rejected: { clientId: string; message: string }[];
}

export interface SubscribeOptions {
  /** Called once when EventSource first opens so the screen can reconcile any gap since initial load. */
  onOpen?: () => void;
  /** Called when EventSource reconnects after a drop so the screen can re-sync Position state. */
  onReconnect?: () => void;
  /** Called when the SSE stream terminates due to an expired session (401). */
  onError?: (error: unknown) => void;
}

/** Events pushed on a Position's live channel (SSE). */
export type PositionEvent =
  | { type: "job"; clientId: string; job: JobState; candidateName?: string }
  | { type: "report"; candidateId: string; status: ReportStatus }
  | { type: "sync" };

// ---------------------------------------------------------------------------------------
// Live API mappers & error handling
// ---------------------------------------------------------------------------------------

type ApiUser = components["schemas"]["UserResponse"];
type ApiPositionSummary = components["schemas"]["PositionSummaryResponse"];
type ApiPositionDetail = components["schemas"]["PositionDetailResponse"];
type ApiCandidateRow = components["schemas"]["CandidateRowResponse"];
type ApiTemplateVersion = components["schemas"]["TemplateVersionResponse"];
type ApiTemplateDraft = components["schemas"]["TemplateDraftResponse"];
type ApiDraftField = components["schemas"]["DraftFieldResponse"];
type ApiDraftInstruction = components["schemas"]["DraftInstructionResponse"];
type ApiTemplateEditSchema = components["schemas"]["TemplateEditSchemaResponse"];
type ApiEditField = components["schemas"]["EditFieldResponse"];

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

function mapTemplateVersion(t: ApiTemplateVersion): TemplateVersion {
  return {
    id: t.id,
    versionNumber: t.version_number,
    status: t.status,
    fileName: t.file_name,
    fieldCount: t.field_count,
    reportCount: t.report_count,
    uploadedByName: t.uploaded_by_name,
    createdByEmail: t.created_by_email,
    derivedFromVersion: t.derived_from_version ?? null,
    createdAt: t.created_at,
  };
}

function mapDraftInstruction(inst: ApiDraftInstruction): DraftInstruction {
  return {
    id: inst.id,
    type: inst.type,
    scope: {
      sectionKey: inst.scope.section_key ?? null,
      fieldKey: inst.scope.field_key ?? null,
      label: inst.scope.label ?? null,
    },
    text: inst.text,
    anchors: inst.anchors,
    dismissed: inst.dismissed ?? false,
  };
}

function mapDraftField(f: ApiDraftField): DraftField {
  return {
    key: f.key,
    label: f.label,
    kind: f.kind,
    kindLabel: f.kind_label,
    section: f.section,
    lock: f.lock,
    matchedKey: f.matched_key,
    matchKind: f.match_kind,
    rule: f.rule,
    placeholder: f.placeholder ?? null,
    targetCount: f.target_count,
  };
}

function mapTemplateDraft(d: ApiTemplateDraft): TemplateDraft {
  return {
    draftId: d.draft_id,
    versionNumber: d.version_number,
    fileName: d.file_name,
    activeVersionNumber: d.active_version_number,
    dateFormat: d.date_format,
    instructions: d.instructions.map(mapDraftInstruction),
    fields: d.fields.map(mapDraftField),
    activeFields: d.active_fields.map((opt) => ({
      key: opt.key,
      label: opt.label,
      rule: opt.rule,
    })),
    droppedLabels: d.dropped_labels,
  };
}

function mapEditField(f: ApiEditField): TemplateEditField {
  return {
    key: f.key,
    label: f.label,
    kind: f.kind,
    kindLabel: f.kind_label,
    section: f.section,
    lock: f.lock,
    rule: f.rule,
    placeholder: f.placeholder ?? null,
    targetCount: f.target_count,
    dismissed: f.dismissed ?? false,
  };
}

function mapTemplateEditSchema(s: ApiTemplateEditSchema): TemplateEditSchema {
  return {
    templateId: s.template_id,
    versionNumber: s.version_number,
    nextVersionNumber: s.next_version_number,
    fileName: s.file_name,
    dateFormatDetected: s.date_format_detected,
    dateFormat: s.date_format,
    fields: s.fields.map(mapEditField),
    instructions: s.instructions.map(mapDraftInstruction),
  };
}

function extractTemplateConflictError(error: unknown): TemplateVersionConflictError | null {
  if (!error || typeof error !== "object" || !("detail" in error)) return null;
  const detail = (error as { detail: unknown }).detail;
  if (!detail || typeof detail !== "object") return null;
  const activeVersionNumber =
    "active_version_number" in detail &&
    typeof (detail as { active_version_number: unknown }).active_version_number === "number"
      ? (detail as { active_version_number: number }).active_version_number
      : 0;
  const message =
    "message" in detail && typeof (detail as { message: unknown }).message === "string"
      ? (detail as { message: string }).message
      : `v${activeVersionNumber} became active while you were reviewing. Nothing was saved.`;
  return new TemplateVersionConflictError(activeVersionNumber, message);
}

function extractTemplateParseError(error: unknown): TemplateParseError | null {
  if (!error || typeof error !== "object" || !("detail" in error)) return null;
  const detail = (error as { detail: unknown }).detail;
  if (!detail || typeof detail !== "object") return null;
  const code = "code" in detail ? (detail as { code: unknown }).code : null;
  const message = "message" in detail ? (detail as { message: unknown }).message : null;
  if (
    (code === "not_docx" || code === "unreadable" || code === "no_fields") &&
    typeof message === "string" &&
    message.trim()
  ) {
    return new TemplateParseError(code, message);
  }
  return null;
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

function assertAuthenticated(response: Response): void {
  if (response.status === 401) {
    throw new SessionExpiredError();
  }
}

function assertOk(response: Response, error: unknown, fallback: string): void {
  assertAuthenticated(response);
  if (!response.ok) {
    const message = extractErrorMessage(error, fallback);
    if (response.status === 409) {
      throw new ConflictError(message);
    }
    throw new Error(message);
  }
}

function dedupeInFlight<T>(fn: () => Promise<T>): () => Promise<T> {
  let inFlight: Promise<T> | null = null;
  return () => {
    if (inFlight) return inFlight;
    inFlight = fn().finally(() => {
      inFlight = null;
    });
    return inFlight;
  };
}

// ---------------------------------------------------------------------------------------
// Session (live API)
// ---------------------------------------------------------------------------------------

export const getSession: () => Promise<User | null> = dedupeInFlight(async () => {
  const { data, response } = await api.GET("/api/auth/me");
  if (response.status === 401 || !response.ok || !data) {
    return null;
  }
  return mapUser(data);
});

/** Returns null when the email or password is incorrect. */
export async function signIn(email: string, password: string): Promise<User | null> {
  const { data, response, error } = await api.POST("/api/auth/login", {
    body: { email, password },
  });
  if (response.status === 401) {
    return null;
  }
  assertOk(response, error, "Unable to sign in.");
  return mapUser(data!);
}

export async function signOut(): Promise<void> {
  await api.POST("/api/auth/logout");
}

// ---------------------------------------------------------------------------------------
// Positions (live API)
// ---------------------------------------------------------------------------------------

export const listPositions: () => Promise<PositionSummary[]> = dedupeInFlight(async () => {
  const { data, response, error } = await api.GET("/api/positions");
  assertOk(response, error, "Unable to load positions.");
  return data!.map(mapPositionSummary);
});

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
  assertAuthenticated(response);
  if (response.status === 404 || response.status === 422) {
    throw new NotFoundError(extractErrorMessage(error, "Position not found."));
  }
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
export const positionZipUrl = (positionId: string, candidateIds?: string[]) => {
  const base = `/api/positions/${positionId}/reports.zip`;
  if (!candidateIds || candidateIds.length === 0) return base;
  const params = new URLSearchParams();
  for (const id of candidateIds) params.append("candidate_ids", id);
  return `${base}?${params.toString()}`;
};

function parseDownloadFilename(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const utf8Match = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (utf8Match?.[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim());
    } catch {
      // Fall back to plain filename parameter if percent-encoding is malformed.
    }
  }
  const quotedMatch = /filename="([^"]+)"/i.exec(header);
  if (quotedMatch?.[1]) return quotedMatch[1];
  const bareMatch = /filename=([^;]+)/i.exec(header);
  return bareMatch?.[1]?.trim() || fallback;
}

async function downloadFile(url: string, fallbackFileName: string): Promise<void> {
  const response = await fetch(url, { credentials: "include" });
  assertAuthenticated(response);
  if (!response.ok) {
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      body = undefined;
    }
    throw new Error(extractErrorMessage(body, "Unable to download file."));
  }

  const blob = await response.blob();
  const fileName = parseDownloadFilename(response.headers.get("Content-Disposition"), fallbackFileName);
  const objectUrl = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = fileName;
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    URL.revokeObjectURL(objectUrl);
  }
}

export async function downloadCandidateReport(
  positionId: string,
  candidateId: string,
  fallbackFileName: string,
): Promise<void> {
  await downloadFile(reportDownloadUrl(positionId, candidateId), fallbackFileName);
}

export async function downloadPositionReportsZip(
  positionId: string,
  fallbackFileName: string,
  candidateIds?: string[],
): Promise<void> {
  await downloadFile(positionZipUrl(positionId, candidateIds), fallbackFileName);
}

// ---------------------------------------------------------------------------------------
// CV pipeline, live SSE, regeneration, CV replacement & candidate deletion (live API)
// ---------------------------------------------------------------------------------------

function mapWireJobState(raw: unknown): JobState | null {
  if (!raw || typeof raw !== "object" || !("kind" in raw)) return null;
  const kind = (raw as { kind: unknown }).kind;
  if (kind === "queued" || kind === "validating" || kind === "extracting" || kind === "generating") {
    return { kind };
  }
  if (kind === "ready") {
    const candidateId =
      "candidate_id" in raw
        ? String((raw as { candidate_id: unknown }).candidate_id)
        : "candidateId" in raw
          ? String((raw as { candidateId: unknown }).candidateId)
          : "";
    return candidateId ? { kind: "ready", candidateId } : null;
  }
  if (kind === "flagged") {
    const reason = (raw as { reason?: unknown }).reason;
    if (reason === "not_cv" || reason === "not_english") {
      return { kind: "flagged", reason };
    }
    return { kind: "flagged", reason: "not_cv" };
  }
  if (kind === "failed") {
    const msg = (raw as { message?: unknown }).message;
    return typeof msg === "string" && msg.trim() ? { kind: "failed", message: msg } : { kind: "failed" };
  }
  return null;
}

function mapWirePositionEvent(raw: unknown): PositionEvent | null {
  if (!raw || typeof raw !== "object" || !("type" in raw)) return null;
  const type = (raw as { type: unknown }).type;
  if (type === "job") {
    const obj = raw as { client_id?: unknown; job?: unknown; candidate_name?: unknown };
    const clientId = typeof obj.client_id === "string" ? obj.client_id : "";
    const job = mapWireJobState(obj.job);
    if (!clientId || !job) return null;
    const candidateName =
      typeof obj.candidate_name === "string" && obj.candidate_name.trim() ? obj.candidate_name : undefined;
    return candidateName ? { type: "job", clientId, job, candidateName } : { type: "job", clientId, job };
  }
  if (type === "report") {
    const obj = raw as { candidate_id?: unknown; status?: unknown };
    const candidateId = typeof obj.candidate_id === "string" ? obj.candidate_id : "";
    const status = obj.status;
    if (
      !candidateId ||
      (status !== "queued" &&
        status !== "validating" &&
        status !== "extracting" &&
        status !== "generating" &&
        status !== "ready" &&
        status !== "failed")
    ) {
      return null;
    }
    return { type: "report", candidateId, status };
  }
  if (type === "sync") {
    return { type: "sync" };
  }
  return null;
}

/** Manager only. Deletes the candidate's DB record, CV PDF, and generated .docx report. */
export async function deleteCandidate(positionId: string, candidateId: string): Promise<void> {
  const { response, error } = await api.DELETE(
    "/api/positions/{position_id}/candidates/{candidate_id}",
    {
      params: { path: { position_id: positionId, candidate_id: candidateId } },
    },
  );
  assertOk(response, error, "Unable to delete candidate.");
}

const SSE_INITIAL_BACKOFF_MS = 1_000;
const SSE_MAX_BACKOFF_MS = 15_000;

async function checkSessionStatus(): Promise<"valid" | "expired" | "unreachable"> {
  try {
    const { response } = await api.GET("/api/auth/me");
    if (response.status === 401) return "expired";
    return response.ok ? "valid" : "unreachable";
  } catch {
    return "unreachable";
  }
}

/** Opens the Position's live SSE channel with 401 detection and backoff reconnect on drops. */
export function subscribeToPosition(
  positionId: string,
  onEvent: (event: PositionEvent) => void,
  options?: SubscribeOptions,
): () => void {
  if (typeof EventSource === "undefined") {
    return () => {};
  }
  const url = `/api/positions/${encodeURIComponent(positionId)}/events`;
  const closedState = EventSource.CLOSED ?? 2;
  let closed = false;
  let openedOnce = false;
  let checkingAuth = false;
  let backoffMs = SSE_INITIAL_BACKOFF_MS;
  let currentSource: EventSource | null = null;
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

  const scheduleReconnect = () => {
    if (closed || reconnectTimer !== null) return;
    const delay = backoffMs;
    backoffMs = Math.min(backoffMs * 2, SSE_MAX_BACKOFF_MS);
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      if (!closed) connect(true);
    }, delay);
  };

  const connect = (isManualReconnect: boolean) => {
    const source = new EventSource(url);
    currentSource = source;

    source.addEventListener("open", () => {
      if (closed || source !== currentSource) return;
      backoffMs = SSE_INITIAL_BACKOFF_MS;
      const reconnected = openedOnce || isManualReconnect;
      openedOnce = true;
      if (reconnected) {
        options?.onReconnect?.();
      } else {
        options?.onOpen?.();
      }
    });

    source.addEventListener("message", (event) => {
      if (closed || source !== currentSource) return;
      try {
        const parsed: unknown = JSON.parse((event as MessageEvent<string>).data);
        const mapped = mapWirePositionEvent(parsed);
        if (mapped) onEvent(mapped);
      } catch {
        // Ignore malformed frames cleanly.
      }
    });

    source.addEventListener("error", () => {
      if (closed || source !== currentSource || source.readyState !== closedState || checkingAuth) {
        return;
      }
      checkingAuth = true;
      void checkSessionStatus().then((status) => {
        checkingAuth = false;
        if (closed || source !== currentSource) return;
        source.close();
        if (status === "expired") {
          closed = true;
          options?.onError?.(new SessionExpiredError());
          return;
        }
        scheduleReconnect();
      });
    });
  };

  connect(false);

  return () => {
    closed = true;
    if (reconnectTimer !== null) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    currentSource?.close();
    currentSource = null;
  };
}

export async function uploadCvs(
  positionId: string,
  files: { clientId: string; file: File; skipCheck: boolean }[],
): Promise<UploadBatchResult> {
  const accepted: string[] = [];
  const rejected: { clientId: string; message: string }[] = [];

  for (const skipValidation of [false, true]) {
    const group = files.filter((item) => item.skipCheck === skipValidation);
    if (group.length === 0) continue;

    const form = new FormData();
    for (const item of group) {
      form.append("files", item.file);
      form.append("client_ids", item.clientId);
    }
    form.append("skip_validation", String(skipValidation));

    const { data, response, error } = await api.POST(
      "/api/positions/{position_id}/candidates/upload",
      {
        params: { path: { position_id: positionId } },
        body: form as unknown as {
          files: string[];
          client_ids: string[];
          skip_validation: boolean;
        },
        bodySerializer: () => form,
      },
    );
    assertOk(response, error, "Unable to upload CV files.");

    if (data) {
      accepted.push(...data.accepted);
      for (const item of data.rejected) {
        rejected.push({ clientId: item.client_id, message: item.message });
      }
    }
  }

  return { accepted, rejected };
}

export async function replaceCv(positionId: string, candidateId: string, file: File): Promise<void> {
  const form = new FormData();
  form.append("file", file);
  const { response, error } = await api.POST(
    "/api/positions/{position_id}/candidates/{candidate_id}/cv",
    {
      params: { path: { position_id: positionId, candidate_id: candidateId } },
      body: form as unknown as { file: string },
      bodySerializer: () => form,
    },
  );
  assertOk(response, error, "Unable to replace candidate CV.");
}

export async function regenerateReports(
  positionId: string,
  candidateIds?: string[],
  options?: { bulk?: boolean },
): Promise<void> {
  if (candidateIds !== undefined && candidateIds.length === 0) return;

  if (!options?.bulk && candidateIds && candidateIds.length === 1) {
    const candidateId = candidateIds[0]!;
    const { response, error } = await api.POST(
      "/api/positions/{position_id}/candidates/{candidate_id}/regenerate",
      {
        params: { path: { position_id: positionId, candidate_id: candidateId } },
      },
    );
    assertOk(response, error, "Unable to regenerate report.");
    return;
  }

  const { response, error } = await api.POST("/api/positions/{position_id}/regenerate", {
    params: { path: { position_id: positionId } },
    body: candidateIds ? { candidate_ids: candidateIds } : {},
  });
  assertOk(response, error, "Unable to regenerate reports.");
}

// ---------------------------------------------------------------------------------------
// Templates (live API)
// ---------------------------------------------------------------------------------------

export async function listTemplates(): Promise<TemplateVersion[]> {
  const { data, response, error } = await api.GET("/api/templates");
  assertOk(response, error, "Unable to load template versions.");
  return data!.map(mapTemplateVersion);
}

export async function uploadTemplate(file: File): Promise<TemplateDraft> {
  const form = new FormData();
  form.append("file", file);
  const { data, response, error } = await api.POST("/api/templates/upload", {
    body: form as unknown as { file: string },
    bodySerializer: () => form,
  });
  assertAuthenticated(response);
  if (!response.ok) {
    const parseError = extractTemplateParseError(error);
    if (parseError) throw parseError;
    throw new Error(extractErrorMessage(error, "Unable to read the uploaded template."));
  }
  return mapTemplateDraft(data!);
}

export async function cancelTemplateDraft(draftId: string): Promise<void> {
  const { response, error } = await api.DELETE("/api/templates/drafts/{draft_id}", {
    params: { path: { draft_id: draftId } },
  });
  assertAuthenticated(response);
  if (response.status === 404 || response.status === 410) {
    return;
  }
  if (!response.ok) {
    throw new Error(extractErrorMessage(error, "Unable to cancel template draft."));
  }
}

export const templateDownloadUrl = (templateId: string) =>
  `/api/templates/${templateId}/file`;

export async function downloadTemplateFile(
  templateId: string,
  fallbackFileName: string,
): Promise<void> {
  await downloadFile(templateDownloadUrl(templateId), fallbackFileName);
}

export async function rebaseTemplateDraft(draftId: string): Promise<TemplateDraft> {
  const { data, response, error } = await api.POST("/api/templates/drafts/{draft_id}/rebase", {
    params: { path: { draft_id: draftId } },
  });
  assertAuthenticated(response);
  if (response.status === 404 || response.status === 410) {
    throw new DraftExpiredError(
      extractErrorMessage(error, "This template draft expired. Please upload the .docx again."),
    );
  }
  assertOk(response, error, "Unable to refresh draft against the active version.");
  return mapTemplateDraft(data!);
}

export async function confirmTemplateDraft(draft: TemplateDraft): Promise<TemplateVersion> {
  const { data, response, error } = await api.POST("/api/templates/drafts/{draft_id}/confirm", {
    params: { path: { draft_id: draft.draftId } },
    body: {
      fields: draft.fields.map((field) => ({
        key: field.key,
        matched_key: field.matchedKey,
        rule: field.rule,
      })),
      instruction_ids: draft.instructions.map((inst) => inst.id),
      date_format: draft.dateFormat,
    },
  });
  assertAuthenticated(response);
  if (response.status === 404 || response.status === 410) {
    throw new DraftExpiredError(
      extractErrorMessage(error, "This template draft expired. Please upload the .docx again."),
    );
  }
  if (response.status === 409) {
    throw (
      extractTemplateConflictError(error) ??
      new TemplateVersionConflictError(0, extractErrorMessage(error, "Active template changed."))
    );
  }
  assertOk(response, error, "Unable to confirm template.");
  return mapTemplateVersion(data!);
}

export async function getTemplateEditSchema(templateId: string): Promise<TemplateEditSchema> {
  const { data, response, error } = await api.GET("/api/templates/{template_id}/schema", {
    params: { path: { template_id: templateId } },
  });
  assertAuthenticated(response);
  if (response.status === 409) {
    throw (
      extractTemplateConflictError(error) ??
      new TemplateVersionConflictError(0, extractErrorMessage(error, "Only the active template can be edited."))
    );
  }
  assertOk(response, error, "Unable to load template rules.");
  return mapTemplateEditSchema(data!);
}

export async function saveTemplateRevision(
  templateId: string,
  payload: TemplateRevisionPayload,
): Promise<TemplateVersion> {
  const { data, response, error } = await api.POST("/api/templates/{template_id}/revisions", {
    params: { path: { template_id: templateId } },
    body: {
      fields: payload.fields.map((f) => ({
        key: f.key,
        rule: f.rule,
        dismissed: f.dismissed,
      })),
      instructions: payload.instructions.map((inst) => ({
        id: inst.id,
        dismissed: inst.dismissed,
      })),
      date_format: payload.dateFormat,
    },
  });
  assertAuthenticated(response);
  if (response.status === 409) {
    throw (
      extractTemplateConflictError(error) ??
      new TemplateVersionConflictError(0, extractErrorMessage(error, "Active template changed."))
    );
  }
  assertOk(response, error, "Unable to save template rules.");
  return mapTemplateVersion(data!);
}

export async function reactivateTemplate(templateId: string): Promise<TemplateVersion> {
  const { data, response, error } = await api.POST("/api/templates/{template_id}/reactivate", {
    params: { path: { template_id: templateId } },
  });
  assertOk(response, error, "Unable to reactivate template version.");
  return mapTemplateVersion(data!);
}
