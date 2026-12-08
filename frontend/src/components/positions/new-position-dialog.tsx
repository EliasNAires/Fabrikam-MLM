"use client";

import { Loader2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

const MAX_LENGTH = 120;
const COUNTER_THRESHOLD = 100;

interface NewPositionDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Resolves with an error message to show inline, or null on success. */
  onCreate: (input: { jobTitle: string; hiringCompany: string }) => Promise<string | null>;
}

/** Screen 02. Focus starts in Job title; Enter submits. */
export function NewPositionDialog({ open, onOpenChange, onCreate }: NewPositionDialogProps) {
  const [jobTitle, setJobTitle] = useState("");
  const [hiringCompany, setHiringCompany] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const valid = jobTitle.trim() !== "" && hiringCompany.trim() !== "";

  const close = (next: boolean) => {
    if (!next) {
      setJobTitle("");
      setHiringCompany("");
      setError(null);
    }
    onOpenChange(next);
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="sm:max-w-[480px]" showCloseButton={false}>
        <form
          className="space-y-4"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!valid) return;
            setSaving(true);
            const message = await onCreate({
              jobTitle: jobTitle.trim(),
              hiringCompany: hiringCompany.trim(),
            });
            setSaving(false);
            if (message) setError(message);
            else close(false);
          }}
        >
          <DialogHeader className="gap-1 text-left">
            <DialogTitle className="text-lg">New position</DialogTitle>
            <DialogDescription>Both values are printed on the cover of every report in this position.</DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="job-title" className="text-[13px]">
              Job title
            </Label>
            <Input
              id="job-title"
              autoFocus
              maxLength={MAX_LENGTH}
              value={jobTitle}
              onChange={(e) => setJobTitle(e.target.value)}
            />
            {jobTitle.length >= COUNTER_THRESHOLD && (
              <p className="text-right text-xs text-muted-foreground tabular-nums">
                {jobTitle.length} / {MAX_LENGTH}
              </p>
            )}
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="hiring-company" className="text-[13px]">
              Hiring company
            </Label>
            <Input
              id="hiring-company"
              aria-describedby="hiring-company-hint"
              maxLength={MAX_LENGTH}
              value={hiringCompany}
              onChange={(e) => setHiringCompany(e.target.value)}
            />
            <div className="flex items-start justify-between gap-2">
              <p id="hiring-company-hint" className="text-xs text-muted-foreground">
                Use the company name exactly as it should appear to the client.
              </p>
              {hiringCompany.length >= COUNTER_THRESHOLD && (
                <p className="shrink-0 text-xs text-muted-foreground tabular-nums">
                  {hiringCompany.length} / {MAX_LENGTH}
                </p>
              )}
            </div>
          </div>
          {error && (
            <p role="alert" className="text-xs text-danger">
              {error}
            </p>
          )}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <Button type="submit" disabled={!valid || saving}>
              {saving && <Loader2 className="animate-spin" />}
              Create position
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
