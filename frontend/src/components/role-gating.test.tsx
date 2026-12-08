import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { AppSidebar } from "@/components/app-shell";
import { CandidateActions } from "@/components/position/candidates-table";
import { PositionMenu } from "@/components/position/position-header";
import { TooltipProvider } from "@/components/ui/tooltip";
import type { CandidateRow, User } from "@/lib/types";

vi.mock("next/navigation", () => ({ usePathname: () => "/" }));

const consultant: User = { id: "u1", email: "clara@fabrikam.example", name: "Clara Whitfield", role: "consultant" };
const manager: User = { id: "u2", email: "daniel@fabrikam.example", name: "Daniel Okafor", role: "manager" };

const candidate: CandidateRow = {
  id: "c1",
  fullName: "Tobias Fenwick",
  headline: "Chief Financial Officer · Northgate Ports",
  status: "ready",
  templateVersion: 3,
  preparedByEmail: "clara@fabrikam.example",
  generatedAt: "2026-11-28T09:00:00Z",
  reportFileName: "Fenwick.docx",
  blankFields: [],
  duplicateOf: [],
};

const actionProps = {
  candidate,
  activeTemplateVersion: 3,
  onOpen: vi.fn(),
  onDownload: vi.fn(),
  onRegenerate: vi.fn(),
  onDelete: vi.fn(),
};

describe("role-gated navigation", () => {
  it("hides Report templates from consultants", () => {
    render(
      <TooltipProvider>
        <AppSidebar user={consultant} onSignOut={vi.fn()} />
      </TooltipProvider>,
    );
    expect(screen.getByRole("link", { name: /positions/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /report templates/i })).not.toBeInTheDocument();
  });

  it("shows Report templates to managers", () => {
    render(
      <TooltipProvider>
        <AppSidebar user={manager} onSignOut={vi.fn()} />
      </TooltipProvider>,
    );
    expect(screen.getByRole("link", { name: /report templates/i })).toBeInTheDocument();
  });
});

describe("role-gated candidate actions", () => {
  it("never offers Delete candidate to consultants", async () => {
    render(
      <TooltipProvider>
        <CandidateActions {...actionProps} role="consultant" />
      </TooltipProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: /more actions for tobias fenwick/i }));
    expect(screen.getByRole("menuitem", { name: /view details/i })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /delete candidate/i })).not.toBeInTheDocument();
  });

  it("offers Delete candidate to managers and asks before deleting", async () => {
    render(
      <TooltipProvider>
        <CandidateActions {...actionProps} role="manager" />
      </TooltipProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: /more actions for tobias fenwick/i }));
    await userEvent.click(screen.getByRole("menuitem", { name: /delete candidate/i }));
    expect(actionProps.onDelete).toHaveBeenCalledWith(candidate);
  });

  it("offers Regenerate on reports whose template version differs from the active template (upgrade or rollback)", () => {
    const { rerender } = render(
      <TooltipProvider>
        <CandidateActions {...actionProps} role="consultant" />
      </TooltipProvider>,
    );
    expect(screen.queryByRole("button", { name: /regenerate report for tobias fenwick/i })).not.toBeInTheDocument();
    rerender(
      <TooltipProvider>
        <CandidateActions {...actionProps} activeTemplateVersion={4} role="consultant" />
      </TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: /regenerate report for tobias fenwick/i })).toBeInTheDocument();
    rerender(
      <TooltipProvider>
        <CandidateActions {...actionProps} activeTemplateVersion={2} role="consultant" />
      </TooltipProvider>,
    );
    expect(screen.getByRole("button", { name: /regenerate report for tobias fenwick/i })).toBeInTheDocument();
  });
});

describe("role-gated position menu", () => {
  it("shows Regenerate all reports for both roles and Delete position for managers only", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <TooltipProvider>
        <PositionMenu
          role="consultant"
          hasCandidates
          regenerating={false}
          onRegenerateAllPrompt={vi.fn()}
          onDelete={vi.fn()}
        />
      </TooltipProvider>,
    );
    await user.click(screen.getByRole("button", { name: /more position actions/i }));
    expect(await screen.findByRole("menuitem", { name: /regenerate all reports/i })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: /delete position/i })).not.toBeInTheDocument();
    await user.keyboard("{Escape}");

    rerender(
      <TooltipProvider>
        <PositionMenu
          role="manager"
          hasCandidates
          regenerating={false}
          onRegenerateAllPrompt={vi.fn()}
          onDelete={vi.fn()}
        />
      </TooltipProvider>,
    );
    await user.click(screen.getByRole("button", { name: /more position actions/i }));
    expect(await screen.findByRole("menuitem", { name: /regenerate all reports/i })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /delete position/i })).toBeInTheDocument();
  });
});
