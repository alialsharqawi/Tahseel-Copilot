"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { useAuth } from "../components/auth-provider";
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

const customerTierKeys: Record<Customer["tier"], TranslationKey> = {
  strategic: "customers.tier.strategic",
  regular: "customers.tier.regular",
};

export default function CustomersPage() {
  const { status: authStatus, refreshSession } = useAuth();
  const { t } = useLocale();
  const [customers, setCustomers] = useState<LoadState<Customer[]>>({
    status: "loading",
  });
  const [retryCount, setRetryCount] = useState(0);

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
          <ul className="customer-list" aria-label={t("customers.directory.list")}>
            {customers.data.map((customer) => (
              <li key={customer.id}>
                <Link
                  className="customer-list-link"
                  href={`/customers/${encodeURIComponent(customer.id)}`}
                >
                  <span className="customer-list-main">
                    <strong>{customer.name}</strong>
                    <span>
                      {t("customers.tier")}: {t(customerTierKeys[customer.tier])}
                    </span>
                  </span>
                  <span className="customer-list-meta">
                    {customer.phone ?? customer.email ?? t("customers.unavailable")}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </CustomerPageFrame>
  );
}
