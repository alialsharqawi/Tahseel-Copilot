"use client";

import { formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";

type PaginationControlsProps = {
  totalItems: number;
  currentPage: number;
  pageSize?: number;
  onPageChange: (page: number) => void;
};

export function PaginationControls({
  totalItems,
  currentPage,
  pageSize = 20,
  onPageChange,
}: PaginationControlsProps) {
  const { locale, t } = useLocale();
  const totalPages = Math.max(1, Math.ceil(totalItems / pageSize));

  if (totalItems <= pageSize) {
    return null;
  }

  const safePage = Math.min(Math.max(1, currentPage), totalPages);
  const start = (safePage - 1) * pageSize + 1;
  const end = Math.min(totalItems, safePage * pageSize);

  const showingLabel = t("pagination.showing")
    .replace("{start}", formatNumber(start, locale))
    .replace("{end}", formatNumber(end, locale))
    .replace("{total}", formatNumber(totalItems, locale));

  const pageOfLabel = t("pagination.pageOf")
    .replace("{page}", formatNumber(safePage, locale))
    .replace("{totalPages}", formatNumber(totalPages, locale));

  return (
    <div
      className="pagination-bar"
      role="group"
      aria-label={t("pagination.label")}
    >
      <span className="pagination-summary" role="status" aria-live="polite">
        {showingLabel}
      </span>
      <div className="pagination-controls">
        <button
          type="button"
          className="btn-secondary pagination-btn"
          disabled={safePage <= 1}
          onClick={() => onPageChange(safePage - 1)}
        >
          {t("pagination.previous")}
        </button>
        <span className="pagination-page-indicator">{pageOfLabel}</span>
        <button
          type="button"
          className="btn-secondary pagination-btn"
          disabled={safePage >= totalPages}
          onClick={() => onPageChange(safePage + 1)}
        >
          {t("pagination.next")}
        </button>
      </div>
    </div>
  );
}
