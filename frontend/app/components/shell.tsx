"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";

import { useAuth } from "./auth-provider";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";
import { getNavigationForRole, type Role } from "../navigation";
import { LanguageSwitcher } from "./language-switcher";
import { NavIcon } from "./ui/icons";

const roleLabelKeys: Record<Role, TranslationKey> = {
  owner: "auth.role.owner" as TranslationKey,
  finance_manager: "auth.role.finance_manager" as TranslationKey,
  collector: "auth.role.collector" as TranslationKey,
};

type ShellProps = {
  role: Role;
  title: TranslationKey;
  subtitle?: TranslationKey;
  children: ReactNode;
};

function initialsFromName(name: string | undefined): string {
  if (!name || !name.trim()) {
    return "TC";
  }
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 1) {
    return parts[0].slice(0, 2).toUpperCase();
  }
  return `${parts[0][0] ?? ""}${parts[parts.length - 1][0] ?? ""}`.toUpperCase();
}

export function Shell({ role, title, subtitle, children }: ShellProps) {
  const router = useRouter();
  const { locale, t } = useLocale();
  const {
    user,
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
          <div className="shell-brand-lockup">
            <div className="shell-brand-mark" aria-hidden="true">
              <svg
                width="19"
                height="19"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <path d="M4 7h16" />
                <path d="M4 12h10" />
                <path d="M4 17h7" />
                <circle cx="17.5" cy="15.5" r="3.5" />
              </svg>
            </div>
            <div className="shell-logo">
              {t("brand")}
              <span className="shell-logo-sub">
                {t("dashboard.logoSubtitle")}
              </span>
            </div>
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
                  <NavIcon href={item.href} />
                  <span>{t(item.label)}</span>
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
          <div className="shell-top-heading">
            <h1>{t(title)}</h1>
            {subtitle && (
              <p className="shell-top-subtitle">{t(subtitle)}</p>
            )}
          </div>
          <div className="shell-chips">
            <LanguageSwitcher />
            <div className="shell-user-card" title={user?.email ?? undefined}>
              <span className="shell-user-avatar" aria-hidden="true">
                {initialsFromName(user?.name)}
              </span>
              <div className="shell-user-meta">
                {user?.name && (
                  <span className="shell-user-name">{user.name}</span>
                )}
                <span className="shell-user-role">
                  {t("dashboard.roleChip")} {t(roleLabelKeys[role])}
                </span>
              </div>
            </div>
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
