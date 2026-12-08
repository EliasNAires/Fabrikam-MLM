"use client";

import { Upload } from "lucide-react";
import { useState } from "react";
import { useFilePicker } from "@/components/file-picker";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

interface DropzoneProps {
  title: string;
  body: string;
  hint: string;
  buttonLabel: string;
  /** ".pdf" for CVs, ".docx" for templates (a hint to the picker; callers check the type). */
  accept: string;
  multiple?: boolean;
  disabled?: boolean;
  onFiles: (files: File[]) => void;
  className?: string;
}

/** Dashed drop area. Keyboard users reach the file picker through the button. */
export function Dropzone({ title, body, hint, buttonLabel, accept, multiple, disabled, onFiles, className }: DropzoneProps) {
  const [dragging, setDragging] = useState(false);
  const picker = useFilePicker({ accept, multiple, onFiles });

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        if (disabled) return;
        const files = Array.from(e.dataTransfer.files);
        if (files.length > 0) onFiles(multiple ? files : files.slice(0, 1));
      }}
      className={cn(
        "flex flex-col items-center rounded-lg border-[1.5px] border-dashed border-subtle-foreground bg-card px-6 py-10 text-center transition-colors hover:border-muted-foreground",
        dragging && "border-primary bg-primary-soft hover:border-primary",
        disabled && "cursor-not-allowed opacity-60",
        className,
      )}
    >
      <span className="mb-3 flex size-10 items-center justify-center rounded-md bg-primary-soft text-primary">
        <Upload className="size-4" strokeWidth={1.8} />
      </span>
      <p className="font-semibold">{title}</p>
      <p className="mt-1.5 text-sm text-muted-foreground">{body}</p>
      <Button className="mt-4" disabled={disabled} onClick={picker.open}>
        <Upload strokeWidth={1.8} />
        {buttonLabel}
      </Button>
      <p className="mt-2.5 text-xs text-muted-foreground">{hint}</p>
      {picker.input}
    </div>
  );
}
