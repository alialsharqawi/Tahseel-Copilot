"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";

import { InfoIcon } from "./icons";

export type InfoTipProps = {
  label: string;
  content: string;
};

type PopoverPos = {
  top: number;
  inlineStart: number;
  openAbove: boolean;
};

/**
 * Accessible, RTL-safe info popover for explaining financial terms & metrics.
 * Uses viewport-clamped fixed positioning so popovers never clip inside
 * scrollable tables or cards.
 */
export function InfoTip({ label, content }: InfoTipProps) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<PopoverPos | null>(null);
  const tipId = useId();
  const containerRef = useRef<HTMLSpanElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  const updatePosition = useCallback(() => {
    const trigger = triggerRef.current;
    if (!trigger) {
      return;
    }
    const rect = trigger.getBoundingClientRect();
    const viewportWidth = window.innerWidth || 1024;
    const viewportHeight = window.innerHeight || 768;
    const popoverWidth = Math.min(304, viewportWidth - 24);
    const isRtl =
      document.documentElement.dir === "rtl" ||
      trigger.closest("[dir='rtl']") !== null;

    // Align popover edge with trigger, clamped inside viewport with 12px margin.
    const rawLeft = isRtl ? rect.left : rect.right - popoverWidth;
    const clampedLeft = Math.max(
      12,
      Math.min(rawLeft, viewportWidth - popoverWidth - 12),
    );
    const inlineStart = isRtl
      ? viewportWidth - (clampedLeft + popoverWidth)
      : clampedLeft;
    const openAbove = rect.bottom + 150 > viewportHeight && rect.top > 160;
    const top = openAbove ? rect.top - 8 : rect.bottom + 8;

    setPos({ top, inlineStart, openAbove });
  }, []);

  useEffect(() => {
    if (!open) {
      return;
    }

    updatePosition();

    function handlePointerDown(event: MouseEvent) {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    }

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
      }
    }

    function handleReposition() {
      updatePosition();
    }

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("scroll", handleReposition, true);
    window.addEventListener("resize", handleReposition);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("scroll", handleReposition, true);
      window.removeEventListener("resize", handleReposition);
    };
  }, [open, updatePosition]);

  return (
    <span className="ds-infotip" ref={containerRef}>
      <button
        ref={triggerRef}
        type="button"
        className="ds-infotip-trigger"
        aria-label={label}
        aria-expanded={open}
        aria-controls={open ? tipId : undefined}
        onClick={() => setOpen((current) => !current)}
      >
        <InfoIcon size={14} />
      </button>
      {open && (
        <span
          id={tipId}
          role="tooltip"
          className={`ds-infotip-popover${pos?.openAbove ? " is-above" : ""}`}
          style={
            pos
              ? {
                  insetBlockStart: `${pos.top}px`,
                  insetInlineStart: `${pos.inlineStart}px`,
                }
              : undefined
          }
        >
          {content}
        </span>
      )}
    </span>
  );
}
