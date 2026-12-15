"use client";

import { useState, type FormEvent } from "react";
import useSWR from "swr";
import { Button, Card, Field, Notice, buttonClass, inputClass } from "@/components/ui";
import { ApiCallError } from "@/lib/api-error";
import { browserApi, unwrap } from "@/lib/api.client";
import type { components } from "@/lib/api-types";
import { relativeTime } from "@/lib/format";
import type { IntegrationResult, Provider } from "@/lib/integration-login";
import { messages } from "@/lib/messages";

const t = messages.settings.integrations;
type Integration = components["schemas"]["IntegrationOut"];
type Flash = { kind: "ok" | "error"; text: string } | null;

function sourceText(item: Integration): string {
  if (!item.connected) return t.off;
  const who = item.label ? t.as(item.label) : "";
  const when = item.connected_at ? ` ${relativeTime(item.connected_at)}` : "";
  if (item.source === "env") return t.fromEnv;
  return `${item.source === "login" ? t.byLogin : t.byPaste}${who}${when}.`;
}

function ProviderCard({
  provider,
  item,
  onChange,
}: {
  provider: Provider;
  item: Integration;
  onChange: () => Promise<unknown>;
}) {
  const p = t.providers[provider];
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState<"paste" | "disconnect" | null>(null);
  const [flash, setFlash] = useState<Flash>(null);
  const inDashboard = item.connected && item.source !== "env";

  async function run(name: "paste" | "disconnect", work: () => Promise<string>) {
    setBusy(name);
    setFlash(null);
    try {
      setFlash({ kind: "ok", text: await work() });
      await onChange();
    } catch (e) {
      setFlash({
        kind: "error",
        text: e instanceof ApiCallError ? e.message : messages.common.loadFailed,
      });
    } finally {
      setBusy(null);
    }
  }

  function paste(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = key.trim();
    return run("paste", async () => {
      await unwrap(
        browserApi.PUT("/api/v1/integrations/{provider}/key", {
          params: { path: { provider } },
          body: { key: value },
        }),
      );
      setKey("");
      return t.pasted;
    });
  }

  return (
    <div className="space-y-3 rounded-lg border border-line p-4">
      <div>
        <h3 className="font-bold">{p.name}</h3>
        <p className="text-sm text-muted">{p.use}</p>
      </div>
      <p className={item.connected ? "" : "text-muted"}>{sourceText(item)}</p>
      {flash ? <Notice kind={flash.kind}>{flash.text}</Notice> : null}
      <div className="flex flex-wrap gap-2">
        <a href={`/api/integrations/${provider}/connect`} className={buttonClass("primary")}>
          {item.connected ? p.again : p.connect}
        </a>
        {inDashboard ? (
          <Button
            variant="ghost"
            disabled={busy !== null}
            onClick={() =>
              run("disconnect", async () => {
                await unwrap(
                  browserApi.DELETE("/api/v1/integrations/{provider}", {
                    params: { path: { provider } },
                  }),
                );
                return t.disconnected;
              })
            }
          >
            {busy === "disconnect" ? t.disconnecting : t.disconnect}
          </Button>
        ) : null}
      </div>
      <details className="text-sm">
        <summary className="cursor-pointer text-muted">{t.pasteInstead}</summary>
        <form onSubmit={paste} className="mt-3 space-y-3">
          <Field label={p.keyLabel} hint={p.keyHint}>
            {(props) => (
              <input
                {...props}
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={key}
                onChange={(e) => setKey(e.target.value)}
                className={inputClass}
              />
            )}
          </Field>
          <Button type="submit" disabled={busy !== null || key.trim().length < 10}>
            {busy === "paste" ? t.checking : t.save}
          </Button>
        </form>
      </details>
    </div>
  );
}

export function IntegrationsSection({
  result,
}: {
  result: { provider: Provider; result: IntegrationResult } | null;
}) {
  const list = useSWR("integrations", () => unwrap(browserApi.GET("/api/v1/integrations")));
  const outcome = result
    ? {
        kind: result.result === "connected" ? ("ok" as const) : ("error" as const),
        text: t.result[result.result](t.providers[result.provider].name),
      }
    : null;

  return (
    <Card className="p-5">
      <section id="integrations" aria-labelledby="s-integrations">
        <h2 id="s-integrations" className="text-base font-bold">
          {t.title}
        </h2>
        <div className="mt-3 space-y-3">
          <p className="text-muted">{t.body}</p>
          {outcome ? <Notice kind={outcome.kind}>{outcome.text}</Notice> : null}
          {list.data ? (
            <>
              <ProviderCard provider="apify" item={list.data.apify} onChange={list.mutate} />
              <ProviderCard
                provider="openrouter"
                item={list.data.openrouter}
                onChange={list.mutate}
              />
            </>
          ) : list.error ? (
            <p role="alert" className="text-fail">
              {messages.common.loadFailed}
            </p>
          ) : (
            <p className="text-muted">{messages.common.loading}</p>
          )}
        </div>
      </section>
    </Card>
  );
}
