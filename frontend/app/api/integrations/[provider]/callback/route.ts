import type { NextRequest } from "next/server";
import { backendFetch } from "@/lib/backend";
import {
  type IntegrationResult,
  backToSettingsWith,
  callbackMatches,
  integrationRedirectUri,
  loginCookie,
  loginCookieOptions,
  parseProvider,
  unpackLogin,
} from "@/lib/integration-login";
import { SESSION_COOKIE, isValidSessionToken } from "@/lib/session";

type Context = { params: Promise<{ provider: string }> };

/** Where Apify / OpenRouter send the browser back, with ?code (and Apify's ?state), or ?error. */
export async function GET(request: NextRequest, context: Context): Promise<Response> {
  if (!(await isValidSessionToken(request.cookies.get(SESSION_COOKIE)?.value))) {
    return new Response(null, { status: 303, headers: { Location: "/login" } });
  }
  const provider = parseProvider((await context.params).provider);
  if (!provider) return new Response(null, { status: 404 });
  const params = request.nextUrl.searchParams;
  const login = unpackLogin(request.cookies.get(loginCookie(provider))?.value);

  const finish = (result: IntegrationResult) => {
    const response = backToSettingsWith(provider, result);
    // The login is single use: drop the cookie whatever happened.
    response.cookies.set(loginCookie(provider), "", { ...loginCookieOptions, maxAge: 0 });
    return response;
  };

  if (!login || !callbackMatches(provider, login, params.get("state"))) return finish("expired");
  if (params.get("error")) return finish("denied");
  const code = params.get("code");
  if (!code) return finish("expired");
  const redirectUri = integrationRedirectUri(provider, request.headers.get("host"));
  if (!redirectUri) return finish("unavailable");

  try {
    const upstream = await backendFetch(`/api/v1/integrations/${provider}/login/exchange`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ redirect_uri: redirectUri, code, code_verifier: login.verifier }),
    });
    if (upstream.status === 422) return finish("refused");
    if (!upstream.ok) return finish("unavailable");
    return finish("connected");
  } catch {
    return finish("unavailable");
  }
}
