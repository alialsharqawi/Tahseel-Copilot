const DEFAULT_ALLOWED_ORIGINS = [
  "http://localhost:3000",
  "http://127.0.0.1:3000",
  "http://localhost",
  "https://localhost",
];

function normalizeOrigin(value: string): string {
  return value.trim().replace(/\/+$/, "");
}

export function isAllowedOrigin(origin: string | null): boolean {
  if (!origin) {
    return false;
  }

  const normalizedOrigin = normalizeOrigin(origin);
  if (!normalizedOrigin) {
    return false;
  }

  const configuredOrigins = process.env.ALLOWED_ORIGINS;
  const rawOrigins = configuredOrigins?.trim()
    ? configuredOrigins.split(",")
    : DEFAULT_ALLOWED_ORIGINS;
  const allowedOrigins = new Set(
    rawOrigins.map(normalizeOrigin).filter(Boolean),
  );

  return allowedOrigins.has(normalizedOrigin);
}
