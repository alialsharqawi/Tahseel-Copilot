const DEFAULT_ALLOWED_ORIGINS = [
  "http://localhost:3000",
  "https://localhost",
];

export function isAllowedOrigin(origin: string | null): boolean {
  if (!origin) {
    return false;
  }

  const configuredOrigins = process.env.ALLOWED_ORIGINS;
  const allowedOrigins = configuredOrigins?.trim()
    ? configuredOrigins.split(",").map((value) => value.trim()).filter(Boolean)
    : DEFAULT_ALLOWED_ORIGINS;

  return allowedOrigins.includes(origin);
}
