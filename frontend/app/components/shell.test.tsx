import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Shell } from "./shell";
import { LocaleProvider } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";

const { mockUsePathname } = vi.hoisted(() => ({
  mockUsePathname: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: mockUsePathname,
}));

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  mockUsePathname.mockReset();
});

function renderShell(
  role: "owner" | "collector",
  title: TranslationKey = "dashboard.title",
) {
  return render(
    <LocaleProvider>
      <Shell role={role} title={title}>
        <p>Page content</p>
      </Shell>
    </LocaleProvider>,
  );
}

describe("Shell navigation", () => {
  it("marks the current manager route in the single primary nav", () => {
    mockUsePathname.mockReturnValue("/dashboard");
    renderShell("owner");

    const navigation = screen.getByRole("navigation", {
      name: "Primary navigation",
    });
    expect(screen.getAllByRole("navigation")).toHaveLength(1);
    expect(
      within(navigation)
        .getByRole("link", { name: "Executive dashboard" })
        .getAttribute("aria-current"),
    ).toBe("page");
    expect(
      within(navigation)
      .getByRole("link", { name: "Settings" })
        .hasAttribute("aria-current"),
    ).toBe(false);
  });

  it("marks the active collector link in Arabic and sets shell direction", () => {
    window.localStorage.setItem("tahseel-locale", "ar");
    mockUsePathname.mockReturnValue("/customers/customer-123");
    renderShell("collector");

    const navigation = screen.getByRole("navigation", {
      name: "التنقل الرئيسي",
    });
    expect(
      within(navigation).getByRole("link", { name: "العملاء" }).getAttribute(
        "aria-current",
      ),
    ).toBe("page");
    expect(navigation.querySelector('[aria-current="page"]')?.textContent).toBe(
      "العملاء",
    );
    expect(screen.getByRole("complementary").closest(".app-shell")?.getAttribute("dir")).toBe(
      "rtl",
    );
    expect(within(navigation).getAllByRole("link")).toHaveLength(3);
  });
});
