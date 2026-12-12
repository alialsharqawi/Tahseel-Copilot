import type { Metadata } from "next";
import type { ReactNode } from "react";

import { AuthProvider } from "./components/auth-provider";
import { dictionaries } from "./i18n/dictionaries";
import { LocaleProvider } from "./i18n/locale-provider";
import "./globals.css";

export const metadata: Metadata = {
  title: dictionaries.en["document.title"],
};

export default function RootLayout({
  children,
}: Readonly<{
  children: ReactNode;
}>) {
  return (
    <html lang="en" dir="ltr">
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link
          rel="preconnect"
          href="https://fonts.gstatic.com"
          crossOrigin="anonymous"
        />
        <link
          href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans+Arabic:wght@400;500;600;700&family=Inter:wght@400;500;600;700&display=swap"
          rel="stylesheet"
        />
      </head>
      <body>
        <LocaleProvider>
          <AuthProvider>{children}</AuthProvider>
        </LocaleProvider>
      </body>
    </html>
  );
}