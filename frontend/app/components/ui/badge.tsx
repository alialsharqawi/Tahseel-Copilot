"use client";

export type BadgeTone =
  | "critical"
  | "high"
  | "medium"
  | "low"
  | "info"
  | "ai"
  | "neutral"
  | "disputed"
  | "strategic";

export function StatusBadge({
  tone,
  children,
}: {
  tone: BadgeTone;
  children: string;
}) {
  return (
    <span className="ds-badge" data-tone={tone}>
      {tone === "ai" && (
        <span className="ds-badge-sparkle" aria-hidden="true">
          ✦
        </span>
      )}
      {children}
    </span>
  );
}

export function riskLevelToTone(level: string): BadgeTone {
  switch (level.trim().toUpperCase()) {
    case "CRITICAL":
      return "critical";
    case "HIGH":
      return "high";
    case "MEDIUM":
      return "medium";
    case "LOW":
      return "low";
    default:
      return "neutral";
  }
}

export function tierToTone(tier: string): BadgeTone {
  switch (tier.trim().toLowerCase()) {
    case "strategic":
      return "strategic";
    case "watchlist":
      return "high";
    default:
      return "neutral";
  }
}
