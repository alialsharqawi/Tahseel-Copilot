"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import {
  parseAuthenticatedUser,
  type AuthenticatedUser,
} from "../lib/auth";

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

type AuthContextValue = {
  status: AuthStatus;
  user: AuthenticatedUser | null;
  login: (credentials: LoginCredentials) => Promise<void>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<void>;
};

const AuthContext = createContext<AuthContextValue | null>(null);

function readCsrfCookie(): string | null {
  const cookie = document.cookie
    .split("; ")
    .find((item) => item.startsWith("tahseel_csrf_token="));

  const token = cookie?.split("=").slice(1).join("=");

  return token && /^[a-f0-9]{64}$/.test(token) ? token : null;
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

  const refreshSession = useCallback(async () => {
    setStatus("loading");

    try {
      const response = await fetch("/bff/auth/me", {
        method: "GET",
        cache: "no-store",
        credentials: "same-origin",
      });

      if (response.status === 401) {
        setUser(null);
        setStatus("unauthenticated");
        return;
      }

      if (!response.ok) {
        setStatus("error");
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
        setStatus("error");
        return;
      }

      setUser(authenticatedUser);
      setStatus("authenticated");
    } catch {
      setStatus("error");
    }
  }, []);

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

        if (response.status === 401) {
          setUser(null);
          setStatus("unauthenticated");
          return;
        }

        if (!response.ok) {
          setStatus("error");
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
          setStatus("error");
          return;
        }

        setUser(authenticatedUser);
        setStatus("authenticated");
      } catch {
        if (!controller.signal.aborted) {
          setStatus("error");
        }
      }
    }

    void restoreSession();

    return () => controller.abort();
  }, []);

  const login = useCallback(
    async (credentials: LoginCredentials) => {
      const response = await fetch("/bff/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(credentials),
      });

      const data = await readJson(response);

      if (!response.ok) {
        const detail =
          typeof data === "object" &&
          data !== null &&
          "detail" in data &&
          typeof data.detail === "string"
            ? data.detail
            : "Sign-in failed";

        throw new Error(detail);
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
        throw new Error("Invalid authentication response");
      }

      setUser(authenticatedUser);
      setStatus("authenticated");
    },
    [],
  );

  const logout = useCallback(async () => {
    const csrfToken = readCsrfCookie();

    if (!csrfToken) {
      throw new Error("CSRF token is missing");
    }

    const response = await fetch("/bff/auth/logout", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "X-CSRF-Token": csrfToken,
      },
    });

    if (!response.ok) {
      throw new Error("Sign-out failed");
    }

    setUser(null);
    setStatus("unauthenticated");
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      login,
      logout,
      refreshSession,
    }),
    [status, user, login, logout, refreshSession],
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
