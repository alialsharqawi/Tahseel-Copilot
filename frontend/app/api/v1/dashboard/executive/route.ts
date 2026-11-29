const reportDateParameters = ["report_date", "period_start", "period_end"] as const;

function getBackendOrigin(): string {
  const configuredOrigin =
    process.env.TAHSEEL_API_URL?.trim().replace(/\/+$/, "") ||
    process.env.NEXT_PUBLIC_API_URL?.trim().replace(/\/+$/, "");

  return configuredOrigin || "http://localhost:8000";
}

export async function GET(request: Request): Promise<Response> {
  const requestUrl = new URL(request.url);
  const query = new URLSearchParams();
  for (const parameter of reportDateParameters) {
    const value = requestUrl.searchParams.get(parameter);
    if (value !== null) {
      query.set(parameter, value);
    }
  }

  const authorization = request.headers.get("authorization");
  const response = await fetch(
    `${getBackendOrigin()}/api/v1/dashboard/executive?${query.toString()}`,
    {
      method: "GET",
      headers: {
        Accept: "application/json",
        ...(authorization ? { Authorization: authorization } : {}),
      },
      cache: "no-store",
    },
  );

  return new Response(response.body, {
    status: response.status,
    headers: {
      "Cache-Control": "no-store",
      "Content-Type": response.headers.get("content-type") ?? "application/json",
    },
  });
}
