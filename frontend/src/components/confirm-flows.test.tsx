import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DeletePositionDialog } from "@/components/position/delete-dialogs";
import { ReviewConfirm } from "@/components/templates/review-confirm";
import type { TemplateDraft } from "@/lib/types";

describe("Delete position (type-to-confirm)", () => {
  const position = { jobTitle: "Chief Financial Officer", hiringCompany: "Halden Maritime Group", candidateCount: 4 };

  it("keeps Delete disabled until the position name is typed exactly", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<DeletePositionDialog open position={position} onOpenChange={vi.fn()} onConfirm={onConfirm} />);

    expect(screen.getByText(/its 4 candidates, their CVs and every report/i)).toBeInTheDocument();
    const deleteButton = screen.getByRole("button", { name: "Delete position" });
    const input = screen.getByLabelText(/type chief financial officer to confirm/i);

    await userEvent.type(input, "Chief Financial");
    expect(deleteButton).toBeDisabled();

    await userEvent.type(input, " Officer");
    expect(deleteButton).toBeEnabled();
    await userEvent.click(deleteButton);
    expect(onConfirm).toHaveBeenCalledOnce();
  });
  it("clears a prior error when closed and reopened", async () => {
    const onConfirm = vi.fn().mockRejectedValue(new Error("Server busy"));
    const onOpenChange = vi.fn();
    const { rerender } = render(
      <DeletePositionDialog open position={position} onOpenChange={onOpenChange} onConfirm={onConfirm} />,
    );

    await userEvent.type(screen.getByLabelText(/type chief financial officer to confirm/i), "Chief Financial Officer");
    await userEvent.click(screen.getByRole("button", { name: "Delete position" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Server busy");

    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    rerender(<DeletePositionDialog open={false} position={position} onOpenChange={onOpenChange} onConfirm={onConfirm} />);
    rerender(<DeletePositionDialog open position={position} onOpenChange={onOpenChange} onConfirm={onConfirm} />);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

const draft: TemplateDraft = {
  draftId: "d1",
  versionNumber: 4,
  fileName: "Fabrikam Candidate Report 2027.docx",
  activeVersionNumber: 3,
  dateFormat: "D MMMM YYYY",
  instructions: ["List education oldest first"],
  activeFields: [
    { key: "f-email", label: "Email", rule: "leave_blank" },
    { key: "f-position", label: "Current position", rule: "leave_blank" },
    { key: "f-education", label: "Education", rule: "remove_line" },
    { key: "f-comments", label: "Comments", rule: "leave_blank" },
    { key: "f-family", label: "Family status", rule: "remove_line" },
  ],
  droppedLabels: ["Family status"],
  fields: [
    { key: "f-email", label: "Email", kind: "single", kindLabel: "Contact detail", lock: "contact", matchedKey: "f-email", matchKind: "same_label", rule: "leave_blank" },
    { key: "d-role", label: "Current role", kind: "single", kindLabel: "Single value", lock: null, matchedKey: "f-position", matchKind: "suggested", rule: "leave_blank" },
    { key: "d-academic", label: "Academic background", kind: "section_list", kindLabel: "Section · list", lock: null, matchedKey: "f-education", matchKind: "suggested", rule: "remove_line" },
    { key: "d-notice", label: "Notice period", kind: "single", kindLabel: "Single value", lock: null, matchedKey: null, matchKind: "new", rule: "leave_blank" },
    { key: "d-comments", label: "Consultant comments", kind: "single", kindLabel: "Filled in by hand", lock: "manual", matchedKey: "f-comments", matchKind: "suggested", rule: "leave_blank" },
  ],
};

const rowFor = (label: string) => screen.getByText(label, { selector: "p" }).closest("tr")!;

describe("Review & confirm a template draft", () => {
  it("locks contact details and hand-filled slots as Always kept", () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    for (const label of ["Email", "Consultant comments"]) {
      const row = within(rowFor(label));
      expect(row.getByText("Always kept")).toBeInTheDocument();
      expect(row.queryByRole("group")).not.toBeInTheDocument();
    }
  });

  it("offers section-level choices on section rows and line-level ones on single values", () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(within(rowFor("Academic background")).getByRole("radio", { name: "Remove section" })).toBeChecked();
    expect(within(rowFor("Notice period")).getByRole("radio", { name: "Keep blank" })).toBeChecked();
  });

  it("counts suggested matches that still need a look until the manager picks one", async () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByText("3 suggested matches still need a look")).toBeInTheDocument();

    await userEvent.click(within(rowFor("Current role")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "None · new field" }));
    expect(screen.getByText("2 suggested matches still need a look")).toBeInTheDocument();
  });

  it("confirms with the manager's missing-field choices", async () => {
    const onConfirm = vi.fn();
    render(<ReviewConfirm draft={draft} onConfirm={onConfirm} onCancel={vi.fn()} />);
    await userEvent.click(within(rowFor("Notice period")).getByRole("radio", { name: "Remove line" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm & make v4 active" }));

    const confirmed: TemplateDraft = onConfirm.mock.calls[0][0];
    expect(confirmed.fields.find((f) => f.key === "d-notice")?.rule).toBe("remove_line");
    expect(confirmed.fields.find((f) => f.key === "f-email")?.rule).toBe("leave_blank");
  });

  it("surfaces detected date format and generator instructions", () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByText("D MMMM YYYY")).toBeInTheDocument();
    expect(screen.getByText(/List education oldest first/)).toBeInTheDocument();
  });

  it("carries over the active field's rule and updates dropped labels on rematch", async () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByText("Not in the new template: Family status")).toBeInTheDocument();
    expect(within(rowFor("Notice period")).getByRole("radio", { name: "Keep blank" })).toBeChecked();

    await userEvent.click(within(rowFor("Notice period")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "Family status" }));

    expect(within(rowFor("Notice period")).getByRole("radio", { name: "Remove line" })).toBeChecked();
    expect(screen.queryByText(/Not in the new template:/)).not.toBeInTheDocument();
  });

  it("cancels and keeps the active version", async () => {
    const onCancel = vi.fn();
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={onCancel} />);
    await userEvent.click(screen.getByRole("button", { name: "Cancel · keep v3" }));
    expect(onCancel).toHaveBeenCalledOnce();
  });
});
