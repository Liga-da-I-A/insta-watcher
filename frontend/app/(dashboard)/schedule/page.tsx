import { requireSession } from "@/lib/dal";
import { onVercel } from "@/lib/env";
import { ScheduleView } from "./schedule-view";

export default async function SchedulePage() {
  await requireSession();
  // On Vercel a video cannot pass through the dashboard (body limit of the function).
  return <ScheduleView videoUploads={!onVercel()} />;
}
