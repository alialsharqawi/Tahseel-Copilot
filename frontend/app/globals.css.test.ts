import { globSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const stylesheetPaths = globSync("**/*.css", {
  cwd: process.cwd(),
  exclude: ["node_modules/**", ".next/**", "coverage/**", "dist/**"],
});
const stylesheets = stylesheetPaths
  .map((path) => readFileSync(resolve(process.cwd(), path), "utf8"))
  .join("\n");

function ruleStyles(selector: string): string {
  const escapedSelector = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return stylesheets.match(
    new RegExp(`(?:^|\\n)${escapedSelector}\\s*\\{([^}]*)\\}`, "m"),
  )?.[1] ?? "";
}

function relativeLuminance(color: string): number {
  const match = /^#([0-9a-f]{6})$/i.exec(color);
  if (!match) {
    return Number.NaN;
  }
  const channel = (offset: number) => {
    const value = Number.parseInt(match[1].slice(offset, offset + 2), 16) / 255;
    return value <= 0.04045
      ? value / 12.92
      : ((value + 0.055) / 1.055) ** 2.4;
  };
  return (
    0.2126 * channel(0) +
    0.7152 * channel(2) +
    0.0722 * channel(4)
  );
}

function contrastRatio(first: string, second: string): number {
  const firstLuminance = relativeLuminance(first);
  const secondLuminance = relativeLuminance(second);
  return (
    (Math.max(firstLuminance, secondLuminance) + 0.05) /
    (Math.min(firstLuminance, secondLuminance) + 0.05)
  );
}

describe("directional layout styles", () => {
  it("keeps import loading neutral while preserving the success treatment", () => {
    const loading = ruleStyles(".import-status");
    const success = ruleStyles(".import-success-note");

    expect(loading).toMatch(/border-inline-start:\s*4px solid #90a4ae/);
    expect(loading).not.toMatch(/#2e7d32|#e8f5e9|#1b5e20/);
    expect(success).toMatch(/border-inline-start:\s*4px solid #2e7d32/);
    expect(success).toMatch(/background:\s*#e8f5e9/);
    expect(success).toMatch(/color:\s*#1b5e20/);
  });

  it("uses the multi-panel import workspace and stacks it at narrow widths", () => {
    const workspace = ruleStyles(".import-review-workspace");
    const sidePanels = ruleStyles(".import-review-side");

    expect(workspace).toMatch(
      /grid-template-columns:\s*minmax\(0,\s*1\.2fr\)\s+minmax\(0,\s*1fr\)/,
    );
    expect(sidePanels).toMatch(/display:\s*grid/);
    expect(stylesheets).toMatch(
      /@media \(max-width: 48rem\)\s*\{\s*\.import-review-workspace\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);/,
    );
  });

  it("uses a viewport-height flex shell with main content filling the remaining space", () => {
    const body = ruleStyles("body");
    const main = ruleStyles("main");

    expect(body).toMatch(/\bdisplay\s*:\s*flex\b/);
    expect(body).toMatch(/\bflex-direction\s*:\s*column\b/);
    expect(body).toMatch(/\bmin-block-size\s*:\s*100vh\b/);
    expect(body).toMatch(/\bmin-block-size\s*:\s*100dvh\b/);
    expect(main).toMatch(/\bflex\s*:\s*1\b/);
    expect(main).not.toMatch(/\bmin-(?:height|block-size)\s*:\s*100(?:d)?vh\b/);
  });

  it("does not use physical directional properties or values in any frontend stylesheet", () => {
    const physicalDirectionalStyles = [
      /\b(?:left|right|inset)\s*:/i,
      /\b(?:margin|padding|inset|scroll-margin|scroll-padding)-(?:left|right)\s*:/i,
      /\bborder-(?:left|right)(?:-(?:width|style|color))?\s*:/i,
      /\bborder-(?:top|bottom)-(?:left|right)-radius\s*:/i,
      /\b(?:text-align|float|clear)\s*:\s*(?:left|right)\b/i,
      /\b(?:background-position|object-position)(?:-[xy])?\s*:[^;{}]*(?:\bleft\b|\bright\b)/i,
    ];

    for (const physicalDirectionalStyle of physicalDirectionalStyles) {
      expect(stylesheets).not.toMatch(physicalDirectionalStyle);
    }
    expect(stylesheetPaths.length).toBeGreaterThan(0);
  });

  it("stacks the shared shell and makes sidebar navigation horizontally scrollable on mobile", () => {
    const narrowScreenStyles =
      stylesheets.split("@media (max-width: 48rem)").at(1) ?? "";

    expect(narrowScreenStyles).toMatch(
      /\.app-shell\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/,
    );
    expect(narrowScreenStyles).toMatch(
      /\.shell-nav\s*\{[^}]*overflow-x:\s*auto/,
    );
    expect(narrowScreenStyles).toMatch(
      /\.shell-nav ul\s*\{[^}]*flex-direction:\s*row/,
    );
    expect(narrowScreenStyles).toMatch(
      /\.shell-nav a\s*\{[^}]*white-space:\s*nowrap/,
    );
    expect(stylesheets).toMatch(
      /\.shell-content\s*\{[^}]*min-inline-size:\s*0/,
    );
  });

  it("allows the top bar to wrap on tablet widths and date inputs to shrink", () => {
    const tabletStyles =
      stylesheets.split("@media (max-width: 64rem)").at(1) ?? "";

    expect(tabletStyles).toMatch(
      /\.shell-top\s*\{[^}]*flex-wrap:\s*wrap/,
    );
    expect(stylesheets).toMatch(
      /\.dashboard-date-form input\s*\{[^}]*min-inline-size:\s*0/,
    );
    expect(stylesheets).toMatch(
      /\.shell-main\s*\{[^}]*align-items:\s*stretch/,
    );
    expect(stylesheets).toMatch(
      /\.dashboard-panels\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/,
    );
    expect(stylesheets).toMatch(
      /\.dashboard-table-scroll\s*\{[^}]*max-inline-size:\s*100%[^}]*overflow-x:\s*auto/,
    );
    expect(tabletStyles).toMatch(
      /\.dashboard-panels\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/,
    );
  });

  it("uses the executive navy sign-in composition and stacks cleanly on mobile", () => {
    const signIn = ruleStyles(".auth-login-panel");
    const intro = ruleStyles(".auth-intro");
    const narrowSignInStyles =
      stylesheets.split("@media (max-width: 40rem)")[1] ?? "";

    expect(signIn).toMatch(
      /grid-template-columns:\s*minmax\(0,\s*0\.95fr\)\s+minmax\(0,\s*1\.05fr\)/,
    );
    expect(intro).toMatch(/var\(--sidebar-bg\)/);
    expect(intro).toMatch(/border-inline-start:\s*4px solid var\(--sidebar-accent\)/);
    expect(narrowSignInStyles).toMatch(
      /\.auth-login-panel\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)[^}]*padding:\s*0/,
    );
    expect(narrowSignInStyles).toMatch(
      /\.auth-form-panel\s*\{[^}]*padding:\s*1\.5rem 1\.25rem/,
    );
  });

  it("stacks customer profile panels and summary fields at narrow breakpoints", () => {
    const tabletStyles =
      stylesheets.split("@media (max-width: 64rem)").at(-1) ?? "";
    const narrowStyles =
      stylesheets.split("@media (max-width: 48rem)").at(-1) ?? "";
    const phoneStyles =
      stylesheets.split("@media (max-width: 32rem)").at(-1) ?? "";

    expect(ruleStyles(".customer-summary-grid")).toMatch(
      /grid-template-columns:\s*repeat\(auto-fit,\s*minmax\(11\.5rem,\s*1fr\)\)/,
    );
    expect(ruleStyles(".customer-summary-value")).toMatch(
      /white-space:\s*nowrap/,
    );
    expect(ruleStyles(".customer-summary-value")).toMatch(
      /font-variant-numeric:\s*tabular-nums/,
    );
    expect(ruleStyles("button:disabled")).toMatch(/cursor:\s*not-allowed/);
    expect(tabletStyles).toMatch(
      /\.customer-summary-grid\s*\{[^}]*grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/,
    );
    expect(narrowStyles).toMatch(
      /\.customer-panel-grid\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/,
    );
    expect(phoneStyles).toMatch(
      /\.customer-summary-grid\s*\{[^}]*grid-template-columns:\s*minmax\(0,\s*1fr\)/,
    );
    expect(stylesheets).toMatch(
      /\.customer-memory-form select:focus-visible,\s*\.customer-memory-form textarea:focus-visible\s*\{[^}]*outline:\s*3px solid/,
    );
  });

  it("uses a contrast-safe focus ring across all AI panel controls", () => {
    const panel = ruleStyles(".customer-ai-panel");
    const focus = ruleStyles(".customer-ai-panel :focus-visible");
    const background = panel.match(/background:\s*(#[0-9a-f]{6})/i)?.[1] ?? "";
    const focusColor =
      focus.match(/outline:\s*3px solid (#[0-9a-f]{6})/i)?.[1] ?? "";

    expect(background.toLowerCase()).toBe("#fffde7");
    expect(focus).toMatch(/outline-offset:\s*2px/);
    expect(contrastRatio(focusColor, background)).toBeGreaterThanOrEqual(3);
  });
});
