"use client";

import { useState, type FormEvent } from "react";

import { useAuth } from "./components/auth-provider";
import { LanguageSwitcher } from "./components/language-switcher";
import { RoleNavigation } from "./components/role-navigation";
import { useLocale } from "./i18n/locale-provider";

const roleLabelKeys = {
  owner: "auth.role.owner",
  finance_manager: "auth.role.finance_manager",
  collector: "auth.role.collector",
} as const;

export default function Home() {
  const { locale, t } = useLocale();
  const { status, user, login, logout, refreshSession } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [tenantId, setTenantId] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [isSigningOut, setIsSigningOut] = useState(false);
  const [loginError, setLoginError] = useState(false);
  const [logoutError, setLogoutError] = useState(false);

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoginError(false);
    setIsSubmitting(true);

    try {
      await login({ email, password, tenant_id: tenantId.trim() || undefined });
    } catch {
      setLoginError(true);
    } finally {
      setIsSubmitting(false);
    }
  }

  async function handleLogout() {
    setLogoutError(false);
    setIsSigningOut(true);

    try {
      await logout();
    } catch {
      setLogoutError(true);
    } finally {
      setIsSigningOut(false);
    }
  }

  return (
    <>
      <header className="app-header">
        <p className="brand">{t("brand")}</p>
        <LanguageSwitcher />
      </header>
      <main
        className="auth-main"
        lang={locale}
        dir={locale === "ar" ? "rtl" : "ltr"}
      >
        {status === "loading" && (
          <section className="auth-panel" role="status" aria-live="polite">
            <p>{t("auth.session.loading")}</p>
          </section>
        )}

        {status === "error" && (
          <section className="auth-panel">
            <p role="alert">{t("auth.session.error")}</p>
            <button type="button" onClick={() => void refreshSession()}>
              {t("auth.session.retry")}
            </button>
          </section>
        )}

        {status === "unauthenticated" && (
          <section className="auth-panel auth-login-panel">
            <div className="auth-intro">
              <h1>{t("auth.login.title")}</h1>
              <p>{t("auth.login.description")}</p>
            </div>
            <div className="auth-form-panel">
              <form
                className="auth-form"
                onSubmit={handleLogin}
                aria-busy={isSubmitting}
              >
                <label htmlFor="login-email">{t("auth.login.email")}</label>
                <input
                  autoComplete="email"
                  id="login-email"
                  name="email"
                  onChange={(event) => setEmail(event.target.value)}
                  required
                  type="email"
                  value={email}
                />
                <label htmlFor="login-password">{t("auth.login.password")}</label>
                <input
                  autoComplete="current-password"
                  id="login-password"
                  name="password"
                  onChange={(event) => setPassword(event.target.value)}
                  required
                  type="password"
                  value={password}
                />
                <label htmlFor="login-tenant-id">{t("auth.login.tenantId")}</label>
                <input
                  autoComplete="off"
                  id="login-tenant-id"
                  name="tenant_id"
                  onChange={(event) => setTenantId(event.target.value)}
                  type="text"
                  value={tenantId}
                />
                {loginError && <p role="alert">{t("auth.login.error")}</p>}
                <button type="submit" disabled={isSubmitting}>
                  {t(isSubmitting ? "auth.login.submitting" : "auth.login.submit")}
                </button>
              </form>
            </div>
          </section>
        )}

        {status === "authenticated" && user && (
          <section className="account-panel">
            <div className="account-heading">
              <div>
                <h1>{t("auth.account.title")}</h1>
                <p className="account-name">{user.name}</p>
                <p>{user.email}</p>
                <p>
                  <span>{t("auth.account.role")}: </span>
                  {t(roleLabelKeys[user.role])}
                </p>
              </div>
              <button
                type="button"
                disabled={isSigningOut}
                onClick={() => void handleLogout()}
              >
                {t(isSigningOut ? "auth.logout.submitting" : "auth.logout")}
              </button>
            </div>
            {logoutError && <p role="alert">{t("auth.logout.error")}</p>}
            <RoleNavigation role={user.role} />
          </section>
        )}
      </main>
    </>
  );
}
