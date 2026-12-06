// Fictional, real-shaped records that back lib/data.ts until the API endpoints exist.
// No real candidate data: every name and company here is invented.
import type { CandidateRow, DraftField, MissingRule, TemplateVersion, User } from "./types";

export const sampleUsers: User[] = [
  { id: "u-clara", email: "clara.whitfield@fabrikam.example", name: "Clara Whitfield", role: "consultant" },
  { id: "u-daniel", email: "daniel.okafor@fabrikam.example", name: "Daniel Okafor", role: "manager" },
  { id: "u-priya", email: "priya.shah@fabrikam.example", name: "Priya Shah", role: "consultant" },
];

export interface SamplePosition {
  id: string;
  jobTitle: string;
  hiringCompany: string;
  createdAt: string;
  createdByName: string;
  candidates: (Omit<CandidateRow, "duplicateOf">)[];
}

const ready = (
  id: string,
  fullName: string,
  headline: string,
  preparedByEmail: string,
  generatedAt: string,
  reportFileName: string,
  blankFields: string[] = [],
  templateVersion = 3,
): Omit<CandidateRow, "duplicateOf"> => ({
  id,
  fullName,
  headline,
  status: "ready",
  templateVersion,
  preparedByEmail,
  generatedAt,
  reportFileName,
  blankFields,
});

const CLARA = "clara.whitfield@fabrikam.example";
const DANIEL = "daniel.okafor@fabrikam.example";

export const samplePositions: SamplePosition[] = [
  {
    id: "p-cfo",
    jobTitle: "Chief Financial Officer",
    hiringCompany: "Halden Maritime Group",
    createdAt: "2026-11-18T10:00:00Z",
    createdByName: "Clara Whitfield",
    candidates: [
      ready("c-castellano", "Amelia Castellano", "Group Finance Director · Altamar Shipping", CLARA, "2026-11-28T09:00:00Z", "Castellano_Amelia_CFO_Halden.docx"),
      ready("c-fenwick", "Tobias Fenwick", "Chief Financial Officer · Northgate Ports", CLARA, "2026-11-28T09:05:00Z", "Fenwick_Tobias_CFO_Halden.docx", ["Date of birth", "Languages"]),
      ready("c-raghunathan", "Priya Raghunathan", "VP Finance · Coraline Logistics", DANIEL, "2026-11-29T14:00:00Z", "Raghunathan_Priya_CFO_Halden.docx"),
      ready("c-solberg", "Henrik Solberg", "Finance Director EMEA · Bluefin Freight", CLARA, "2026-11-30T11:30:00Z", "Solberg_Henrik_CFO_Halden.docx", ["Phone"]),
    ],
  },
  {
    id: "p-coo",
    jobTitle: "Chief Operating Officer",
    hiringCompany: "Verity Foods plc",
    createdAt: "2026-11-09T10:00:00Z",
    createdByName: "Daniel Okafor",
    candidates: [
      ready("c-marsh", "Eleanor Marsh", "COO · Brookfield Dairies", DANIEL, "2026-11-12T10:00:00Z", "Marsh_Eleanor_COO_Verity.docx"),
      ready("c-adeyemi", "Kola Adeyemi", "Operations Director · Harrow Bakeries", DANIEL, "2026-11-12T10:02:00Z", "Adeyemi_Kola_COO_Verity.docx"),
      ready("c-lund", "Sofie Lund", "VP Operations · Nordmark Foods", CLARA, "2026-11-13T08:40:00Z", "Lund_Sofie_COO_Verity.docx", ["Nationality"]),
      ready("c-hale", "Marcus Hale", "Supply Chain Director · Ardent Retail", DANIEL, "2026-11-14T16:20:00Z", "Hale_Marcus_COO_Verity.docx"),
      ready("c-ito", "Naomi Ito", "Head of Manufacturing · Kanso Beverages", DANIEL, "2026-11-14T16:25:00Z", "Ito_Naomi_COO_Verity.docx"),
    ],
  },
  {
    id: "p-gc",
    jobTitle: "General Counsel",
    hiringCompany: "Ashcombe Energy",
    createdAt: "2026-11-25T10:00:00Z",
    createdByName: "Clara Whitfield",
    candidates: [
      ready("c-whitlock", "James Whitlock", "Deputy General Counsel · Corran Power", CLARA, "2026-11-26T12:00:00Z", "Whitlock_James_GC_Ashcombe.docx"),
      ready("c-baptiste", "Inès Baptiste", "Head of Legal · Solenne Renewables", CLARA, "2026-11-26T12:04:00Z", "Baptiste_Ines_GC_Ashcombe.docx"),
    ],
  },
  {
    id: "p-digital",
    jobTitle: "Head of Digital Transformation",
    hiringCompany: "Larkspur Insurance",
    createdAt: "2026-12-02T10:00:00Z",
    createdByName: "Priya Shah",
    candidates: [],
  },
];

