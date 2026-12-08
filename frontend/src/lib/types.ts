// Frontend view models. They mirror docs/erd.md plus the projections the API returns
// (prepared_by_email, template_version, duplicate_of[], report_count).

export type Role = "consultant" | "manager";

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
}

export interface PositionSummary {
  id: string;
  jobTitle: string;
  hiringCompany: string;
  createdAt: string; // ISO date
  createdByName: string;
  candidateCount: number;
  readyCount: number;
}

/** Saved report states (regenerations only; new uploads live in the session). */
export type ReportStatus = "queued" | "validating" | "extracting" | "generating" | "ready" | "failed";

export interface CandidateRow {
  id: string;
  fullName: string;
  /** "Current role · Company", taken from the extracted data when present. */
  headline: string | null;
  status: ReportStatus;
  templateVersion: number;
  preparedByEmail: string;
  generatedAt: string; // ISO date
  reportFileName: string;
  blankFields: string[];
  /** Formatted summaries (name, optional headline, prepared-by email) of other candidates in the Position with the same full name. */
  duplicateOf: string[];
}

export interface PositionDetail extends PositionSummary {
  activeTemplateVersion: number;
  candidates: CandidateRow[];
}

export type TemplateStatus = "active" | "archived";

export interface TemplateVersion {
  id: string;
  versionNumber: number;
  status: TemplateStatus;
  fileName: string;
  fieldCount: number;
  reportCount: number;
  uploadedByName: string;
  createdByEmail: string;
  derivedFromVersion?: number | null;
  createdAt: string; // ISO date
}

/** How a field behaves when a CV doesn't include it. */
export type MissingRule = "leave_blank" | "remove_line";
export type FieldLock = "contact" | "manual" | null;
export type FieldKind = "single" | "list" | "section_list" | "section_nested";
export type MatchKind = "same_label" | "suggested" | "new";
export type InstructionType = "formatting" | "ordering" | "content_guidance";

export interface InstructionScope {
  sectionKey: string | null;
  fieldKey: string | null;
  label: string | null;
}

export interface DraftInstruction {
  id: string;
  type: InstructionType;
  scope: InstructionScope;
  text: string;
  anchors: string[];
  dismissed?: boolean;
}

export interface DraftField {
  key: string;
  label: string;
  kind: FieldKind;
  /** Human description, e.g. "Section · companies → roles". */
  kindLabel: string;
  section?: string | null;
  lock: FieldLock;
  /** Key of the matched field in the active version, or null for a new field. */
  matchedKey: string | null;
  matchKind: MatchKind;
  rule: MissingRule;
  placeholder?: string | null;
  /** Number of XML placement targets in the .docx filled by this logical field. */
  targetCount?: number;
}

export interface TemplateDraft {
  draftId: string;
  versionNumber: number;
  fileName: string;
  activeVersionNumber: number;
  /** Detected or selected cover date format (e.g. "D MMMM YYYY"), or null if default. */
  dateFormat: string | null;
  /** Generator instructions detected in the template (applied during generation, never printed). */
  instructions: DraftInstruction[];
  fields: DraftField[];
  /** Fields of the active version, offered in the match picker (with their saved rules). */
  activeFields: { key: string; label: string; rule: MissingRule }[];
  /** Active-version fields with no match in the draft. */
  droppedLabels: string[];
}

export interface TemplateEditField {
  key: string;
  label: string;
  kind: FieldKind;
  kindLabel: string;
  section?: string | null;
  lock: FieldLock;
  rule: MissingRule;
  placeholder?: string | null;
  targetCount?: number;
  dismissed: boolean;
}

export interface TemplateEditSchema {
  templateId: string;
  versionNumber: number;
  nextVersionNumber: number;
  fileName: string;
  dateFormatDetected: string | null;
  dateFormat: string | null;
  fields: TemplateEditField[];
  instructions: DraftInstruction[];
}

export interface TemplateRevisionPayload {
  fields: { key: string; rule: MissingRule; dismissed: boolean }[];
  instructions: { id: string; dismissed: boolean }[];
  dateFormat: string | null;
}

/** Live state of one file uploaded in this browser session (not saved unless ready). */
export type JobState =
  | { kind: "queued" }
  | { kind: "validating" }
  | { kind: "extracting" }
  | { kind: "generating" }
  | { kind: "ready"; candidateId: string }
  | { kind: "flagged"; reason: "not_cv" | "not_english" }
  | { kind: "failed"; message?: string };
