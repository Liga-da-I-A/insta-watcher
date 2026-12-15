// "Connect with Apify" and "Connect with OpenRouter", browser side. The API registers the
// client, builds the authorize URL and exchanges the code; this server keeps the state and the
// PKCE verifier in an httpOnly cookie, so the callback only accepts a login that started here,
// in this browser, and a stolen code is useless without the verifier.

import { NextResponse } from "next/server";
import { publicOrigin, statesMatch } from "@/lib/instagram-login";

const production = process.env.NODE_ENV === "production";

export const PROVIDERS = ["apify", "openrouter"] as const;
export type Provider = (typeof PROVIDERS)[number];

export function parseProvider(value: unknown): Provider | null {
  return typeof value === "string" && (PROVIDERS as readonly string[]).includes(value)
    ? (value as Provider)
    : null;
}

// Where the browser may be sent: only each provider's own login page.
export const AUTHORIZE_PREFIX: Record<Provider, string> = {
  apify: "https://console.apify.com/authorize/oauth?",
  openrouter: "https://openrouter.ai/auth?",
};

export function callbackPath(provider: Provider): string {
  return `/api/integrations/${provider}/callback`;
}

/** The return address sent to the provider, from the address the browser used. */
export function integrationRedirectUri(
  provider: Provider,
  host: string | null | undefined,
): string | null {
  const origin = publicOrigin(host);
  return origin ? `${origin}${callbackPath(provider)}` : null;
}

// "__Host-" needs Secure and path "/", like the session cookie.
export function loginCookie(provider: Provider): string {
  return production ? `__Host-iw_${provider}_login` : `iw_${provider}_login`;
}

export const loginCookieOptions = {
  httpOnly: true,
  secure: production,
  sameSite: "lax" as const, // the callback is a top-level GET coming from the provider
  path: "/",
  maxAge: 10 * 60,
};

function base64url(bytes: Uint8Array): string {
  return Buffer.from(bytes).toString("base64url");
}

/** A fresh state, PKCE verifier and its S256 challenge (RFC 7636). */
export async function newLogin(): Promise<{ state: string; verifier: string; challenge: string }> {
  const state = base64url(crypto.getRandomValues(new Uint8Array(32)));
  const verifier = base64url(crypto.getRandomValues(new Uint8Array(48)));
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
  return { state, verifier, challenge: base64url(new Uint8Array(digest)) };
}

/** The cookie holds "state.verifier"; both are base64url, so the dot is unambiguous. */
export function packLogin(state: string, verifier: string): string {
  return `${state}.${verifier}`;
}

export function unpackLogin(value: string | undefined): { state: string; verifier: string } | null {
  if (!value) return null;
  const [state, verifier, extra] = value.split(".");
  if (!state || !verifier || extra !== undefined) return null;
  return { state, verifier };
}

/**
 * Whether the callback belongs to the login started here. Apify echoes the state; OpenRouter
 * does not, so there the verifier in the cookie is the proof (the code is bound to it).
 */
export function callbackMatches(
  provider: Provider,
  login: { state: string } | null,
  receivedState: string | null,
): boolean {
  if (!login) return false;
  return provider === "openrouter" ? true : statesMatch(login.state, receivedState);
}

export const INTEGRATION_RESULTS = ["connected", "denied", "expired", "refused", "unavailable"] as const;
export type IntegrationResult = (typeof INTEGRATION_RESULTS)[number];

export function parseIntegrationResult(
  value: unknown,
): { provider: Provider; result: IntegrationResult } | null {
  if (typeof value !== "string") return null;
  const [provider, result] = value.split(":");
  const p = parseProvider(provider);
  if (!p || !(INTEGRATION_RESULTS as readonly string[]).includes(result ?? "")) return null;
  return { provider: p, result: result as IntegrationResult };
}

/** Back to the settings page with the outcome. A relative Location keeps the browser's origin. */
export function backToSettingsWith(provider: Provider, result: IntegrationResult): NextResponse {
  const response = new NextResponse(null, {
    status: 303,
    headers: {
      Location: `/settings?integration=${provider}:${result}#integrations`,
      "Cache-Control": "no-store",
    },
  });
  return response;
}
