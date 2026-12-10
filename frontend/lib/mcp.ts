// Ready-to-paste setups for the MCP page. Pure, so each client's format has a test.

export const TOKEN_PLACEHOLDER = "COLE_O_TOKEN_AQUI";

export type McpClient = "claude-code" | "claude-desktop" | "cursor" | "codex";
export const MCP_CLIENTS: readonly McpClient[] = ["claude-code", "claude-desktop", "cursor", "codex"];

/** The API's PUBLIC_URL/mcp, or, without it (local mode), the dashboard's own origin. */
export function mcpUrl(apiUrl: string | null | undefined, origin: string): string {
  if (apiUrl) return apiUrl;
  return `${origin.replace(/\/+$/, "")}/mcp`;
}

export function clientSetup(client: McpClient, url: string, token: string | null): string {
  const value = token ?? TOKEN_PLACEHOLDER;
  switch (client) {
    case "claude-code":
      // Leading space: kept out of the shell history where HISTCONTROL=ignorespace.
      return ` claude mcp add --transport http --scope user insta-watcher ${url} --header "Authorization: Bearer ${value}"`;
    case "claude-desktop":
      return JSON.stringify(
        {
          mcpServers: {
            "insta-watcher": {
              command: "npx",
              args: ["-y", "mcp-remote", url, "--header", "Authorization:${IW_MCP_AUTH}"],
              env: { IW_MCP_AUTH: `Bearer ${value}` },
            },
          },
        },
        null,
        2,
      );
    case "cursor":
      return JSON.stringify(
        {
          mcpServers: {
            "insta-watcher": { url, headers: { Authorization: `Bearer ${value}` } },
          },
        },
        null,
        2,
      );
    case "codex":
      return [
        "# ~/.codex/config.toml",
        "[mcp_servers.insta-watcher]",
        `url = "${url}"`,
        'bearer_token_env_var = "IW_MCP_TOKEN"',
        "",
        "# e, no terminal (ou nas variáveis de ambiente do sistema):",
        `# export IW_MCP_TOKEN=${value}`,
      ].join("\n");
  }
}
