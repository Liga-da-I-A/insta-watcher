import { headers } from "next/headers";
import { requireSession } from "@/lib/dal";
import { parseConnectResult, redirectUriFor } from "@/lib/instagram-login";
import { parseIntegrationResult } from "@/lib/integration-login";
import { SettingsView } from "./settings-view";

type Props = {
  searchParams: Promise<{ instagram?: string | string[]; integration?: string | string[] }>;
};

export default async function SettingsPage({ searchParams }: Props) {
  await requireSession();
  const params = await searchParams;
  const result = parseConnectResult(params.instagram);
  const integration = parseIntegrationResult(params.integration);
  const redirectUri = redirectUriFor((await headers()).get("host"));
  return (
    <SettingsView
      connectResult={result}
      integrationResult={integration}
      redirectUri={redirectUri}
    />
  );
}
