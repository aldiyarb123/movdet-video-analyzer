import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ANNOTATION_STORE,
  describeStoreError,
  getServerLabelFile,
  loadLocalDraft,
  openLabelFile,
  putServerLabelFile,
  saveLocalDraft,
} from "./annotations";
import { normalizeLabelFile, serializeLabelFile } from "./labelFile";
import type { LabelFile } from "./types";

const FIXTURE = JSON.parse(
  readFileSync(new URL("./__fixtures__/label-file.example.json", import.meta.url), "utf8")
) as LabelFile;

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (key) => data.get(key) ?? null,
    key: (index) => [...data.keys()][index] ?? null,
    removeItem: (key) => void data.delete(key),
    setItem: (key, value) => void data.set(key, String(value)),
  };
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  vi.stubGlobal("localStorage", memoryStorage());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("server store (DIP-68 PUT/GET /api/jobs/{id}/annotations)", () => {
  it("uses the API as the main store", () => {
    expect(ANNOTATION_STORE).toBe("api");
  });

  it("GETs the stored file and treats annotations_not_found as no file", async () => {
    const fetch = vi.fn(async () => json(200, FIXTURE));
    vi.stubGlobal("fetch", fetch);
    expect(await getServerLabelFile("job 1")).toEqual(FIXTURE);
    expect(fetch).toHaveBeenCalledWith("/api/jobs/job%201/annotations", undefined);

    vi.stubGlobal("fetch", vi.fn(async () => json(404, { detail: { code: "annotations_not_found" } })));
    expect(await getServerLabelFile("job")).toBeNull();

    vi.stubGlobal("fetch", vi.fn(async () => json(404, { detail: "Job not found." })));
    await expect(getServerLabelFile("job")).rejects.toMatchObject({ status: 404 });
  });

  it("PUTs exactly the exported label file", async () => {
    const fetch = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async () =>
      json(200, { job_id: "job", annotations: 4, reviewed: true })
    );
    vi.stubGlobal("fetch", fetch);
    const file = normalizeLabelFile(FIXTURE);
    expect(await putServerLabelFile("job", file)).toEqual({ annotations: 4, reviewed: true });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/api/jobs/job/annotations");
    expect(init?.method).toBe("PUT");
    expect(init?.body).toBe(serializeLabelFile(file));
    expect(JSON.parse(String(init?.body))).not.toHaveProperty("reviewed");
  });

  it("keeps a reviewed flag that is already in the file", () => {
    const draft = normalizeLabelFile({ ...FIXTURE, reviewed: false });
    expect(JSON.parse(serializeLabelFile(draft)).reviewed).toBe(false);
  });

  it("shows the backend's list of label-file errors on 422", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        json(422, { detail: { code: "invalid_label_file", errors: ["annotation #0: no track_ids entry for ['laptop_01']", "track 9 is not in this job"] } })
      )
    );
    const error = await putServerLabelFile("job", FIXTURE).catch((e: unknown) => e);
    expect(describeStoreError(error)).toBe(
      "The server rejected the label file; the previous server copy is kept. annotation #0: no track_ids entry for ['laptop_01']; track 9 is not in this job"
    );
  });

  it("explains 409, 413 and an unavailable server", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(409, { detail: "Results are not ready: job is running." })));
    expect(describeStoreError(await putServerLabelFile("job", FIXTURE).catch((e: unknown) => e))).toBe(
      "The job is not finished: Results are not ready: job is running."
    );
    vi.stubGlobal("fetch", vi.fn(async () => json(413, { detail: "Label file must be at most 2 MiB." })));
    expect(describeStoreError(await putServerLabelFile("job", FIXTURE).catch((e: unknown) => e))).toBe(
      "The label file is larger than 2 MiB and was not stored."
    );
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    expect(describeStoreError(await putServerLabelFile("job", FIXTURE).catch((e: unknown) => e))).toBe(
      "The API server is unavailable; the label file stays in this browser as a draft."
    );
  });
});

describe("opening a job: server copy, local draft as draft/fallback", () => {
  const serverFile = { ...FIXTURE, session_id: "SERVER" };
  const draftFile = { ...FIXTURE, session_id: "DRAFT" };

  it("opens the server copy when there is no unsaved draft", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(200, serverFile)));
    saveLocalDraft("job", draftFile, true);
    expect(await openLabelFile("job")).toMatchObject({ source: "server", file: { session_id: "SERVER" }, serverFile: null });
  });

  it("opens an unsaved draft first and offers the server copy", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(200, serverFile)));
    saveLocalDraft("job", draftFile, false);
    const opened = await openLabelFile("job");
    expect(opened).toMatchObject({ source: "draft", file: { session_id: "DRAFT" }, serverFile: { session_id: "SERVER" } });
    expect(opened.savedAt).toBeInstanceOf(Date);
  });

  it("falls back to the local draft while the server is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("Failed to fetch"))));
    saveLocalDraft("job", draftFile, true);
    expect(await openLabelFile("job")).toMatchObject({
      source: "draft",
      file: { session_id: "DRAFT" },
      serverError: "The API server is unavailable; the label file stays in this browser as a draft.",
    });
  });

  it("starts empty when neither exists", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json(404, { detail: { code: "annotations_not_found" } })));
    expect(await openLabelFile("job")).toEqual({ file: null, source: "empty", savedAt: null, serverFile: null, serverError: null });
  });

  it("marks a draft as synced after a successful save", () => {
    saveLocalDraft("job", draftFile, true);
    expect(loadLocalDraft("job")?.synced).toBe(true);
    saveLocalDraft("job", draftFile);
    expect(loadLocalDraft("job")?.synced).toBe(false);
  });
});
