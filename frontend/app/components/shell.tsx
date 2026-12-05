"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";

import { useAuth } from "./auth-provider";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";
import { getNavigationForRole, type Role } from "../navigation";
import { LanguageSwitcher } from "./language-switcher";

const roleLabelKeys: Record<Role, TranslationKey> = {
  owner: "auth.role.owner" as TranslationKey,
  finance_manager: "auth.role.finance_manager" as TranslationKey,
  collector: "auth.role.collector" as TranslationKey,
};

type ShellProps = {
  role: Role;
  title: TranslationKey;
  children: ReactNode;
};

export function Shell({ role, title, children }: ShellProps) {
  const router = useRouter();
  const { locale, t } = useLocale();
  const { logout } = useAuth();
  const pathname = usePathname();
  const items = getNavigationForRole(role);
  const [isSigningOut, setIsSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState(false);

  async function handleSignOut() {
    setLogoutError(false);
    setIsSigningOut(true);

    try {
      await logout();
      router.replace("/");
    } catch {
      setLogoutError(true);
    } finally {
      setIsSigningOut(false);
    }
  }

  return (
    <div
      className="app-shell"
      lang={locale}
      dir={locale === "ar" ? "rtl" : "ltr"}
    >
      <aside className="shell-sidebar">
        <div className="shell-logo">
          {t("brand")}
          <span className="shell-logo-sub">{t("dashboard.logoSubtitle")}</span>
        </div>
        <nav
          className="shell-nav"
          aria-label={t("navigation.primary")}
        >
          <ul>
            {items.map((item) => (
              <li key={item.href}>
                <Link
                  href={item.href}
                  aria-current={
                    pathname === item.href ||
                    pathname?.startsWith(`${item.href}/`)
                      ? "page"
                      : undefined
                  }
                >
                  {t(item.label)}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </aside>
      <main className="shell-main" lang={locale} dir={locale === "ar" ? "rtl" : "ltr"}>
        <header className="shell-top">
          <h1>{t(title)}</h1>
          <div className="shell-chips">
            <span className="shell-chip">
              {t("dashboard.roleChip")} {t(roleLabelKeys[role])}
            </span>
            <div className="shell-account-actions">
              <button
                type="button"
                disabled={isSigningOut}
                onClick={() => void handleSignOut()}
              >
                {t(isSigningOut ? "auth.logout.submitting" : "auth.logout")}
              </button>
              {logoutError && (
                <p className="shell-logout-error" role="alert">
                  {t("auth.logout.error")}
                </p>
              )}
            </div>
            <LanguageSwitcher />
          </div>
        </header>
        <div className="shell-content">{children}</div>
      </main>
    </div>
  );
}
