import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { DeletePositionDialog } from "@/components/position/delete-dialogs";
import { NewPositionDialog } from "@/components/positions/new-position-dialog";
import { ReviewConfirm } from "@/components/templates/review-confirm";
import type { TemplateDraft } from "@/lib/types";

describe("Delete position (type-to-confirm)", () => {
  const position = { jobTitle: "Chief Financial Officer", hiringCompany: "Halden Maritime Group", candidateCount: 4, readyCount: 3 };

  it("keeps Delete disabled until the position name is typed exactly, with non-prefilled placeholder and auto-focus", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(<DeletePositionDialog open position={position} onOpenChange={vi.fn()} onConfirm={onConfirm} />);

    expect(screen.getByRole("heading", { name: 'Delete "Chief Financial Officer"?' })).toBeInTheDocument();
    expect(screen.getByText(/4 candidates/i)).toBeInTheDocument();
    expect(screen.getByText(/3 reports/i)).toBeInTheDocument();
    const deleteButton = screen.getByRole("button", { name: "Delete position" });
    const input = screen.getByLabelText(/type chief financial officer to confirm/i);
    expect(input).toHaveAttribute("placeholder", "Type the position name");
    expect(input).toHaveFocus();

    await userEvent.type(input, "Chief Financial");
    expect(deleteButton).toBeDisabled();

    await userEvent.type(input, " Officer");
    expect(deleteButton).toBeEnabled();
    await userEvent.click(deleteButton);
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it("skips type-to-confirm when the position has 0 candidates", async () => {
    const onConfirm = vi.fn().mockResolvedValue(undefined);
    render(
      <DeletePositionDialog
        open
        position={{ ...position, candidateCount: 0, readyCount: 0 }}
        onOpenChange={vi.fn()}
        onConfirm={onConfirm}
      />,
    );

    expect(screen.getByText(/this position has no candidates/i)).toBeInTheDocument();
    expect(screen.queryByPlaceholderText("Type the position name")).not.toBeInTheDocument();
    const deleteButton = screen.getByRole("button", { name: "Delete position" });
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

describe("NewPositionDialog", () => {
  it("enforces maxLength=120, shows character counter from 100 chars, and trims on submit", async () => {
    const onCreate = vi.fn().mockResolvedValue(null);
    render(<NewPositionDialog open onOpenChange={vi.fn()} onCreate={onCreate} />);

    const titleInput = screen.getByLabelText("Job title");
    const companyInput = screen.getByLabelText("Hiring company");
    expect(titleInput).toHaveAttribute("maxlength", "120");
    expect(companyInput).toHaveAttribute("maxlength", "120");
    expect(screen.queryByText(/\/ 120/)).not.toBeInTheDocument();

    const longTitle = "A".repeat(105);
    await userEvent.type(titleInput, `  ${longTitle}  `);
    expect(screen.getByText("109 / 120")).toBeInTheDocument();

    await userEvent.type(companyInput, "  Nordic Group  ");
    await userEvent.click(screen.getByRole("button", { name: "Create position" }));

    expect(onCreate).toHaveBeenCalledWith({
      jobTitle: longTitle,
      hiringCompany: "Nordic Group",
    });
  });
});

const draft: TemplateDraft = {
  draftId: "d1",
  versionNumber: 4,
  fileName: "Fabrikam Candidate Report 2027.docx",
  activeVersionNumber: 3,
  dateFormat: "D MMMM YYYY",
  instructions: [{ id: "inst_1", text: "List education oldest first", anchors: ["p18"] }],
  activeFields: [
    { key: "f-email", label: "Email", rule: "leave_blank" },
    { key: "f-position", label: "Current position", rule: "leave_blank" },
    { key: "f-education", label: "Education", rule: "remove_line" },
    { key: "f-family", label: "Family status", rule: "remove_line" },
  ],
  droppedLabels: ["Family status"],
  fields: [
    { key: "f-email", label: "Email", kind: "single", kindLabel: "Contact detail", lock: "contact", matchedKey: "f-email", matchKind: "same_label", rule: "leave_blank" },
    { key: "d-role", label: "Current role", kind: "single", kindLabel: "Single value", lock: null, matchedKey: "f-position", matchKind: "suggested", rule: "leave_blank" },
    { key: "d-academic", label: "Academic background", kind: "section_list", kindLabel: "Section · list", lock: null, matchedKey: "f-education", matchKind: "suggested", rule: "remove_line" },
    { key: "d-notice", label: "Notice period", kind: "single", kindLabel: "Single value", lock: null, matchedKey: null, matchKind: "new", rule: "leave_blank" },
    {
      key: "d-comments",
      label: "Consultant comments",
      kind: "single",
      kindLabel: "Filled in by hand",
      lock: "manual",
      matchedKey: null,
      matchKind: "new",
      rule: "leave_blank",
      placeholder: "[Write your comments on the candidate here.]",
    },
  ],
};

const rowFor = (label: string) => screen.getByText(label, { selector: "p" }).closest("tr")!;

describe("Review & confirm a template draft", () => {
  it("groups CV fields, manual slots, and generator instructions separately", () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByRole("heading", { name: /detected cv fields/i })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /manual slots/i })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /generator instructions/i })).toBeInTheDocument();
    expect(screen.getByText("[Write your comments on the candidate here.]")).toBeInTheDocument();
  });

  it("locks contact details and hand-filled slots as Always kept", () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    const emailRow = within(rowFor("Email"));
    expect(emailRow.getByText("Always kept")).toBeInTheDocument();
    expect(emailRow.queryByRole("group")).not.toBeInTheDocument();

    const manualSection = screen.getByRole("region", { name: /manual slots/i });
    expect(within(manualSection).getByText("Consultant comments")).toBeInTheDocument();
    expect(within(manualSection).getByText("Always kept")).toBeInTheDocument();
  });

  it("offers section-level choices on section rows and line-level ones on single values", () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(within(rowFor("Academic background")).getByRole("radio", { name: "Remove section" })).toBeChecked();
    expect(within(rowFor("Notice period")).getByRole("radio", { name: "Keep blank" })).toBeChecked();
  });

  it("counts suggested matches that still need a look until the manager picks one", async () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);
    expect(screen.getByText("2 suggested matches still need a look")).toBeInTheDocument();

    await userEvent.click(within(rowFor("Current role")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "None · new field" }));
    expect(screen.getByText("1 suggested match still needs a look")).toBeInTheDocument();
  });

  it("supports Dismiss and Undo across CV fields, manual slots, and instructions, and omits dismissed items on confirm", async () => {
    const onConfirm = vi.fn();
    render(<ReviewConfirm draft={draft} onConfirm={onConfirm} onCancel={vi.fn()} />);

    // Dismiss a CV field, then Undo it, then dismiss Notice period permanently
    await userEvent.click(screen.getByRole("button", { name: "Dismiss Notice period" }));
    expect(screen.getByRole("button", { name: "Undo dismiss Notice period" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Undo dismiss Notice period" }));
    expect(screen.getByRole("button", { name: "Dismiss Notice period" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Dismiss Notice period" }));

    // Dismiss the manual slot and the generator instruction
    await userEvent.click(screen.getByRole("button", { name: "Dismiss Consultant comments" }));
    await userEvent.click(screen.getByRole("button", { name: "Dismiss instruction List education oldest first" }));

    await userEvent.click(screen.getByRole("button", { name: "Confirm & make v4 active" }));

    const confirmed: TemplateDraft = onConfirm.mock.calls[0][0];
    expect(confirmed.fields.map((f) => f.key)).toEqual(["f-email", "d-role", "d-academic"]);
    expect(confirmed.instructions).toEqual([]);
  });

  it("disables Confirm when all CV fields are dismissed until one is restored via Undo", async () => {
    render(<ReviewConfirm draft={draft} onConfirm={vi.fn()} onCancel={vi.fn()} />);

    for (const label of ["Email", "Current role", "Academic background", "Notice period"]) {
      await userEvent.click(screen.getByRole("button", { name: `Dismiss ${label}` }));
    }

    const confirmBtn = screen.getByRole("button", { name: "Confirm & make v4 active" });
    expect(confirmBtn).toBeDisabled();
    expect(screen.getByText(/at least one cv field/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Undo dismiss Email" }));
    expect(confirmBtn).toBeEnabled();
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

  it("shows a multi-place indicator when a field fills multiple locations", () => {
    const multiDraft: TemplateDraft = {
      ...draft,
      fields: draft.fields.map((f) =>
        f.key === "d-role" ? { ...f, targetCount: 2 } : f,
      ),
    };
    render(<ReviewConfirm draft={multiDraft} onConfirm={vi.fn()} onCancel={vi.fn()} />);

    expect(within(rowFor("Current role")).getByText("Single value · 2 places")).toBeInTheDocument();
    expect(within(rowFor("Notice period")).getByText("Single value")).toBeInTheDocument();
    expect(within(rowFor("Notice period")).queryByText(/places/)).not.toBeInTheDocument();
  });

  it("clears a restored field's match on Undo if another field claimed that active key", async () => {
    const onConfirm = vi.fn();
    render(<ReviewConfirm draft={draft} onConfirm={onConfirm} onCancel={vi.fn()} />);

    // Dismiss Current role (matched to f-position), reassign Notice period to Current position,
    // then Undo dismiss on Current role -> Current role must drop f-position to preserve 1:1 uniqueness.
    await userEvent.click(screen.getByRole("button", { name: "Dismiss Current role" }));
    await userEvent.click(within(rowFor("Notice period")).getByRole("combobox"));
    await userEvent.click(screen.getByRole("option", { name: "Current position" }));
    await userEvent.click(screen.getByRole("button", { name: "Undo dismiss Current role" }));

    await userEvent.click(screen.getByRole("button", { name: "Confirm & make v4 active" }));

    const confirmed: TemplateDraft = onConfirm.mock.calls[0][0];
    expect(confirmed.fields.find((f) => f.key === "d-notice")?.matchedKey).toBe("f-position");
    expect(confirmed.fields.find((f) => f.key === "d-role")?.matchedKey).toBeNull();
  });
});
