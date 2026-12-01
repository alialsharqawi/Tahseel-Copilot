import type { TranslationKey } from "./i18n/dictionaries";

export const roles = ["collector", "finance_manager", "owner"] as const;

export type Role = (typeof roles)[number];

export type NavigationItem = {
  href: string;
  label: Extract<TranslationKey, `navigation.${string}`>;
  roles: readonly Role[];
};

const allRoles = ["collector", "finance_manager", "owner"] as const satisfies readonly Role[];
const managers = ["finance_manager", "owner"] as const satisfies readonly Role[];

// Manager sidebar (8 items): Dashboard, Collection Queue, Customers, Disputed invoices,
// Import, Policies and rules, Settings, Audit log.
// Collector sidebar (3 items): Collection Queue, Customers, Disputed invoices.
// Tasks is intentionally not a sidebar item (D47). /users is intentionally absent
// (user management lives inside Settings for Owners, T-099). Disputed invoices is a
// dead link that stays 404 until its destination is specified (D47).
export const navigationItems = [
  { href: "/dashboard", label: "navigation.dashboard", roles: managers },
  { href: "/queue", label: "navigation.collectionQueue", roles: allRoles },
  { href: "/customers", label: "navigation.customers", roles: allRoles },
  { href: "/disputed-invoices", label: "navigation.disputedInvoices", roles: allRoles },
  { href: "/import", label: "navigation.import", roles: managers },
  { href: "/policies", label: "navigation.policies", roles: managers },
  { href: "/settings", label: "navigation.settings", roles: managers },
  { href: "/audit", label: "navigation.auditLog", roles: managers },
] as const satisfies readonly NavigationItem[];

export function getNavigationForRole(role: Role) {
  return navigationItems.filter((item) =>
    item.roles.some((allowedRole) => allowedRole === role),
  );
}
