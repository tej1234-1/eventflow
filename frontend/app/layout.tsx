import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL("https://eventflow-tej.onrender.com"),
  title: "EventFlow — Workflow Studio",
  description: "Design, run and monitor durable event-driven workflows with EventFlow. Build visual automations, route events, and inspect execution history.",
  alternates: { canonical: "/" },
  verification: { google: "Gj6sqjYpH8AWfCiy-Jgr0iLP6wWIMWqBZlhUXGXxWJ0" },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body>{children}</body></html>;
}
