"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  parseAuthenticatedUser,
  type AuthenticatedUser,
} from "../lib/auth";

export class AuthLoginError extends Error {
  constructor(
    message: string,
    readonly status: number | null,
  ) {
    super(message);
    this.name = "AuthLoginError";
  }
}

type AuthStatus =
  | "loading"
  | "authenticated"
  | "unauthenticated"
  | "error";

type LoginCredentials = {
  email: string;
  password: string;
  tenant_id?: string;
};

export type RefreshSessionOptions = {
  preserveOnUnauthorized?: boolean;
};

type AuthContextValue = {
  status: AuthStatus;
  user: AuthenticatedUser | null;
  isRevalidating: boolean;
  sessionExpired: boolean;
  dismissSessionExpired: () => void;
  login: (credentials: LoginCredentials) => Promise<void>;
  logout: () => Promise<void>;
  refreshSession: (options?: RefreshSessionOptions) => Promise<void>;
};

const AUTH_SYNC_STORAGE_KEY = "tahseel_auth_sync";

const AuthContext = createContext<AuthContextValue | null>(null);

function readCsrfCookie(): string | null {
  const cookie = document.cookie
    .split("; ")
    .find((item) => item.startsWith("tahseel_csrf_token="));

  const token = cookie?.split("=").slice(1).join("=");

  return token && /^[a-f0-9]{64}$/.test(token) ? token : null;
}

function notifyAuthSync(event: "login" | "logout"): void {
  try {
    window.localStorage.setItem(
      AUTH_SYNC_STORAGE_KEY,
      `${event}:${Date.now()}`,
    );
  } catch {
    // Ignore storage unavailability (e.g. private mode or quota).
  }
}

