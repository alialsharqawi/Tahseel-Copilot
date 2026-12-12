"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { useAuth } from "../components/auth-provider";
import { Shell } from "../components/shell";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";

export function CustomerPageFrame({
  title,
  subtitle,
  children,
  authRequiredMessage = "customers.authRequired",
}: {
  title: TranslationKey;
  subtitle?: TranslationKey;
  children: ReactNode;
  authRequiredMessage?: TranslationKey;
}) {
  const { status, user, refreshSession } = useAuth();
  const { t } = useLocale();

  if (status === "loading") {
    return (
      <section className="dashboard-message" role="status" aria-live="polite">
        {t("auth.session.loading")}
      </section>
    );
  }

  if (status === "error") {
    return (
      <section className="dashboard-message">
        <p role="alert">{t("auth.session.error")}</p>
        <button type="button" onClick={() => void refreshSession()}>
          {t("auth.session.retry")}
        </button>
      </section>
    );
  }

  if (status === "unauthenticated" || !user) {
    return (
      <section className="dashboard-message">
        <p>{t(authRequiredMessage)}</p>
        <Link href="/">{t("customers.signIn")}</Link>
      </section>
    );
  }

  return (
    <Shell role={user.role} title={title} subtitle={subtitle}>
      {children}
    </Shell>
  );
}
