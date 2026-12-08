import type { Metadata } from "next";
import { cookies } from "next/headers";
import { messages } from "@/lib/messages";
import { THEME_COOKIE, parseTheme, themeAttribute } from "@/lib/theme";
import "./globals.css";

// No web font: the type is the system stack of the Liga platform (globals.css, --font-sans),
// so nothing is downloaded and the CSP keeps font-src 'self'.

export const metadata: Metadata = {
  title: messages.appName,
  robots: { index: false, follow: false },
};

// Every page carries a per-request CSP nonce (proxy.ts), so none can be prerendered.
export const dynamic = "force-dynamic";

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // The theme comes from a cookie, so the server paints the right one from the first byte.
  const theme = parseTheme((await cookies()).get(THEME_COOKIE)?.value);
  return (
    <html lang="pt-BR" data-theme={themeAttribute(theme)}>
      <body className="min-h-screen antialiased">{children}</body>
    </html>
  );
}
