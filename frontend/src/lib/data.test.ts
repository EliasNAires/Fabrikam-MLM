import { afterEach, describe, expect, it, vi } from "vitest";
import {
  cancelTemplateDraft,
  confirmTemplateDraft,
  createPosition,
  deletePosition,
  DraftExpiredError,
  getPosition,
  getSession,
  listPositions,
  listTemplates,
  reactivateTemplate,
  SessionExpiredError,
  signIn,
  signOut,
  TemplateParseError,
  updatePosition,
  uploadTemplate,
} from "./data";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("frontend data seam (auth & positions)", () => {
  it("getSession returns User on 200 and null on 401", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse({
          id: "u-1",
          email: "clara.whitfield@fabrikam.example",
          name: "Clara Whitfield",
          role: "consultant",
        }),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: "Not authenticated." }, 401));
    vi.stubGlobal("fetch", fetchMock);

    await expect(getSession()).resolves.toEqual({
      id: "u-1",
      email: "clara.whitfield@fabrikam.example",
      name: "Clara Whitfield",
      role: "consultant",
    });
    await expect(getSession()).resolves.toBeNull();
  });

  it("signIn returns User on 200 and null on 401", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse({
          id: "u-2",
          email: "daniel.okafor@fabrikam.example",
          name: "Daniel Okafor",
          role: "manager",
        }),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: "Invalid email or password." }, 401));
    vi.stubGlobal("fetch", fetchMock);

    await expect(signIn("daniel.okafor@fabrikam.example", "fabrikam-dev")).resolves.toEqual({
      id: "u-2",
      email: "daniel.okafor@fabrikam.example",
      name: "Daniel Okafor",
      role: "manager",
    });
    await expect(signIn("daniel.okafor@fabrikam.example", "wrong")).resolves.toBeNull();
  });

  it("signOut posts to /api/auth/logout", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);

    await expect(signOut()).resolves.toBeUndefined();
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.method).toBe("POST");
    expect(request.url).toContain("/api/auth/logout");
  });

  it("listPositions maps snake_case payloads and throws SessionExpiredError on 401", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse([
          {
            id: "p-1",
            job_title: "Chief Financial Officer",
            hiring_company: "Halden Maritime Group",
            created_at: "2026-12-06T10:00:00Z",
            created_by_name: "Clara Whitfield",
            candidate_count: 4,
            ready_count: 3,
          },
        ]),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: "Session expired." }, 401));
    vi.stubGlobal("fetch", fetchMock);

    await expect(listPositions()).resolves.toEqual([
      {
        id: "p-1",
        jobTitle: "Chief Financial Officer",
        hiringCompany: "Halden Maritime Group",
        createdAt: "2026-12-06T10:00:00Z",
        createdByName: "Clara Whitfield",
        candidateCount: 4,
        readyCount: 3,
      },
    ]);
    await expect(listPositions()).rejects.toBeInstanceOf(SessionExpiredError);
  });

  it("createPosition sends snake_case body and maps PositionSummary", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      jsonResponse(
        {
          id: "p-2",
          job_title: "General Counsel",
          hiring_company: "Ashcombe Energy",
          created_at: "2026-12-06T12:00:00Z",
          created_by_name: "Clara Whitfield",
          candidate_count: 0,
          ready_count: 0,
        },
        201,
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const created = await createPosition({
      jobTitle: "General Counsel",
      hiringCompany: "Ashcombe Energy",
    });

    expect(created).toEqual({
      id: "p-2",
      jobTitle: "General Counsel",
      hiringCompany: "Ashcombe Energy",
      createdAt: "2026-12-06T12:00:00Z",
      createdByName: "Clara Whitfield",
      candidateCount: 0,
      readyCount: 0,
    });
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.method).toBe("POST");
    expect(await request.json()).toEqual({
      job_title: "General Counsel",
      hiring_company: "Ashcombe Energy",
    });
  });

  it("getPosition maps PositionDetail with candidates", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      jsonResponse({
        id: "p-1",
        job_title: "CFO",
        hiring_company: "Halden",
        created_at: "2026-12-06T10:00:00Z",
        created_by_name: "Clara Whitfield",
        candidate_count: 1,
        ready_count: 1,
        active_template_version: 3,
        candidates: [
          {
            id: "c-1",
            full_name: "Amelia Castellano",
            headline: "Group Finance Director · Altamar",
            status: "ready",
            template_version: 3,
            prepared_by_email: "clara.whitfield@fabrikam.example",
            generated_at: "2026-12-06T11:00:00Z",
            report_file_name: "Castellano_Amelia.docx",
            blank_fields: ["Phone"],
            duplicate_of: ["daniel.okafor@fabrikam.example"],
          },
        ],
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(getPosition("p-1")).resolves.toEqual({
      id: "p-1",
      jobTitle: "CFO",
      hiringCompany: "Halden",
      createdAt: "2026-12-06T10:00:00Z",
      createdByName: "Clara Whitfield",
      candidateCount: 1,
      readyCount: 1,
      activeTemplateVersion: 3,
      candidates: [
        {
          id: "c-1",
          fullName: "Amelia Castellano",
          headline: "Group Finance Director · Altamar",
          status: "ready",
          templateVersion: 3,
          preparedByEmail: "clara.whitfield@fabrikam.example",
          generatedAt: "2026-12-06T11:00:00Z",
          reportFileName: "Castellano_Amelia.docx",
          blankFields: ["Phone"],
          duplicateOf: ["daniel.okafor@fabrikam.example"],
        },
      ],
    });
  });

  it("deletePosition throws SessionExpiredError on 401 and Error on 403", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(jsonResponse({ detail: "Not authenticated." }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: "Manager role required." }, 403));
    vi.stubGlobal("fetch", fetchMock);

    await expect(deletePosition("p-1")).resolves.toBeUndefined();
    await expect(deletePosition("p-1")).rejects.toBeInstanceOf(SessionExpiredError);
    await expect(deletePosition("p-1")).rejects.toThrow("Manager role required.");
  });

  it("updatePosition patches snake_case fields and maps PositionSummary", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValueOnce(
      jsonResponse({
        id: "p-1",
        job_title: "Group CFO",
        hiring_company: "Halden Maritime Group",
        created_at: "2026-12-06T10:00:00Z",
        created_by_name: "Clara Whitfield",
        candidate_count: 2,
        ready_count: 1,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const updated = await updatePosition("p-1", { jobTitle: "Group CFO" });
    expect(updated.jobTitle).toBe("Group CFO");
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.method).toBe("PATCH");
    expect(await request.json()).toEqual({ job_title: "Group CFO" });
  });
});

