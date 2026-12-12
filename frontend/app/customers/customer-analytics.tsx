"use client";

import { useId, useMemo, useState } from "react";

import { formatMoneyCompact } from "../dashboard/formatters";
import type { Locale, TranslationKey } from "../i18n/dictionaries";
import { formatNumber } from "../i18n/formatters";
import type { CustomerInvoice, CustomerPayment } from "./customer-data";

export type CustomerAnalyticsSummary = {
  totalInvoiced: number;
  totalPaid: number;
  collectibleOverdue: number;
  disputedBalance: number;
  currentBalance: number;
  collectionRatePct: number;
};

export function computeCustomerAnalytics(
  invoices: readonly CustomerInvoice[],
): CustomerAnalyticsSummary {
  let totalInvoiced = 0;
  let totalPaid = 0;
  let collectibleOverdue = 0;
  let disputedBalance = 0;
  let currentBalance = 0;

  for (const inv of invoices) {
    const amount = Number.parseFloat(inv.amount) || 0;
    const paid = Math.min(amount, Number.parseFloat(inv.paid_amount) || 0);
    const balance =
      inv.balance !== null ? Math.max(0, Number.parseFloat(inv.balance) || 0) : 0;

    totalInvoiced += amount;
    totalPaid += paid;
    if (balance > 0) {
      if (inv.status === "disputed") {
        disputedBalance += balance;
      } else if (inv.days_overdue !== null && inv.days_overdue > 0) {
        collectibleOverdue += balance;
      } else {
        currentBalance += balance;
      }
    }
  }

  const collectionRatePct =
    totalInvoiced > 0 ? Math.min(100, (totalPaid / totalInvoiced) * 100) : 0;

  return {
    totalInvoiced,
    totalPaid,
    collectibleOverdue,
    disputedBalance,
    currentBalance,
    collectionRatePct,
  };
}

const methodColors: Record<string, string> = {
  cash: "#15803d",
  check: "#1d4ed8",
  bank_transfer: "#5b21b6",
  import: "#64748b",
};

const methodLabelKeys: Record<string, TranslationKey> = {
  cash: "customers.payments.method.cash",
  check: "customers.payments.method.check",
  bank_transfer: "customers.payments.method.bank_transfer",
  import: "customers.payments.method.import",
};

