import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Ringwell",
  description: "Talk to an AI receptionist for a made-up business.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body className="min-h-dvh bg-page font-sans text-ink antialiased">{children}</body>
    </html>
  );
}
