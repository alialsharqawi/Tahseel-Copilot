"use client";

import { useId } from "react";
import Link from "next/link";

import { formatMoneyCompact } from "./formatters";

export type AgingChartBucket = {
  key: string;
  label: string;
  total: string;
  disputed: string;
};

export type AgingBarChartProps = {
  buckets: AgingChartBucket[];
  currency: string;
  ariaLabel: string;
  totalLegend: string;
  disputedLegend: string;
  totalPrefix?: string;
  disputedPrefix?: string;
  rtl?: boolean;
};

export type RiskTierKey = "critical" | "high" | "medium" | "low";

export type RiskDistributionTier = {
  key: RiskTierKey;
  label: string;
  count: number;
  accountsLabel: string;
  exposure: string;
  href?: string;
};

export type RiskDistributionChartProps = {
  tiers: RiskDistributionTier[];
  currency: string;
  ariaLabel: string;
  rtl?: boolean;
};

export type ExpectedCashRangeBarProps = {
  low: string;
  expected: string;
  high: string;
  lowLabel: string;
  expectedLabel: string;
  highLabel: string;
  ariaLabel: string;
  rtl?: boolean;
};

const riskTierColors: Record<RiskTierKey, string> = {
  critical: "#b91c1c",
  high: "#ea580c",
  medium: "#d97706",
  low: "#15803d",
};

function toNonNegativeMagnitude(decimalString: string): number {
  const parsed = Number.parseFloat(decimalString);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
}

