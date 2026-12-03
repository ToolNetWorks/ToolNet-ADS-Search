"use client";

interface AdDetailEnrichNoteProps {
  enrichNote: string | null;
}

export function AdDetailEnrichNote({ enrichNote }: AdDetailEnrichNoteProps) {
  if (!enrichNote) return null;

  return (
    <div className="rounded-lg border border-zinc-200 bg-white px-3.5 py-2 text-xs text-zinc-700">
      {enrichNote}
    </div>
  );
}