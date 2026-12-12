"use client";

type IconProps = {
  className?: string;
  size?: number;
};

const baseProps = (size: number, className?: string) => ({
  width: size,
  height: size,
  viewBox: "0 0 20 20",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.65,
  strokeLinecap: "round" as const,
  strokeLinejoin: "round" as const,
  "aria-hidden": true as const,
  focusable: false as const,
  className: className ? `ds-icon ${className}` : "ds-icon",
});

export function NavIcon({
  href,
  size = 18,
}: {
  href: string;
  size?: number;
}) {
  const props = baseProps(size, "ds-nav-icon");
  switch (href) {
    case "/dashboard":
      return (
        <svg {...props}>
          <rect x="2.5" y="3" width="6" height="6.5" rx="1.4" />
          <rect x="11.5" y="3" width="6" height="4" rx="1.4" />
          <rect x="11.5" y="10" width="6" height="7" rx="1.4" />
          <rect x="2.5" y="12.5" width="6" height="4.5" rx="1.4" />
        </svg>
      );
    case "/queue":
      return (
        <svg {...props}>
          <path d="M4 5.5h12M4 10h9M4 14.5h6.5" />
          <circle cx="15" cy="14" r="2.3" />
        </svg>
      );
    case "/customers":
      return (
        <svg {...props}>
          <circle cx="7.5" cy="6.5" r="2.75" />
          <path d="M2.8 16c.5-2.6 2.3-4 4.7-4s4.2 1.4 4.7 4" />
          <circle cx="14.2" cy="7.3" r="2" />
          <path d="M13.5 11.8c1.8.3 3.2 1.5 3.7 3.7" />
        </svg>
      );
    case "/disputed-invoices":
      return (
        <svg {...props}>
          <path d="M10 3L2.8 16h14.4L10 3z" />
          <path d="M10 8v3.6M10 14h.01" />
        </svg>
      );
    case "/import":
      return (
        <svg {...props}>
          <path d="M10 3.5v8.5M6.8 8.8L10 12l3.2-3.2" />
          <path d="M3.5 13.5v2a1.5 1.5 0 001.5 1.5h10a1.5 1.5 0 001.5-1.5v-2" />
        </svg>
      );
    case "/policies":
      return (
        <svg {...props}>
          <path d="M5 3.2h7.5L16 6.7V16.8H5V3.2z" />
          <path d="M12.2 3.2v3.6h3.6M7.5 10h5M7.5 13h3.5" />
        </svg>
      );
    case "/settings":
      return (
        <svg {...props}>
          <circle cx="10" cy="10" r="2.6" />
          <path d="M10 2.8v1.7M10 15.5v1.7M2.8 10h1.7M15.5 10h1.7M4.9 4.9l1.2 1.2M13.9 13.9l1.2 1.2M15.1 4.9l-1.2 1.2M6.1 13.9l-1.2 1.2" />
        </svg>
      );
    case "/audit":
      return (
        <svg {...props}>
          <path d="M10 2.8L4 5.3v4.4c0 3.7 2.5 6.4 6 7.5 3.5-1.1 6-3.8 6-7.5V5.3L10 2.8z" />
          <path d="M7.6 10.2l1.6 1.6 3.3-3.5" />
        </svg>
      );
    default:
      return (
        <svg {...props}>
          <circle cx="10" cy="10" r="6" />
        </svg>
      );
  }
}

export function InfoIcon({ className, size = 15 }: IconProps) {
  return (
    <svg {...baseProps(size, className)}>
      <circle cx="10" cy="10" r="7.2" />
      <path d="M10 9v4.2M10 6.5h.01" />
    </svg>
  );
}

export function PrintIcon({ className, size = 16 }: IconProps) {
  return (
    <svg {...baseProps(size, className)}>
      <path d="M5.5 7V3.5h9V7" />
      <rect x="3" y="7" width="14" height="6.5" rx="1.5" />
      <path d="M5.5 11.5h9V16.5h-9v-5z" />
    </svg>
  );
}

export function UserIcon({ className, size = 15 }: IconProps) {
  return (
    <svg {...baseProps(size, className)}>
      <circle cx="10" cy="6.8" r="3" />
      <path d="M4.2 16.5c.7-2.8 2.8-4.3 5.8-4.3s5.1 1.5 5.8 4.3" />
    </svg>
  );
}

export function ChevronInlineIcon({
  className,
  size = 14,
  rtl = false,
}: IconProps & { rtl?: boolean }) {
  return (
    <svg {...baseProps(size, className)}>
      {rtl ? <path d="M12 5.5L7.5 10 12 14.5" /> : <path d="M8 5.5L12.5 10 8 14.5" />}
    </svg>
  );
}
