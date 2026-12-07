"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { useAuth } from "../components/auth-provider";
import { PaginationControls } from "../components/pagination";
import { useLocale } from "../i18n/locale-provider";
import type { TranslationKey } from "../i18n/dictionaries";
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

type TierFilter = Customer["tier"] | "all";

export default function CustomersPage() {
  const { status: authStatus, refreshSession } = useAuth();
  const { t } = useLocale();
  const [customers, setCustomers] = useState<LoadState<Customer[]>>({
    status: "loading",
  });
  const [retryCount, setRetryCount] = useState(0);
  const [search, setSearch] = useState("");
  const [tierFilter, setTierFilter] = useState<TierFilter>("all");
  const [page, setPage] = useState(1);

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

  const filteredCustomers = useMemo(() => {
    if (customers.status !== "loaded") {
      return [];
    }
    const query = search.trim().toLocaleLowerCase();
    return customers.data.filter((customer) => {
      if (tierFilter !== "all" && customer.tier !== tierFilter) {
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
  }, [customers, search, tierFilter]);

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
  const filtersActive = tierFilter !== "all" || search.trim() !== "";

  return (
    <CustomerPageFrame title="customers.title">
      <div className="customer-directory">
        <p className="customer-intro">
          {t("customers.directory.description")}{" "}
          <Link href="/customers/recall">
            {t("customers.directory.memoryRecall")}
          </Link>
        </p>
        {customers.status === "loading" && (
          <section className="customer-state" role="status" aria-live="polite">
            {t("customers.directory.loading")}
          </section>
        )}
        {customers.status === "error" && (
          <section className="customer-state">
            <p role="alert">{t(customerErrorKey(customers.code))}</p>
            <button type="button" onClick={retry}>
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
                <span>{t("customers.tier")}</span>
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
                  <option value="regular">{t("customers.tier.regular")}</option>
                </select>
              </label>
              {filtersActive && (
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => {
                    setSearch("");
                    setTierFilter("all");
                    setPage(1);
                  }}
                >
                  {t("queue.filter.clear")}
                </button>
              )}
            </form>

            {filteredCustomers.length === 0 ? (
              <p className="customer-empty" role="status">
                {t("customers.directory.noMatches")}
              </p>
            ) : (
              <>
                <ul
                  className="customer-list"
                  aria-label={t("customers.directory.list")}
                >
                  {pagedCustomers.map((customer) => (
                    <li key={customer.id}>
                      <Link
                        className="customer-list-link"
                        href={`/customers/${encodeURIComponent(customer.id)}`}
                      >
                        <span className="customer-list-main">
                          <strong>{customer.name}</strong>
                          <span>
                            {t("customers.tier")}:{" "}
                            {t(customerTierKeys[customer.tier])}
                          </span>
                        </span>
                        <span className="customer-list-meta">
                          {customer.phone || customer.email ? (
                            <bdi dir="ltr">
                              {customer.phone ?? customer.email}
                            </bdi>
                          ) : (
                            t("customers.unavailable")
                          )}
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
                <PaginationControls
                  totalItems={filteredCustomers.length}
                  currentPage={safePage}
                  pageSize={PAGE_SIZE}
                  onPageChange={setPage}
                />
              </>
            )}
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
