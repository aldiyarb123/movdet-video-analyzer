// Shared HTTP helpers for the API modules. Screens never call fetch directly.

export type ApiErrorKind = "network" | "http" | "invalid_response";

/** Error raised by every API function. */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  /** Structured backend code, e.g. DIP-58 503 `detail.code` ("model_not_found"). */
  readonly code: string | null;

  constructor(kind: ApiErrorKind, message: string, status: number | null = null, code: string | null = null) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
    this.code = code;
  }
}

export const API_BASE_URL = "/api";

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/**
 * Read FastAPI's `detail` in its shapes: a string (400/404/409/422),
 * `{code, message}` (DIP-58 503), `{code, errors: [...]}` (DIP-68 422
 * invalid_label_file) or a list of validation errors (422 for JSON bodies).
 */
export function parseErrorDetail(detail: unknown): { message: string | null; code: string | null } {
  if (typeof detail === "string") return { message: detail, code: null };
  if (isRecord(detail) && !Array.isArray(detail)) {
    const errors = Array.isArray(detail.errors) ? detail.errors.filter((e): e is string => typeof e === "string") : [];
    const message =
      typeof detail.message === "string" ? detail.message : errors.length ? errors.join("; ") : null;
    const code = typeof detail.code === "string" ? detail.code : null;
    return { message, code };
  }
  if (Array.isArray(detail)) {
    const parts = detail
      .filter(isRecord)
      .map((item) => {
        const loc = Array.isArray(item.loc) ? item.loc.filter((p) => p !== "body").join(".") : "";
        const msg = typeof item.msg === "string" ? item.msg : "invalid value";
        return loc ? `${loc}: ${msg}` : msg;
      });
    return { message: parts.length ? `Invalid request: ${parts.join("; ")}` : null, code: null };
  }
  return { message: null, code: null };
}

export async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, init);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError("network", "Cannot connect to the API server. Check that the backend is running.");
  }

  if (!response.ok) {
    let message = `Request failed (HTTP ${response.status}).`;
    let code: string | null = null;
    try {
      const data: unknown = await response.json();
      if (isRecord(data) && "detail" in data) {
        const parsed = parseErrorDetail(data.detail);
        if (parsed.message) message = parsed.message;
        code = parsed.code;
      }
    } catch {
      // Keep the HTTP status message if the body is not JSON.
    }
    throw new ApiError("http", message, response.status, code);
  }
  return response;
}

export async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    throw new ApiError("invalid_response", "API returned a response that is not JSON.");
  }
}

export function postJson(path: string, body: unknown): Promise<Response> {
  return request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function patchJson(path: string, body: unknown): Promise<Response> {
  return request(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
