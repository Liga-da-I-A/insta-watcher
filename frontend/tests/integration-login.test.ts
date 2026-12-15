import { createHash } from "node:crypto";
import { NextRequest } from "next/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { GET as callback } from "@/app/api/integrations/[provider]/callback/route";
import { GET as connect } from "@/app/api/integrations/[provider]/connect/route";
import {
  integrationRedirectUri,
  loginCookie,
  newLogin,
  packLogin,
  parseIntegrationResult,
  unpackLogin,
} from "@/lib/integration-login";
import { SESSION_COOKIE, createSessionToken } from "@/lib/session";
import { setupTestEnv } from "./setup";

setupTestEnv();

const HOST = "insta.example.test";
const STATE = "A".repeat(43);
const VERIFIER = "V".repeat(64);
const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => vi.unstubAllGlobals());

async function request(path: string, cookies: Record<string, string> = {}, session = true) {
  const jar = { ...cookies };
  if (session) jar[SESSION_COOKIE] = await createSessionToken();
  const cookie = Object.entries(jar)
    .map(([k, v]) => `${k}=${v}`)
    .join("; ");
  return new NextRequest(`https://${HOST}${path}`, { headers: { host: HOST, cookie } });
}

const ctx = (provider: string) => ({ params: Promise.resolve({ provider }) });
const location = (response: Response) => response.headers.get("location");

describe("helpers", () => {
  it("makes a real S256 challenge of the verifier", async () => {
    const login = await newLogin();
    expect(login.verifier).toMatch(/^[A-Za-z0-9_-]{43,128}$/);
    const expected = createHash("sha256").update(login.verifier).digest("base64url");
    expect(login.challenge).toBe(expected);
    expect(login.challenge).toHaveLength(43);
  });

  it("packs and unpacks the login cookie", () => {
    expect(unpackLogin(packLogin(STATE, VERIFIER))).toEqual({ state: STATE, verifier: VERIFIER });
    expect(unpackLogin("a.b.c")).toBeNull();
    expect(unpackLogin("only")).toBeNull();
    expect(unpackLogin(undefined)).toBeNull();
  });

  it("builds the return address per provider", () => {
    expect(integrationRedirectUri("apify", HOST)).toBe(
      `https://${HOST}/api/integrations/apify/callback`,
    );
    expect(integrationRedirectUri("openrouter", "localhost:8080")).toBe(
      "http://localhost:8080/api/integrations/openrouter/callback",
    );
  });

  it("only accepts known results from the URL", () => {
    expect(parseIntegrationResult("apify:connected")).toEqual({
      provider: "apify",
      result: "connected",
    });
    expect(parseIntegrationResult("evil:connected")).toBeNull();
    expect(parseIntegrationResult("apify:<script>")).toBeNull();
  });
});

describe("connect route", () => {
  it("refuses an unknown provider", async () => {
    const response = await connect(await request("/api/integrations/x/connect"), ctx("x"));
    expect(response.status).toBe(404);
  });

  it("sends a challenge, never the verifier, and keeps both secrets in a cookie", async () => {
    fetchMock.mockImplementation(async () =>
      Response.json({ authorize_url: "https://console.apify.com/authorize/oauth?client_id=c" }),
    );
    const response = await connect(await request("/api/integrations/apify/connect"), ctx("apify"));
    expect(response.status).toBe(303);
    expect(location(response)).toMatch(/^https:\/\/console\.apify\.com\/authorize\/oauth\?/);
    const sent = JSON.parse(String(fetchMock.mock.calls[0]![1].body)) as Record<string, string>;
    expect(sent.redirect_uri).toBe(`https://${HOST}/api/integrations/apify/callback`);
    const cookie = response.headers.get("set-cookie") ?? "";
    expect(cookie).toContain(`${loginCookie("apify")}=`);
    expect(cookie.toLowerCase()).toContain("httponly");
    const login = unpackLogin(decodeURIComponent(cookie.split(";")[0]!.split("=")[1]!));
    expect(login?.state).toBe(sent.state);
    expect(createHash("sha256").update(login!.verifier).digest("base64url")).toBe(
      sent.code_challenge,
    );
    expect(JSON.stringify(sent)).not.toContain(login!.verifier);
  });

  it("never redirects anywhere but the provider's login page", async () => {
    fetchMock.mockImplementation(async () =>
      Response.json({ authorize_url: "https://evil.example/auth?" }),
    );
    const response = await connect(
      await request("/api/integrations/openrouter/connect"),
      ctx("openrouter"),
    );
    expect(location(response)).toBe("/settings?integration=openrouter:unavailable#integrations");
  });
});

describe("callback route", () => {
  const cookies = (provider: "apify" | "openrouter") => ({
    [loginCookie(provider)]: packLogin(STATE, VERIFIER),
  });

  it("refuses a callback without the login cookie", async () => {
    const response = await callback(
      await request("/api/integrations/apify/callback?code=x&state=" + STATE),
      ctx("apify"),
    );
    expect(location(response)).toBe("/settings?integration=apify:expired#integrations");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("refuses an Apify callback with another state", async () => {
    const response = await callback(
      await request("/api/integrations/apify/callback?code=x&state=" + "B".repeat(43), cookies("apify")),
      ctx("apify"),
    );
    expect(location(response)).toBe("/settings?integration=apify:expired#integrations");
  });

  it("exchanges the code with the verifier and drops the cookie", async () => {
    fetchMock.mockImplementation(async () => Response.json({ connected: true }));
    const response = await callback(
      await request("/api/integrations/openrouter/callback?code=abc", cookies("openrouter")),
      ctx("openrouter"),
    );
    expect(location(response)).toBe("/settings?integration=openrouter:connected#integrations");
    const sent = JSON.parse(String(fetchMock.mock.calls[0]![1].body)) as Record<string, string>;
    expect(sent).toEqual({
      redirect_uri: `https://${HOST}/api/integrations/openrouter/callback`,
      code: "abc",
      code_verifier: VERIFIER,
    });
    expect(response.headers.get("set-cookie")).toMatch(/Max-Age=0/i);
  });

  it("reports a refused login", async () => {
    fetchMock.mockImplementation(async () => Response.json({}, { status: 422 }));
    const response = await callback(
      await request("/api/integrations/apify/callback?code=x&state=" + STATE, cookies("apify")),
      ctx("apify"),
    );
    expect(location(response)).toBe("/settings?integration=apify:refused#integrations");
  });
});