export function AgingBarChart({
  buckets,
  currency,
  ariaLabel,
  totalLegend,
  disputedLegend,
  totalPrefix,
  disputedPrefix,
  rtl = false,
}: AgingBarChartProps) {
  const patternId = useId();
  const chartWidth = 560;
  const barHeight = 14;
  const moneyDir = /[\u0600-\u06FF]/.test(currency) ? "rtl" : "ltr";
  const maxTotal = buckets.reduce(
    (highest, bucket) => Math.max(highest, toNonNegativeMagnitude(bucket.total)),
    0,
  );

  return (
    <div className="chart-block">
      <div className="chart-legend" aria-hidden="true">
        <span className="chart-legend-item">
          <span className="chart-swatch chart-swatch-total" />
          <span>{totalLegend}</span>
        </span>
        <span className="chart-legend-item">
          <span className="chart-swatch chart-swatch-disputed" />
          <span>{disputedLegend}</span>
        </span>
      </div>
      <div
        className="aging-chart-rows"
        role="img"
        aria-label={ariaLabel}
      >
        {buckets.map((bucket, index) => {
          const totalMag = toNonNegativeMagnitude(bucket.total);
          const disputedMag = Math.min(
            totalMag,
            toNonNegativeMagnitude(bucket.disputed),
          );
          const totalBarWidth =
            maxTotal > 0 && totalMag > 0
              ? Math.max(6, (totalMag / maxTotal) * chartWidth)
              : 0;
          const disputedBarWidth =
            maxTotal > 0 && disputedMag > 0
              ? Math.min(
                  totalBarWidth,
                  Math.max(4, (disputedMag / maxTotal) * chartWidth),
                )
              : 0;
          const totalBarX = rtl ? chartWidth - totalBarWidth : 0;
          const disputedBarX = rtl ? chartWidth - disputedBarWidth : 0;
          const compactTotal = formatMoneyCompact(bucket.total, currency);
          const compactDisputed =
            disputedMag > 0
              ? formatMoneyCompact(bucket.disputed, currency)
              : null;
          const rowPatternId = `${patternId}-${index}`;

          return (
            <div className="aging-bar-row" key={bucket.key}>
              <div className="aging-bar-row-header">
                {bucket.label}{" "}
                <span className="aging-bar-values">
                  {totalPrefix && (
                    <span className="aging-bar-prefix">{totalPrefix}</span>
                  )}
                  <bdi className="aging-bar-total" dir={moneyDir}>
                    {compactTotal}
                  </bdi>
                  {compactDisputed && (
                    <>
                      {" · "}
                      {disputedPrefix && (
                        <span className="aging-bar-prefix aging-bar-disputed">
                          {disputedPrefix}
                        </span>
                      )}
                      <bdi className="aging-bar-disputed" dir={moneyDir}>
                        {compactDisputed}
                      </bdi>
                    </>
                  )}
                </span>
              </div>
              <svg
                aria-hidden="true"
                focusable="false"
                viewBox={`0 0 ${chartWidth} ${barHeight}`}
                className="chart-svg aging-bar-svg"
              >
                {disputedBarWidth > 0 && (
                  <defs>
                    <pattern
                      id={rowPatternId}
                      width="8"
                      height="8"
                      patternUnits="userSpaceOnUse"
                      patternTransform="rotate(45)"
                    >
                      <rect width="8" height="8" fill="#fef3c7" />
                      <rect width="4" height="8" fill="#d97706" />
                    </pattern>
                  </defs>
                )}
                <rect
                  x={0}
                  y={0}
                  width={chartWidth}
                  height={barHeight}
                  rx={4}
                  fill="#e8eef5"
                />
                {totalBarWidth > 0 && (
                  <rect
                    x={totalBarX}
                    y={0}
                    width={totalBarWidth}
                    height={barHeight}
                    rx={4}
                    fill="#1e3a5f"
                  />
                )}
                {disputedBarWidth > 0 && (
                  <rect
                    x={disputedBarX}
                    y={0}
                    width={disputedBarWidth}
                    height={barHeight}
                    rx={4}
                    fill={`url(#${rowPatternId})`}
                    stroke="#b45309"
                    strokeWidth={1}
                  />
                )}
              </svg>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function RiskDistributionChart({
  tiers,
  currency,
  ariaLabel,
  rtl = false,
}: RiskDistributionChartProps) {
  const chartWidth = 560;
  const barHeight = 20;
  const moneyDir = /[\u0600-\u06FF]/.test(currency) ? "rtl" : "ltr";
  const totalExposure = tiers.reduce(
    (sum, tier) => sum + toNonNegativeMagnitude(tier.exposure),
    0,
  );
  const totalCount = tiers.reduce((sum, tier) => sum + tier.count, 0);
  const useExposure = totalExposure > 0;
  const denominator = useExposure ? totalExposure : totalCount;

  const segments = tiers.reduce<
    Array<{
      key: RiskTierKey;
      x: number;
      width: number;
      color: string;
    }>
  >((acc, tier) => {
    const value = useExposure
      ? toNonNegativeMagnitude(tier.exposure)
      : tier.count;
    if (denominator <= 0 || value <= 0) {
      return acc;
    }
    const width = (value / denominator) * chartWidth;
    const consumed = acc.reduce((sum, item) => sum + item.width, 0);
    const x = rtl ? chartWidth - consumed - width : consumed;
    acc.push({
      key: tier.key,
      x,
      width,
      color: riskTierColors[tier.key],
    });
    return acc;
  }, []);

  return (
    <div className="chart-block">
      <svg
        role="img"
        aria-label={ariaLabel}
        viewBox={`0 0 ${chartWidth} ${barHeight + 8}`}
        className="chart-svg risk-chart-svg"
      >
        <title>{ariaLabel}</title>
        <rect
          x={0}
          y={4}
          width={chartWidth}
          height={barHeight}
          rx={6}
          fill="#e8eef5"
        />
        {segments.map((segment) => (
          <rect
            key={segment.key}
            x={segment.x}
            y={4}
            width={segment.width}
            height={barHeight}
            rx={segments.length === 1 ? 6 : 2}
            fill={segment.color}
          />
        ))}
      </svg>
      <div className="dashboard-risk-grid">
        {tiers.map((tier) => {
          const exactExposure = `${currency} ${tier.exposure}`;
          const cardContent = (
            <>
              <div className="dashboard-risk-card-head">
                <span
                  className="chart-tier-dot"
                  style={{ backgroundColor: riskTierColors[tier.key] }}
                  aria-hidden="true"
                />
                <strong>{tier.label}</strong>
              </div>
              <span className="dashboard-risk-count">{tier.accountsLabel}</span>
              <bdi
                className="dashboard-money"
                dir={moneyDir}
                tabIndex={tier.href ? undefined : 0}
                aria-label={exactExposure}
                data-exact={exactExposure}
                title={exactExposure}
              >
                <span aria-hidden="true">
                  {formatMoneyCompact(tier.exposure, currency)}
                </span>
              </bdi>
            </>
          );

          if (tier.href) {
            return (
              <Link
                key={tier.key}
                href={tier.href}
                className={`dashboard-risk-card dashboard-risk-card-${tier.key} dashboard-risk-card-link`}
              >
                {cardContent}
              </Link>
            );
          }

          return (
            <div
              key={tier.key}
              className={`dashboard-risk-card dashboard-risk-card-${tier.key}`}
            >
              {cardContent}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function ExpectedCashRangeBar({
  low,
  expected,
  high,
  lowLabel,
  expectedLabel,
  highLabel,
  ariaLabel,
  rtl = false,
}: ExpectedCashRangeBarProps) {
  const lowValue = toNonNegativeMagnitude(low);
  const expectedValue = toNonNegativeMagnitude(expected);
  const highValue = toNonNegativeMagnitude(high);
  const ratio =
    highValue > lowValue
      ? Math.min(1, Math.max(0, (expectedValue - lowValue) / (highValue - lowValue)))
      : 0.5;
  const normalizedPos = rtl ? 1 - ratio : ratio;
  const trackStart = 14;
  const trackWidth = 252;
  const markerX = trackStart + normalizedPos * trackWidth;
  const markerY = 17;
  const diamondPoints = `${markerX},${markerY - 7} ${markerX + 7},${markerY} ${markerX},${markerY + 7} ${markerX - 7},${markerY}`;

  return (
    <div className="range-bar-block">
      <svg
        role="img"
        aria-label={ariaLabel}
        viewBox="0 0 280 34"
        className="chart-svg range-chart-svg"
      >
        <title>{ariaLabel}</title>
        <rect
          x={trackStart}
          y={13}
          width={trackWidth}
          height={8}
          rx={4}
          fill="#dbeafe"
          stroke="#93c5fd"
          strokeWidth={1}
        />
        <circle cx={trackStart} cy={markerY} r={4} fill="#64748b" />
        <circle
          cx={trackStart + trackWidth}
          cy={markerY}
          r={4}
          fill="#64748b"
        />
        <polygon
          points={diamondPoints}
          fill="#1d4ed8"
          stroke="#ffffff"
          strokeWidth={2}
        />
      </svg>
      <div className="range-bar-labels" aria-hidden="true">
        <span>{lowLabel}</span>
        <span>{expectedLabel}</span>
        <span>{highLabel}</span>
      </div>
    </div>
  );
}
