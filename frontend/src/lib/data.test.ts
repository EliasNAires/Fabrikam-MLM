import { afterEach, describe, expect, it, vi } from "vitest";
import {
  cancelTemplateDraft,
  confirmTemplateDraft,
  createPosition,
  deleteCandidate,
  deletePosition,
  downloadCandidateReport,
  downloadPositionReportsZip,
  DraftExpiredError,
  getPosition,
  getSession,
  getTemplateEditSchema,
  listPositions,
  listTemplates,
  reactivateTemplate,
  rebaseTemplateDraft,
  regenerateReports,
  replaceCv,
  saveTemplateRevision,
  SessionExpiredError,
  signIn,
  signOut,
  subscribeToPosition,
  TemplateParseError,
  TemplateVersionConflictError,
  updatePosition,
  uploadCvs,
  uploadTemplate,
  type PositionEvent,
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
            created_by_email: "daniel.okafor@fabrikam.example",
            derived_from_version: 1,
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
        createdByEmail: "daniel.okafor@fabrikam.example",
        derivedFromVersion: 1,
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
          instructions: [
            {
              id: "inst_1",
              type: "ordering",
              scope: { section_key: "education", field_key: null, label: "Education" },
              text: "List oldest first",
              anchors: ["p8"],
              dismissed: false,
            },
          ],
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
    expect(draft.instructions).toEqual([
      {
        id: "inst_1",
        type: "ordering",
        scope: { sectionKey: "education", fieldKey: null, label: "Education" },
        text: "List oldest first",
        anchors: ["p8"],
        dismissed: false,
      },
    ]);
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
            created_by_email: "daniel.okafor@fabrikam.example",
            derived_from_version: null,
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
      instructions: [
        {
          id: "inst_1",
          type: "ordering" as const,
          scope: { sectionKey: "education", fieldKey: null, label: "Education" },
          text: "List oldest first",
          anchors: ["p8"],
          dismissed: false,
        },
      ],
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
      date_format: "D MMMM YYYY",
    });

    await expect(confirmTemplateDraft(draft)).rejects.toBeInstanceOf(DraftExpiredError);
  });

  it("getTemplateEditSchema, saveTemplateRevision, and rebaseTemplateDraft map responses & 409 conflicts", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse({
          template_id: "t-2",
          version_number: 2,
          next_version_number: 3,
          file_name: "Fabrikam_v2.docx",
          date_format_detected: "D MMMM YYYY",
          date_format: "DD/MM/YYYY",
          fields: [
            {
              key: "hobbies",
              label: "Hobbies",
              kind: "single",
              kind_label: "Single value",
              section: "Personal",
              lock: null,
              rule: "remove_line",
              placeholder: null,
              target_count: 1,
              dismissed: true,
            },
          ],
          instructions: [],
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: {
              code: "active_version_changed",
              active_version_number: 4,
              message: "v4 became active while you were reviewing. Nothing was saved.",
            },
          },
          409,
        ),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          draft_id: "d-2",
          version_number: 5,
          file_name: "Fabrikam_v2.docx",
          active_version_number: 4,
          date_format: null,
          instructions: [],
          fields: [],
          active_fields: [],
          dropped_labels: [],
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const schema = await getTemplateEditSchema("t-2");
    expect(schema.nextVersionNumber).toBe(3);
    expect(schema.fields[0]?.dismissed).toBe(true);

    await expect(
      saveTemplateRevision("t-2", {
        fields: [{ key: "hobbies", rule: "leave_blank", dismissed: false }],
        instructions: [],
        dateFormat: "D MMMM YYYY",
      }),
    ).rejects.toMatchObject({
      activeVersionNumber: 4,
    });

    const rebased = await rebaseTemplateDraft("d-1");
    expect(rebased.draftId).toBe("d-2");
    expect(rebased.activeVersionNumber).toBe(4);
    expect(TemplateVersionConflictError).toBeDefined();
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
          created_by_email: "daniel.okafor@fabrikam.example",
          derived_from_version: null,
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

describe("frontend data seam (CV pipeline, regeneration, deletion & SSE)", () => {
  it("uploadCvs posts FormData with client_ids and skip_validation and returns rejected items", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            batch_id: "b-1",
            accepted: ["cid-1"],
            rejected: [
              {
                client_id: "cid-2",
                file_name: "bad.pdf",
                code: "not_pdf",
                message: '"bad.pdf" is not a valid PDF file.',
              },
            ],
          },
          202,
        ),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: "Not authenticated." }, 401));
    vi.stubGlobal("fetch", fetchMock);

    const res = await uploadCvs("pos-1", [
      { clientId: "cid-1", file: new File(["%PDF-1.4"], "good.pdf") },
      { clientId: "cid-2", file: new File(["nope"], "bad.pdf") },
    ]);

    expect(res).toEqual({
      accepted: ["cid-1"],
      rejected: [{ clientId: "cid-2", message: '"bad.pdf" is not a valid PDF file.' }],
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const req = fetchMock.mock.calls[0]?.[0] as Request;
    expect(req.method).toBe("POST");
    expect(req.url).toContain("/api/positions/pos-1/candidates/upload");

    await expect(
      uploadCvs("pos-1", [{ clientId: "cid-3", file: new File(["%PDF"], "a.pdf") }], { skipCheck: true }),
    ).rejects.toBeInstanceOf(SessionExpiredError);

    // Empty file list short-circuits without issuing a network request.
    const empty = await uploadCvs("pos-1", []);
    expect(empty).toEqual({ accepted: [], rejected: [] });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("regenerateReports hits single endpoint for 1 candidate and bulk endpoint for bulk/multiple", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ queued_ids: ["c-1"], skipped_ids: [] }, 202))
      .mockResolvedValueOnce(jsonResponse({ queued_ids: ["c-1", "c-2"], skipped_ids: [] }, 202))
      .mockResolvedValueOnce(jsonResponse({ queued_ids: ["c-1"], skipped_ids: [] }, 202));
    vi.stubGlobal("fetch", fetchMock);

    await regenerateReports("pos-1", ["c-1"]);
    const singleReq = fetchMock.mock.calls[0]?.[0] as Request;
    expect(singleReq.method).toBe("POST");
    expect(singleReq.url).toContain("/api/positions/pos-1/candidates/c-1/regenerate");

    await regenerateReports("pos-1", ["c-1", "c-2"]);
    const bulkReq = fetchMock.mock.calls[1]?.[0] as Request;
    expect(bulkReq.method).toBe("POST");
    expect(bulkReq.url).toContain("/api/positions/pos-1/regenerate");
    expect(await bulkReq.json()).toEqual({ candidate_ids: ["c-1", "c-2"] });

    await regenerateReports("pos-1", ["c-1"], { bulk: true });
    const bulkSingleReq = fetchMock.mock.calls[2]?.[0] as Request;
    expect(bulkSingleReq.method).toBe("POST");
    expect(bulkSingleReq.url).toContain("/api/positions/pos-1/regenerate");
  });

  it("replaceCv uploads new PDF and deleteCandidate calls DELETE", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ queued_ids: ["c-1"], skipped_ids: [] }, 202))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(jsonResponse({ detail: "Manager role required." }, 403));
    vi.stubGlobal("fetch", fetchMock);

    await replaceCv("pos-1", "c-1", new File(["%PDF-1.4"], "updated.pdf"));
    const replaceReq = fetchMock.mock.calls[0]?.[0] as Request;
    expect(replaceReq.method).toBe("POST");
    expect(replaceReq.url).toContain("/api/positions/pos-1/candidates/c-1/cv");

    await deleteCandidate("pos-1", "c-1");
    const delReq = fetchMock.mock.calls[1]?.[0] as Request;
    expect(delReq.method).toBe("DELETE");
    expect(delReq.url).toContain("/api/positions/pos-1/candidates/c-1");

    await expect(deleteCandidate("pos-1", "c-1")).rejects.toThrow("Manager role required.");
  });

  function installFakeEventSource() {
    const instances: {
      url: string;
      readyState: number;
      closed: boolean;
      emit: (type: string, event: Event) => void;
    }[] = [];

    class FakeEventSource {
      static readonly CONNECTING = 0;
      static readonly OPEN = 1;
      static readonly CLOSED = 2;
      readyState = FakeEventSource.OPEN;
      closed = false;
      private readonly listeners = new Map<string, ((ev: Event) => void)[]>();

      constructor(public readonly url: string) {
        instances.push(this);
      }
      addEventListener(type: string, cb: (ev: Event) => void) {
        this.listeners.set(type, [...(this.listeners.get(type) ?? []), cb]);
      }
      emit(type: string, ev: Event) {
        this.listeners.get(type)?.forEach((cb) => cb(ev));
      }
      close() {
        this.closed = true;
        this.readyState = FakeEventSource.CLOSED;
      }
    }

    vi.stubGlobal("EventSource", FakeEventSource);
    return { instances, FakeEventSource };
  }

  it("subscribeToPosition maps SSE frames and invokes onReconnect after a reconnect", () => {
    const { instances } = installFakeEventSource();

    const events: PositionEvent[] = [];
    let reconnects = 0;
    const unsubscribe = subscribeToPosition("pos-1", (ev) => events.push(ev), {
      onReconnect: () => {
        reconnects += 1;
      },
    });

    expect(instances).toHaveLength(1);
    const source = instances[0]!;
    expect(source.url).toBe("/api/positions/pos-1/events");

    // First open does not trigger reconnect; second open (after drop) does
    source.emit("open", new Event("open"));
    expect(reconnects).toBe(0);
    source.emit("open", new Event("open"));
    expect(reconnects).toBe(1);

    // Job ready event maps snake_case -> camelCase
    source.emit(
      "message",
      new MessageEvent("message", {
        data: JSON.stringify({
          type: "job",
          client_id: "cid-1",
          candidate_name: "Henrik Dahl",
          job: { kind: "ready", candidate_id: "cand-1" },
        }),
      }),
    );
    // Shared report event
    source.emit(
      "message",
      new MessageEvent("message", {
        data: JSON.stringify({
          type: "report",
          candidate_id: "cand-1",
          status: "generating",
        }),
      }),
    );

    expect(events).toEqual([
      {
        type: "job",
        clientId: "cid-1",
        candidateName: "Henrik Dahl",
        job: { kind: "ready", candidateId: "cand-1" },
      },
      { type: "report", candidateId: "cand-1", status: "generating" },
    ]);

    unsubscribe();
    expect(source.closed).toBe(true);
  });

  it("subscribeToPosition maps sync events, calls onOpen on initial & reconnect opens, surfaces SessionExpiredError on 401 close, and reconnects with backoff on transient close", async () => {
    vi.useFakeTimers();
    try {
      const { instances, FakeEventSource } = installFakeEventSource();

      const fetchMock = vi
        .fn<typeof fetch>()
        // 1st closed error -> transient backend 503 (must reconnect, not expire session)
        .mockResolvedValueOnce(jsonResponse({ detail: "Unavailable" }, 503))
        // 2nd closed error -> expired session 401 (must call onError with SessionExpiredError and stop)
        .mockResolvedValueOnce(jsonResponse({ detail: "Session expired." }, 401));
      vi.stubGlobal("fetch", fetchMock);

      const events: PositionEvent[] = [];
      let opens = 0;
      const errors: unknown[] = [];
      let reconnects = 0;

      const unsubscribe = subscribeToPosition("pos-1", (ev) => events.push(ev), {
        onOpen: () => {
          opens += 1;
        },
        onReconnect: () => {
          reconnects += 1;
        },
        onError: (err) => errors.push(err),
      });

      expect(instances).toHaveLength(1);
      instances[0]!.emit("open", new Event("open"));
      instances[0]!.emit(
        "message",
        new MessageEvent("message", { data: JSON.stringify({ type: "sync" }) }),
      );
      expect(opens).toBe(1);
      expect(reconnects).toBe(0);
      expect(events).toEqual([{ type: "sync" }]);

      // Transient CLOSED error (e.g. proxy 503) triggers auth check, then reconnects after backoff
      instances[0]!.readyState = FakeEventSource.CLOSED;
      instances[0]!.emit("error", new Event("error"));
      await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
      expect(errors).toEqual([]);
      expect(instances).toHaveLength(1);

      await vi.advanceTimersByTimeAsync(1_000);
      expect(instances).toHaveLength(2);
      instances[1]!.emit("open", new Event("open"));
      expect(opens).toBe(1);
      expect(reconnects).toBe(1);

      // Permanent 401 CLOSED error triggers SessionExpiredError and does NOT reconnect
      instances[1]!.readyState = FakeEventSource.CLOSED;
      instances[1]!.emit("error", new Event("error"));
      await vi.waitFor(() => expect(errors).toHaveLength(1));
      expect(errors[0]).toBeInstanceOf(SessionExpiredError);

      await vi.advanceTimersByTimeAsync(20_000);
      expect(instances).toHaveLength(2);

      unsubscribe();
    } finally {
      vi.useRealTimers();
    }
  });

  it("downloadCandidateReport and downloadPositionReportsZip decode RFC 5987 filenames, throw SessionExpiredError on 401, and surface 404 errors", async () => {
    const createObjectURL = vi.fn(() => "blob:mock-report");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal("URL", { ...URL, createObjectURL, revokeObjectURL });
    const clicked: { download: string; href: string }[] = [];
    const origCreateElement = document.createElement.bind(document);
    vi.spyOn(document, "createElement").mockImplementation((tagName: string) => {
      const el = origCreateElement(tagName);
      if (tagName.toLowerCase() === "a") {
        vi.spyOn(el as HTMLAnchorElement, "click").mockImplementation(() => {
          clicked.push({
            download: (el as HTMLAnchorElement).download,
            href: (el as HTMLAnchorElement).href,
          });
        });
      }
      return el;
    });

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response("docx-bytes", {
          status: 200,
          headers: {
            "Content-Disposition":
              "attachment; filename=\"Lukasz_Nowak.docx\"; filename*=UTF-8''%C5%81ukasz_Nowak.docx",
          },
        }),
      )
      .mockResolvedValueOnce(jsonResponse({ detail: "Sign in to continue." }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: "No ready reports available." }, 404));
    vi.stubGlobal("fetch", fetchMock);

    await downloadCandidateReport("pos-1", "cand-1", "fallback.docx");
    expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/positions/pos-1/candidates/cand-1/report", {
      credentials: "include",
    });
    expect(clicked).toEqual([{ download: "Łukasz_Nowak.docx", href: "blob:mock-report" }]);
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:mock-report");

    await expect(downloadCandidateReport("pos-1", "cand-1", "fallback.docx")).rejects.toBeInstanceOf(
      SessionExpiredError,
    );
    await expect(downloadPositionReportsZip("pos-1", "reports.zip")).rejects.toThrow(
      "No ready reports available.",
    );
  });
});