export const sampleTemplates: TemplateVersion[] = [
  { id: "t-3", versionNumber: 3, status: "active", fileName: "Fabrikam Candidate Report 2026.docx", fieldCount: 10, reportCount: 0, uploadedByName: "Daniel Okafor", createdAt: "2026-11-12T10:00:00Z" },
  { id: "t-2", versionNumber: 2, status: "archived", fileName: "Candidate Report – spring update.docx", fieldCount: 9, reportCount: 0, uploadedByName: "Daniel Okafor", createdAt: "2026-03-03T10:00:00Z" },
  { id: "t-1", versionNumber: 1, status: "archived", fileName: "Fabrikam Report Template.docx", fieldCount: 8, reportCount: 0, uploadedByName: "Helena Brook", createdAt: "2025-09-14T10:00:00Z" },
];

/** Fields of the active version, used to build a sample draft for any uploaded .docx. */
export const sampleActiveFields: { key: string; label: string; rule: MissingRule }[] = [
  { key: "f-name", label: "Candidate name", rule: "leave_blank" },
  { key: "f-email", label: "Email", rule: "leave_blank" },
  { key: "f-phone", label: "Phone", rule: "leave_blank" },
  { key: "f-position", label: "Current position", rule: "leave_blank" },
  { key: "f-nationality", label: "Nationality", rule: "remove_line" },
  { key: "f-dob", label: "Date of birth", rule: "leave_blank" },
  { key: "f-family", label: "Family status", rule: "remove_line" },
  { key: "f-languages", label: "Languages", rule: "leave_blank" },
  { key: "f-education", label: "Education", rule: "remove_line" },
  { key: "f-career", label: "Professional career", rule: "leave_blank" },
  { key: "f-courses", label: "Courses & certifications", rule: "remove_line" },
  { key: "f-comments", label: "Comments", rule: "leave_blank" },
];

export const sampleDraftFields: DraftField[] = [
  { key: "f-name", label: "Candidate name", kind: "single", kindLabel: "Single value", lock: null, matchedKey: "f-name", matchKind: "same_label", rule: "leave_blank" },
  { key: "f-email", label: "Email", kind: "single", kindLabel: "Contact detail", lock: "contact", matchedKey: "f-email", matchKind: "same_label", rule: "leave_blank" },
  { key: "f-phone", label: "Phone", kind: "single", kindLabel: "Contact detail", lock: "contact", matchedKey: "f-phone", matchKind: "same_label", rule: "leave_blank" },
  { key: "d-role", label: "Current role", kind: "single", kindLabel: "Single value", lock: null, matchedKey: "f-position", matchKind: "suggested", rule: "leave_blank" },
  { key: "f-nationality", label: "Nationality", kind: "single", kindLabel: "Single value", lock: null, matchedKey: "f-nationality", matchKind: "same_label", rule: "remove_line" },
  { key: "f-dob", label: "Date of birth", kind: "single", kindLabel: "Single value", lock: null, matchedKey: "f-dob", matchKind: "same_label", rule: "leave_blank" },
  { key: "f-languages", label: "Languages", kind: "list", kindLabel: "List", lock: null, matchedKey: "f-languages", matchKind: "same_label", rule: "leave_blank" },
  { key: "d-academic", label: "Academic background", kind: "section_list", kindLabel: "Section · list", lock: null, matchedKey: "f-education", matchKind: "suggested", rule: "remove_line" },
  { key: "f-career", label: "Professional career", kind: "section_nested", kindLabel: "Section · companies → roles", lock: null, matchedKey: "f-career", matchKind: "same_label", rule: "leave_blank" },
  { key: "d-boards", label: "Board memberships", kind: "section_list", kindLabel: "Section · list", lock: null, matchedKey: null, matchKind: "new", rule: "remove_line" },
  { key: "d-notice", label: "Notice period", kind: "single", kindLabel: "Single value", lock: null, matchedKey: null, matchKind: "new", rule: "leave_blank" },
  { key: "d-comments", label: "Consultant comments", kind: "single", kindLabel: "Filled in by hand", lock: "manual", matchedKey: "f-comments", matchKind: "suggested", rule: "leave_blank" },
];
