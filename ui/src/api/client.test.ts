import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, describeApiError, formatDetail, setAuthToken, setUnauthorizedHandler } from "./client";

function respond(status: number, body: unknown) {
  return new Response(typeof body === "string" ? body : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  setAuthToken(null);
  setUnauthorizedHandler(null);
});

describe("describeApiError", () => {
  it("says a decision was not recorded when the audit store is down", () => {
    expect(describeApiError(503, "", "decision")).toMatch(/NOT recorded/);
  });

  it("explains a conflict without claiming the decision went through", () => {
    expect(describeApiError(409, "", "decision")).toMatch(/was not recorded/);
  });

  it("explains an unreachable server", () => {
    expect(describeApiError(0, "")).toMatch(/Cannot reach the FinGuard API/);
  });
});

describe("formatDetail", () => {
  it("flattens FastAPI validation errors into readable text", () => {
    const detail = [{ loc: ["body", "rationale"], msg: "String should have at least 1 character" }];
    expect(formatDetail(detail)).toBe("rationale: String should have at least 1 character");
  });
});

describe("api", () => {
  it("sends the bearer token and reads JSON", async () => {
    const fetchMock = vi.fn().mockResolvedValue(respond(200, [{ alert: { alert_id: "A" } }]));
    vi.stubGlobal("fetch", fetchMock);
    setAuthToken("tok");
    await expect(api.alerts()).resolves.toHaveLength(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/alerts");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok");
  });

  it("drops the session when a request made with a token is rejected", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(respond(401, { detail: "expired" })));
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    setAuthToken("stale");
    await expect(api.me()).rejects.toMatchObject({ status: 401 });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("reports a network failure as an unreachable API, not as a decision", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const error = await api.decide("CASE-1", "close", "a long enough rationale").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(0);
  });

  it("trims the rationale it sends", async () => {
    const fetchMock = vi.fn().mockResolvedValue(respond(200, { decision_id: "D" }));
    vi.stubGlobal("fetch", fetchMock);
    await api.decide("CASE-1", "close", "  padded rationale text  ");
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    expect(JSON.parse(init.body as string)).toEqual({ action: "close", rationale: "padded rationale text" });
  });
});
