import { useCallback, useEffect, useState } from "react";

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}
export async function api<T = any>(
  path: string,
  method = "GET",
  body?: unknown,
  key?: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(
    path.startsWith("/health/") ? path : "/api/v1" + path,
    {
      method,
      credentials: "same-origin",
      signal,
      headers: {
        Accept: "application/json",
        ...(method !== "GET"
          ? { "Content-Type": "application/json", "X-Media-Client": "web" }
          : {}),
        ...(key ? { "Idempotency-Key": key } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    },
  );
  if (response.status === 204) return undefined as T;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401)
      window.dispatchEvent(new Event("media:unauthorized"));
    throw new ApiError(
      response.status,
      data.error?.code ?? "request_failed",
      data.error?.message ?? "The request could not be completed.",
    );
  }
  return data as T;
}
export function useQuery<T = any>(
  path: string | null,
  interval = 0,
  settled?: (data: T) => boolean,
) {
  const [revision, setRevision] = useState(0);
  const key = path + ":" + revision;
  const [result, setResult] = useState<{
    key: string;
    data: T | null;
    error: Error | null;
  }>({ key: "", data: null, error: null });
  const refresh = useCallback(() => setRevision((x) => x + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    if (!path) return;
    let pending = false;
    let finished = false;
    const run = () => {
      if (pending) return;
      pending = true;
      return api<T>(path, "GET", undefined, undefined, controller.signal)
        .then((value) => {
          if (!controller.signal.aborted) {
            setResult({ key, data: value, error: null });
            finished = settled?.(value) ?? false;
          }
        })
        .catch((e) => {
          if (!controller.signal.aborted)
            setResult({ key, data: null, error: e });
        })
        .finally(() => {
          pending = false;
        });
    };
    void run();
    const timer = interval
      ? window.setInterval(() => {
          if (!finished && document.visibilityState === "visible") void run();
        }, interval)
      : undefined;
    return () => {
      controller.abort();
      if (timer) window.clearInterval(timer);
    };
  }, [path, key, interval, settled]);
  return {
    data: path && result.key === key ? result.data : null,
    error: path && result.key === key ? result.error : null,
    loading: !!path && result.key !== key,
    refresh,
  };
}
export const label = (value: unknown) =>
  String(value ?? "—").replaceAll("_", " ");
export const bytes = (n: number) =>
  n >= 1073741824
    ? (n / 1073741824).toFixed(1) + " GB"
    : n >= 1048576
      ? (n / 1048576).toFixed(1) + " MB"
      : (n / 1024).toFixed(0) + " KB";
export const date = (value?: string) =>
  value
    ? new Date(value).toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "—";

export interface Profile {
  id: string;
  owner_id: string;
  name: string;
  version: number;
  anime_audio_language: string;
  audio_language: string;
  subtitle_language: string | null;
}
export interface Title {
  poster_url?: string | null;
  group_path?: string;
  seasons?: number;
  providers?: string[];
  id: string;
  source_release_id?: number | null;
  name: string;
  kind: string;
  format: string;
  year: number | null;
  episodes: number;
  downloaded: number;
  completed: number;
  saved: boolean;
  watched: boolean;
}
export interface MediaVersion {
  transfer_id: string;
  container: string;
  size_bytes: number;
  audio: {
    language?: string;
    group?: { name: string; group_id: string };
    kind?: string;
  };
  resolution: string | number;
  duration_seconds: number;
  playable: boolean;
  unavailable_reason?: string;
}
export interface Episode {
  id: string;
  number: number;
  name: string | null;
  part_id: string;
  part_name: string;
  season: number;
  versions: MediaVersion[];
  position_ms: number;
  completed: boolean;
}
export interface TitleDetail {
  id: string;
  name: string;
  kind: string;
  format: string;
  year: number | null;
  owner: boolean;
  watched: boolean;
  preference: { version: number; saved: boolean; watched: boolean };
  episodes: Episode[];
  next_offset: number | null;
}
