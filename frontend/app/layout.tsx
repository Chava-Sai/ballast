import type { Metadata } from "next";
import { Barlow, Barlow_Condensed, Instrument_Serif } from "next/font/google";
import "./globals.css";

// Barlow 400/500/600 for the interface, Instrument Serif for display headlines, Barlow Condensed 700
// for the split-flap lettering only. Code and labels use the system monospace.
const barlow = Barlow({ variable: "--font-barlow", subsets: ["latin"], weight: ["400", "500", "600"] });
const condensed = Barlow_Condensed({ variable: "--font-condensed", subsets: ["latin"], weight: ["700"] });
const instrument = Instrument_Serif({ variable: "--font-instrument", subsets: ["latin"], weight: ["400"] });

export const metadata: Metadata = {
  title: "Ballast · Self-healing reliability for LLM apps",
  description:
    "A quota-aware LLM gateway, grounded answers checked claim by claim, and a control loop that rolls back, reroutes and repairs on its own.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${barlow.variable} ${condensed.variable} ${instrument.variable} h-full`}>
      <body className="min-h-full">{children}</body>
    </html>
  );
}
