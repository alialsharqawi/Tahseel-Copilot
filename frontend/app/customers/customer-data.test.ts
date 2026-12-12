// @vitest-environment node

import { describe, expect, it } from "vitest";

import {
  parseCustomer,
  parseCustomerInvoiceList,
  parseCustomerNote,
  parseCustomerPayments,
  parseCustomerRisk,
  parsePromiseRecord,
} from "./customer-data";

const customer = {
  id: "62a0b0c1-3a4b-4c5d-8e9f-0123456789ab",
  tenant_id: "9f1d7b49-9e82-4c59-a586-793c858b00c8",
  name: "Northstar Supplies",
  phone: null,
  email: null,
  credit_limit: "125000.00",
  payment_terms: "30 days",
  tier: "strategic",
  sales_rep: null,
  assigned_collector: null,
  preferred_channel: null,
  contact_person: null,
  status: "active",
  created_at: "2026-01-03T08:30:00Z",
};

describe("customer API response parsing", () => {
  it("accepts the customer summary schema and preserves decimal strings", () => {
    expect(parseCustomer(customer)).toMatchObject({
      id: customer.id,
      credit_limit: "125000.00",
      payment_terms: "30 days",
    });
  });

  it("rejects incomplete or malformed customer summaries", () => {
    const missingCreditLimit: Record<string, unknown> = { ...customer };
    delete missingCreditLimit.credit_limit;
    expect(parseCustomer(missingCreditLimit)).toBeNull();
    expect(
      parseCustomer({ ...customer, credit_limit: "1e9" }),
    ).toBeNull();
    expect(parseCustomer({ ...customer, tier: "core" })).toBeNull();
    expect(parseCustomer({ ...customer, preferred_channel: "phone" })).toBeNull();
    expect(parseCustomer({ ...customer, status: "paused" })).toBeNull();
  });

  it("accepts only documented risk fields and non-negative factor points", () => {
    const score = {
      score: 42,
      level: "MEDIUM",
      calculated_at: "2026-11-29T10:00:00Z",
      factors: [
        {
          factor: "days_overdue",
          points: 12,
          detail: "oldest overdue invoice is 20 days overdue",
        },
      ],
    };

    expect(parseCustomerRisk(score)?.factors[0].points).toBe(12);
    expect(
      parseCustomerRisk({
        ...score,
        factors: [{ ...score.factors[0], points: -1 }],
      }),
    ).toBeNull();
  });

  it("preserves author, source, timestamp, and backend promise status", () => {
    const note = {
      id: "45d61b5b-ddb0-4b9d-9c9b-e6dc5c09ed71",
      note_type: "collector",
      text: "Follow up next week.",
      author_id: "c7444fd9-912c-4a56-9330-a3b6b323a893",
      source: "ui",
      created_at: "2026-11-28T15:15:00Z",
      deleted_at: null,
    };
    const promise = {
      id: "61b81a37-3a85-420d-a6bf-6befa26c7aa8",
      invoice_id: "472ce490-3471-4f5f-87fd-76a519639e59",
      promised_amount: "500.00",
      promise_date: "2026-12-10",
      status: "pending",
      source: "ui",
      recorded_by: note.author_id,
      created_at: "2026-11-28T15:30:00Z",
      resolved_at: null,
      deleted_at: null,
    };

    expect(parseCustomerNote(note)?.author_id).toBe(note.author_id);
    expect(parsePromiseRecord(promise)?.status).toBe("pending");
    expect(parsePromiseRecord({ ...promise, source: null })?.source).toBeNull();
    expect(parsePromiseRecord({ ...promise, source: "guessed" })).toBeNull();
    expect(
      parsePromiseRecord({ ...promise, promise_date: "2026-02-30" }),
    ).toBeNull();
  });

  it("accepts T-013 invoice totals and payment-backed invoice rows", () => {
    const invoiceList = {
      report_date: "2026-12-02",
      total_outstanding: "750.00",
      overdue_amount: "750.00",
      invoices: [
        {
          id: "472ce490-3471-4f5f-87fd-76a519639e59",
          invoice_number: "INV-1001",
          amount: "1000.00",
          paid_amount: "250.00",
          balance: "750.00",
          due_date: "2026-11-20",
          status: "open",
          days_overdue: 12,
        },
      ],
    };
    const payments = [
      {
        id: "a7aa9515-891a-416f-853e-28bd7a3a0012",
        invoice_id: "472ce490-3471-4f5f-87fd-76a519639e59",
        invoice_number: "INV-1001",
        amount: "250.00",
        payment_date: "2026-11-25",
        method: "bank_transfer",
      },
    ];

    expect(parseCustomerInvoiceList(invoiceList)?.invoices[0]).toMatchObject({
      amount: "1000.00",
      paid_amount: "250.00",
      balance: "750.00",
      days_overdue: 12,
    });

    const withCredit = {
      ...invoiceList,
      total_credit_balance: "10000.00",
      invoices: [
        { ...invoiceList.invoices[0], credit_balance: "10000.00" },
      ],
    };
    const parsedWithCredit = parseCustomerInvoiceList(withCredit);
    expect(parsedWithCredit?.total_credit_balance).toBe("10000.00");
    expect(parsedWithCredit?.invoices[0].credit_balance).toBe("10000.00");
    expect(
      parseCustomerInvoiceList({ ...invoiceList, total_credit_balance: "-5" }),
    ).toBeNull();
    expect(
      parseCustomerInvoiceList({
        ...invoiceList,
        invoices: [{ ...invoiceList.invoices[0], credit_balance: 100 }],
      }),
    ).toBeNull();
    expect(parseCustomerPayments(payments)?.[0].invoice_number).toBe("INV-1001");
    expect(
      parseCustomerInvoiceList({
        ...invoiceList,
        invoices: [{ ...invoiceList.invoices[0], days_overdue: -1 }],
      }),
    ).toBeNull();
    expect(
      parseCustomerPayments([{ ...payments[0], invoice_number: "" }]),
    ).toBeNull();
  });
});
