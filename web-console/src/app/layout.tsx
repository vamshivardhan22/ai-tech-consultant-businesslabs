import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AI Tech Consultant | BusinessLabs Capstone",
  description:
    "Unified AI Tech Consultant Console: Knowledge Brain (Python), Inbox Agent (TypeScript), and Meeting-to-Scope (Python).",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
