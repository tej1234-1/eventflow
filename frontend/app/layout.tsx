import type { Metadata } from "next";
import "./globals.css";
export const metadata: Metadata = {title:"EventFlow — Workflow Studio",description:"Design, run and monitor durable event-driven workflows."};
export default function RootLayout({children}:{children:React.ReactNode}) { return <html lang="en"><body>{children}</body></html>; }
