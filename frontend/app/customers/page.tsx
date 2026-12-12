"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "../components/auth-provider";
import { PaginationControls } from "../components/pagination";
import { StatusBadge, riskLevelToTone } from "../components/ui/badge";
import { ChevronInlineIcon } from "../components/ui/icons";
import { formatAccountCount } from "../components/ui/plurals";
import { formatMoneyCompact } from "../dashboard/formatters";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import { CustomerPageFrame } from "./customer-page-frame";
import {
  customerErrorCode,
  customerErrorKey,
  requestCustomerJson,
} from "./customer-api";
import {
  parseCustomerList,
  type Customer,
  type LoadState,
} from "./customer-data";

const PAGE_SIZE = 20;

const customerTierKeys: Record<Customer["tier"], TranslationKey> = {
  strategic: "customers.tier.strategic",
  regular: "customers.tier.regular",
};

const riskLevelKeys: Record<
  NonNullable<Customer["risk_level"]>,
  TranslationKey
> = {
  LOW: "customers.riskLevel.low",
  MEDIUM: "customers.riskLevel.medium",
  HIGH: "customers.riskLevel.high",
  CRITICAL: "customers.riskLevel.critical",
};

const channelKeys: Record<
  NonNullable<Customer["preferred_channel"]>,
  TranslationKey
> = {
  call: "customers.channel.call",
  whatsapp: "customers.channel.whatsapp",
  email: "customers.channel.email",
};

type TierFilter = Customer["tier"] | "all";
type RiskFilter = NonNullable<Customer["risk_level"]> | "all";

function hasPositiveDecimal(value: string | null | undefined): boolean {
  return Boolean(value && /[1-9]/.test(value));
}

function sumDecimalStrings(values: readonly (string | null | undefined)[]): string {
  const hundred = BigInt(100);
  let totalCents = BigInt(0);
  for (const raw of values) {
    if (!raw) {
      continue;
    }
    const match = /^(\d+)(?:\.(\d{1,2})\d*)?$/.exec(raw.trim());
    if (!match) {
      continue;
    }
    totalCents +=
      BigInt(match[1]) * hundred + BigInt((match[2] ?? "").padEnd(2, "0"));
  }
  const whole = totalCents / hundred;
  const cents = totalCents % hundred;
  return `${whole.toString()}.${cents.toString().padStart(2, "0")}`;
}

