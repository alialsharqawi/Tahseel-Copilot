import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { RoleNavigation } from "./role-navigation";
import { LocaleProvider } from "../i18n/locale-provider";
import type { Role } from "../navigation";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

function renderNavigation(role: Role) {
  return render(
    <LocaleProvider>
      <RoleNavigation role={role} />
    </LocaleProvider>,
  );
}

function navigationLinks() {
  const navigation = screen.getByRole("navigation", { name: "Primary navigation" });
  return within(navigation).getAllByRole("link").map((link) => ({
    label: link.textContent,
    href: link.getAttribute("href"),
  }));
}

describe("RoleNavigation", () => {
  it("shows Collection Queue, Customers, and Disputed invoices only to collectors", () => {
    renderNavigation("collector");

    const links = navigationLinks();
    expect(links).toEqual([
      { label: "Collection queue", href: "/queue" },
      { label: "Customers", href: "/customers" },
      { label: "Disputed invoices", href: "/disputed-invoices" },
    ]);
    // Tasks is intentionally not a sidebar item (D47).
    expect(links.some(({ label }) => label === "Tasks")).toBe(false);
    expect(links.some(({ label }) => label === "Users and roles")).toBe(false);
  });

  it("shows the eight-item manager sidebar without Tasks or Users", () => {
    renderNavigation("finance_manager");

    expect(navigationLinks()).toEqual([
      { label: "Executive dashboard", href: "/dashboard" },
      { label: "Collection queue", href: "/queue" },
      { label: "Customers", href: "/customers" },
      { label: "Disputed invoices", href: "/disputed-invoices" },
      { label: "Import receivables", href: "/import" },
      { label: "Policies and rules", href: "/policies" },
      { label: "Settings", href: "/settings" },
      { label: "Audit log", href: "/audit" },
    ]);
    expect(linksContainLabel(navigationLinks(), "Tasks")).toBe(false);
    expect(linksContainLabel(navigationLinks(), "Users and roles")).toBe(false);
  });

  it("shows all configured navigation links to owners", () => {
    renderNavigation("owner");

    expect(navigationLinks()).toEqual([
      { label: "Executive dashboard", href: "/dashboard" },
      { label: "Collection queue", href: "/queue" },
      { label: "Customers", href: "/customers" },
      { label: "Disputed invoices", href: "/disputed-invoices" },
      { label: "Import receivables", href: "/import" },
      { label: "Policies and rules", href: "/policies" },
      { label: "Settings", href: "/settings" },
      { label: "Audit log", href: "/audit" },
    ]);
    expect(linksContainLabel(navigationLinks(), "Tasks")).toBe(false);
    expect(linksContainLabel(navigationLinks(), "Users and roles")).toBe(false);
  });

  it("translates navigation labels into Arabic", () => {
    window.localStorage.setItem("tahseel-locale", "ar");
    renderNavigation("collector");

    const navigation = screen.getByRole("navigation", { name: "التنقل الرئيسي" });
    expect(within(navigation).getByRole("link", { name: "قائمة التحصيل" })).toBeTruthy();
    expect(within(navigation).getByRole("link", { name: "الفواتير محل النزاع" })).toBeTruthy();
  });
});

function linksContainLabel(links: Array<{ label: string; href: string | null }>, label: string) {
  return links.some((link) => link.label === label);
}
