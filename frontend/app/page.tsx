"use client";

import { useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";

import { AuthLoginError, useAuth } from "./components/auth-provider";
import { LanguageSwitcher } from "./components/language-switcher";
import type { TranslationKey } from "./i18n/dictionaries";
import { useLocale } from "./i18n/locale-provider";

const highlightKeys: readonly TranslationKey[] = [
  "auth.login.highlight1",
  "auth.login.highlight2",
  "auth.login.highlight3",
];

function loginErrorKey(error: unknown): TranslationKey {
  if (error instanceof AuthLoginError) {
    if (error.status === 409) {
      return "auth.login.error.multiTenant";
    }
    if (error.status === 403) {
      return "auth.login.error.origin";
    }
    if (
      error.status === 502 ||
      error.status === 503 ||
      error.status === null
    ) {
      return "auth.login.error.unavailable";
    }
  }
  return "auth.login.error";
}

function BrandMark() {
  return (
    <svg
      aria-hidden="true"
      className="auth-brand-mark"
      fill="none"
      height="28"
      viewBox="0 0 28 28"
      width="28"
    >
      <rect fill="#0f1f33" height="28" rx="7" width="28" />
      <rect
        fill="#38bdf8"
        height="3.2"
        rx="1.6"
        width="14"
        x="7"
        y="7.5"
      />
      <rect fill="#e2ecf7" height="3.2" rx="1.6" width="11" x="7" y="13.2" />
      <rect fill="#7dd3fc" height="3.2" rx="1.6" width="7.5" x="7" y="18.9" />
    </svg>
  );
}

export default function Home() {
  const router = useRouter();
  const { locale, t } = useLocale();
  const { status, user, login, refreshSession } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [tenantId, setTenantId] = useState("");
  const [showAdvancedTenant, setShowAdvancedTenant] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [loginError, setLoginError] = useState<TranslationKey | null>(null);

  useEffect(() => {
    if (status === "authenticated" && user) {
      router.replace(user.role === "collector" ? "/queue" : "/dashboard");
    }
  }, [router, status, user]);

  async function handleLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoginError(null);
    setIsSubmitting(true);

    try {
      await login({ email, password, tenant_id: tenantId.trim() || undefined });
    } catch (error) {
      const nextError = loginErrorKey(error);
      setLoginError(nextError);
      if (nextError === "auth.login.error.multiTenant") {
        setShowAdvancedTenant(true);
      }
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <>
      <header className="app-header auth-header">
        <div className="auth-brand-lockup">
          <BrandMark />
          <p className="brand">{t("brand")}</p>
        </div>
        <LanguageSwitcher />
      </header>
      <main
        className="auth-main"
        lang={locale}
        dir={locale === "ar" ? "rtl" : "ltr"}
      >
        {status === "loading" && (
          <section
            className="auth-panel auth-status-panel"
            role="status"
            aria-live="polite"
          >
            <p>{t("auth.session.loading")}</p>
          </section>
        )}

        {status === "authenticated" && (
          <section
            className="auth-panel auth-status-panel"
            role="status"
            aria-live="polite"
          >
            <p>{t("auth.session.redirecting")}</p>
          </section>
        )}

        {status === "error" && (
          <section className="auth-panel auth-status-panel">
            <p className="auth-error-alert" role="alert">
              {t("auth.session.error")}
            </p>
            <button
              type="button"
              className="btn-primary"
              onClick={() => void refreshSession()}
            >
              {t("auth.session.retry")}
            </button>
          </section>
        )}

        {status === "unauthenticated" && (
          <section className="auth-panel auth-login-panel">
            <div className="auth-intro">
              <svg
                aria-hidden="true"
                className="auth-intro-pattern"
                fill="none"
                viewBox="0 0 220 220"
              >
                <rect
                  height="160"
                  rx="24"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  width="160"
                  x="30"
                  y="30"
                />
                <rect
                  height="110"
                  rx="16"
                  stroke="#38bdf8"
                  strokeWidth="1.5"
                  width="110"
                  x="55"
                  y="55"
                />
                <line
                  stroke="currentColor"
                  strokeWidth="1.5"
                  x1="78"
                  x2="142"
                  y1="95"
                  y2="95"
                />
                <line
                  stroke="currentColor"
                  strokeWidth="1.5"
                  x1="78"
                  x2="128"
                  y1="115"
                  y2="115"
                />
                <line
                  stroke="#38bdf8"
                  strokeWidth="1.5"
                  x1="78"
                  x2="112"
                  y1="135"
                  y2="135"
                />
              </svg>
              <div className="auth-intro-top">
                <span className="auth-brand-caption">
                  {t("dashboard.logoSubtitle")}
                </span>
                <h1>{t("auth.login.title")}</h1>
                <p className="auth-intro-lead">{t("auth.login.description")}</p>
              </div>
              <ul className="auth-highlights">
                {highlightKeys.map((key) => (
                  <li key={key} className="auth-highlight-item">
                    <span className="auth-highlight-icon" aria-hidden="true">
                      <svg
                        fill="none"
                        height="14"
                        viewBox="0 0 16 16"
                        width="14"
                      >
                        <path
                          d="M3.5 8.2L6.5 11.2L12.5 5"
                          stroke="currentColor"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          strokeWidth="2"
                        />
                      </svg>
                    </span>
                    <span>{t(key)}</span>
                  </li>
                ))}
              </ul>
              <p className="auth-role-notice">{t("auth.login.roleNotice")}</p>
            </div>
            <div className="auth-form-panel">
              <div className="auth-form-header">
                <h2>{t("auth.login.formTitle")}</h2>
              </div>
              <form
                className="auth-form"
                onSubmit={handleLogin}
                aria-busy={isSubmitting}
              >
                <div className="auth-field">
                  <label htmlFor="login-email">{t("auth.login.email")}</label>
                  <input
                    autoComplete="email"
                    id="login-email"
                    name="email"
                    onChange={(event) => setEmail(event.target.value)}
                    placeholder={t("auth.login.emailPlaceholder")}
                    required
                    type="email"
                    value={email}
                  />
                </div>
                <div className="auth-field">
                  <label htmlFor="login-password">
                    {t("auth.login.password")}
                  </label>
                  <div className="auth-password-wrap">
                    <input
                      autoComplete="current-password"
                      id="login-password"
                      name="password"
                      onChange={(event) => setPassword(event.target.value)}
                      placeholder={t("auth.login.passwordPlaceholder")}
                      required
                      type={showPassword ? "text" : "password"}
                      value={password}
                    />
                    <button
                      aria-label={t(
                        showPassword
                          ? "auth.login.hidePasswordLabel"
                          : "auth.login.showPasswordLabel",
                      )}
                      aria-pressed={showPassword}
                      className="auth-password-toggle"
                      onClick={() => setShowPassword((prev) => !prev)}
                      type="button"
                    >
                      {t(
                        showPassword
                          ? "auth.login.hidePassword"
                          : "auth.login.showPassword",
                      )}
                    </button>
                  </div>
                </div>
                <details
                  className="auth-advanced"
                  open={
                    showAdvancedTenant ||
                    tenantId.trim().length > 0 ||
                    loginError === "auth.login.error.multiTenant"
                  }
                  onToggle={(event) =>
                    setShowAdvancedTenant(event.currentTarget.open)
                  }
                >
                  <summary className="auth-advanced-summary">
                    {t("auth.login.advancedToggle")}
                  </summary>
                  <div className="auth-field auth-advanced-body">
                    <label htmlFor="login-tenant-id">
                      {t("auth.login.tenantId")}
                    </label>
                    <input
                      aria-describedby="login-tenant-hint"
                      aria-invalid={
                        loginError === "auth.login.error.multiTenant" || undefined
                      }
                      autoComplete="off"
                      id="login-tenant-id"
                      name="tenant_id"
                      onChange={(event) => setTenantId(event.target.value)}
                      placeholder={t("auth.login.tenantPlaceholder")}
                      type="text"
                      value={tenantId}
                    />
                    <span className="auth-field-hint" id="login-tenant-hint">
                      {t("auth.login.tenantHint")}
                    </span>
                  </div>
                </details>
                {loginError && (
                  <p className="auth-error-alert" role="alert">
                    {t(loginError)}
                  </p>
                )}
                <button
                  className="btn-primary auth-submit-btn"
                  disabled={isSubmitting}
                  type="submit"
                >
                  {t(
                    isSubmitting
                      ? "auth.login.submitting"
                      : "auth.login.submit",
                  )}
                </button>
              </form>
            </div>
          </section>
        )}
      </main>
    </>
  );
}
