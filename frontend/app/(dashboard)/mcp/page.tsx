import { requireSession } from "@/lib/dal";
import { McpView } from "./mcp-view";

export default async function McpPage() {
  await requireSession();
  return <McpView />;
}
