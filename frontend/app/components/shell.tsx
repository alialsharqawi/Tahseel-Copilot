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
  const {
    logout,
    sessionExpired = false,
    dismissSessionExpired,
  } = useAuth();
  const pathname = usePathname();
  const items = getNavigationForRole(role);
  const [isSigningOut, setIsSigningOut] = useState(false);
  const [logoutError, setLogoutError] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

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
      <a href="#main-content" className="skip-link">
        {t("navigation.skipToContent")}
      </a>
      <aside className="shell-sidebar">
        <div className="shell-sidebar-header">
          <div className="shell-logo">
            {t("brand")}
            <span className="shell-logo-sub">{t("dashboard.logoSubtitle")}</span>
          </div>
          <button
            type="button"
            className="shell-menu-toggle"
            aria-expanded={mobileNavOpen}
            aria-controls="shell-primary-nav"
            aria-label={t(
              mobileNavOpen ? "navigation.closeMenu" : "navigation.openMenu",
            )}
            onClick={() => setMobileNavOpen((open) => !open)}
          >
            <span aria-hidden="true">{mobileNavOpen ? "✕" : "☰"}</span>
            <span>{t("navigation.menu")}</span>
          </button>
        </div>
        <nav
          id="shell-primary-nav"
          className={`shell-nav${mobileNavOpen ? " is-open" : ""}`}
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
                  onClick={() => setMobileNavOpen(false)}
                >
                  {t(item.label)}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </aside>
      <main
        id="main-content"
        tabIndex={-1}
        className="shell-main"
        lang={locale}
        dir={locale === "ar" ? "rtl" : "ltr"}
      >
        <header className="shell-top">
          <h1>{t(title)}</h1>
          <div className="shell-chips">
            <span className="shell-chip">
              {t("dashboard.roleChip")} {t(roleLabelKeys[role])}
            </span>
            <div className="shell-account-actions">
              <button
                type="button"
                className="btn-ghost shell-action-pill"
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
        {sessionExpired && (
          <div className="shell-session-banner" role="alert">
            <p>{t("auth.session.expiredNotice")}</p>
            <div className="shell-session-banner-actions">
              <Link href="/" target="_blank" rel="noopener noreferrer">
                {t("auth.session.signInNewTab")}
              </Link>
              {dismissSessionExpired && (
                <button
                  type="button"
                  className="shell-banner-dismiss"
                  onClick={dismissSessionExpired}
                >
                  {t("auth.session.dismiss")}
                </button>
              )}
            </div>
          </div>
        )}
        <div className="shell-content">{children}</div>
      </main>
    </div>
  );
}
