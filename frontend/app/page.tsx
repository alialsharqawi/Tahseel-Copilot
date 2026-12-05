"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";

import { useAuth } from "./components/auth-provider";
import { LanguageSwitcher } from "./components/language-switcher";
import { useLocale } from "./i18n/locale-provider";

export default function Home() {
  const router = useRouter();
  const { locale, t } = useLocale();
  const { status, user, login, refreshSession } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [tenantId, setTenantId] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [loginError, setLoginError] = useState(false);

  useEffect(() => {
    if (status === "authenticated" && user) {
      router.replace(user.role === "collector" ? "/queue" : "/dashboard");
    }
  }, [router, status, user]);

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

        {status === "authenticated" && (
          <section className="auth-panel" role="status" aria-live="polite">
            <p>{t("auth.session.redirecting")}</p>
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

      </main>
    </>
  );
}
