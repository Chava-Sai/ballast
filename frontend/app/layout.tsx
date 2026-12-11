import { Analytics } from "@vercel/analytics/next";
import type { Metadata } from "next";
import { Barlow_Condensed, Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

// Geist (variable) for the interface and headlines, Geist Mono for labels, data and code, and
// Barlow Condensed 700 for the split-flap lettering only.
const geist = Geist({ variable: "--font-geist", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });
const condensed = Barlow_Condensed({ variable: "--font-condensed", subsets: ["latin"], weight: ["700"] });

export const metadata: Metadata = {
  title: "Ballast · Self-healing reliability for LLM apps",
  description:
    "A quota-aware LLM gateway, grounded answers checked claim by claim, and a control loop that rolls back, reroutes and repairs on its own.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${geist.variable} ${geistMono.variable} ${condensed.variable} h-full`}>
      <body className="min-h-full">
        {children}
        {/* Vercel Web Analytics: cookie-free page views and unique visitors, no personal data stored */}
        <Analytics />
      </body>
    </html>
  );
}