describe("frontend data seam (templates)", () => {
  it("listTemplates maps snake_case versions and throws SessionExpiredError on 401", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse([
          {
            id: "t-2",
            version_number: 2,
            status: "active",
            file_name: "Fabrikam_v2.docx",
            field_count: 9,
            report_count: 3,
            uploaded_by_name: "Daniel Okafor",
            created_at: "2026-12-06T10:00:00Z",
          },
        ]),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: "Not authenticated." }, 401));
    vi.stubGlobal("fetch", fetchMock);

    await expect(listTemplates()).resolves.toEqual([
      {
        id: "t-2",
        versionNumber: 2,
        status: "active",
        fileName: "Fabrikam_v2.docx",
        fieldCount: 9,
        reportCount: 3,
        uploadedByName: "Daniel Okafor",
        createdAt: "2026-12-06T10:00:00Z",
      },
    ]);
    await expect(listTemplates()).rejects.toBeInstanceOf(SessionExpiredError);
  });

  it("uploadTemplate sends multipart FormData and maps structured TemplateParseError", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse({
          draft_id: "d-1",
          version_number: 2,
          file_name: "Fabrikam_v2.docx",
          active_version_number: 1,
          date_format: "D MMMM YYYY",
          instructions: [{ id: "inst_1", text: "List oldest first", anchors: ["p8"] }],
          fields: [
            {
              key: "family_status",
              label: "Family status",
              kind: "single",
              kind_label: "Single value",
              section: "Personal",
              lock: null,
              matched_key: "marital_status",
              match_kind: "suggested",
              rule: "remove_line",
              placeholder: null,
              target_count: 2,
            },
          ],
          active_fields: [{ key: "marital_status", label: "Marital status", rule: "remove_line" }],
          dropped_labels: [],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          { detail: { code: "no_fields", message: "No fields found." } },
          422,
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const file = new File(["bytes"], "Fabrikam_v2.docx");
    const draft = await uploadTemplate(file);
    expect(draft.draftId).toBe("d-1");
    expect(draft.instructions).toEqual([{ id: "inst_1", text: "List oldest first", anchors: ["p8"] }]);
    expect(draft.fields[0]?.matchedKey).toBe("marital_status");
    expect(draft.fields[0]?.targetCount).toBe(2);

    try {
      await uploadTemplate(new File(["bytes"], "empty.docx"));
      expect.unreachable("should have thrown");
    } catch (error) {
      expect(error).toBeInstanceOf(TemplateParseError);
      expect((error as TemplateParseError).code).toBe("no_fields");
    }
  });

  it("confirmTemplateDraft posts kept fields/instructions and maps 410 to DraftExpiredError", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            id: "t-2",
            version_number: 2,
            status: "active",
            file_name: "Fabrikam_v2.docx",
            field_count: 1,
            report_count: 0,
            uploaded_by_name: "Daniel Okafor",
            created_at: "2026-12-06T12:00:00Z",
          },
          201,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: "Draft expired." }, 410));
    vi.stubGlobal("fetch", fetchMock);

    const draft = {
      draftId: "d-1",
      versionNumber: 2,
      fileName: "Fabrikam_v2.docx",
      activeVersionNumber: 1,
      dateFormat: "D MMMM YYYY",
      instructions: [{ id: "inst_1", text: "List oldest first", anchors: ["p8"] }],
      fields: [
        {
          key: "family_status",
          label: "Family status",
          kind: "single" as const,
          kindLabel: "Single value",
          lock: null,
          matchedKey: "marital_status",
          matchKind: "suggested" as const,
          rule: "remove_line" as const,
        },
      ],
      activeFields: [{ key: "marital_status", label: "Marital status", rule: "remove_line" as const }],
      droppedLabels: [],
    };

    const version = await confirmTemplateDraft(draft);
    expect(version.versionNumber).toBe(2);
    const request = fetchMock.mock.calls[0]?.[0] as Request;
    expect(request.method).toBe("POST");
    expect(await request.json()).toEqual({
      fields: [{ key: "family_status", matched_key: "marital_status", rule: "remove_line" }],
      instruction_ids: ["inst_1"],
    });

    await expect(confirmTemplateDraft(draft)).rejects.toBeInstanceOf(DraftExpiredError);
  });

  it("cancelTemplateDraft sends DELETE and reactivateTemplate sends POST", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(
        jsonResponse({
          id: "t-1",
          version_number: 1,
          status: "active",
          file_name: "v1.docx",
          field_count: 8,
          report_count: 2,
          uploaded_by_name: "Daniel Okafor",
          created_at: "2026-12-06T09:00:00Z",
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    await expect(cancelTemplateDraft("d-1")).resolves.toBeUndefined();
    const delReq = fetchMock.mock.calls[0]?.[0] as Request;
    expect(delReq.method).toBe("DELETE");
    expect(delReq.url).toContain("/api/templates/drafts/d-1");

    const reactivated = await reactivateTemplate("t-1");
    expect(reactivated.status).toBe("active");
    const postReq = fetchMock.mock.calls[1]?.[0] as Request;
    expect(postReq.method).toBe("POST");
    expect(postReq.url).toContain("/api/templates/t-1/reactivate");
  });
});
