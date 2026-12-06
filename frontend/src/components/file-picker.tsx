"use client";

import { useRef } from "react";

/**
 * A hidden file input opened from any button. Every chosen file is passed on: callers
 * decide what to do with the wrong type, so it can be explained instead of ignored.
 */
export function useFilePicker({
  accept,
  multiple = false,
  onFiles,
}: {
  accept: string;
  multiple?: boolean;
  onFiles: (files: File[]) => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const input = (
    <input
      ref={ref}
      type="file"
      accept={accept}
      multiple={multiple}
      className="hidden"
      onChange={(e) => {
        const files = Array.from(e.target.files ?? []);
        if (files.length > 0) onFiles(files);
        e.target.value = ""; // Choosing the same file again still fires onChange.
      }}
    />
  );
  return { open: () => ref.current?.click(), input };
}
