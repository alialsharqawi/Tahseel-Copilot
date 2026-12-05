type DecimalString = string;

const compactScales = [
  { threshold: "1000000000000", shift: 12, suffix: "T" },
  { threshold: "1000000000", shift: 9, suffix: "B" },
  { threshold: "1000000", shift: 6, suffix: "M" },
  { threshold: "1000", shift: 3, suffix: "K" },
] as const;

function incrementInteger(value: string): string {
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

function roundedDecimal(
  integer: string,
  fraction: string,
  shift: number,
  places: number,
): string {
  const allDigits = `${integer}${fraction}`;
  const decimalPosition = integer.length - shift;
  const whole =
    decimalPosition > 0
      ? allDigits.slice(0, decimalPosition)
      : "0";
  const shiftedFraction =
    decimalPosition >= 0
      ? allDigits.slice(decimalPosition)
      : `${"0".repeat(-decimalPosition)}${allDigits}`;
  const keptFraction = shiftedFraction.slice(0, places).padEnd(places, "0");
  let roundedDigits = `${whole}${keptFraction}`.replace(/^0+/, "") || "0";

  if ((shiftedFraction[places] ?? "0") >= "5") {
    roundedDigits = incrementInteger(roundedDigits);
  }

  return places === 0
    ? roundedDigits
    : `${roundedDigits.padStart(places + 1, "0").slice(0, -places)}.${roundedDigits
        .padStart(places + 1, "0")
        .slice(-places)}`;
}

function meetsThreshold(integer: string, threshold: string): boolean {
  const normalized = integer.replace(/^0+(?=\d)/, "");
  return (
    normalized.length > threshold.length ||
    (normalized.length === threshold.length && normalized >= threshold)
  );
}

/** Compact a decimal string without converting the amount to a JS number. */
export function formatMoneyCompact(
  value: DecimalString,
  currency: string,
): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
  if (!match) {
    throw new TypeError("Money values must be decimal strings.");
  }

  const [, sign, rawInteger, fraction = ""] = match;
  const integer = rawInteger.replace(/^0+(?=\d)/, "");
  const scale = compactScales.find(({ threshold }) =>
    meetsThreshold(integer, threshold),
  );
  const scaled = roundedDecimal(
    integer,
    fraction,
    scale?.shift ?? 0,
    scale ? 1 : 2,
  );

  return `${currency} ${sign}${scaled}${scale?.suffix ?? ""}`;
}

export function formatPercentage(value: DecimalString | null): string | null {
  if (value === null || !/^-?\d+(?:\.\d+)?$/.test(value)) {
    return null;
  }

  const negative = value.startsWith("-");
  const unsigned = negative ? value.slice(1) : value;
  const [whole, fraction = ""] = unsigned.split(".");
  const digits = `${whole}${fraction}`;
  const percentDecimalPosition = whole.length + 2;
  const paddedDigits = digits.padEnd(percentDecimalPosition, "0");
  const integer = paddedDigits
    .slice(0, percentDecimalPosition)
    .replace(/^0+(?=\d)/, "");
  const decimal = paddedDigits.slice(percentDecimalPosition).replace(/0+$/, "");
  const exactAmount = decimal ? `${integer}.${decimal}` : integer;
  const roundedAmount = roundedDecimal(integer, decimal, 0, 1);
  const amount =
    roundedAmount === "0.0"
      ? exactAmount
      : roundedAmount.replace(/\.0$/, "");

  return `${negative ? "-" : ""}${amount}%`;
}

export function formatWholeDecimal(value: DecimalString): string {
  const match = /^(-?)(\d+)(?:\.\d+)?$/.exec(value);
  if (!match) {
    throw new TypeError("Values must be decimal strings.");
  }

  const [, sign, rawInteger] = match;
  const integer = rawInteger.replace(/^0+(?=\d)/, "");
  return `${sign === "-" && integer !== "0" ? "-" : ""}${integer}`;
}
