import type { Locale } from "./dictionaries";

const localeTags: Record<Locale, string> = {
  en: "en-EG",
  ar: "ar-EG",
};

const westernDigits = { numberingSystem: "latn" } as const;

export function formatNumber(value: number, locale: Locale): string {
  return new Intl.NumberFormat(localeTags[locale], westernDigits).format(value);
}

export function formatDate(value: Date | number, locale: Locale): string {
  return new Intl.DateTimeFormat(localeTags[locale], {
    ...westernDigits,
    dateStyle: "medium",
  }).format(value);
}

export function formatDateTime(value: Date | number, locale: Locale): string {
  return new Intl.DateTimeFormat(localeTags[locale], {
    ...westernDigits,
    dateStyle: "medium",
    timeStyle: "short",
  }).format(value);
}

export function formatCurrency(value: number, locale: Locale): string {
  return new Intl.NumberFormat(localeTags[locale], {
    ...westernDigits,
    style: "currency",
    currency: "EGP",
  }).format(value);
}

function incrementDigits(value: string): string {
  const digits = value.split("");
  for (let index = digits.length - 1; index >= 0; index -= 1) {
    if (digits[index] !== "9") {
      digits[index] = String.fromCharCode(digits[index].charCodeAt(0) + 1);
      return digits.join("");
    }
    digits[index] = "0";
  }
  return `1${digits.join("")}`;
}

function roundToTwoDecimals(
  rawInteger: string,
  rawFraction: string,
): { whole: string; fraction: string } {
  const integer = rawInteger.replace(/^0+(?=\d)/, "") || "0";
  const keptFraction = rawFraction.slice(0, 2).padEnd(2, "0");
  let combined = `${integer}${keptFraction}`.replace(/^0+/, "") || "0";

  if ((rawFraction[2] ?? "0") >= "5") {
    combined = incrementDigits(combined);
  }

  const padded = combined.padStart(3, "0");
  return {
    whole: padded.slice(0, -2),
    fraction: padded.slice(-2),
  };
}

/**
 * Format an exact decimal string as EGP currency without lossy Number coercion.
 * Preserves locale currency placement and Western digits (latn) via Intl parts.
 */
export function formatExactCurrency(
  decimalString: string,
  locale: Locale,
): string {
  const trimmed = decimalString.trim();
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(trimmed);
  if (!match) {
    return decimalString;
  }

  const [, sign, rawInteger, rawFraction = ""] = match;
  const { whole, fraction } = roundToTwoDecimals(rawInteger, rawFraction);
  const isNegative = sign === "-" && (whole !== "0" || fraction !== "00");

  const formatter = new Intl.NumberFormat(localeTags[locale], {
    ...westernDigits,
    style: "currency",
    currency: "EGP",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });

  const sampleParts = formatter.formatToParts(isNegative ? -1000 : 1000);
  const groupSeparator =
    sampleParts.find((part) => part.type === "group")?.value ?? ",";
  const groupedWhole = whole.replace(/\B(?=(\d{3})+(?!\d))/g, groupSeparator);

  const templateParts = formatter.formatToParts(isNegative ? -1 : 1);
  return templateParts
    .map((part) => {
      if (part.type === "integer") {
        return groupedWhole;
      }
      if (part.type === "fraction") {
        return fraction;
      }
      return part.value;
    })
    .join("");
}
