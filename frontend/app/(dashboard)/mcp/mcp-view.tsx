"use client";

import { useEffect, useState, type ReactNode } from "react";
import useSWR from "swr";
import { Button, Card, Notice, PageHeader } from "@/components/ui";
import { ApiCallError } from "@/lib/api-error";
import { browserApi, unwrap } from "@/lib/api.client";
import { MCP_CLIENTS, clientSetup, mcpUrl, type McpClient } from "@/lib/mcp";
import { messages } from "@/lib/messages";

const t = messages.mcp;

function Section({ title, children }: { title: string; children: ReactNode }) {
  const id = `s-${title}`;
  return (
    <Card className="p-5">
      <section aria-labelledby={id}>
        <h2 id={id} className="text-base font-bold">
          {title}
        </h2>
        <div className="mt-3 space-y-3">{children}</div>
      </section>
    </Card>
  );
}

function CopyButton({ text, label }: { text: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const id = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(id);
  }, [copied]);
  return (
    <Button
      variant="ghost"
      onClick={async () => {
        await navigator.clipboard.writeText(text);
        setCopied(true);
      }}
    >
      {copied ? t.copied : (label ?? t.copy)}
    </Button>
  );
}

export function McpView() {
  const info = useSWR("mcp", () => unwrap(browserApi.GET("/api/v1/mcp")));
  const [token, setToken] = useState<string | null>(null);
  const [shown, setShown] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [client, setClient] = useState<McpClient>("claude-code");

  async function reveal() {
    setBusy(true);
    setError(null);
    try {
      const out = await unwrap(browserApi.POST("/api/v1/mcp/token"));
      setToken(out.token);
      setShown(true);
    } catch (e) {
      setError(e instanceof ApiCallError ? e.message : messages.common.loadFailed);
    } finally {
      setBusy(false);
    }
  }

  if (info.error) {
    return (
      <>
        <PageHeader title={t.title} />
        <Notice kind="error">{messages.common.loadFailed}</Notice>
      </>
    );
  }
  if (!info.data) {
    return (
      <>
        <PageHeader title={t.title} />
        <p className="text-muted">{messages.common.loading}</p>
      </>
    );
  }
  if (!info.data.enabled) {
    return (
      <>
        <PageHeader title={t.title} />
        <div className="max-w-3xl space-y-4">
          <p className="text-muted">{t.intro}</p>
          <Card className="p-5"><p className="text-wait">{t.off}</p></Card>
        </div>
      </>
    );
  }

  // Only reached in the browser: the data comes from SWR, which does not run on the server.
  const url = mcpUrl(info.data.url, typeof window === "undefined" ? "" : window.location.origin);
  const setup = clientSetup(client, url, token);

  return (
    <>
      <PageHeader title={t.title} />
      <div className="max-w-3xl space-y-4">
        <p className="text-muted">{t.intro}</p>
        {error ? <Notice kind="error">{error}</Notice> : null}

        <Section title={t.address.title}>
          <div className="flex flex-wrap items-center gap-2">
            <code className="break-all rounded bg-surface-2 px-2 py-1 text-fg">{url}</code>
            <CopyButton text={url} />
          </div>
          {info.data.url ? null : <p className="text-sm text-muted">{t.address.local}</p>}
        </Section>

        <Section title={t.token.title}>
          <p className="text-muted">{t.token.body}</p>
          {token ? (
            <div className="flex flex-wrap items-center gap-2">
              <code className="break-all rounded bg-surface-2 px-2 py-1 text-fg">
                {shown ? token : "•".repeat(32)}
              </code>
              <Button variant="ghost" onClick={() => setShown((s) => !s)}>
                {shown ? t.token.hide : t.token.show}
              </Button>
              <CopyButton text={token} />
            </div>
          ) : (
            <Button variant="primary" disabled={busy} onClick={reveal}>
              {busy ? t.token.revealing : t.token.reveal}
            </Button>
          )}
          <p className="text-sm text-muted">{t.token.warning}</p>
        </Section>

        <Section title={t.setup.title}>
          <div role="tablist" aria-label={t.setup.title} className="flex flex-wrap gap-2">
            {MCP_CLIENTS.map((c) => (
              <Button
                key={c}
                role="tab"
                aria-selected={client === c}
                variant={client === c ? "primary" : "secondary"}
                onClick={() => setClient(c)}
              >
                {t.clients[c].name}
              </Button>
            ))}
          </div>
          <p className="text-muted">{t.clients[client].how}</p>
          <pre className="overflow-x-auto rounded bg-surface-2 p-3 text-sm text-fg">
            <code>{setup}</code>
          </pre>
          <div className="flex flex-wrap items-center gap-2">
            <CopyButton text={setup.replace(/^ /, "")} label={t.setup.copy} />
            {token ? null : <span className="text-sm text-muted">{t.setup.placeholder}</span>}
          </div>
          <p className="text-sm text-muted">{t.clients[client].after}</p>
        </Section>

        <Section title={t.try.title}>
          <ul className="list-disc space-y-1 pl-5">
            {t.try.prompts.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
          <p className="text-sm text-muted">{t.try.limits}</p>
        </Section>
      </div>
    </>
  );
}
