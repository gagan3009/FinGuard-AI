import type {
  Alert,
  AlertSummary,
  AuditEvent,
  BaselineResponse,
  BaselineSystem,
  Case,
  Decision,
  DevTokenResponse,
  DispositionAction,
  Principal,
  ReportFormat,
  Scorecard,
  SystemStatus,
  TimingMode,
  TimingName,
  VerificationResult,
} from "./types";

/** What the caller was doing, so an error can say what did NOT happen. */
export type ErrorContext = "general" | "decision" | "timing" | "case" | "report";

export function formatDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // FastAPI request-validation errors arrive as a list of {loc, msg}.
    return detail
      .map((item: unknown) => {
        if (item && typeof item === "object" && "msg" in item) {
          const { loc, msg } = item as { loc?: unknown; msg: unknown };
          const field = Array.isArray(loc) ? loc.filter((p) => p !== "body").join(".") : "";
          return field ? `${field}: ${String(msg)}` : String(msg);
        }
        return String(item);
      })
      .join("; ");
  }
  if (detail === null || detail === undefined) return "";
  return JSON.stringify(detail);
}

export function describeApiError(
  status: number,
  detail: string,
  context: ErrorContext = "general",
): string {
  const server = detail ? ` Server said: ${detail}` : "";
  switch (status) {
    case 0:
      return "Cannot reach the FinGuard API. Check that the server is running, then try again.";
    case 401:
      return "Your session is missing or has expired. Sign in again.";
    case 403:
      return `Not permitted: ${detail || "your role cannot perform this action."}`;
    case 404:
      return `Not found: ${detail || "the requested item does not exist."}`;
    case 409:
      return context === "decision"
        ? `This case was already decided, or it was changed by another writer. Your decision was not recorded. Reload the case to see its current state.${server}`
        : `This case was already decided, or it was changed by another writer. Reload the case to see its current state.${server}`;
    case 422:
      return `The request was rejected as invalid: ${detail || "check the values and try again."}`;
    case 503:
      return context === "decision"
        ? "A required store (the audit log or the case store) is unavailable, so the decision was NOT recorded. Nothing was changed. Try again once it is back."
        : "A required store (the audit log or the case store) is unavailable, so the action was NOT recorded. Nothing was changed. Try again shortly.";
    default:
      return status >= 500
        ? `The server reported an error (${status}).${server}`
        : `The request failed (${status}).${server}`;
  }
}

/** Failure of an API call. `message` is user-facing; `detail` is the server's own text. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly context: ErrorContext;

  constructor(status: number, detail = "", context: ErrorContext = "general") {
    super(describeApiError(status, detail, context));
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.context = context;
  }
}

let authToken: string | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function setAuthToken(token: string | null): void {
  authToken = token;
}

export function getAuthToken(): string | null {
  return authToken;
}

/** Called when a request made with a token comes back 401, so the app can drop the session. */
export function setUnauthorizedHandler(handler: (() => void) | null): void {
  unauthorizedHandler = handler;
}

interface RequestOptions {
  method?: "GET" | "POST";
  body?: unknown;
  query?: Record<string, string | undefined>;
  context?: ErrorContext;
  signal?: AbortSignal;
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

async function readDetail(response: Response): Promise<string> {
  let text = "";
  try {
    text = await response.text();
  } catch {
    return "";
  }
  if (!text) return "";
  try {
    const parsed: unknown = JSON.parse(text);
    if (parsed && typeof parsed === "object" && "detail" in parsed) {
      return formatDetail((parsed as { detail: unknown }).detail);
    }
  } catch {
    // A non-JSON body (for example a proxy error page) is not shown to the user.
  }
  return "";
}

function buildUrl(path: string, query?: Record<string, string | undefined>): string {
  if (!query) return path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== "") params.set(key, value);
  }
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

async function send(path: string, options: RequestOptions = {}): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = authToken;
  if (token) headers.Authorization = `Bearer ${token}`;
  let body: string | undefined;
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.query), {
      method: options.method ?? "GET",
      headers,
      body,
      signal: options.signal,
      cache: "no-store",
    });
  } catch (cause) {
    if (isAbort(cause)) throw cause;
    throw new ApiError(0, "", options.context);
  }
  if (!response.ok) {
    const detail = await readDetail(response);
    if (response.status === 401 && token && unauthorizedHandler) unauthorizedHandler();
    throw new ApiError(response.status, detail, options.context);
  }
  return response;
}

async function json<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await send(path, options);
  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError(response.status, "The server returned a response that is not valid JSON.");
  }
}

const enc = encodeURIComponent;

export const api = {
  health: (signal?: AbortSignal) => json<SystemStatus>("/health", { signal }),
  status: (signal?: AbortSignal) => json<SystemStatus>("/api/status", { signal }),
  devUsers: (signal?: AbortSignal) => json<Principal[]>("/api/auth/dev-users", { signal }),
  devToken: (user: string) =>
    json<DevTokenResponse>("/api/auth/dev-token", { method: "POST", body: { user } }),
  me: (signal?: AbortSignal) => json<Principal>("/api/me", { signal }),

  alerts: (signal?: AbortSignal) => json<AlertSummary[]>("/api/alerts", { signal }),
  alert: (alertId: string, signal?: AbortSignal) =>
    json<Alert>(`/api/alerts/${enc(alertId)}`, { signal }),

  /** Creates the case for an alert, or returns it. A failed case is re-investigated. */
  createCase: (alertId: string, signal?: AbortSignal) =>
    json<Case>("/api/cases", {
      method: "POST",
      body: { alert_id: alertId },
      context: "case",
      signal,
    }),
  getCase: (caseId: string, signal?: AbortSignal) =>
    json<Case>(`/api/cases/${enc(caseId)}`, { signal }),

  decide: (caseId: string, action: DispositionAction, rationale: string) =>
    json<Decision>(`/api/cases/${enc(caseId)}/decision`, {
      method: "POST",
      body: { action, rationale: rationale.trim() },
      context: "decision",
    }),

  recordTiming: async (caseId: string, name: TimingName, mode: TimingMode): Promise<void> => {
    await send(`/api/cases/${enc(caseId)}/timing`, {
      method: "POST",
      body: { name, mode },
      context: "timing",
    });
  },

  caseAudit: (caseId: string, signal?: AbortSignal) =>
    json<AuditEvent[]>(`/api/cases/${enc(caseId)}/audit`, { signal }),
  verifyAudit: (signal?: AbortSignal) => json<VerificationResult>("/api/audit/verify", { signal }),

  /** The report as text. A plain link cannot carry the bearer header, so it is fetched. */
  report: async (caseId: string, format: ReportFormat): Promise<string> => {
    const response = await send(`/api/cases/${enc(caseId)}/report`, {
      query: { format },
      context: "report",
    });
    return response.text();
  },

  baseline: (
    system: BaselineSystem,
    params: { accountId?: string; query?: string },
    signal?: AbortSignal,
  ) =>
    json<BaselineResponse>(`/api/baseline/${enc(system)}`, {
      query: { account_id: params.accountId, q: params.query },
      signal,
    }),

  scorecard: (signal?: AbortSignal) => json<Scorecard>("/api/scorecard", { signal }),
};

export type Api = typeof api;