async function readJson(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [user, setUser] = useState<AuthenticatedUser | null>(null);
  const [isRevalidating, setIsRevalidating] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);

  const statusRef = useRef<AuthStatus>("loading");
  const refreshInFlightRef = useRef<Promise<void> | null>(null);
  const preserveUnauthorizedRef = useRef(false);

  const applyStatus = useCallback((nextStatus: AuthStatus) => {
    statusRef.current = nextStatus;
    setStatus(nextStatus);
  }, []);

  const dismissSessionExpired = useCallback(() => {
    setSessionExpired(false);
  }, []);

  const refreshSession = useCallback(
    async (options?: RefreshSessionOptions) => {
      if (options?.preserveOnUnauthorized) {
        preserveUnauthorizedRef.current = true;
      }

      if (refreshInFlightRef.current) {
        return refreshInFlightRef.current;
      }

      const wasAuthenticated = statusRef.current === "authenticated";
      if (!wasAuthenticated) {
        applyStatus("loading");
      } else {
        setIsRevalidating(true);
      }

      const task = (async () => {
        try {
          const response = await fetch("/bff/auth/me", {
            method: "GET",
            cache: "no-store",
            credentials: "same-origin",
          });

          if (response.status === 401) {
            if (
              preserveUnauthorizedRef.current &&
              statusRef.current === "authenticated"
            ) {
              setSessionExpired(true);
              return;
            }
            setUser(null);
            setSessionExpired(false);
            applyStatus("unauthenticated");
            return;
          }

          if (!response.ok) {
            setUser(null);
            setSessionExpired(false);
            applyStatus("error");
            return;
          }

          const data = await readJson(response);
          const authenticatedUser =
            typeof data === "object" &&
            data !== null &&
            !Array.isArray(data)
              ? parseAuthenticatedUser(
                  (data as Record<string, unknown>).user,
                )
              : null;

          if (!authenticatedUser) {
            setUser(null);
            setSessionExpired(false);
            applyStatus("error");
            return;
          }

          setUser(authenticatedUser);
          setSessionExpired(false);
          applyStatus("authenticated");
        } catch {
          setUser(null);
          setSessionExpired(false);
          applyStatus("error");
        } finally {
          setIsRevalidating(false);
          preserveUnauthorizedRef.current = false;
          refreshInFlightRef.current = null;
        }
      })();

      refreshInFlightRef.current = task;
      return task;
    },
    [applyStatus],
  );

  useEffect(() => {
    const controller = new AbortController();

    async function restoreSession() {
      try {
        const response = await fetch("/bff/auth/me", {
          method: "GET",
          cache: "no-store",
          credentials: "same-origin",
          signal: controller.signal,
        });

        if (controller.signal.aborted) {
          return;
        }

        if (response.status === 401) {
          setUser(null);
          setSessionExpired(false);
          applyStatus("unauthenticated");
          return;
        }

        if (!response.ok) {
          setUser(null);
          setSessionExpired(false);
          applyStatus("error");
          return;
        }

        const data = await readJson(response);
        const authenticatedUser =
          typeof data === "object" &&
          data !== null &&
          !Array.isArray(data)
            ? parseAuthenticatedUser(
                (data as Record<string, unknown>).user,
              )
            : null;

        if (!authenticatedUser) {
          setUser(null);
          setSessionExpired(false);
          applyStatus("error");
          return;
        }

        setUser(authenticatedUser);
        setSessionExpired(false);
        applyStatus("authenticated");
      } catch {
        if (!controller.signal.aborted) {
          setUser(null);
          setSessionExpired(false);
          applyStatus("error");
        }
      }
    }

    void restoreSession();

    return () => controller.abort();
  }, [applyStatus]);

  useEffect(() => {
    function handleStorage(event: StorageEvent) {
      if (event.key !== AUTH_SYNC_STORAGE_KEY || !event.newValue) {
        return;
      }

      if (event.newValue.startsWith("logout:")) {
        setUser(null);
        setSessionExpired(false);
        applyStatus("unauthenticated");
        return;
      }

      if (event.newValue.startsWith("login:")) {
        void refreshSession();
      }
    }

    window.addEventListener("storage", handleStorage);
    return () => window.removeEventListener("storage", handleStorage);
  }, [applyStatus, refreshSession]);

  const login = useCallback(
    async (credentials: LoginCredentials) => {
      let response: Response;
      try {
        response = await fetch("/bff/auth/login", {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify(credentials),
        });
      } catch {
        throw new AuthLoginError("Authentication service unavailable", null);
      }

      const data = await readJson(response);

      if (!response.ok) {
        const detail =
          typeof data === "object" &&
          data !== null &&
          "detail" in data &&
          typeof data.detail === "string"
            ? data.detail
            : "Sign-in failed";

        throw new AuthLoginError(detail, response.status);
      }

      const authenticatedUser =
        typeof data === "object" &&
        data !== null &&
        !Array.isArray(data)
          ? parseAuthenticatedUser(
              (data as Record<string, unknown>).user,
            )
          : null;

      const csrfToken =
        typeof data === "object" &&
        data !== null &&
        !Array.isArray(data) &&
        "csrfToken" in data &&
        typeof data.csrfToken === "string"
          ? data.csrfToken
          : null;

      if (
        !authenticatedUser ||
        !csrfToken ||
        !/^[a-f0-9]{64}$/.test(csrfToken) ||
        readCsrfCookie() !== csrfToken
      ) {
        throw new AuthLoginError("Invalid authentication response", 502);
      }

      setUser(authenticatedUser);
      setSessionExpired(false);
      applyStatus("authenticated");
      notifyAuthSync("login");
    },
    [applyStatus],
  );

  const logout = useCallback(async () => {
    const csrfToken = readCsrfCookie();

    if (!csrfToken) {
      setUser(null);
      setSessionExpired(false);
      applyStatus("unauthenticated");
      notifyAuthSync("logout");
      return;
    }

    const response = await fetch("/bff/auth/logout", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "X-CSRF-Token": csrfToken,
      },
    });

    if (response.status === 401 || response.status === 403) {
      setUser(null);
      setSessionExpired(false);
      applyStatus("unauthenticated");
      notifyAuthSync("logout");
      return;
    }

    if (!response.ok) {
      throw new Error("Sign-out failed");
    }

    setUser(null);
    setSessionExpired(false);
    applyStatus("unauthenticated");
    notifyAuthSync("logout");
  }, [applyStatus]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      isRevalidating,
      sessionExpired,
      dismissSessionExpired,
      login,
      logout,
      refreshSession,
    }),
    [
      status,
      user,
      isRevalidating,
      sessionExpired,
      dismissSessionExpired,
      login,
      logout,
      refreshSession,
    ],
  );

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);

  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }

  return context;
}
