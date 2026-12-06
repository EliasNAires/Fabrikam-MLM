import { afterEach, describe, expect, it, vi } from "vitest";
import {
  createPosition,
  deletePosition,
  getPosition,
  getSession,
  listPositions,
  SessionExpiredError,
  signIn,
  signOut,
  updatePosition,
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
