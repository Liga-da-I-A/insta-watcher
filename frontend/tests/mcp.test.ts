import { describe, expect, it } from "vitest";
import { MCP_CLIENTS, TOKEN_PLACEHOLDER, clientSetup, mcpUrl } from "@/lib/mcp";

const URL_ = "https://insta.exemplo.com.br/mcp";
const TOKEN = "a".repeat(64);

describe("mcpUrl", () => {
  it("prefers the API's public address", () => {
    expect(mcpUrl(URL_, "https://painel.vercel.app")).toBe(URL_);
  });
  it("falls back to the dashboard origin in the local mode", () => {
    expect(mcpUrl(null, "http://localhost:8080/")).toBe("http://localhost:8080/mcp");
  });
});

describe("clientSetup", () => {
  it("uses a placeholder until the token is revealed", () => {
    for (const client of MCP_CLIENTS) {
      const text = clientSetup(client, URL_, null);
      expect(text).toContain(TOKEN_PLACEHOLDER);
      expect(text).toContain(URL_);
    }
  });
  it("puts the revealed token in every setup", () => {
    for (const client of MCP_CLIENTS) {
      expect(clientSetup(client, URL_, TOKEN)).toContain(TOKEN);
    }
  });
  it("writes valid JSON for the JSON clients", () => {
    const desktop = JSON.parse(clientSetup("claude-desktop", URL_, TOKEN));
    expect(desktop.mcpServers["insta-watcher"].env.IW_MCP_AUTH).toBe(`Bearer ${TOKEN}`);
    const cursor = JSON.parse(clientSetup("cursor", URL_, TOKEN));
    expect(cursor.mcpServers["insta-watcher"].headers.Authorization).toBe(`Bearer ${TOKEN}`);
  });
  it("starts the Claude Code line with a space, out of the shell history", () => {
    expect(clientSetup("claude-code", URL_, TOKEN).startsWith(" claude mcp add")).toBe(true);
  });
});