export default function CustomersPage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { t, locale } = useLocale();
  const [customers, setCustomers] = useState<LoadState<Customer[]>>({
    status: "loading",
  });
  const [retryCount, setRetryCount] = useState(0);
  const [search, setSearch] = useState("");
  const [tierFilter, setTierFilter] = useState<TierFilter>("all");
  const [riskFilter, setRiskFilter] = useState<RiskFilter>("all");
  const [collectorFilter, setCollectorFilter] = useState<string>("all");
  const [page, setPage] = useState(1);

  const isManager = user?.role === "owner" || user?.role === "finance_manager";

  useEffect(() => {
    if (authStatus !== "authenticated") {
      return;
    }

    const controller = new AbortController();

    async function loadCustomers() {
      try {
        const data = await requestCustomerJson("/bff/customers", {
          method: "GET",
          signal: controller.signal,
        });
        const parsed = parseCustomerList(data);
        if (!parsed) {
          setCustomers({ status: "error", code: null });
          return;
        }
        setCustomers({ status: "loaded", data: parsed });
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        const code = customerErrorCode(error);
        if (code === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
        }
        setCustomers({ status: "error", code });
      }
    }

    void loadCustomers();
    return () => controller.abort();
  }, [authStatus, refreshSession, retryCount]);

  const retry = useCallback(() => {
    setCustomers({ status: "loading" });
    setRetryCount((count) => count + 1);
  }, []);

  const collectors = useMemo(() => {
    if (customers.status !== "loaded") {
      return [];
    }
    const map = new Map<string, string>();
    for (const customer of customers.data) {
      if (customer.assigned_collector && customer.assigned_collector_name) {
        map.set(customer.assigned_collector, customer.assigned_collector_name);
      }
    }
    return Array.from(map.entries()).sort((a, b) => a[1].localeCompare(b[1]));
  }, [customers]);

  const filteredCustomers = useMemo(() => {
    if (customers.status !== "loaded") {
      return [];
    }
    const query = search.trim().toLocaleLowerCase();
    return customers.data.filter((customer) => {
      if (tierFilter !== "all" && customer.tier !== tierFilter) {
        return false;
      }
      if (riskFilter !== "all" && customer.risk_level !== riskFilter) {
        return false;
      }
      if (
        collectorFilter !== "all" &&
        customer.assigned_collector !== collectorFilter
      ) {
        return false;
      }
      if (!query) {
        return true;
      }
      return (
        customer.name.toLocaleLowerCase().includes(query) ||
        (customer.phone?.toLocaleLowerCase().includes(query) ?? false) ||
        (customer.email?.toLocaleLowerCase().includes(query) ?? false) ||
        (customer.contact_person?.toLocaleLowerCase().includes(query) ?? false)
      );
    });
  }, [customers, search, tierFilter, riskFilter, collectorFilter]);

  const stats = useMemo(() => {
    const list = customers.status === "loaded" ? customers.data : [];
    const strategicCount = list.filter((c) => c.tier === "strategic").length;
    const overdueCustomers = list.filter((c) =>
      hasPositiveDecimal(c.collectible_overdue),
    );
    const totalCollectible = sumDecimalStrings(
      overdueCustomers.map((c) => c.collectible_overdue),
    );
    const disputedCustomers = list.filter(
      (c) => (c.disputed_invoice_count ?? 0) > 0,
    );
    const totalDisputedInvoices = list.reduce(
      (sum, c) => sum + (c.disputed_invoice_count ?? 0),
      0,
    );
    return {
      total: list.length,
      strategicCount,
      overdueCount: overdueCustomers.length,
      totalCollectible,
      disputedAccountCount: disputedCustomers.length,
      totalDisputedInvoices,
    };
  }, [customers]);

  const totalPages = Math.max(
    1,
    Math.ceil(filteredCustomers.length / PAGE_SIZE),
  );
  const safePage = Math.min(page, totalPages);
  const pagedCustomers = useMemo(
    () =>
      filteredCustomers.slice(
        (safePage - 1) * PAGE_SIZE,
        safePage * PAGE_SIZE,
      ),
    [filteredCustomers, safePage],
  );
  const filtersActive =
    tierFilter !== "all" ||
    riskFilter !== "all" ||
    collectorFilter !== "all" ||
    search.trim() !== "";

  return (
    <CustomerPageFrame
      title="customers.title"
      subtitle="pageSubtitle.customers"
    >
      <div className="customer-directory-v2">
        {customers.status === "loading" && (
          <section className="customer-state" role="status" aria-live="polite">
            {t("customers.directory.loading")}
          </section>
        )}
        {customers.status === "error" && (
          <section className="customer-state">
            <p role="alert">{t(customerErrorKey(customers.code))}</p>
            <button type="button" className="queue-button" onClick={retry}>
              {t("customers.retry")}
            </button>
          </section>
        )}
        {customers.status === "loaded" && customers.data.length === 0 && (
          <p className="customer-empty" role="status">
            {t("customers.directory.empty")}
          </p>
        )}
        {customers.status === "loaded" && customers.data.length > 0 && (
          <>
            <section
              className="le-kpi-grid-4"
              aria-label={t("customers.title")}
            >
              <article className="le-kpi-card" data-accent="cobalt">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">{t("customers.directory.kpiTotal")}</h2>
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">{formatNumber(stats.total, locale)}</bdi>
                </p>
                <p className="le-kpi-sub">
                  {formatAccountCount(filteredCustomers.length, locale)}
                </p>
              </article>

              <article className="le-kpi-card" data-accent="purple">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">{t("customers.directory.kpiStrategic")}</h2>
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">
                    {formatNumber(stats.strategicCount, locale)}
                  </bdi>
                </p>
                <button
                  type="button"
                  className="dashboard-kpi-link queue-kpi-action"
                  onClick={() => {
                    setTierFilter((current) =>
                      current === "strategic" ? "all" : "strategic",
                    );
                    setPage(1);
                  }}
                >
                  <span>{t("customers.tier.strategic")}</span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </button>
              </article>

              <article className="le-kpi-card" data-accent="orange">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">{t("customers.directory.kpiOverdue")}</h2>
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">{formatNumber(stats.overdueCount, locale)}</bdi>
                </p>
                {hasPositiveDecimal(stats.totalCollectible) && (
                  <p className="le-kpi-sub">
                    <bdi dir={locale === "ar" ? "rtl" : "ltr"}>
                      {formatMoneyCompact(
                        stats.totalCollectible,
                        t("dashboard.currency"),
                      )}
                    </bdi>
                  </p>
                )}
              </article>

              <article className="le-kpi-card" data-accent="amber">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">{t("customers.directory.kpiDisputed")}</h2>
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">
                    {formatNumber(stats.disputedAccountCount, locale)}
                  </bdi>
                </p>
                <Link href="/disputed-invoices" className="dashboard-kpi-link">
                  <span>{t("dashboard.metric.drilldownDisputed")}</span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </Link>
              </article>
            </section>

            <div className="ds-toolbar-card">
              <form
                className="queue-filters"
                role="search"
                aria-label={t("customers.directory.filtersLabel")}
                onSubmit={(event) => event.preventDefault()}
              >
                <label className="queue-filter-search">
                  <span>{t("customers.directory.search")}</span>
                  <input
                    type="search"
                    value={search}
                    placeholder={t("customers.directory.searchPlaceholder")}
                    onChange={(event) => {
                      setSearch(event.target.value);
                      setPage(1);
                    }}
                  />
                </label>
                <label>
                  <span>{t("queue.filter.tier")}</span>
                  <select
                    value={tierFilter}
                    onChange={(event) => {
                      setTierFilter(event.target.value as TierFilter);
                      setPage(1);
                    }}
                  >
                    <option value="all">{t("queue.filter.all")}</option>
                    <option value="strategic">
                      {t("customers.tier.strategic")}
                    </option>
                    <option value="regular">
                      {t("customers.tier.regular")}
                    </option>
                  </select>
                </label>
                <label>
                  <span>{t("customers.directory.filterRisk")}</span>
                  <select
                    value={riskFilter}
                    onChange={(event) => {
                      setRiskFilter(event.target.value as RiskFilter);
                      setPage(1);
                    }}
                  >
                    <option value="all">{t("queue.filter.all")}</option>
                    {(["CRITICAL", "HIGH", "MEDIUM", "LOW"] as const).map(
                      (level) => (
                        <option key={level} value={level}>
                          {t(riskLevelKeys[level])}
                        </option>
                      ),
                    )}
                  </select>
                </label>
                {isManager && collectors.length > 0 && (
                  <label>
                    <span>{t("customers.directory.filterCollector")}</span>
                    <select
                      value={collectorFilter}
                      onChange={(event) => {
                        setCollectorFilter(event.target.value);
                        setPage(1);
                      }}
                    >
                      <option value="all">{t("queue.filter.all")}</option>
                      {collectors.map(([id, name]) => (
                        <option key={id} value={id}>
                          {name}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {filtersActive && (
                  <button
                    type="button"
                    className="queue-button"
                    onClick={() => {
                      setSearch("");
                      setTierFilter("all");
                      setRiskFilter("all");
                      setCollectorFilter("all");
                      setPage(1);
                    }}
                  >
                    {t("queue.filter.clear")}
                  </button>
                )}
              </form>
            </div>

            {filteredCustomers.length === 0 ? (
              <p className="customer-empty" role="status">
                {t("customers.directory.noMatches")}
              </p>
            ) : (
              <section className="le-card">
                <div
                  className="customer-table-scroll"
                  role="region"
                  aria-label={t("customers.title")}
                  tabIndex={0}
                >
                  <table className="le-data-table">
                    <thead>
                      <tr>
                        <th scope="col">{t("customers.directory.colCustomer")}</th>
                        <th scope="col">
                          {t("customers.directory.colOutstanding")}
                        </th>
                        <th scope="col">{t("customers.directory.colOverdue")}</th>
                        <th scope="col">{t("customers.directory.colRisk")}</th>
                        <th scope="col">
                          {t("customers.directory.colCollector")}
                        </th>
                        <th scope="col">{t("customers.directory.colTerms")}</th>
                        <th scope="col">{t("customers.directory.colContact")}</th>
                        <th scope="col">
                          <span className="sr-only">{t("queue.open")}</span>
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {pagedCustomers.map((customer) => {
                        const currency = t("dashboard.currency");
                        const hasDisputed = hasPositiveDecimal(
                          customer.disputed_outstanding,
                        );
                        return (
                          <tr key={customer.id}>
                            <th scope="row" className="queue-customer">
                              <div className="queue-cell-content">
                                <div>
                                  <Link
                                    className="queue-customer-link"
                                    href={`/customers/${encodeURIComponent(customer.id)}`}
                                  >
                                    <strong>{customer.name}</strong>
                                  </Link>
                                  {customer.tier === "strategic" && (
                                    <span className="queue-tag-wrap">
                                      <StatusBadge tone="strategic">
                                        {t(customerTierKeys.strategic)}
                                      </StatusBadge>
                                    </span>
                                  )}
                                </div>
                                {customer.contact_person && (
                                  <span className="customer-subtle">
                                    {customer.contact_person}
                                  </span>
                                )}
                              </div>
                            </th>
                            <td className="queue-money">
                              {customer.outstanding_balance !== undefined &&
                              customer.outstanding_balance !== null ? (
                                <bdi
                                  dir={locale === "ar" ? "rtl" : "ltr"}
                                  title={`${currency} ${customer.outstanding_balance}`}
                                >
                                  {formatMoneyCompact(
                                    customer.outstanding_balance,
                                    currency,
                                  )}
                                </bdi>
                              ) : (
                                "—"
                              )}
                            </td>
                            <td className="queue-money">
                              <div className="queue-cell-content">
                                {customer.collectible_overdue !== undefined &&
                                customer.collectible_overdue !== null ? (
                                  <bdi
                                    dir={locale === "ar" ? "rtl" : "ltr"}
                                    title={`${currency} ${customer.collectible_overdue}`}
                                  >
                                    {formatMoneyCompact(
                                      customer.collectible_overdue,
                                      currency,
                                    )}
                                  </bdi>
                                ) : (
                                  "—"
                                )}
                                {hasDisputed && customer.disputed_outstanding && (
                                  <span className="customer-disputed-mini">
                                    {t("customers.kpi.disputedNote").replace(
                                      "{amount}",
                                      formatMoneyCompact(
                                        customer.disputed_outstanding,
                                        currency,
                                      ),
                                    )}
                                  </span>
                                )}
                              </div>
                            </td>
                            <td>
                              {customer.risk_level &&
                              customer.risk_score !== undefined &&
                              customer.risk_score !== null ? (
                                <StatusBadge
                                  tone={riskLevelToTone(customer.risk_level)}
                                >
                                  {`${t(riskLevelKeys[customer.risk_level])} · ${formatNumber(customer.risk_score, locale)}`}
                                </StatusBadge>
                              ) : (
                                "—"
                              )}
                            </td>
                            <td>
                              {customer.assigned_collector_name ?? "—"}
                            </td>
                            <td>
                              <div className="queue-cell-content">
                                {customer.credit_limit ? (
                                  <bdi dir={locale === "ar" ? "rtl" : "ltr"}>
                                    {formatMoneyCompact(
                                      customer.credit_limit,
                                      currency,
                                    )}
                                  </bdi>
                                ) : (
                                  <span>—</span>
                                )}
                                <span className="customer-subtle">
                                  {customer.payment_terms.toLowerCase() ===
                                  "unspecified"
                                    ? t("customers.paymentTerms.unspecified")
                                    : customer.payment_terms}
                                </span>
                              </div>
                            </td>
                            <td>
                              <div className="queue-cell-content">
                                {customer.preferred_channel && (
                                  <StatusBadge tone="neutral">
                                    {t(channelKeys[customer.preferred_channel])}
                                  </StatusBadge>
                                )}
                                <span className="customer-subtle">
                                  <bdi dir="ltr">
                                    {customer.phone ??
                                      customer.email ??
                                      t("customers.unavailable")}
                                  </bdi>
                                </span>
                              </div>
                            </td>
                            <td className="queue-open-cell">
                              <Link
                                className="queue-button queue-button-compact"
                                href={`/customers/${encodeURIComponent(customer.id)}`}
                                aria-label={`${t("queue.open")}: ${customer.name}`}
                              >
                                <span>{t("queue.open")}</span>
                                <ChevronInlineIcon
                                  size={13}
                                  rtl={locale === "ar"}
                                />
                              </Link>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="le-table-footer">
                  <PaginationControls
                    totalItems={filteredCustomers.length}
                    currentPage={safePage}
                    pageSize={PAGE_SIZE}
                    onPageChange={setPage}
                  />
                </div>
              </section>
            )}
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
