import type { Locale } from "../../i18n/dictionaries";
import { formatNumber } from "../../i18n/formatters";

type ArabicForms = {
  zero: string;
  one: string;
  two: string;
  few: string; // 3..10
  many: string; // 11..99
  other: string; // 100+
};

function formatArabicPlural(count: number, forms: ArabicForms): string {
  const abs = Math.abs(Math.trunc(count));
  const formatted = formatNumber(count, "ar");
  if (abs === 0) {
    return `${formatted} ${forms.zero}`;
  }
  if (abs === 1) {
    return forms.one;
  }
  if (abs === 2) {
    return forms.two;
  }
  const mod100 = abs % 100;
  if (mod100 >= 3 && mod100 <= 10) {
    return `${formatted} ${forms.few}`;
  }
  if (mod100 >= 11 && mod100 <= 99) {
    return `${formatted} ${forms.many}`;
  }
  return `${formatted} ${forms.other}`;
}

export function formatAccountCount(count: number, locale: Locale): string {
  if (locale === "ar") {
    return formatArabicPlural(count, {
      zero: "حساب",
      one: "حساب واحد",
      two: "حسابان",
      few: "حسابات",
      many: "حساباً",
      other: "حساب",
    });
  }
  return `${formatNumber(count, "en")} ${count === 1 ? "account" : "accounts"}`;
}

export function formatInvoiceCount(count: number, locale: Locale): string {
  if (locale === "ar") {
    return formatArabicPlural(count, {
      zero: "فاتورة",
      one: "فاتورة واحدة",
      two: "فاتورتان",
      few: "فواتير",
      many: "فاتورة",
      other: "فاتورة",
    });
  }
  return `${formatNumber(count, "en")} ${count === 1 ? "invoice" : "invoices"}`;
}

export function formatDaysValue(wholeDecimal: string, locale: Locale): string {
  if (locale === "ar") {
    const parsed = Number.parseInt(wholeDecimal, 10);
    if (!Number.isFinite(parsed)) {
      return `${wholeDecimal} يوم`;
    }
    const abs = Math.abs(parsed);
    const mod100 = abs % 100;
    const unit =
      abs === 1
        ? "يوم"
        : abs === 2
          ? "يومان"
          : mod100 >= 3 && mod100 <= 10
            ? "أيام"
            : mod100 >= 11 && mod100 <= 99
              ? "يوماً"
              : "يوم";
    return `\u2066${wholeDecimal}\u2069 ${unit}`;
  }
  return `${wholeDecimal} days`;
}

export function formatDaysNatural(count: number, locale: Locale): string {
  if (locale === "ar") {
    return formatArabicPlural(count, {
      zero: "أيام",
      one: "يوم واحد",
      two: "يومان",
      few: "أيام",
      many: "يوماً",
      other: "يوم",
    });
  }
  return `${formatNumber(count, "en")} ${count === 1 ? "day" : "days"}`;
}

export function formatUserCount(count: number, locale: Locale): string {
  if (locale === "ar") {
    return formatArabicPlural(count, {
      zero: "مستخدمين",
      one: "مستخدم واحد",
      two: "مستخدمان",
      few: "مستخدمين",
      many: "مستخدماً",
      other: "مستخدم",
    });
  }
  return `${formatNumber(count, "en")} ${count === 1 ? "user" : "users"}`;
}

export function formatRuleCount(count: number, locale: Locale): string {
  if (locale === "ar") {
    return formatArabicPlural(count, {
      zero: "قواعد",
      one: "قاعدة واحدة",
      two: "قاعدتان",
      few: "قواعد",
      many: "قاعدة",
      other: "قاعدة",
    });
  }
  return `${formatNumber(count, "en")} ${count === 1 ? "rule" : "rules"}`;
}

export function formatDocumentCount(count: number, locale: Locale): string {
  if (locale === "ar") {
    return formatArabicPlural(count, {
      zero: "مستندات",
      one: "مستند واحد",
      two: "مستندان",
      few: "مستندات",
      many: "مستنداً",
      other: "مستند",
    });
  }
  return `${formatNumber(count, "en")} ${count === 1 ? "document" : "documents"}`;
}
