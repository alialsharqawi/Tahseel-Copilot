import type { Role } from "../navigation";

type BackendRole = "OWNER" | "FINANCE_MANAGER" | "COLLECTOR";

export type AuthenticatedUser = {
  id: string;
  tenant_id: string;
  name: string;
  email: string;
  role: Role;
  created_at: string;
};

const roleMap: Record<BackendRole, Role> = {
  OWNER: "owner",
  FINANCE_MANAGER: "finance_manager",
  COLLECTOR: "collector",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function mapBackendRole(value: unknown): Role | null {
  if (typeof value !== "string" || !(value in roleMap)) {
    return null;
  }

  return roleMap[value as BackendRole];
}

export function parseAuthenticatedUser(
  value: unknown,
): AuthenticatedUser | null {
  if (!isRecord(value)) {
    return null;
  }

  const role = mapBackendRole(value.role);

  if (
    !role ||
    typeof value.id !== "string" ||
    !value.id ||
    typeof value.tenant_id !== "string" ||
    !value.tenant_id ||
    typeof value.name !== "string" ||
    !value.name ||
    typeof value.email !== "string" ||
    !value.email ||
    typeof value.created_at !== "string" ||
    !value.created_at
  ) {
    return null;
  }

  return {
    id: value.id,
    tenant_id: value.tenant_id,
    name: value.name,
    email: value.email,
    role,
    created_at: value.created_at,
  };
}

export function shouldUseSecureCookies(request?: {
  url: string;
  headers: Pick<Headers, "get">;
}): boolean {
  const override = process.env.COOKIE_SECURE?.trim().toLowerCase();
  if (override === "true") {
    return true;
  }
  if (override === "false") {
    return false;
  }

  if (request) {
    const forwardedProto = request.headers
      .get("x-forwarded-proto")
      ?.split(",")[0]
      ?.trim()
      .toLowerCase();
    if (forwardedProto) {
      return forwardedProto === "https";
    }
    return request.url.startsWith("https:");
  }

  return false;
}