export function CustomerAnalyticsCharts({
  invoices,
  payments,
  locale,
  t,
}: {
  invoices: readonly CustomerInvoice[];
  payments: readonly CustomerPayment[];
  locale: Locale;
  t: (key: TranslationKey) => string;
}) {
  const patternId = useId();
  const currency = t("dashboard.currency");
  const rtl = locale === "ar";
  const summary = useMemo(() => computeCustomerAnalytics(invoices), [invoices]);
  const [hoveredMonth, setHoveredMonth] = useState<{
    month: string;
    total: number;
  } | null>(null);

  const balanceSegments = useMemo(() => {
    const total =
      summary.totalPaid +
      summary.collectibleOverdue +
      summary.disputedBalance +
      summary.currentBalance;
    if (total <= 0) {
      return [];
    }
    const raw = [
      {
        key: "paid",
        label: t("customers.analytics.paid"),
        value: summary.totalPaid,
        color: "#15803d",
        swatchClass: "le-swatch-paid",
        striped: false,
      },
      {
        key: "current",
        label: t("customers.analytics.current"),
        value: summary.currentBalance,
        color: "#1e3a5f",
        swatchClass: "le-swatch-current",
        striped: false,
      },
      {
        key: "overdue",
        label: t("customers.analytics.collectibleOverdue"),
        value: summary.collectibleOverdue,
        color: "#ea580c",
        swatchClass: "le-swatch-overdue",
        striped: false,
      },
      {
        key: "disputed",
        label: t("customers.analytics.disputed"),
        value: summary.disputedBalance,
        color: "#d97706",
        swatchClass: "le-swatch-disputed",
        striped: true,
      },
    ].filter((seg) => seg.value > 0);

    const width = 920;
    let consumed = 0;
    return raw.map((seg) => {
      const segWidth = (seg.value / total) * width;
      const x = rtl ? width - consumed - segWidth : consumed;
      consumed += segWidth;
      return {
        ...seg,
        x,
        width: segWidth,
        pct: Math.round((seg.value / total) * 1000) / 10,
      };
    });
  }, [summary, rtl, t]);

  const monthlyPayments = useMemo(() => {
    const byMonth = new Map<string, number>();
    for (const payment of payments) {
      const monthKey = payment.payment_date.slice(0, 7);
      const amount = Number.parseFloat(payment.amount) || 0;
      if (amount > 0) {
        byMonth.set(monthKey, (byMonth.get(monthKey) ?? 0) + amount);
      }
    }
    return Array.from(byMonth.entries())
      .sort(([a], [b]) => a.localeCompare(b))
      .slice(-10)
      .map(([month, total]) => ({
        month,
        shortLabel: month.slice(5),
        total,
      }));
  }, [payments]);

  const paymentMethods = useMemo(() => {
    const byMethod = new Map<string, number>();
    let total = 0;
    for (const payment of payments) {
      const key = payment.method.trim().toLowerCase() || "import";
      const amount = Number.parseFloat(payment.amount) || 0;
      if (amount > 0) {
        byMethod.set(key, (byMethod.get(key) ?? 0) + amount);
        total += amount;
      }
    }
    const entries = Array.from(byMethod.entries()).sort((a, b) => b[1] - a[1]);
    const radius = 42;
    const circumference = 2 * Math.PI * radius;
    const items = entries.reduce<
      Array<{
        key: string;
        label: string;
        amount: number;
        pct: number;
        color: string;
        dash: number;
        offset: number;
        circumference: number;
      }>
    >((acc, [key, amount]) => {
      const ratio = total > 0 ? amount / total : 0;
      const dash = ratio * circumference;
      const prev = acc[acc.length - 1];
      const offset = prev ? prev.offset + prev.dash : 0;
      acc.push({
        key,
        label: methodLabelKeys[key] ? t(methodLabelKeys[key]) : key,
        amount,
        pct: Math.round(ratio * 100),
        color: methodColors[key] ?? "#475569",
        dash,
        offset,
        circumference,
      });
      return acc;
    }, []);
    return {
      total,
      items,
    };
  }, [payments, t]);

  const maxMonthly = monthlyPayments.reduce(
    (highest, item) => Math.max(highest, item.total),
    0,
  );

  return (
    <div className="le-analytics-stack">
      {/* Full-width Balance & Collection Breakdown Card */}
      <section className="le-card">
        <div className="le-card-header">
          <h2 className="le-card-title">{t("customers.analytics.balanceTitle")}</h2>
          {summary.totalInvoiced > 0 && (
            <span className="le-chart-readout">
              <bdi dir={rtl ? "rtl" : "ltr"}>
                {formatMoneyCompact(summary.totalInvoiced.toFixed(2), currency)}
              </bdi>
            </span>
          )}
        </div>
        <div className="le-card-body">
          {balanceSegments.length === 0 ? (
            <p className="customer-subtle">
              {t("customers.analytics.noPaymentsChart")}
            </p>
          ) : (
            <>
              <svg
                role="img"
                aria-label={t("customers.analytics.balanceTitle")}
                viewBox="0 0 920 34"
                className="le-stacked-svg"
              >
                <defs>
                  <pattern
                    id={patternId}
                    width="8"
                    height="8"
                    patternUnits="userSpaceOnUse"
                    patternTransform="rotate(45)"
                  >
                    <rect width="8" height="8" fill="#fef3c7" />
                    <rect width="4" height="8" fill="#f59e0b" />
                  </pattern>
                </defs>
                <rect x={0} y={5} width={920} height={24} rx={8} fill="#f1f5f9" />
                {balanceSegments.map((seg) => (
                  <rect
                    key={seg.key}
                    x={seg.x}
                    y={5}
                    width={Math.max(4, seg.width)}
                    height={24}
                    rx={balanceSegments.length === 1 ? 8 : 3}
                    fill={seg.striped ? `url(#${patternId})` : seg.color}
                    stroke={seg.striped ? "#b45309" : "#ffffff"}
                    strokeWidth={1.5}
                  >
                    <title>{`${seg.label}: ${formatMoneyCompact(seg.value.toFixed(2), currency)} (${seg.pct}%)`}</title>
                  </rect>
                ))}
              </svg>

              <div className="le-breakdown-legend">
                {balanceSegments.map((seg) => (
                  <div key={seg.key} className="le-legend-item">
                    <div className="le-legend-head">
                      <span
                        className={`le-swatch ${seg.swatchClass}`}
                        aria-hidden="true"
                      />
                      <span>{seg.label}</span>
                    </div>
                    <strong className="le-legend-val">
                      <bdi dir={rtl ? "rtl" : "ltr"}>
                        {formatMoneyCompact(seg.value.toFixed(2), currency)}
                      </bdi>
                    </strong>
                    <span className="le-legend-meta">
                      {formatNumber(seg.pct, locale)}%
                    </span>
                  </div>
                ))}
              </div>
            </>
          )}
        </div>
      </section>

      {/* Full-width Payment History & Method Mix Card */}
      <section className="le-card">
        <div className="le-card-header">
          <h2 className="le-card-title">{t("customers.analytics.paymentsTitle")}</h2>
          {payments.length > 0 && (
            <span className="le-chart-readout">
              {hoveredMonth ? (
                <bdi dir={rtl ? "rtl" : "ltr"}>
                  {`${hoveredMonth.month} · ${formatMoneyCompact(hoveredMonth.total.toFixed(2), currency)}`}
                </bdi>
              ) : (
                <bdi dir={rtl ? "rtl" : "ltr"}>
                  {`${t("customers.analytics.totalCollected")}: ${formatMoneyCompact(paymentMethods.total.toFixed(2), currency)}`}
                </bdi>
              )}
            </span>
          )}
        </div>
        <div className="le-card-body">
          {payments.length === 0 ? (
            <p className="customer-subtle">
              {t("customers.analytics.noPaymentsChart")}
            </p>
          ) : (
            <div className="le-charts-split">
              <div className="le-chart-box">
                <svg
                  role="img"
                  aria-label={t("customers.analytics.paymentsTitle")}
                  viewBox="0 0 460 154"
                  className="le-bars-svg"
                >
                  {[24, 62, 100, 128].map((gridY) => (
                    <line
                      key={gridY}
                      x1={8}
                      x2={452}
                      y1={gridY}
                      y2={gridY}
                      stroke="#e2e8f0"
                      strokeDasharray={gridY === 128 ? undefined : "3 3"}
                      strokeWidth={1}
                    />
                  ))}
                  {monthlyPayments.map((item, idx) => {
                    const count = Math.max(monthlyPayments.length, 1);
                    const slot = 444 / count;
                    const barW = Math.min(34, slot * 0.56);
                    const barH =
                      maxMonthly > 0
                        ? Math.max(8, (item.total / maxMonthly) * 102)
                        : 0;
                    const x = 8 + idx * slot + (slot - barW) / 2;
                    const y = 128 - barH;
                    const isHovered = hoveredMonth?.month === item.month;
                    return (
                      <g
                        key={item.month}
                        onMouseEnter={() => setHoveredMonth(item)}
                        onMouseLeave={() => setHoveredMonth(null)}
                        style={{ cursor: "pointer" }}
                      >
                        <rect
                          x={x}
                          y={y}
                          width={barW}
                          height={barH}
                          rx={5}
                          fill={isHovered ? "#0c1b2e" : "#1d4ed8"}
                          opacity={isHovered ? 1 : 0.88}
                        >
                          <title>{`${item.month}: ${formatMoneyCompact(item.total.toFixed(2), currency)}`}</title>
                        </rect>
                        <text
                          x={x + barW / 2}
                          y={146}
                          textAnchor="middle"
                          className="customer-chart-tick"
                        >
                          {item.shortLabel}
                        </text>
                      </g>
                    );
                  })}
                </svg>
              </div>

              <div className="le-donut-layout">
                <svg
                  viewBox="0 0 120 120"
                  className="le-donut-svg"
                  aria-hidden="true"
                >
                  <circle
                    cx={60}
                    cy={60}
                    r={42}
                    fill="none"
                    stroke="#f1f5f9"
                    strokeWidth={14}
                  />
                  {paymentMethods.items.map((item) => (
                    <circle
                      key={item.key}
                      cx={60}
                      cy={60}
                      r={42}
                      fill="none"
                      stroke={item.color}
                      strokeWidth={14}
                      strokeDasharray={`${item.dash} ${item.circumference}`}
                      strokeDashoffset={-item.offset}
                      transform="rotate(-90 60 60)"
                    />
                  ))}
                  <text
                    x={60}
                    y={57}
                    textAnchor="middle"
                    className="le-donut-center-num"
                  >
                    {formatNumber(payments.length, locale)}
                  </text>
                  <text
                    x={60}
                    y={72}
                    textAnchor="middle"
                    className="le-donut-center-sub"
                  >
                    {locale === "ar" ? "دفعة" : "txns"}
                  </text>
                </svg>

                <ul className="le-method-list">
                  {paymentMethods.items.map((item) => (
                    <li key={item.key} className="le-method-row">
                      <span className="le-method-name">
                        <span
                          className="chart-tier-dot"
                          style={{ backgroundColor: item.color }}
                          aria-hidden="true"
                        />
                        <span>{item.label}</span>
                      </span>
                      <strong className="dashboard-money">
                        {formatNumber(item.pct, locale)}%
                      </strong>
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
