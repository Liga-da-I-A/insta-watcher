import type { NextRequest } from "next/server";
import { NextResponse } from "next/server";
import { backendFetch } from "@/lib/backend";
import {
  OAUTH_STATE_COOKIE,
  apiErrorMessage,
  backToSettings,
  newState,
  redirectUriFor,
  resultFromApi,
  stateCookieOptions,
} from "@/lib/instagram-login";
import { SESSION_COOKIE, isValidSessionToken } from "@/lib/session";

// Instagram Login (older apps) or Unified Login (Facebook Login for Business, new apps).
const AUTHORIZE_PREFIXES = [
  "https://www.instagram.com/oauth/authorize?",
  "https://www.facebook.com/dialog/oauth?",
];

/** "Connect with Instagram": opens Instagram's login with a fresh state tied to this browser. */
export async function GET(request: NextRequest): Promise<Response> {
  if (!(await isValidSessionToken(request.cookies.get(SESSION_COOKIE)?.value))) {
    return new Response(null, { status: 303, headers: { Location: "/login" } });
  }
  const redirectUri = redirectUriFor(request.headers.get("host"));
  if (!redirectUri) return backToSettings("unavailable");

  const state = newState();
  let authorizeUrl: string;
  try {
    const upstream = await backendFetch("/api/v1/account/oauth/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ redirect_uri: redirectUri, state }),
    });
    if (!upstream.ok) {
      return backToSettings(resultFromApi(upstream.status, await apiErrorMessage(upstream)));
    }
    authorizeUrl = String(((await upstream.json()) as { authorize_url?: unknown }).authorize_url);
  } catch {
    return backToSettings("unavailable");
  }
  // Only ever send the browser to Meta's own login pages.
  if (!AUTHORIZE_PREFIXES.some((prefix) => authorizeUrl.startsWith(prefix))) {
    return backToSettings("unavailable");
  }

  const response = NextResponse.redirect(authorizeUrl, 303);
  response.headers.set("Cache-Control", "no-store");
  response.cookies.set(OAUTH_STATE_COOKIE, state, stateCookieOptions);
  return response;
}
