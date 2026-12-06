/** Turns a failed fetch into text that names the HTTP status and the server's own message. */

export interface ApiFailure {
  /** HTTP status, or null when no response arrived. */
  status: number | null;
  message: string;
}

const MAX_MESSAGE = 300;

function clip(text: string): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > MAX_MESSAGE ? `${flat.slice(0, MAX_MESSAGE)}…` : flat;
}

function messageFromBody(body: unknown): string | null {
  if (typeof body === "string") return body.trim() ? clip(body) : null;
  if (!body || typeof body !== "object") return null;
  const record = body as Record<string, unknown>;
  for (const key of ["detail", "error", "message"]) {
    const value = record[key];
    if (typeof value === "string" && value.trim()) return clip(value);
    if (value && typeof value === "object") return clip(JSON.stringify(value));
  }
  return null;
}

/** Reads a response body once. Returns the parsed JSON when it parses, otherwise the raw text. */
export async function readBody(response: Response): Promise<unknown> {
  const text = await response.text();
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

export function failureFromResponse(response: Response, body: unknown, fallback: string): ApiFailure {
  return {
    status: response.status,
    message: messageFromBody(body) ?? (response.statusText ? clip(response.statusText) : fallback),
  };
}

export function failureFromError(error: unknown): ApiFailure {
  const message = error instanceof Error && error.message ? clip(error.message) : "The request did not complete.";
  return { status: null, message };
}

export function describeFailure(failure: ApiFailure): string {
  return failure.status == null ? `Network error: ${failure.message}` : `HTTP ${failure.status}: ${failure.message}`;
}
