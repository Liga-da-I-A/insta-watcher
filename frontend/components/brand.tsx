import { EyeIcon } from "@/components/icons";
import { TitleDot } from "@/components/ui";
import { messages } from "@/lib/messages";

/** The wordmark in the Liga style: heavy, tight, and the jade dot at the end. */
export function Brand() {
  return (
    <div className="flex items-center gap-2.5 px-1">
      <span className="grid size-8 place-items-center rounded-lg bg-accent text-accent-fg">
        <EyeIcon size={18} />
      </span>
      <span className="text-lg leading-none font-extrabold tracking-[-0.06em]">
        {messages.appName}
        <TitleDot />
      </span>
    </div>
  );
}
