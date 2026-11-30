import { timingSafeEqual } from "node:crypto";
import { NextRequest } from "next/server";

import { isAllowedOrigin } from "./origins";

const CSRF_COOKIE = "tahseel_csrf_token";
const CSRF_TOKEN_PATTERN = /^[a-f0-9]{64}$/;

export function hasValidCsrfToken(request: NextRequest): boolean {
  const origin = request.headers.get("origin");
  const cookieToken = request.cookies.get(CSRF_COOKIE)?.value;
  const headerToken = request.headers.get("x-csrf-token");

  if (
    !isAllowedOrigin(origin) ||
    !cookieToken ||
    !headerToken ||
    !CSRF_TOKEN_PATTERN.test(cookieToken) ||
    !CSRF_TOKEN_PATTERN.test(headerToken)
  ) {
    return false;
  }

  return timingSafeEqual(
    Buffer.from(cookieToken, "hex"),
    Buffer.from(headerToken, "hex"),
  );
}
