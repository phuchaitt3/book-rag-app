"use client";

import { useEffect, useState } from "react";

import {
  apiFetch,
  type IngestionProgress,
  type UploadedBook,
  ingestionJobPath,
  routes,
} from "@/api/client";

const POLL_MS = 2_000;

async function errorText(res: Response): Promise<string> {
  const body = await res.json().catch(() => null);
  return typeof body?.detail === "string" ? body.detail : `request failed (${res.status})`;
}

export function UploadForm({ onUploaded }: { onUploaded: () => void }) {
  const [jobId, setJobId] = useState<string | null>(null);
  const [progress, setProgress] = useState<IngestionProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(form: FormData) {
    setError(null);
    setProgress(null);
    setSending(true);
    try {
      const res = await apiFetch(routes.books, {
        method: "POST",
        body: form,
      });
      if (!res.ok) throw new Error(await errorText(res));
      const uploaded: UploadedBook = await res.json();
      setJobId(uploaded.job_id);
      onUploaded();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  }

  useEffect(() => {
    if (!jobId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const res = await apiFetch(ingestionJobPath(jobId));
        if (res.status === 404) {
          // The book was deleted while it was being processed, and its job went with it.
          if (!stopped) {
            setProgress(null);
            setError(null);
          }
          return;
        }
        if (!res.ok) throw new Error(await errorText(res));
        const job: IngestionProgress = await res.json();
        if (stopped) return;
        setProgress(job);
        if (job.status === "succeeded" || job.status === "failed") return;
      } catch (e) {
        if (!stopped) setError(e instanceof Error ? e.message : String(e));
      }
      if (!stopped) timer = setTimeout(poll, POLL_MS);
    };
    poll();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [jobId]);

  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-medium">Upload a book</h2>
      <form action={submit} className="flex flex-wrap items-center gap-2">
        <input
          type="file"
          name="file"
          accept="application/pdf"
          required
          className="text-sm file:mr-2 file:rounded file:border-0 file:bg-zinc-200 file:px-3 file:py-1.5 dark:file:bg-zinc-800"
        />
        <input
          name="title"
          placeholder="Title (optional)"
          className="rounded border border-zinc-300 px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-900"
        />
        <button
          type="submit"
          disabled={sending}
          className="rounded bg-zinc-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900"
        >
          {sending ? "Uploading…" : "Upload"}
        </button>
      </form>
      {error && (
        <p className="text-sm text-red-600" role="alert">
          {error}
        </p>
      )}
      {progress && <JobProgress job={progress} />}
    </section>
  );
}

// The worker's stages in order. A job starts in "parse", which has no row of its own.
const STAGES = ["parse", "read", "chunk", "embed", "copy"];

type Phase = {
  stage: string;
  name: string;
  // Only for phases whose progress the API counts; chunking reports no count.
  count?: { done: number; total: number; unit: string };
};

function JobProgress({ job }: { job: IngestionProgress }) {
  const phases: Phase[] = [
    ...(job.pages_flagged > 0
      ? [
          {
            stage: "read",
            name: "Read",
            count: { done: job.pages_read, total: job.pages_flagged, unit: "image pages read" },
          },
        ]
      : []),
    { stage: "chunk", name: "Chunk" },
    {
      stage: "embed",
      name: "Embed",
      count: { done: job.chunks_embedded, total: job.chunks_total, unit: "chunks embedded" },
    },
    // The vectors go to the vector store; skipped while that is Postgres (ADR 0020).
    { stage: "copy", name: "Index" },
  ];
  // A failed job keeps the stage it failed in; a queued job has none.
  const current = job.status === "succeeded" ? STAGES.length : STAGES.indexOf(job.stage ?? "");
  const header =
    job.status === "failed"
      ? `failed: ${job.error ?? "unknown error"}`
      : job.status === "running" && job.stage === "parse"
        ? "running: parsing the PDF"
        : job.status;
  return (
    <div className="flex flex-col gap-2 text-sm" role="status">
      <span>Ingestion {header}</span>
      <ol className="flex flex-col gap-2">
        {phases.map(({ stage, name, count }) => {
          const index = STAGES.indexOf(stage);
          const isCurrent = index === current;
          const state =
            index < current
              ? "done"
              : !isCurrent
                ? "waiting"
                : job.status === "failed"
                  ? "failed"
                  : "in progress";
          return (
            <li
              key={stage}
              aria-current={isCurrent ? "step" : undefined}
              className={`flex flex-col gap-1 ${state === "waiting" ? "text-zinc-500" : ""}`}
            >
              <span className={isCurrent ? "font-medium" : ""}>
                {name}: {state}
                {/* No counts before a phase starts: a re-run still has the last attempt's. */}
                {count && state !== "waiting" && `, ${count.done}/${count.total} ${count.unit}`}
              </span>
              {count && state !== "waiting" && (
                <progress
                  aria-label={`${name} progress`}
                  value={count.done}
                  max={count.total || 1}
                  className="w-full"
                />
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}
