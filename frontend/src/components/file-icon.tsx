import { cn } from "@/lib/utils";

/** 32×38 file tile. Decorative: the file name next to it carries the meaning. */
export function FileIcon({ type }: { type: "pdf" | "docx" }) {
  return (
    <span
      aria-hidden
      className={cn(
        "flex h-[38px] w-8 shrink-0 items-end justify-center rounded-sm border pb-1 text-[9px] font-semibold uppercase",
        type === "pdf" ? "border-danger-border bg-danger-bg text-danger" : "border-info-border bg-info-bg text-info",
      )}
    >
      {type}
    </span>
  );
}
