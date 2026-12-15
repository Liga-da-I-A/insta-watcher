import type { NextRequest } from "next/server";
import { NextResponse } from "next/server";
import { backendFetch } from "@/lib/backend";
import {
  AUTHORIZE_PREFIX,
  backToSettingsWith,
  integrationRedirectUri,
  loginCookie,
  loginCookieOptions,
  newLogin,
  packLogin,
  parseProvider,
} from "@/lib/integration-login";
import { SESSION_COOKIE, isValidSessionToken } from "@/lib/session";

type Context = { params: Promise<{ provider: string }> };

/** "Connect with Apify / OpenRouter": opens the provider's login with a fresh state and PKCE. */
export async function GET(request: NextRequest, context: Context): Promise<Response> {
  if (!(await isValidSessionToken(request.cookies.get(SESSION_COOKIE)?.value))) {
    return new Response(null, { status: 303, headers: { Location: "/login" } });
  }
  const provider = parseProvider((await context.params).provider);
  if (!provider) return new Response(null, { status: 404 });
  const redirectUri = integrationRedirectUri(provider, request.headers.get("host"));
  if (!redirectUri) return backToSettingsWith(provider, "unavailable");

  const login = await newLogin();
  let authorizeUrl: string;
  try {
    const upstream = await backendFetch(`/api/v1/integrations/${provider}/login/start`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        redirect_uri: redirectUri,
        state: login.state,
        code_challenge: login.challenge,
      }),
    });
    if (!upstream.ok) return backToSettingsWith(provider, "unavailable");
    authorizeUrl = String(((await upstream.json()) as { authorize_url?: unknown }).authorize_url);
  } catch {
    return backToSettingsWith(provider, "unavailable");
  }
  // Only ever send the browser to the provider's own login page.
  if (!authorizeUrl.startsWith(AUTHORIZE_PREFIX[provider])) {
    return backToSettingsWith(provider, "unavailable");
  }

  const response = NextResponse.redirect(authorizeUrl, 303);
  response.headers.set("Cache-Control", "no-store");
  response.cookies.set(loginCookie(provider), packLogin(login.state, login.verifier), loginCookieOptions);
  return response;
}
