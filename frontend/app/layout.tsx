import type { Metadata } from "next";
import { Barlow, Barlow_Condensed } from "next/font/google";
import "./globals.css";

// Four font files: Barlow 400/500/600 for the interface and headlines, Barlow Condensed 700 for
// the split-flap lettering only. Code uses the system monospace.
const barlow = Barlow({ variable: "--font-barlow", subsets: ["latin"], weight: ["400", "500", "600"] });
const condensed = Barlow_Condensed({ variable: "--font-condensed", subsets: ["latin"], weight: ["700"] });

export const metadata: Metadata = {
  title: "Ballast · Self-healing reliability for LLM apps",
  description:
    "A quota-aware LLM gateway, grounded answers checked claim by claim, and a control loop that rolls back, reroutes and repairs on its own.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${barlow.variable} ${condensed.variable} h-full`}>
      <body className="min-h-full">{children}</body>
    </html>
  );
}
