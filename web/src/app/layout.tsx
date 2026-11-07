import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { ClerkProvider } from "@clerk/nextjs";
import Providers from "@/components/Providers";
import { themeScript } from "@/lib/themeScript";
import "@/styles/tokens.css";
import "@/styles/styles.css";
import "@/styles/tailwind.css";

// The reference's single static title, kept on every route (index.html).
export const metadata: Metadata = { title: "Tessera | Story analysis" };

// Newsroom's light ground, and only for the frames before the theme script runs: it
// rewrites the tag from whatever --paper resolved to, because a per-account override
// cannot be expressed as media-scoped metas (#75).
export const viewport: Viewport = { width: "device-width", initialScale: 1, themeColor: "#faf8f4" };

// The three faces per theme DESIGN.md §4 assigns — eight families, one request: the
// browser fetches only the woff2 of a family it actually renders, so a reader in one
// theme does not pay for the other two. Same URL as the reference's index.html.
const FONTS_HREF =
  "https://fonts.googleapis.com/css2?family=Archivo:wght@400..700&family=Bricolage+Grotesque:opsz,wght@12..96,400..800&family=DM+Mono:wght@400;500&family=DM+Sans:opsz,wght@9..40,400..700&family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600;700&family=Instrument+Serif&family=Spline+Sans+Mono:wght@400;500&display=swap";

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    // data-theme="newsroom" is the signed-out theme every reader paints until the script
    // below reads the stored role. suppressHydrationWarning: that script changes
    // data-theme and class before React hydrates, on purpose.
    <html lang="en" data-theme="newsroom" suppressHydrationWarning>
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="" />
        <link rel="stylesheet" href={FONTS_HREF} />
        {/* Inline, in <head> after the stylesheets, so it runs before the first paint and
            can read --paper. */}
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        <ClerkProvider>
          <Providers>{children}</Providers>
        </ClerkProvider>
      </body>
    </html>
  );
}
