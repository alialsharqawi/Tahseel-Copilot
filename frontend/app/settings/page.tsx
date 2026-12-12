"use client";

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";

import { useAuth } from "../components/auth-provider";
import { StatusBadge, type BadgeTone } from "../components/ui/badge";
import { ChevronInlineIcon } from "../components/ui/icons";
import { InfoTip } from "../components/ui/info-tip";
import {
  formatDaysNatural,
  formatUserCount,
} from "../components/ui/plurals";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { Locale, TranslationKey } from "../i18n/dictionaries";
import { formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import { mapBackendRole } from "../lib/auth";
import {
  BffApiError,
  isRecord,
  parseDateTimeForDisplay,
  readCsrfToken,
  requestBffJson,
} from "../lib/bff-client";
import type { Role } from "../navigation";

type Tone = "formal" | "friendly" | "firm";
type BackendRole = "OWNER" | "FINANCE_MANAGER" | "COLLECTOR";

type UrgencySettings = {
  broken_promise_multiplier: number;
  broken_promise_window_days: number;
  escalation_crossing_multiplier: number;
  escalation_crossing_window_days: number;
  upcoming_promise_multiplier: number;
  upcoming_promise_window_days: number;
  no_contact_multiplier: number;
  follow_up_interval_days: number;
  default_multiplier: number;
};

type TenantSettingsPayload = {
  risk_weights: {
    days_overdue: number;
    historical_payment_delay: number;
    broken_promises: number;
    recent_payment_behavior: number;
  };
  risk_caps: {
    days_overdue: number;
    historical_payment_delay: number;
    broken_promises: number;
    recent_payment_behavior: number;
  };
  min_history_invoices: number;
  insufficient_history_ratio: number;
  urgency: UrgencySettings;
  escalation_trigger_days: number[];
  promise_grace_days: number;
  timezone: string;
  grace_period_days: Record<string, number> | null;
  reminder_cap: { count: number; period_days: number } | null;
  tone_defaults_by_tier: { strategic: Tone; regular: Tone } | null;
};

type TenantUser = {
  id: string;
  tenant_id: string;
  name: string;
  email: string;
  role: BackendRole;
  created_at: string;
};

const COMMON_TIMEZONES: readonly string[] = [
  "Africa/Cairo",
  "UTC",
  "Asia/Riyadh",
  "Asia/Dubai",
  "Asia/Amman",
  "Asia/Kuwait",
  "Europe/London",
];

const TIMEZONE_LABEL_KEYS: Record<string, TranslationKey> = {
  "Africa/Cairo": "settings.tz.Africa/Cairo",
  UTC: "settings.tz.UTC",
  "Asia/Riyadh": "settings.tz.Asia/Riyadh",
  "Asia/Dubai": "settings.tz.Asia/Dubai",
  "Asia/Amman": "settings.tz.Asia/Amman",
  "Asia/Kuwait": "settings.tz.Asia/Kuwait",
  "Europe/London": "settings.tz.Europe/London",
};

const DEFAULT_URGENCY: UrgencySettings = {
  broken_promise_multiplier: 2.0,
  broken_promise_window_days: 7,
  escalation_crossing_multiplier: 2.0,
  escalation_crossing_window_days: 7,
  upcoming_promise_multiplier: 1.5,
  upcoming_promise_window_days: 3,
  no_contact_multiplier: 1.5,
  follow_up_interval_days: 7,
  default_multiplier: 1.0,
};

const DEFAULT_SETTINGS: TenantSettingsPayload = {
  risk_weights: {
    days_overdue: 30,
    historical_payment_delay: 25,
    broken_promises: 25,
    recent_payment_behavior: 20,
  },
  risk_caps: {
    days_overdue: 60,
    historical_payment_delay: 45,
    broken_promises: 3,
    recent_payment_behavior: 30,
  },
  min_history_invoices: 3,
  insufficient_history_ratio: 0.4,
  urgency: DEFAULT_URGENCY,
  escalation_trigger_days: [30, 60, 90],
  promise_grace_days: 2,
  timezone: "UTC",
  grace_period_days: null,
  reminder_cap: null,
  tone_defaults_by_tier: null,
};

const roleLabelKeys: Record<Role, TranslationKey> = {
  owner: "auth.role.owner",
  finance_manager: "auth.role.finance_manager",
  collector: "auth.role.collector",
};

const roleTones: Record<Role, BadgeTone> = {
  owner: "strategic",
  finance_manager: "info",
  collector: "neutral",
};

const backendRoleDescKeys: Record<BackendRole, TranslationKey> = {
  OWNER: "settings.users.roleDesc.OWNER",
  FINANCE_MANAGER: "settings.users.roleDesc.FINANCE_MANAGER",
  COLLECTOR: "settings.users.roleDesc.COLLECTOR",
};

const toneLabelKeys: Record<Tone, TranslationKey> = {
  formal: "settings.tone.formal",
  friendly: "settings.tone.friendly",
  firm: "settings.tone.firm",
};

const tonePreviewKeys: Record<Tone, TranslationKey> = {
  formal: "settings.tone.preview.formal",
  friendly: "settings.tone.preview.friendly",
  firm: "settings.tone.preview.firm",
};

type SettingsFormValues = {
  wDaysOverdue: string;
  wHistoricalDelay: string;
  wBrokenPromises: string;
  wRecentBehavior: string;
  cDaysOverdue: string;
  cHistoricalDelay: string;
  cBrokenPromises: string;
  cRecentBehavior: string;
  minHistoryInvoices: string;
  insufficientHistoryRatio: string;
  escalationTriggers: string;
  promiseGraceDays: string;
  timezone: string;
  reminderCapCount: string;
  reminderCapPeriod: string;
  toneStrategic: "" | Tone;
  toneRegular: "" | Tone;
  uBrokenMultiplier: string;
  uBrokenWindow: string;
  uEscalationMultiplier: string;
  uEscalationWindow: string;
  uUpcomingMultiplier: string;
  uUpcomingWindow: string;
  uNoContactMultiplier: string;
  uFollowUpInterval: string;
  uDefaultMultiplier: string;
};

function settingsToFormValues(
  settings: TenantSettingsPayload,
): SettingsFormValues {
  const urgency = settings.urgency;
  return {
    wDaysOverdue: String(settings.risk_weights.days_overdue),
    wHistoricalDelay: String(settings.risk_weights.historical_payment_delay),
    wBrokenPromises: String(settings.risk_weights.broken_promises),
    wRecentBehavior: String(settings.risk_weights.recent_payment_behavior),
    cDaysOverdue: String(settings.risk_caps.days_overdue),
    cHistoricalDelay: String(settings.risk_caps.historical_payment_delay),
    cBrokenPromises: String(settings.risk_caps.broken_promises),
    cRecentBehavior: String(settings.risk_caps.recent_payment_behavior),
    minHistoryInvoices: String(settings.min_history_invoices),
    insufficientHistoryRatio: String(settings.insufficient_history_ratio),
    escalationTriggers: settings.escalation_trigger_days.join(", "),
    promiseGraceDays: String(settings.promise_grace_days),
    timezone: settings.timezone,
    reminderCapCount: settings.reminder_cap
      ? String(settings.reminder_cap.count)
      : "",
    reminderCapPeriod: settings.reminder_cap
      ? String(settings.reminder_cap.period_days)
      : "",
    toneStrategic: settings.tone_defaults_by_tier?.strategic ?? "",
    toneRegular: settings.tone_defaults_by_tier?.regular ?? "",
    uBrokenMultiplier: String(urgency.broken_promise_multiplier),
    uBrokenWindow: String(urgency.broken_promise_window_days),
    uEscalationMultiplier: String(urgency.escalation_crossing_multiplier),
    uEscalationWindow: String(urgency.escalation_crossing_window_days),
    uUpcomingMultiplier: String(urgency.upcoming_promise_multiplier),
    uUpcomingWindow: String(urgency.upcoming_promise_window_days),
    uNoContactMultiplier: String(urgency.no_contact_multiplier),
    uFollowUpInterval: String(urgency.follow_up_interval_days),
    uDefaultMultiplier: String(urgency.default_multiplier),
  };
}

function normalizeArabicDigits(raw: string): string {
  return raw
    .replace(/[\u0660-\u0669]/g, (ch) => String(ch.charCodeAt(0) - 0x0660))
    .replace(/[\u06f0-\u06f9]/g, (ch) => String(ch.charCodeAt(0) - 0x06f0))
    .replace(/،/g, ",");
}

function parseTriggerChipList(raw: string): number[] {
  const seen = new Set<number>();
  for (const part of normalizeArabicDigits(raw).split(",")) {
    const trimmed = part.trim();
    if (!/^\d+$/.test(trimmed)) {
      continue;
    }
    const num = Number.parseInt(trimmed, 10);
    if (num > 0) {
      seen.add(num);
    }
  }
  return Array.from(seen).sort((a, b) => a - b);
}

function formatNaturalDate(date: Date, locale: Locale): string {
  if (locale === "ar") {
    return new Intl.DateTimeFormat("ar-EG", {
      numberingSystem: "latn",
      day: "numeric",
      month: "long",
      year: "numeric",
    }).format(date);
  }
  return new Intl.DateTimeFormat("en-US", {
    day: "numeric",
    month: "short",
    year: "numeric",
  }).format(date);
}

function formatShortTimelineDate(date: Date, locale: Locale): string {
  if (locale === "ar") {
    return new Intl.DateTimeFormat("ar-EG", {
      numberingSystem: "latn",
      day: "numeric",
      month: "long",
    }).format(date);
  }
  return new Intl.DateTimeFormat("en-US", {
    day: "numeric",
    month: "short",
  }).format(date);
}

function formatNaturalDateTime(date: Date, locale: Locale): string {
  if (locale === "ar") {
    return new Intl.DateTimeFormat("ar-EG", {
      numberingSystem: "latn",
      day: "numeric",
      month: "long",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }).format(date);
  }
  return new Intl.DateTimeFormat("en-US", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "numeric",
    minute: "2-digit",
  }).format(date);
}

function passwordStrength(password: string): "weak" | "fair" | "strong" {
  if (password.length < 8) {
    return "weak";
  }
  let score = 0;
  if (password.length >= 12) score += 1;
  if (/[A-Z]/.test(password) && /[a-z]/.test(password)) score += 1;
  if (/\d/.test(password)) score += 1;
  if (/[^A-Za-z0-9]/.test(password)) score += 1;
  if (score >= 3) {
    return "strong";
  }
  return "fair";
}

function parseTone(value: unknown): Tone | null {
  return value === "formal" || value === "friendly" || value === "firm"
    ? value
    : null;
}

function parseUrgency(raw: unknown): UrgencySettings {
  if (!isRecord(raw)) {
    return DEFAULT_URGENCY;
  }
  const num = (key: keyof UrgencySettings, fallback: number): number =>
    typeof raw[key] === "number" && Number.isFinite(raw[key]) && raw[key] > 0
      ? (raw[key] as number)
      : fallback;
  const intVal = (key: keyof UrgencySettings, fallback: number): number =>
    typeof raw[key] === "number" &&
    Number.isInteger(raw[key]) &&
    (raw[key] as number) > 0
      ? (raw[key] as number)
      : fallback;

  return {
    broken_promise_multiplier: num(
      "broken_promise_multiplier",
      DEFAULT_URGENCY.broken_promise_multiplier,
    ),
    broken_promise_window_days: intVal(
      "broken_promise_window_days",
      DEFAULT_URGENCY.broken_promise_window_days,
    ),
    escalation_crossing_multiplier: num(
      "escalation_crossing_multiplier",
      DEFAULT_URGENCY.escalation_crossing_multiplier,
    ),
    escalation_crossing_window_days: intVal(
      "escalation_crossing_window_days",
      DEFAULT_URGENCY.escalation_crossing_window_days,
    ),
    upcoming_promise_multiplier: num(
      "upcoming_promise_multiplier",
      DEFAULT_URGENCY.upcoming_promise_multiplier,
    ),
    upcoming_promise_window_days: intVal(
      "upcoming_promise_window_days",
      DEFAULT_URGENCY.upcoming_promise_window_days,
    ),
    no_contact_multiplier: num(
      "no_contact_multiplier",
      DEFAULT_URGENCY.no_contact_multiplier,
    ),
    follow_up_interval_days: intVal(
      "follow_up_interval_days",
      DEFAULT_URGENCY.follow_up_interval_days,
    ),
    default_multiplier: num(
      "default_multiplier",
      DEFAULT_URGENCY.default_multiplier,
    ),
  };
}

function parseSettingsResponse(raw: unknown): {
  settings: TenantSettingsPayload;
  updatedAt: string | null;
  updatedByName: string | null;
} | null {
  if (!isRecord(raw) || !isRecord(raw.settings)) {
    return null;
  }
  const s = raw.settings;
  if (
    !isRecord(s.risk_weights) ||
    !isRecord(s.risk_caps) ||
    typeof s.min_history_invoices !== "number" ||
    typeof s.insufficient_history_ratio !== "number" ||
    !Array.isArray(s.escalation_trigger_days) ||
    typeof s.promise_grace_days !== "number"
  ) {
    return null;
  }

  const weights = s.risk_weights;
  const caps = s.risk_caps;
  if (
    typeof weights.days_overdue !== "number" ||
    typeof weights.historical_payment_delay !== "number" ||
    typeof weights.broken_promises !== "number" ||
    typeof weights.recent_payment_behavior !== "number" ||
    typeof caps.days_overdue !== "number" ||
    typeof caps.historical_payment_delay !== "number" ||
    typeof caps.broken_promises !== "number" ||
    typeof caps.recent_payment_behavior !== "number"
  ) {
    return null;
  }

  let gracePeriodDays: Record<string, number> | null = null;
  if (isRecord(s.grace_period_days)) {
    gracePeriodDays = {};
    for (const [key, val] of Object.entries(s.grace_period_days)) {
      if (typeof val === "number") {
        gracePeriodDays[key] = val;
      }
    }
  }

  let reminderCap: { count: number; period_days: number } | null = null;
  if (
    isRecord(s.reminder_cap) &&
    typeof s.reminder_cap.count === "number" &&
    typeof s.reminder_cap.period_days === "number"
  ) {
    reminderCap = {
      count: s.reminder_cap.count,
      period_days: s.reminder_cap.period_days,
    };
  }

  let toneDefaults: { strategic: Tone; regular: Tone } | null = null;
  if (isRecord(s.tone_defaults_by_tier)) {
    const strategic = parseTone(s.tone_defaults_by_tier.strategic);
    const regular = parseTone(s.tone_defaults_by_tier.regular);
    if (strategic && regular) {
      toneDefaults = { strategic, regular };
    }
  }

  const timezone =
    typeof s.timezone === "string" && s.timezone.trim()
      ? s.timezone.trim()
      : "UTC";

  return {
    settings: {
      risk_weights: {
        days_overdue: weights.days_overdue,
        historical_payment_delay: weights.historical_payment_delay,
        broken_promises: weights.broken_promises,
        recent_payment_behavior: weights.recent_payment_behavior,
      },
      risk_caps: {
        days_overdue: caps.days_overdue,
        historical_payment_delay: caps.historical_payment_delay,
        broken_promises: caps.broken_promises,
        recent_payment_behavior: caps.recent_payment_behavior,
      },
      min_history_invoices: s.min_history_invoices,
      insufficient_history_ratio: s.insufficient_history_ratio,
      urgency: parseUrgency(s.urgency),
      escalation_trigger_days: s.escalation_trigger_days.filter(
        (item): item is number => typeof item === "number",
      ),
      promise_grace_days: s.promise_grace_days,
      timezone,
      grace_period_days: gracePeriodDays,
      reminder_cap: reminderCap,
      tone_defaults_by_tier: toneDefaults,
    },
    updatedAt: typeof raw.updated_at === "string" ? raw.updated_at : null,
    updatedByName:
      typeof raw.updated_by_name === "string" ? raw.updated_by_name : null,
  };
}

function parseUser(value: unknown): TenantUser | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.tenant_id !== "string" ||
    typeof value.name !== "string" ||
    typeof value.email !== "string" ||
    typeof value.created_at !== "string" ||
    (value.role !== "OWNER" &&
      value.role !== "FINANCE_MANAGER" &&
      value.role !== "COLLECTOR")
  ) {
    return null;
  }

  return {
    id: value.id,
    tenant_id: value.tenant_id,
    name: value.name,
    email: value.email,
    role: value.role,
    created_at: value.created_at,
  };
}

function parsePositiveInt(value: string): number | null {
  const normalized = normalizeArabicDigits(value).trim();
  if (!/^\d+$/.test(normalized)) {
    return null;
  }
  const parsed = Number.parseInt(normalized, 10);
  return parsed > 0 ? parsed : null;
}

function parseNonNegativeInt(value: string): number | null {
  const normalized = normalizeArabicDigits(value).trim();
  if (!/^\d+$/.test(normalized)) {
    return null;
  }
  const parsed = Number.parseInt(normalized, 10);
  return parsed >= 0 ? parsed : null;
}

function parsePositiveDecimal(value: string): number | null {
  const trimmed = normalizeArabicDigits(value).trim();
  if (!trimmed) {
    return null;
  }
  const numeric = Number(trimmed);
  return Number.isFinite(numeric) && numeric > 0 ? numeric : null;
}

function userMutationErrorKey(error: unknown): TranslationKey {
  if (error instanceof BffApiError) {
    if (error.code === "csrf_invalid") {
      return "settings.error.csrf";
    }
    if (error.status === 401) {
      return "settings.error.unauthorized";
    }
    if (error.status === 403) {
      return "settings.users.error.forbidden";
    }
    if (error.status === 404) {
      return "settings.users.error.notFound";
    }
    if (error.status === 409) {
      if (error.message.toLowerCase().includes("last owner")) {
        return "settings.users.error.lastOwner";
      }
      return "settings.users.error.duplicateEmail";
    }
    if (error.status === 400 || error.status === 422) {
      return "settings.users.error.invalid";
    }
  }
  return "settings.users.error.generic";
}

export default function SettingsPage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();
  const editSectionRef = useRef<HTMLElement | null>(null);
  const advancedSectionRef = useRef<HTMLDetailsElement | null>(null);

  const canEditSettings =
    user?.role === "owner" || user?.role === "finance_manager";
  const isOwner = user?.role === "owner";

  const [activeTab, setActiveTab] = useState<"credit" | "users">("credit");
  const [pendingTabConfirm, setPendingTabConfirm] = useState(false);

  const [settingsLoadStatus, setSettingsLoadStatus] = useState<
    "loading" | "loaded" | "error"
  >("loading");
  const [settingsLoadError, setSettingsLoadError] =
    useState<TranslationKey | null>(null);
  const [settingsUsingDefaults, setSettingsUsingDefaults] = useState(false);
  const [settingsUpdatedAt, setSettingsUpdatedAt] = useState<string | null>(
    null,
  );
  const [settingsUpdatedByName, setSettingsUpdatedByName] = useState<
    string | null
  >(null);
  const [relativeNowMs, setRelativeNowMs] = useState<number | null>(null);
  const [preservedGracePeriodDays, setPreservedGracePeriodDays] = useState<
    Record<string, number> | null
  >(null);
  const [isAdvancedOpen, setIsAdvancedOpen] = useState(false);
  const [newTriggerInput, setNewTriggerInput] = useState("");
  const [isResetConfirmOpen, setIsResetConfirmOpen] = useState(false);

  const [form, setForm] = useState<SettingsFormValues>(() =>
    settingsToFormValues(DEFAULT_SETTINGS),
  );
  const [savedFormSnapshot, setSavedFormSnapshot] =
    useState<SettingsFormValues>(() => settingsToFormValues(DEFAULT_SETTINGS));
  const [isCustomTimezone, setIsCustomTimezone] = useState(false);
  const [settingsReloadTick, setSettingsReloadTick] = useState(0);

  const [isSavingSettings, setIsSavingSettings] = useState(false);
  const [settingsSuccess, setSettingsSuccess] =
    useState<TranslationKey | null>(null);
  const [settingsError, setSettingsError] = useState<TranslationKey | null>(
    null,
  );

  // Users tab state
  const [usersState, setUsersState] = useState<
    | { status: "idle" }
    | { status: "loading" }
    | { status: "loaded"; users: TenantUser[] }
    | { status: "error"; messageKey: TranslationKey }
  >({ status: "loading" });
  const [usersReloadTick, setUsersReloadTick] = useState(0);
  const [userSearch, setUserSearch] = useState("");
  const [userRoleFilter, setUserRoleFilter] = useState<"all" | BackendRole>(
    "all",
  );
  const [userSuccess, setUserSuccess] = useState<TranslationKey | null>(null);
  const [userError, setUserError] = useState<TranslationKey | null>(null);
  const [showAddUserForm, setShowAddUserForm] = useState(false);
  const [showRoleComparison, setShowRoleComparison] = useState(false);
  const [newlyCreatedUserId, setNewlyCreatedUserId] = useState<string | null>(
    null,
  );

  const [createName, setCreateName] = useState("");
  const [createEmail, setCreateEmail] = useState("");
  const [createPassword, setCreatePassword] = useState("");
  const [showCreatePassword, setShowCreatePassword] = useState(false);
  const [createRole, setCreateRole] = useState<BackendRole>("COLLECTOR");
  const [isCreatingUser, setIsCreatingUser] = useState(false);

  const [editingUser, setEditingUser] = useState<TenantUser | null>(null);
  const [editName, setEditName] = useState("");
  const [editEmail, setEditEmail] = useState("");
  const [editRole, setEditRole] = useState<BackendRole>("COLLECTOR");
  const [editPassword, setEditPassword] = useState("");
  const [showEditPassword, setShowEditPassword] = useState(false);
  const [isUpdatingUser, setIsUpdatingUser] = useState(false);

  // Sync URL hash (#users / #credit)
  useEffect(() => {
    if (typeof window === "undefined" || !isOwner) {
      return;
    }
    if (window.location.hash !== "#users") {
      return;
    }
    let active = true;
    queueMicrotask(() => {
      if (active) {
        setActiveTab("users");
      }
    });
    return () => {
      active = false;
    };
  }, [isOwner]);

  const applyTabChange = useCallback((nextTab: "credit" | "users") => {
    setActiveTab(nextTab);
    setPendingTabConfirm(false);
    if (typeof window !== "undefined") {
      const nextHash = nextTab === "users" ? "#users" : "#credit";
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${nextHash}`);
    }
  }, []);

  const applyParsedSettings = useCallback(
    (parsed: {
      settings: TenantSettingsPayload;
      updatedAt: string | null;
      updatedByName: string | null;
    }) => {
      setPreservedGracePeriodDays(
        parsed.settings.grace_period_days
          ? { ...parsed.settings.grace_period_days }
          : null,
      );
      const nextForm = settingsToFormValues(parsed.settings);
      setForm(nextForm);
      setSavedFormSnapshot(nextForm);
      setIsCustomTimezone(
        !COMMON_TIMEZONES.includes(parsed.settings.timezone),
      );
      setSettingsUpdatedAt(parsed.updatedAt);
      setSettingsUpdatedByName(parsed.updatedByName);
      setRelativeNowMs(Date.now());
    },
    [],
  );

  useEffect(() => {
    if (authStatus !== "authenticated" || !canEditSettings) {
      return;
    }

    const controller = new AbortController();

    async function loadSettings() {
      try {
        const raw = await requestBffJson("/bff/settings", {
          method: "GET",
          signal: controller.signal,
        });
        const parsed = parseSettingsResponse(raw);
        if (!parsed) {
          setSettingsLoadStatus("error");
          setSettingsLoadError("settings.error.load");
          return;
        }
        applyParsedSettings(parsed);
        setSettingsUsingDefaults(false);
        setSettingsLoadStatus("loaded");
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof BffApiError && error.status === 404) {
          const fallback = settingsToFormValues(DEFAULT_SETTINGS);
          setForm(fallback);
          setSavedFormSnapshot(fallback);
          setIsCustomTimezone(false);
          setPreservedGracePeriodDays(null);
          setSettingsUpdatedAt(null);
          setSettingsUpdatedByName(null);
          setSettingsUsingDefaults(true);
          setSettingsLoadStatus("loaded");
          return;
        }
        if (error instanceof BffApiError && error.status === 403) {
          await refreshSession({ preserveOnUnauthorized: true });
          if (controller.signal.aborted) {
            return;
          }
          setSettingsLoadStatus("error");
          setSettingsLoadError("settings.error.forbidden");
          return;
        }
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
          setSettingsLoadStatus("error");
          setSettingsLoadError("settings.error.unauthorized");
          return;
        }
        setSettingsLoadStatus("error");
        setSettingsLoadError("settings.error.load");
      }
    }

    void loadSettings();
    return () => controller.abort();
  }, [
    applyParsedSettings,
    authStatus,
    canEditSettings,
    refreshSession,
    settingsReloadTick,
  ]);

  useEffect(() => {
    if (authStatus !== "authenticated" || !isOwner || activeTab !== "users") {
      return;
    }

    const controller = new AbortController();

    async function loadUsers() {
      try {
        const raw = await requestBffJson("/bff/users", {
          method: "GET",
          signal: controller.signal,
        });
        if (!Array.isArray(raw)) {
          setUsersState({
            status: "error",
            messageKey: "settings.users.error.load",
          });
          return;
        }
        const parsed = raw
          .map(parseUser)
          .filter((entry): entry is TenantUser => entry !== null);
        if (parsed.length !== raw.length) {
          setUsersState({
            status: "error",
            messageKey: "settings.users.error.load",
          });
          return;
        }
        setUsersState({ status: "loaded", users: parsed });
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
          setUsersState({
            status: "error",
            messageKey: "settings.error.unauthorized",
          });
          return;
        }
        if (error instanceof BffApiError && error.status === 403) {
          setUsersState({
            status: "error",
            messageKey: "settings.users.error.forbidden",
          });
          return;
        }
        setUsersState({
          status: "error",
          messageKey: "settings.users.error.load",
        });
      }
    }

    void loadUsers();
    return () => controller.abort();
  }, [activeTab, authStatus, isOwner, refreshSession, usersReloadTick]);

  const weightParts = useMemo(() => {
    const overdue = parseNonNegativeInt(form.wDaysOverdue) ?? 0;
    const delay = parseNonNegativeInt(form.wHistoricalDelay) ?? 0;
    const promises = parseNonNegativeInt(form.wBrokenPromises) ?? 0;
    const recent = parseNonNegativeInt(form.wRecentBehavior) ?? 0;
    return {
      overdue,
      delay,
      promises,
      recent,
      sum: overdue + delay + promises + recent,
    };
  }, [
    form.wBrokenPromises,
    form.wDaysOverdue,
    form.wHistoricalDelay,
    form.wRecentBehavior,
  ]);

  const savedWeightSum = useMemo(() => {
    return (
      (parseNonNegativeInt(savedFormSnapshot.wDaysOverdue) ?? 0) +
      (parseNonNegativeInt(savedFormSnapshot.wHistoricalDelay) ?? 0) +
      (parseNonNegativeInt(savedFormSnapshot.wBrokenPromises) ?? 0) +
      (parseNonNegativeInt(savedFormSnapshot.wRecentBehavior) ?? 0)
    );
  }, [savedFormSnapshot]);

  const weightSum = weightParts.sum;

  const changedFields = useMemo(
    () =>
      (Object.keys(form) as Array<keyof SettingsFormValues>).filter(
        (key) => form[key] !== savedFormSnapshot[key],
      ),
    [form, savedFormSnapshot],
  );
  const isDirty = changedFields.length > 0;

  const isCapUnlimited =
    form.reminderCapCount.trim() === "" && form.reminderCapPeriod.trim() === "";

  const triggerChips = useMemo(
    () => parseTriggerChipList(form.escalationTriggers),
    [form.escalationTriggers],
  );

  const timelineSteps = useMemo(() => {
    const base = new Date(Date.UTC(2026, 11, 10));
    const grace = parseNonNegativeInt(form.promiseGraceDays) ?? 0;
    const brokenDate = new Date(base.getTime() + grace * 86_400_000);
    const items: Array<{ dateLabel: string; caption: string }> = [
      {
        dateLabel: formatShortTimelineDate(base, locale),
        caption: t("settings.timeline.promiseDay"),
      },
      {
        dateLabel: formatShortTimelineDate(brokenDate, locale),
        caption: t("settings.timeline.brokenDay"),
      },
    ];
    for (const day of triggerChips) {
      const target = new Date(base.getTime() + day * 86_400_000);
      items.push({
        dateLabel: formatShortTimelineDate(target, locale),
        caption: t("settings.timeline.escalationDay").replace(
          "{day}",
          formatNumber(day, locale),
        ),
      });
    }
    return items;
  }, [form.promiseGraceDays, locale, t, triggerChips]);

  const dirtyAreasSummary = useMemo(() => {
    const areas: string[] = [];
    if (
      changedFields.some((k) =>
        [
          "escalationTriggers",
          "promiseGraceDays",
          "reminderCapCount",
          "reminderCapPeriod",
        ].includes(k),
      )
    ) {
      areas.push(t("settings.affects.queue"), t("settings.affects.escalations"));
    }
    if (
      changedFields.some((k) =>
        ["timezone", "toneStrategic", "toneRegular"].includes(k),
      )
    ) {
      areas.push(t("settings.affects.allScreens"), t("settings.affects.drafts"));
    }
    if (changedFields.some((k) => k.startsWith("w") || k.startsWith("c") || k === "minHistoryInvoices" || k === "insufficientHistoryRatio")) {
      areas.push(t("settings.affects.riskScore"));
    }
    if (changedFields.some((k) => k.startsWith("u"))) {
      areas.push(t("settings.affects.priorityOrder"));
    }
    return Array.from(new Set(areas)).join(" · ");
  }, [changedFields, t]);

  const filteredUsers = useMemo(() => {
    if (usersState.status !== "loaded") {
      return [];
    }
    const query = userSearch.trim().toLocaleLowerCase();
    return usersState.users.filter((entry) => {
      if (userRoleFilter !== "all" && entry.role !== userRoleFilter) {
        return false;
      }
      if (!query) {
        return true;
      }
      return (
        entry.name.toLocaleLowerCase().includes(query) ||
        entry.email.toLocaleLowerCase().includes(query)
      );
    });
  }, [userRoleFilter, userSearch, usersState]);

  const roleCounts = useMemo(() => {
    const counts = { OWNER: 0, FINANCE_MANAGER: 0, COLLECTOR: 0 };
    if (usersState.status !== "loaded") {
      return counts;
    }
    for (const entry of usersState.users) {
      counts[entry.role] += 1;
    }
    return counts;
  }, [usersState]);

  const updateField = useCallback(
    <K extends keyof SettingsFormValues>(
      field: K,
      value: SettingsFormValues[K],
    ) => {
      setForm((prev) => ({ ...prev, [field]: value }));
    },
    [],
  );

  const handleAddTriggerChip = useCallback(() => {
    const num = parsePositiveInt(newTriggerInput);
    if (num === null) {
      return;
    }
    const next = Array.from(new Set([...triggerChips, num])).sort(
      (a, b) => a - b,
    );
    updateField("escalationTriggers", next.join(", "));
    setNewTriggerInput("");
  }, [newTriggerInput, triggerChips, updateField]);

  const handleRemoveTriggerChip = useCallback(
    (day: number) => {
      const next = triggerChips.filter((item) => item !== day);
      updateField("escalationTriggers", next.join(", "));
    },
    [triggerChips, updateField],
  );

  const handleSaveSettings = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setSettingsError(null);
      setSettingsSuccess(null);

      const wDays = parseNonNegativeInt(form.wDaysOverdue);
      const wDelay = parseNonNegativeInt(form.wHistoricalDelay);
      const wPromises = parseNonNegativeInt(form.wBrokenPromises);
      const wRecent = parseNonNegativeInt(form.wRecentBehavior);

      if (
        wDays === null ||
        wDelay === null ||
        wPromises === null ||
        wRecent === null ||
        wDays > 100 ||
        wDelay > 100 ||
        wPromises > 100 ||
        wRecent > 100
      ) {
        setSettingsError("settings.error.numbers");
        return;
      }
      if (wDays + wDelay + wPromises + wRecent !== 100) {
        setSettingsError("settings.error.weightsSum");
        return;
      }

      const cDays = parsePositiveInt(form.cDaysOverdue);
      const cDelay = parsePositiveInt(form.cHistoricalDelay);
      const cPromises = parsePositiveInt(form.cBrokenPromises);
      const cRecent = parsePositiveInt(form.cRecentBehavior);
      const minHistory = parsePositiveInt(form.minHistoryInvoices);
      const ratioTrimmed = normalizeArabicDigits(
        form.insufficientHistoryRatio,
      ).trim();
      const ratio = ratioTrimmed === "" ? Number.NaN : Number(ratioTrimmed);
      const promiseGrace = parseNonNegativeInt(form.promiseGraceDays);

      if (
        cDays === null ||
        cDelay === null ||
        cPromises === null ||
        cRecent === null ||
        minHistory === null ||
        !Number.isFinite(ratio) ||
        ratio < 0 ||
        ratio > 1 ||
        promiseGrace === null
      ) {
        setSettingsError("settings.error.numbers");
        return;
      }

      const trimmedTimezone = form.timezone.trim();
      if (
        !trimmedTimezone ||
        trimmedTimezone.length > 64 ||
        /\s/.test(trimmedTimezone)
      ) {
        setSettingsError("settings.error.timezone");
        return;
      }

      const rawTriggers = normalizeArabicDigits(form.escalationTriggers)
        .split(",")
        .map((part) => part.trim())
        .filter(Boolean);
      const parsedTriggers = rawTriggers.map((part) => parsePositiveInt(part));
      if (
        parsedTriggers.length === 0 ||
        parsedTriggers.some((item) => item === null)
      ) {
        setSettingsError("settings.error.escalationTriggers");
        return;
      }
      const triggerNumbers = parsedTriggers as number[];
      for (let i = 1; i < triggerNumbers.length; i += 1) {
        if (triggerNumbers[i] <= triggerNumbers[i - 1]) {
          setSettingsError("settings.error.escalationTriggers");
          return;
        }
      }

      const hasCapCount = form.reminderCapCount.trim() !== "";
      const hasCapPeriod = form.reminderCapPeriod.trim() !== "";
      if (hasCapCount !== hasCapPeriod) {
        setSettingsError("settings.error.reminderCapPair");
        return;
      }
      let reminderCap: { count: number; period_days: number } | null = null;
      if (hasCapCount && hasCapPeriod) {
        const count = parsePositiveInt(form.reminderCapCount);
        const periodDays = parsePositiveInt(form.reminderCapPeriod);
        if (count === null || periodDays === null) {
          setSettingsError("settings.error.numbers");
          return;
        }
        reminderCap = { count, period_days: periodDays };
      }

      const hasStrategicTone = form.toneStrategic !== "";
      const hasRegularTone = form.toneRegular !== "";
      if (hasStrategicTone !== hasRegularTone) {
        setSettingsError("settings.error.tonePair");
        return;
      }
      const toneDefaults =
        form.toneStrategic && form.toneRegular
          ? {
              strategic: form.toneStrategic,
              regular: form.toneRegular,
            }
          : null;

      const uBrokenM = parsePositiveDecimal(form.uBrokenMultiplier);
      const uBrokenW = parsePositiveInt(form.uBrokenWindow);
      const uEscM = parsePositiveDecimal(form.uEscalationMultiplier);
      const uEscW = parsePositiveInt(form.uEscalationWindow);
      const uUpM = parsePositiveDecimal(form.uUpcomingMultiplier);
      const uUpW = parsePositiveInt(form.uUpcomingWindow);
      const uNoContactM = parsePositiveDecimal(form.uNoContactMultiplier);
      const uFollowUpW = parsePositiveInt(form.uFollowUpInterval);
      const uDefaultM = parsePositiveDecimal(form.uDefaultMultiplier);

      if (
        uBrokenM === null ||
        uBrokenW === null ||
        uEscM === null ||
        uEscW === null ||
        uUpM === null ||
        uUpW === null ||
        uNoContactM === null ||
        uFollowUpW === null ||
        uDefaultM === null
      ) {
        setSettingsError("settings.error.urgency");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setSettingsError("settings.error.csrf");
        return;
      }

      const payload: TenantSettingsPayload = {
        risk_weights: {
          days_overdue: wDays,
          historical_payment_delay: wDelay,
          broken_promises: wPromises,
          recent_payment_behavior: wRecent,
        },
        risk_caps: {
          days_overdue: cDays,
          historical_payment_delay: cDelay,
          broken_promises: cPromises,
          recent_payment_behavior: cRecent,
        },
        min_history_invoices: minHistory,
        insufficient_history_ratio: ratio,
        urgency: {
          broken_promise_multiplier: uBrokenM,
          broken_promise_window_days: uBrokenW,
          escalation_crossing_multiplier: uEscM,
          escalation_crossing_window_days: uEscW,
          upcoming_promise_multiplier: uUpM,
          upcoming_promise_window_days: uUpW,
          no_contact_multiplier: uNoContactM,
          follow_up_interval_days: uFollowUpW,
          default_multiplier: uDefaultM,
        },
        escalation_trigger_days: triggerNumbers,
        promise_grace_days: promiseGrace,
        timezone: trimmedTimezone,
        grace_period_days: preservedGracePeriodDays,
        reminder_cap: reminderCap,
        tone_defaults_by_tier: toneDefaults,
      };

      setIsSavingSettings(true);
      try {
        const raw = await requestBffJson("/bff/settings", {
          method: "PUT",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify(payload),
        });
        const parsed = parseSettingsResponse(raw);
        if (parsed) {
          applyParsedSettings(parsed);
        }
        setSettingsUsingDefaults(false);
        setIsResetConfirmOpen(false);
        setSettingsSuccess("settings.success.saved");
      } catch (error) {
        if (error instanceof BffApiError) {
          if (error.code === "csrf_invalid") {
            setSettingsError("settings.error.csrf");
            return;
          }
          if (error.status === 401) {
            await refreshSession({ preserveOnUnauthorized: true });
            setSettingsError("settings.error.unauthorized");
            return;
          }
          if (error.status === 403) {
            await refreshSession({ preserveOnUnauthorized: true });
            setSettingsError("settings.error.forbidden");
            return;
          }
          if (error.status === 400 || error.status === 422) {
            setSettingsError("settings.error.invalid");
            return;
          }
        }
        setSettingsError("settings.error.generic");
      } finally {
        setIsSavingSettings(false);
      }
    },
    [applyParsedSettings, form, preservedGracePeriodDays, refreshSession],
  );

  const handleCreateUser = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setUserError(null);
      setUserSuccess(null);

      const trimmedName = createName.trim();
      const trimmedEmail = createEmail.trim();
      if (!trimmedName || !trimmedEmail || !createPassword) {
        setUserError("settings.users.error.required");
        return;
      }
      if (
        createPassword.length < 8 ||
        createPassword.trim() !== createPassword
      ) {
        setUserError("settings.users.error.passwordLength");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setUserError("settings.error.csrf");
        return;
      }

      setIsCreatingUser(true);
      try {
        const raw = await requestBffJson("/bff/users", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({
            name: trimmedName,
            email: trimmedEmail,
            password: createPassword,
            role: createRole,
          }),
        });
        const created = parseUser(raw);
        if (!created) {
          setUserError("settings.users.error.generic");
          return;
        }
        setUsersState((prev) =>
          prev.status === "loaded"
            ? { status: "loaded", users: [...prev.users, created] }
            : prev,
        );
        setNewlyCreatedUserId(created.id);
        setCreateName("");
        setCreateEmail("");
        setCreatePassword("");
        setShowCreatePassword(false);
        setCreateRole("COLLECTOR");
        setShowAddUserForm(false);
        setUserSuccess("settings.users.success.created");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setUserError(userMutationErrorKey(error));
      } finally {
        setIsCreatingUser(false);
      }
    },
    [createEmail, createName, createPassword, createRole, refreshSession],
  );

  const currentUserId = user?.id;
  const handleUpdateUser = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (!editingUser) {
        return;
      }

      setUserError(null);
      setUserSuccess(null);

      const trimmedName = editName.trim();
      const trimmedEmail = editEmail.trim();
      if (!trimmedName || !trimmedEmail) {
        setUserError("settings.users.error.emptyRequired");
        return;
      }

      const patch: Record<string, unknown> = {};
      if (trimmedName !== editingUser.name) {
        patch.name = trimmedName;
      }
      if (trimmedEmail.toLowerCase() !== editingUser.email.toLowerCase()) {
        patch.email = trimmedEmail;
      }
      if (editRole !== editingUser.role) {
        patch.role = editRole;
      }
      if (editPassword !== "") {
        if (
          editPassword.length < 8 ||
          editPassword.trim() !== editPassword
        ) {
          setUserError("settings.users.error.passwordLength");
          return;
        }
        patch.password = editPassword;
      }

      if (Object.keys(patch).length === 0) {
        setUserError("settings.users.error.noChanges");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setUserError("settings.error.csrf");
        return;
      }

      setIsUpdatingUser(true);
      try {
        const raw = await requestBffJson(`/bff/users/${editingUser.id}`, {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify(patch),
        });
        const updated = parseUser(raw);
        if (!updated) {
          setUserError("settings.users.error.generic");
          return;
        }
        setUsersState((prev) =>
          prev.status === "loaded"
            ? {
                status: "loaded",
                users: prev.users.map((entry) =>
                  entry.id === updated.id ? updated : entry,
                ),
              }
            : prev,
        );
        const editedSelf = updated.id === currentUserId;
        setEditingUser(null);
        setEditPassword("");
        setShowEditPassword(false);
        if (editedSelf) {
          await refreshSession({ preserveOnUnauthorized: true });
          if (updated.role !== "OWNER") {
            applyTabChange("credit");
          }
          setUserSuccess("settings.users.selfEditNotice");
        } else {
          setUserSuccess("settings.users.success.updated");
        }
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setUserError(userMutationErrorKey(error));
      } finally {
        setIsUpdatingUser(false);
      }
    },
    [
      applyTabChange,
      currentUserId,
      editEmail,
      editName,
      editPassword,
      editRole,
      editingUser,
      refreshSession,
    ],
  );

  function startEditUser(entry: TenantUser) {
    setUserError(null);
    setUserSuccess(null);
    setEditingUser(entry);
    setEditName(entry.name);
    setEditEmail(entry.email);
    setEditRole(entry.role);
    setEditPassword("");
    setShowEditPassword(false);
    if (typeof window !== "undefined") {
      window.requestAnimationFrame(() => {
        editSectionRef.current?.scrollIntoView?.({
          behavior: "smooth",
          block: "nearest",
        });
      });
    }
  }

  function displayDate(value: string): string {
    const dt = parseDateTimeForDisplay(value);
    return dt ? formatNaturalDate(dt, locale) : value;
  }

  function displayDateTime(value: string): string {
    const dt = parseDateTimeForDisplay(value);
    return dt ? formatNaturalDateTime(dt, locale) : value;
  }

  function formatRelativeUpdated(value: string): string | null {
    const dt = parseDateTimeForDisplay(value);
    if (!dt || relativeNowMs === null) {
      return null;
    }
    const diffDays = Math.floor((relativeNowMs - dt.getTime()) / 86_400_000);
    if (diffDays <= 0) {
      return t("settings.saveBar.relativeToday");
    }
    return t("settings.saveBar.relativeAgo").replace(
      "{days}",
      formatDaysNatural(diffDays, locale),
    );
  }

  function friendlyTimezoneLabel(tz: string): string {
    const key = TIMEZONE_LABEL_KEYS[tz];
    return key ? t(key) : tz;
  }

  const createStrength = createPassword
    ? passwordStrength(createPassword)
    : null;
  const editStrength = editPassword ? passwordStrength(editPassword) : null;

  const savedGrace = parseNonNegativeInt(savedFormSnapshot.promiseGraceDays) ?? 0;
  const savedCapText =
    savedFormSnapshot.reminderCapCount && savedFormSnapshot.reminderCapPeriod
      ? t("settings.kpi.capSub")
          .replace("{count}", savedFormSnapshot.reminderCapCount)
          .replace(
            "{days}",
            formatDaysNatural(
              parsePositiveInt(savedFormSnapshot.reminderCapPeriod) ?? 1,
              locale,
            ),
          )
      : t("settings.kpi.noCapSub");

  return (
    <CustomerPageFrame
      title="navigation.settings"
      subtitle="pageSubtitle.settings"
      authRequiredMessage="settings.authRequired"
    >
      <div className="settings-workspace">
        {authStatus === "authenticated" && !canEditSettings ? (
          <section className="le-card">
            <div className="le-card-body">
              <p className="workspace-notice-error" role="alert">
                {t("settings.noPermission")}
              </p>
            </div>
          </section>
        ) : (
          <>
            <div className="policies-explainer">
              <p className="policies-explainer-text">
                {t("settings.workflow.summary")}
              </p>
              <div className="policies-explainer-links">
                <Link href="/policies" className="le-btn-secondary le-btn-sm">
                  {t("settings.workflow.linkPolicies")}
                </Link>
                <Link href="/audit" className="le-btn-secondary le-btn-sm">
                  {t("settings.workflow.linkAudit")}
                </Link>
              </div>
            </div>

            {activeTab === "credit" && settingsLoadStatus === "loaded" && (
              <section
                className="le-kpi-grid-4"
                aria-label={t("navigation.settings")}
              >
                <article
                  className="le-kpi-card"
                  data-accent={savedWeightSum === 100 ? "green" : "amber"}
                >
                  <div className="customer-kpi-head">
                    <h2 className="le-kpi-label">
                      {t("settings.kpi.weights")}
                    </h2>
                    <InfoTip
                      label={t("settings.kpi.weightsInfoLabel")}
                      content={t("settings.kpi.weightsInfoText")}
                    />
                  </div>
                  <p className="le-kpi-value">
                    <bdi dir="ltr">
                      {formatNumber(savedWeightSum, locale)}/100
                    </bdi>
                  </p>
                  <button
                    type="button"
                    className="dashboard-kpi-link queue-kpi-action"
                    onClick={() => {
                      setIsAdvancedOpen(true);
                      if (typeof window !== "undefined") {
                        window.requestAnimationFrame(() => {
                          advancedSectionRef.current?.scrollIntoView?.({
                            behavior: "smooth",
                            block: "start",
                          });
                        });
                      }
                    }}
                  >
                    <span>
                      {savedWeightSum === 100
                        ? t("settings.kpi.weightsBalanced")
                        : savedWeightSum < 100
                          ? t("settings.kpi.weightsRemaining").replace(
                              "{n}",
                              formatNumber(100 - savedWeightSum, locale),
                            )
                          : t("settings.kpi.weightsExcess").replace(
                              "{n}",
                              formatNumber(savedWeightSum - 100, locale),
                            )}{" "}
                      · {t("settings.kpi.viewWeights")}
                    </span>
                    <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                  </button>
                </article>

                <article className="le-kpi-card" data-accent="cobalt">
                  <div className="customer-kpi-head">
                    <h2 className="le-kpi-label">
                      {t("settings.kpi.escalation")}
                    </h2>
                    <InfoTip
                      label={t("settings.kpi.escalationInfoLabel")}
                      content={t("settings.kpi.escalationInfoText")}
                    />
                  </div>
                  <p className="le-kpi-value">
                    <bdi dir="ltr">
                      {savedFormSnapshot.escalationTriggers || "—"}
                    </bdi>
                  </p>
                  <p className="le-kpi-sub">
                    {t("settings.kpi.promiseGraceSub").replace(
                      "{days}",
                      formatDaysNatural(savedGrace, locale),
                    )}
                    {changedFields.some((f) =>
                      ["escalationTriggers", "promiseGraceDays"].includes(f),
                    ) && (
                      <>
                        {" "}
                        ·{" "}
                        <StatusBadge tone="medium">
                          {t("settings.kpi.unsavedBadge")}
                        </StatusBadge>
                      </>
                    )}
                  </p>
                </article>

                <article className="le-kpi-card" data-accent="cobalt">
                  <div className="customer-kpi-head">
                    <h2 className="le-kpi-label">
                      {t("settings.kpi.timezoneTitle")}
                    </h2>
                    <InfoTip
                      label={t("settings.info.timezoneLabel")}
                      content={t("settings.info.timezoneText")}
                    />
                  </div>
                  <p className="le-kpi-value">
                    {friendlyTimezoneLabel(savedFormSnapshot.timezone || "UTC")}
                  </p>
                  <p className="le-kpi-sub">
                    {savedCapText}
                    {changedFields.some((f) =>
                      [
                        "timezone",
                        "reminderCapCount",
                        "reminderCapPeriod",
                      ].includes(f),
                    ) && (
                      <>
                        {" "}
                        ·{" "}
                        <StatusBadge tone="medium">
                          {t("settings.kpi.unsavedBadge")}
                        </StatusBadge>
                      </>
                    )}
                  </p>
                </article>

                <article className="le-kpi-card" data-accent="cobalt">
                  <div className="customer-kpi-head">
                    <h2 className="le-kpi-label">{t("settings.kpi.tones")}</h2>
                    <InfoTip
                      label={t("settings.kpi.tonesInfoLabel")}
                      content={t("settings.kpi.tonesInfoText")}
                    />
                  </div>
                  <p className="le-kpi-value">
                    {savedFormSnapshot.toneStrategic
                      ? t(toneLabelKeys[savedFormSnapshot.toneStrategic])
                      : t("settings.tone.none")}
                  </p>
                  <p className="le-kpi-sub">
                    {savedFormSnapshot.toneRegular
                      ? t(toneLabelKeys[savedFormSnapshot.toneRegular])
                      : t("settings.tone.none")}
                  </p>
                </article>
              </section>
            )}

            <div
              className="le-tabs"
              role="tablist"
              aria-label={t("settings.tabs.label")}
            >
              <button
                id="settings-tab-credit"
                type="button"
                role="tab"
                aria-selected={activeTab === "credit"}
                aria-controls="settings-panel-credit"
                className={`le-tab-btn${activeTab === "credit" ? " is-active" : ""}`}
                onClick={() => applyTabChange("credit")}
              >
                {t("settings.tabs.creditControl")}
              </button>
              {isOwner && (
                <button
                  id="settings-tab-users"
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "users"}
                  aria-controls="settings-panel-users"
                  className={`le-tab-btn${activeTab === "users" ? " is-active" : ""}`}
                  onClick={() => {
                    if (activeTab === "credit" && isDirty) {
                      setPendingTabConfirm(true);
                    } else {
                      applyTabChange("users");
                    }
                  }}
                >
                  {t("settings.tabs.users")}
                </button>
              )}
            </div>

            {pendingTabConfirm && (
              <div className="policies-edit-warning" role="alert">
                <div className="settings-cap-header">
                  <span>{t("settings.unsavedTabWarning")}</span>
                  <div className="workspace-actions">
                    <button
                      type="button"
                      className="le-btn-secondary le-btn-sm"
                      onClick={() => setPendingTabConfirm(false)}
                    >
                      {t("settings.unsavedTabStay")}
                    </button>
                    <button
                      type="button"
                      className="workspace-btn-small"
                      onClick={() => applyTabChange("users")}
                    >
                      {t("settings.unsavedTabProceed")}
                    </button>
                  </div>
                </div>
              </div>
            )}

            {activeTab === "credit" && (
              <div
                id="settings-panel-credit"
                role="tabpanel"
                aria-labelledby="settings-tab-credit"
              >
                {settingsLoadStatus === "loading" ? (
                  <section
                    className="le-card"
                    role="status"
                    aria-live="polite"
                  >
                    <div className="le-card-body">
                      <p className="workspace-subtle">
                        {t("settings.loading")}
                      </p>
                    </div>
                  </section>
                ) : settingsLoadStatus === "error" ? (
                  <section className="le-card">
                    <div className="le-card-body">
                      <p className="workspace-notice-error" role="alert">
                        {t(settingsLoadError ?? "settings.error.load")}
                      </p>
                      <div>
                        <button
                          type="button"
                          onClick={() => {
                            setSettingsLoadStatus("loading");
                            setSettingsLoadError(null);
                            setSettingsReloadTick((tick) => tick + 1);
                          }}
                        >
                          {t("settings.retry")}
                        </button>
                      </div>
                    </div>
                  </section>
                ) : (
                  <form
                    className="settings-form-stack"
                    onSubmit={handleSaveSettings}
                  >
                    {settingsUsingDefaults && (
                      <div className="workspace-notice" role="status">
                        {t("settings.defaultsNotice")}
                      </div>
                    )}

                    {settingsSuccess && (
                      <div className="workspace-notice-success" role="status">
                        {t(settingsSuccess)}
                      </div>
                    )}

                    {settingsError && (
                      <div className="workspace-notice-error" role="alert">
                        {t(settingsError)}
                      </div>
                    )}

                    <h2 className="settings-section-heading">
                      {t("settings.everyday.heading")}
                    </h2>

                    <section className="le-card">
                      <header className="le-card-header">
                        <div className="le-card-title-group">
                          <h3 className="le-card-title">
                            {t("settings.everyday.escalationTitle")}
                          </h3>
                          <InfoTip
                            label={t("settings.info.escalationGraceLabel")}
                            content={t("settings.info.escalationGraceText")}
                          />
                        </div>
                        <div className="settings-affects-row">
                          <span>{t("settings.affects.prefix")}</span>
                          <span className="settings-affect-tag">
                            {t("settings.affects.queue")}
                          </span>
                          <span className="settings-affect-tag">
                            {t("settings.affects.escalations")}
                          </span>
                          <span className="settings-affect-tag">
                            {t("settings.affects.drafts")}
                          </span>
                        </div>
                      </header>
                      <div className="le-card-body">
                        <div className="settings-grid-2">
                          <div className="settings-field">
                            <div className="settings-field-label">
                              <label htmlFor="escalation-triggers">
                                {t("settings.field.escalationTriggers")}
                              </label>
                              <span className="settings-unit-tag">
                                ({t("settings.escalation.unit")})
                              </span>
                            </div>
                            <div className="settings-chips-editor">
                              {triggerChips.map((day, idx) => (
                                <span key={day} className="settings-chip-item">
                                  <span>
                                    {t("settings.escalation.stageLabel").replace(
                                      "{n}",
                                      formatNumber(idx + 1, locale),
                                    )}
                                    : {formatDaysNatural(day, locale)}
                                  </span>
                                  <button
                                    type="button"
                                    className="settings-chip-remove"
                                    aria-label={t(
                                      "settings.escalation.removeDay",
                                    ).replace("{day}", String(day))}
                                    onClick={() => handleRemoveTriggerChip(day)}
                                  >
                                    ×
                                  </button>
                                </span>
                              ))}
                              <div className="settings-chip-add-row">
                                <input
                                  id="escalation-triggers-add"
                                  type="text"
                                  className="settings-chip-add-input"
                                  placeholder={t(
                                    "settings.escalation.addPlaceholder",
                                  )}
                                  value={newTriggerInput}
                                  onChange={(event) =>
                                    setNewTriggerInput(event.target.value)
                                  }
                                  onKeyDown={(event) => {
                                    if (event.key === "Enter") {
                                      event.preventDefault();
                                      handleAddTriggerChip();
                                    }
                                  }}
                                />
                                <button
                                  type="button"
                                  className="le-btn-secondary le-btn-sm"
                                  onClick={handleAddTriggerChip}
                                >
                                  {t("settings.escalation.addBtn")}
                                </button>
                              </div>
                            </div>
                            <input
                              id="escalation-triggers"
                              type="text"
                              dir="ltr"
                              aria-label={t(
                                "settings.field.escalationTriggers",
                              )}
                              value={form.escalationTriggers}
                              onChange={(event) =>
                                updateField(
                                  "escalationTriggers",
                                  event.target.value,
                                )
                              }
                            />
                            <p className="settings-field-hint">
                              {t("settings.escalation.policyNote")}{" "}
                              <Link href="/policies">
                                {t("settings.workflow.linkPolicies")}
                              </Link>
                            </p>
                          </div>

                          <div className="settings-field">
                            <div className="settings-field-label">
                              <label htmlFor="promise-grace-days">
                                {t("settings.field.promiseGraceDays")}
                              </label>
                              <span className="settings-unit-tag">
                                ({t("settings.escalation.unit")})
                              </span>
                            </div>
                            <input
                              id="promise-grace-days"
                              type="number"
                              min={0}
                              value={form.promiseGraceDays}
                              onChange={(event) =>
                                updateField(
                                  "promiseGraceDays",
                                  event.target.value,
                                )
                              }
                            />

                            <div className="settings-cap-box">
                              <div className="settings-cap-header">
                                <div className="settings-field-label">
                                  <span>{t("settings.reminderCap.title")}</span>
                                  <InfoTip
                                    label={t("settings.info.reminderCapLabel")}
                                    content={t("settings.info.reminderCapText")}
                                  />
                                </div>
                                <label className="settings-field-label">
                                  <input
                                    type="checkbox"
                                    checked={isCapUnlimited}
                                    onChange={(event) => {
                                      if (event.target.checked) {
                                        updateField("reminderCapCount", "");
                                        updateField("reminderCapPeriod", "");
                                      } else {
                                        updateField("reminderCapCount", "3");
                                        updateField("reminderCapPeriod", "14");
                                      }
                                    }}
                                  />
                                  <span>
                                    {t("settings.reminderCap.unlimitedToggle")}
                                  </span>
                                </label>
                              </div>

                              {!isCapUnlimited && (
                                <div className="settings-cap-sentence">
                                  <span>
                                    {t("settings.reminderCap.prefix")}
                                  </span>
                                  <input
                                    id="reminder-cap-count"
                                    type="number"
                                    min={1}
                                    aria-label={t(
                                      "settings.field.reminderCapCount",
                                    )}
                                    value={form.reminderCapCount}
                                    onChange={(event) =>
                                      updateField(
                                        "reminderCapCount",
                                        event.target.value,
                                      )
                                    }
                                  />
                                  <span>
                                    {t("settings.reminderCap.middle")}
                                  </span>
                                  <input
                                    id="reminder-cap-period"
                                    type="number"
                                    min={1}
                                    aria-label={t(
                                      "settings.field.reminderCapPeriod",
                                    )}
                                    value={form.reminderCapPeriod}
                                    onChange={(event) =>
                                      updateField(
                                        "reminderCapPeriod",
                                        event.target.value,
                                      )
                                    }
                                  />
                                  <span>
                                    {t("settings.reminderCap.suffix")}
                                  </span>
                                </div>
                              )}
                              <p className="settings-field-hint">
                                {t("settings.reminderCap.policyNote")}
                              </p>
                            </div>
                          </div>
                        </div>

                        <div className="settings-timeline" aria-live="polite">
                          {timelineSteps.map((step, idx) => (
                            <div
                              key={`${step.dateLabel}-${idx}`}
                              className="settings-timeline-step"
                            >
                              {idx > 0 && (
                                <span
                                  className="settings-timeline-arrow"
                                  aria-hidden="true"
                                >
                                  {locale === "ar" ? "←" : "→"}
                                </span>
                              )}
                              <div className="settings-timeline-node">
                                <strong>{step.dateLabel}</strong>
                                <span>{step.caption}</span>
                              </div>
                            </div>
                          ))}
                        </div>

                        <div className="settings-live-example">
                          <span>
                            <strong>{t("settings.liveExample.label")}</strong>{" "}
                            {t("settings.liveExample.escalationAndPromise")
                              .replace(
                                "{promiseDate}",
                                timelineSteps[0]?.dateLabel ?? "",
                              )
                              .replace(
                                "{brokenDate}",
                                timelineSteps[1]?.dateLabel ?? "",
                              )
                              .replace(
                                "{brokenDay}",
                                formatNumber(
                                  10 +
                                    (parseNonNegativeInt(
                                      form.promiseGraceDays,
                                    ) ?? 0),
                                  locale,
                                ),
                              )
                              .replace(
                                "{triggers}",
                                triggerChips.length > 0
                                  ? triggerChips.join(" ← ")
                                  : form.escalationTriggers.trim() || "30, 60, 90",
                              )}{" "}
                            {!isCapUnlimited &&
                            form.reminderCapCount.trim() &&
                            form.reminderCapPeriod.trim()
                              ? t("settings.liveExample.reminderCapLimited")
                                  .replace(
                                    "{count}",
                                    form.reminderCapCount.trim(),
                                  )
                                  .replace(
                                    "{days}",
                                    formatDaysNatural(
                                      parsePositiveInt(
                                        form.reminderCapPeriod,
                                      ) ?? 1,
                                      locale,
                                    ),
                                  )
                              : t("settings.liveExample.reminderCapUnlimited")}
                          </span>
                        </div>
                      </div>
                    </section>

                    <section className="le-card">
                      <header className="le-card-header">
                        <div className="le-card-title-group">
                          <h3 className="le-card-title">
                            {t("settings.section.timezoneAndTones")}
                          </h3>
                          <InfoTip
                            label={t("settings.info.tonesLabel")}
                            content={t("settings.info.tonesText")}
                          />
                        </div>
                        <div className="settings-affects-row">
                          <span>{t("settings.affects.prefix")}</span>
                          <span className="settings-affect-tag">
                            {t("settings.affects.allScreens")}
                          </span>
                          <span className="settings-affect-tag">
                            {t("settings.affects.drafts")}
                          </span>
                        </div>
                      </header>
                      <div className="le-card-body">
                        {form.timezone === "UTC" && (
                          <div className="settings-cairo-suggest">
                            <span>{t("settings.timezone.cairoSuggest")}</span>
                            <button
                              type="button"
                              className="le-btn-secondary le-btn-sm"
                              onClick={() => {
                                setIsCustomTimezone(false);
                                updateField("timezone", "Africa/Cairo");
                              }}
                            >
                              {t("settings.timezone.cairoSuggestBtn")}
                            </button>
                          </div>
                        )}

                        <div className="settings-grid-3">
                          <div className="settings-field">
                            <div className="settings-field-label">
                              <label htmlFor="settings-timezone-select">
                                {t("settings.timezone.label")}
                              </label>
                              <InfoTip
                                label={t("settings.info.timezoneLabel")}
                                content={t("settings.info.timezoneText")}
                              />
                            </div>
                            <select
                              id="settings-timezone-select"
                              value={
                                isCustomTimezone ? "__custom__" : form.timezone
                              }
                              onChange={(event) => {
                                const val = event.target.value;
                                if (val === "__custom__") {
                                  setIsCustomTimezone(true);
                                } else {
                                  setIsCustomTimezone(false);
                                  updateField("timezone", val);
                                }
                              }}
                            >
                              {COMMON_TIMEZONES.map((tz) => (
                                <option key={tz} value={tz}>
                                  {friendlyTimezoneLabel(tz)}
                                </option>
                              ))}
                              <option value="__custom__">
                                {t("settings.timezone.customOption")}
                              </option>
                            </select>
                            <p className="settings-field-hint">
                              {t("settings.timezone.hintIana")}
                            </p>
                          </div>

                          <div className="settings-field">
                            <label
                              htmlFor="tone-strategic"
                              className="settings-field-label"
                            >
                              {t("settings.field.toneStrategic")}
                            </label>
                            <select
                              id="tone-strategic"
                              value={form.toneStrategic}
                              onChange={(event) =>
                                updateField(
                                  "toneStrategic",
                                  event.target.value as "" | Tone,
                                )
                              }
                            >
                              <option value="">
                                {t("settings.tone.none")}
                              </option>
                              <option value="formal">
                                {t("settings.tone.formal")}
                              </option>
                              <option value="friendly">
                                {t("settings.tone.friendly")}
                              </option>
                              <option value="firm">
                                {t("settings.tone.firm")}
                              </option>
                            </select>
                            {form.toneStrategic && (
                              <div className="settings-tone-preview">
                                <strong>
                                  {t("settings.tone.previewLabel")}
                                </strong>{" "}
                                {t(tonePreviewKeys[form.toneStrategic])}
                              </div>
                            )}
                          </div>

                          <div className="settings-field">
                            <label
                              htmlFor="tone-regular"
                              className="settings-field-label"
                            >
                              {t("settings.field.toneRegular")}
                            </label>
                            <select
                              id="tone-regular"
                              value={form.toneRegular}
                              onChange={(event) =>
                                updateField(
                                  "toneRegular",
                                  event.target.value as "" | Tone,
                                )
                              }
                            >
                              <option value="">
                                {t("settings.tone.none")}
                              </option>
                              <option value="formal">
                                {t("settings.tone.formal")}
                              </option>
                              <option value="friendly">
                                {t("settings.tone.friendly")}
                              </option>
                              <option value="firm">
                                {t("settings.tone.firm")}
                              </option>
                            </select>
                            {form.toneRegular && (
                              <div className="settings-tone-preview">
                                <strong>
                                  {t("settings.tone.previewLabel")}
                                </strong>{" "}
                                {t(tonePreviewKeys[form.toneRegular])}
                              </div>
                            )}
                          </div>
                        </div>

                        {isCustomTimezone && (
                          <div className="settings-field">
                            <label
                              htmlFor="settings-timezone-custom"
                              className="settings-field-label"
                            >
                              {t("settings.timezone.customLabel")}
                            </label>
                            <input
                              id="settings-timezone-custom"
                              type="text"
                              dir="ltr"
                              placeholder={t(
                                "settings.timezone.customPlaceholder",
                              )}
                              value={form.timezone}
                              onChange={(event) =>
                                updateField("timezone", event.target.value)
                              }
                            />
                          </div>
                        )}

                        <p className="settings-field-hint">
                          {t("settings.tone.firmNote")}{" "}
                          <Link href="/policies">
                            {t("settings.tone.strategicLink")}
                          </Link>
                        </p>

                        <div className="settings-live-example">
                          <span>
                            <strong>{t("settings.liveExample.label")}</strong>{" "}
                            {t("settings.liveExample.timezoneAndTones")
                              .replace(
                                "{tz}",
                                friendlyTimezoneLabel(
                                  form.timezone.trim() || "UTC",
                                ),
                              )
                              .replace(
                                "{strategic}",
                                form.toneStrategic
                                  ? t(toneLabelKeys[form.toneStrategic])
                                  : t("settings.tone.none"),
                              )
                              .replace(
                                "{regular}",
                                form.toneRegular
                                  ? t(toneLabelKeys[form.toneRegular])
                                  : t("settings.tone.none"),
                              )}
                          </span>
                        </div>
                      </div>
                    </section>

                    <details
                      ref={advancedSectionRef}
                      className="settings-advanced-group"
                      open={isAdvancedOpen || weightSum !== 100}
                      onToggle={(event) => {
                        setIsAdvancedOpen(
                          (event.currentTarget as HTMLDetailsElement).open,
                        );
                      }}
                    >
                      <summary>
                        <div>
                          <div className="le-card-title-group">
                            <h2 className="le-card-title">
                              {t("settings.advanced.title")}
                            </h2>
                            <StatusBadge
                              tone={weightSum === 100 ? "neutral" : "critical"}
                            >
                              {t("settings.advanced.badge")}
                            </StatusBadge>
                          </div>
                          <p className="le-card-subtitle">
                            {t("settings.advanced.subtitle")}
                          </p>
                        </div>
                        <span className="settings-advanced-summary-action">
                          <span>{t("settings.kpi.viewWeights")}</span>
                          <span className="settings-chevron" aria-hidden="true">
                            ▾
                          </span>
                        </span>
                      </summary>

                      <div className="settings-advanced-body">
                        <section className="le-card">
                          <header className="le-card-header">
                            <div className="le-card-title-group">
                              <h3 className="le-card-title">
                                {t("settings.section.riskWeights")}
                              </h3>
                              <InfoTip
                                label={t("settings.info.riskWeightsLabel")}
                                content={t("settings.info.riskWeightsText")}
                              />
                              <div className="settings-affects-row">
                                <span>{t("settings.affects.prefix")}</span>
                                <span className="settings-affect-tag">
                                  {t("settings.affects.riskScore")}
                                </span>
                              </div>
                            </div>
                            <StatusBadge
                              tone={weightSum === 100 ? "low" : "critical"}
                            >
                              {weightSum === 100
                                ? t("settings.riskWeights.valid").replace(
                                    "{sum}",
                                    formatNumber(weightSum, locale),
                                  )
                                : t("settings.riskWeights.invalid")}
                            </StatusBadge>
                          </header>
                          <div className="le-card-body">
                            <p className="le-card-subtitle">
                              {t("settings.section.riskWeightsHint")}
                            </p>
                            <div
                              className="settings-weight-bar"
                              aria-hidden="true"
                            >
                              <span
                                className="settings-weight-seg seg-overdue"
                                style={{
                                  inlineSize: `${Math.min(100, weightParts.overdue)}%`,
                                }}
                              />
                              <span
                                className="settings-weight-seg seg-delay"
                                style={{
                                  inlineSize: `${Math.min(100, weightParts.delay)}%`,
                                }}
                              />
                              <span
                                className="settings-weight-seg seg-promises"
                                style={{
                                  inlineSize: `${Math.min(100, weightParts.promises)}%`,
                                }}
                              />
                              <span
                                className="settings-weight-seg seg-recent"
                                style={{
                                  inlineSize: `${Math.min(100, weightParts.recent)}%`,
                                }}
                              />
                            </div>

                            <div className="settings-grid-4">
                              <div className="settings-field">
                                <label
                                  htmlFor="weight-days-overdue"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.daysOverdue")}
                                </label>
                                <input
                                  id="weight-days-overdue"
                                  type="number"
                                  min={0}
                                  max={100}
                                  value={form.wDaysOverdue}
                                  onChange={(event) =>
                                    updateField(
                                      "wDaysOverdue",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="weight-historical-delay"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.historicalDelay")}
                                </label>
                                <input
                                  id="weight-historical-delay"
                                  type="number"
                                  min={0}
                                  max={100}
                                  value={form.wHistoricalDelay}
                                  onChange={(event) =>
                                    updateField(
                                      "wHistoricalDelay",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="weight-broken-promises"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.brokenPromises")}
                                </label>
                                <input
                                  id="weight-broken-promises"
                                  type="number"
                                  min={0}
                                  max={100}
                                  value={form.wBrokenPromises}
                                  onChange={(event) =>
                                    updateField(
                                      "wBrokenPromises",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="weight-recent-behavior"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.recentBehavior")}
                                </label>
                                <input
                                  id="weight-recent-behavior"
                                  type="number"
                                  min={0}
                                  max={100}
                                  value={form.wRecentBehavior}
                                  onChange={(event) =>
                                    updateField(
                                      "wRecentBehavior",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                            </div>

                            <div className="settings-live-example">
                              <span>
                                <strong>{t("settings.liveExample.label")}</strong>{" "}
                                {t("settings.liveExample.riskWeights")
                                  .replace(
                                    "{capDays}",
                                    form.cDaysOverdue.trim() || "60",
                                  )
                                  .replace(
                                    "{weightDays}",
                                    form.wDaysOverdue.trim() || "30",
                                  )}
                              </span>
                            </div>

                            <p className="settings-field-hint">
                              {t("settings.riskWeights.total")}{" "}
                              <strong dir="ltr">
                                {formatNumber(weightSum, locale)}
                              </strong>
                            </p>
                          </div>
                        </section>

                        <section className="le-card">
                          <header className="le-card-header">
                            <div className="le-card-title-group">
                              <h3 className="le-card-title">
                                {t("settings.section.riskCaps")}
                              </h3>
                              <InfoTip
                                label={t("settings.info.riskCapsLabel")}
                                content={t("settings.info.riskCapsText")}
                              />
                            </div>
                            <div className="settings-affects-row">
                              <span>{t("settings.affects.prefix")}</span>
                              <span className="settings-affect-tag">
                                {t("settings.affects.riskScore")}
                              </span>
                            </div>
                          </header>
                          <div className="le-card-body">
                            <div className="settings-grid-4">
                              <div className="settings-field">
                                <label
                                  htmlFor="cap-days-overdue"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.capDaysOverdue")}
                                </label>
                                <input
                                  id="cap-days-overdue"
                                  type="number"
                                  min={1}
                                  value={form.cDaysOverdue}
                                  onChange={(event) =>
                                    updateField(
                                      "cDaysOverdue",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="cap-historical-delay"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.capHistoricalDelay")}
                                </label>
                                <input
                                  id="cap-historical-delay"
                                  type="number"
                                  min={1}
                                  value={form.cHistoricalDelay}
                                  onChange={(event) =>
                                    updateField(
                                      "cHistoricalDelay",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="cap-broken-promises"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.capBrokenPromises")}
                                </label>
                                <input
                                  id="cap-broken-promises"
                                  type="number"
                                  min={1}
                                  value={form.cBrokenPromises}
                                  onChange={(event) =>
                                    updateField(
                                      "cBrokenPromises",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="cap-recent-behavior"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.capRecentBehavior")}
                                </label>
                                <input
                                  id="cap-recent-behavior"
                                  type="number"
                                  min={1}
                                  value={form.cRecentBehavior}
                                  onChange={(event) =>
                                    updateField(
                                      "cRecentBehavior",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                            </div>

                            <div className="settings-grid-2">
                              <div className="settings-field">
                                <label
                                  htmlFor="min-history-invoices"
                                  className="settings-field-label"
                                >
                                  {t("settings.field.minHistoryInvoices")}
                                </label>
                                <input
                                  id="min-history-invoices"
                                  type="number"
                                  min={1}
                                  value={form.minHistoryInvoices}
                                  onChange={(event) =>
                                    updateField(
                                      "minHistoryInvoices",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <div className="settings-field-label">
                                  <label htmlFor="insufficient-history-ratio">
                                    {t("settings.field.insufficientHistoryRatio")}
                                  </label>
                                  <InfoTip
                                    label={t(
                                      "settings.info.insufficientHistoryLabel",
                                    )}
                                    content={t(
                                      "settings.info.insufficientHistoryText",
                                    )}
                                  />
                                </div>
                                <input
                                  id="insufficient-history-ratio"
                                  type="number"
                                  min={0}
                                  max={1}
                                  step="0.05"
                                  value={form.insufficientHistoryRatio}
                                  onChange={(event) =>
                                    updateField(
                                      "insufficientHistoryRatio",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                            </div>

                            <div className="settings-live-example">
                              <span>
                                <strong>{t("settings.liveExample.label")}</strong>{" "}
                                {t("settings.liveExample.insufficientHistory")
                                  .replace(
                                    "{minInv}",
                                    form.minHistoryInvoices.trim() || "3",
                                  )
                                  .replace(
                                    "{pct}",
                                    formatNumber(
                                      Math.round(
                                        (Number.isFinite(
                                          Number(form.insufficientHistoryRatio),
                                        )
                                          ? Number(
                                              form.insufficientHistoryRatio,
                                            )
                                          : 0) * 100,
                                      ),
                                      locale,
                                    ),
                                  )}
                              </span>
                            </div>
                          </div>
                        </section>

                        <section className="le-card">
                          <header className="le-card-header">
                            <div className="le-card-title-group">
                              <h3 className="le-card-title">
                                {t("settings.urgency.title")}
                              </h3>
                              <InfoTip
                                label={t("settings.info.urgencyLabel")}
                                content={t("settings.info.urgencyText")}
                              />
                            </div>
                            <div className="settings-affects-row">
                              <span>{t("settings.affects.prefix")}</span>
                              <span className="settings-affect-tag">
                                {t("settings.affects.priorityOrder")}
                              </span>
                            </div>
                          </header>
                          <div className="le-card-body">
                            <p className="le-card-subtitle">
                              {t("settings.urgency.subtitle")}
                            </p>
                            <div className="settings-grid-3">
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-broken-mult"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.brokenPromiseMultiplier")}
                                </label>
                                <input
                                  id="urgency-broken-mult"
                                  type="number"
                                  min="0.1"
                                  step="0.1"
                                  value={form.uBrokenMultiplier}
                                  onChange={(event) =>
                                    updateField(
                                      "uBrokenMultiplier",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-broken-window"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.brokenPromiseWindow")}
                                </label>
                                <input
                                  id="urgency-broken-window"
                                  type="number"
                                  min={1}
                                  value={form.uBrokenWindow}
                                  onChange={(event) =>
                                    updateField(
                                      "uBrokenWindow",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-esc-mult"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.escalationMultiplier")}
                                </label>
                                <input
                                  id="urgency-esc-mult"
                                  type="number"
                                  min="0.1"
                                  step="0.1"
                                  value={form.uEscalationMultiplier}
                                  onChange={(event) =>
                                    updateField(
                                      "uEscalationMultiplier",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-esc-window"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.escalationWindow")}
                                </label>
                                <input
                                  id="urgency-esc-window"
                                  type="number"
                                  min={1}
                                  value={form.uEscalationWindow}
                                  onChange={(event) =>
                                    updateField(
                                      "uEscalationWindow",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-upcoming-mult"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.upcomingPromiseMultiplier")}
                                </label>
                                <input
                                  id="urgency-upcoming-mult"
                                  type="number"
                                  min="0.1"
                                  step="0.1"
                                  value={form.uUpcomingMultiplier}
                                  onChange={(event) =>
                                    updateField(
                                      "uUpcomingMultiplier",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-upcoming-window"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.upcomingPromiseWindow")}
                                </label>
                                <input
                                  id="urgency-upcoming-window"
                                  type="number"
                                  min={1}
                                  value={form.uUpcomingWindow}
                                  onChange={(event) =>
                                    updateField(
                                      "uUpcomingWindow",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-nocontact-mult"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.noContactMultiplier")}
                                </label>
                                <input
                                  id="urgency-nocontact-mult"
                                  type="number"
                                  min="0.1"
                                  step="0.1"
                                  value={form.uNoContactMultiplier}
                                  onChange={(event) =>
                                    updateField(
                                      "uNoContactMultiplier",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-followup-days"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.followUpInterval")}
                                </label>
                                <input
                                  id="urgency-followup-days"
                                  type="number"
                                  min={1}
                                  value={form.uFollowUpInterval}
                                  onChange={(event) =>
                                    updateField(
                                      "uFollowUpInterval",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                              <div className="settings-field">
                                <label
                                  htmlFor="urgency-default-mult"
                                  className="settings-field-label"
                                >
                                  {t("settings.urgency.defaultMultiplier")}
                                </label>
                                <input
                                  id="urgency-default-mult"
                                  type="number"
                                  min="0.1"
                                  step="0.1"
                                  value={form.uDefaultMultiplier}
                                  onChange={(event) =>
                                    updateField(
                                      "uDefaultMultiplier",
                                      event.target.value,
                                    )
                                  }
                                />
                              </div>
                            </div>

                            <div className="settings-live-example">
                              <span>
                                <strong>{t("settings.liveExample.label")}</strong>{" "}
                                {t("settings.liveExample.urgency")
                                  .replace(
                                    "{brokenWin}",
                                    formatDaysNatural(
                                      parsePositiveInt(form.uBrokenWindow) ?? 7,
                                      locale,
                                    ),
                                  )
                                  .replace(
                                    "{brokenMult}",
                                    form.uBrokenMultiplier.trim() || "2",
                                  )
                                  .replace(
                                    "{followUp}",
                                    formatDaysNatural(
                                      parsePositiveInt(form.uFollowUpInterval) ??
                                        7,
                                      locale,
                                    ),
                                  )
                                  .replace(
                                    "{noContactMult}",
                                    form.uNoContactMultiplier.trim() || "1.5",
                                  )}
                              </span>
                            </div>
                          </div>
                        </section>
                      </div>
                    </details>

                    <div className="settings-save-bar settings-save-bar-sticky">
                      <div className="settings-save-meta">
                        {isDirty ? (
                          <>
                            <StatusBadge tone="medium">
                              {changedFields.length === 1
                                ? t("settings.saveBar.changesOne")
                                : t("settings.saveBar.changesCount").replace(
                                    "{count}",
                                    formatNumber(changedFields.length, locale),
                                  )}
                            </StatusBadge>
                            {dirtyAreasSummary && (
                              <span>
                                {t("settings.saveBar.impactPrefix")}{" "}
                                {dirtyAreasSummary}
                              </span>
                            )}
                          </>
                        ) : (
                          <span>{t("settings.saveBar.noChanges")}</span>
                        )}
                        {settingsUpdatedAt && (
                          <span>
                            {t("settings.savedAt")}{" "}
                            <bdi>{displayDateTime(settingsUpdatedAt)}</bdi>
                            {formatRelativeUpdated(settingsUpdatedAt) && (
                              <> ({formatRelativeUpdated(settingsUpdatedAt)})</>
                            )}
                            {settingsUpdatedByName && (
                              <>
                                {" "}
                                {t("settings.updatedBy").replace(
                                  "{name}",
                                  settingsUpdatedByName,
                                )}
                              </>
                            )}
                            {" · "}
                            <Link href="/audit">
                              {t("settings.saveBar.viewHistory")}
                            </Link>
                          </span>
                        )}
                      </div>

                      <div className="settings-save-actions">
                        {isResetConfirmOpen ? (
                          <>
                            <span className="settings-field-hint">
                              {t("settings.reset.confirmTitle")}
                            </span>
                            <button
                              type="button"
                              className="le-btn-secondary le-btn-sm"
                              onClick={() => {
                                setSettingsError(null);
                                setSettingsSuccess(null);
                                setForm(settingsToFormValues(DEFAULT_SETTINGS));
                                setIsCustomTimezone(false);
                                setIsResetConfirmOpen(false);
                              }}
                            >
                              {t("settings.reset.confirmBtn")}
                            </button>
                            <button
                              type="button"
                              className="settings-reset-link"
                              onClick={() => setIsResetConfirmOpen(false)}
                            >
                              {t("settings.users.form.cancel")}
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            className="settings-reset-link"
                            disabled={isSavingSettings}
                            onClick={() => setIsResetConfirmOpen(true)}
                          >
                            {t("settings.resetDefaults")}
                          </button>
                        )}
                        <button
                          type="submit"
                          disabled={
                            isSavingSettings ||
                            weightSum !== 100 ||
                            (!isDirty && !settingsUsingDefaults)
                          }
                        >
                          {t(
                            isSavingSettings
                              ? "settings.saving"
                              : "settings.save",
                          )}
                        </button>
                      </div>
                    </div>
                  </form>
                )}
              </div>
            )}

            {activeTab === "users" && isOwner && (
              <div
                id="settings-panel-users"
                role="tabpanel"
                aria-labelledby="settings-tab-users"
                className="settings-form-stack"
              >
                {userSuccess && (
                  <div className="workspace-notice-success" role="status">
                    {t(userSuccess)}
                  </div>
                )}

                {userError && (
                  <div className="workspace-notice-error" role="alert">
                    {t(userError)}
                  </div>
                )}

                {usersState.status === "loading" && (
                  <section
                    className="le-card"
                    role="status"
                    aria-live="polite"
                  >
                    <div className="le-card-body">
                      <p className="workspace-subtle">
                        {t("settings.users.loading")}
                      </p>
                    </div>
                  </section>
                )}

                {usersState.status === "error" && (
                  <section className="le-card">
                    <div className="le-card-body">
                      <p className="workspace-notice-error" role="alert">
                        {t(usersState.messageKey)}
                      </p>
                      <div>
                        <button
                          type="button"
                          onClick={() =>
                            setUsersReloadTick((tick) => tick + 1)
                          }
                        >
                          {t("settings.retry")}
                        </button>
                      </div>
                    </div>
                  </section>
                )}

                {usersState.status === "loaded" && (
                  <>
                    <section className="ds-toolbar-card disputed-toolbar-stack">
                      <div className="settings-cap-header">
                        <div className="policies-pill-group">
                          <button
                            type="button"
                            className="disputed-pill-btn"
                            aria-pressed={userRoleFilter === "all"}
                            onClick={() => setUserRoleFilter("all")}
                          >
                            <span>{t("settings.users.filterRoleAll")}</span>
                            <span className="disputed-pill-count">
                              {formatNumber(usersState.users.length, locale)}
                            </span>
                          </button>
                          {(
                            [
                              {
                                id: "OWNER",
                                label: t("auth.role.owner"),
                                count: roleCounts.OWNER,
                              },
                              {
                                id: "FINANCE_MANAGER",
                                label: t("auth.role.finance_manager"),
                                count: roleCounts.FINANCE_MANAGER,
                              },
                              {
                                id: "COLLECTOR",
                                label: t("auth.role.collector"),
                                count: roleCounts.COLLECTOR,
                              },
                            ] as const
                          ).map((pill) => (
                            <button
                              key={pill.id}
                              type="button"
                              className="disputed-pill-btn"
                              aria-pressed={userRoleFilter === pill.id}
                              onClick={() => setUserRoleFilter(pill.id)}
                            >
                              <span>{pill.label}</span>
                              <span className="disputed-pill-count">
                                {formatNumber(pill.count, locale)}
                              </span>
                            </button>
                          ))}
                        </div>

                        <div className="workspace-actions">
                          <button
                            type="button"
                            className="le-btn-secondary le-btn-sm"
                            onClick={() =>
                              setShowRoleComparison((prev) => !prev)
                            }
                          >
                            {t("settings.users.compareRoles")}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setShowAddUserForm((prev) => !prev)
                            }
                          >
                            {t("settings.users.addButton")}
                          </button>
                        </div>
                      </div>

                      <div className="policies-filter-row">
                        <label className="policies-filter-search">
                          <span>{t("settings.users.searchLabel")}</span>
                          <input
                            type="search"
                            value={userSearch}
                            placeholder={t("settings.users.searchPlaceholder")}
                            onChange={(event) =>
                              setUserSearch(event.target.value)
                            }
                          />
                        </label>
                      </div>
                    </section>

                    {showRoleComparison && (
                      <section className="le-card">
                        <header className="le-card-header">
                          <h3 className="le-card-title">
                            {t("settings.users.compareRoles")}
                          </h3>
                        </header>
                        <div className="le-card-body settings-permissions-grid">
                          {(
                            ["OWNER", "FINANCE_MANAGER", "COLLECTOR"] as const
                          ).map((r) => {
                            const mapped = mapBackendRole(r) ?? "collector";
                            return (
                              <div key={r} className="settings-perm-item">
                                <div>
                                  <StatusBadge tone={roleTones[mapped]}>
                                    {t(roleLabelKeys[mapped])}
                                  </StatusBadge>
                                </div>
                                <p>{t(backendRoleDescKeys[r])}</p>
                              </div>
                            );
                          })}
                        </div>
                      </section>
                    )}

                    <section className="le-card">
                      <header className="le-card-header">
                        <div>
                          <h2 className="le-card-title">
                            {t("settings.users.title")}
                          </h2>
                          <p className="le-card-subtitle">
                            {t("settings.users.description")}
                          </p>
                        </div>
                        <span className="disputed-table-meta">
                          {formatUserCount(filteredUsers.length, locale)}
                        </span>
                      </header>

                      {usersState.users.length === 0 ? (
                        <div className="le-card-body">
                          <p className="workspace-notice">
                            {t("settings.users.empty")}
                          </p>
                        </div>
                      ) : filteredUsers.length === 0 ? (
                        <div className="le-card-body">
                          <p className="workspace-notice">
                            {t("settings.users.noMatches")}
                          </p>
                        </div>
                      ) : (
                        <div className="workspace-table-scroll" tabIndex={0}>
                          <table
                            className="le-data-table"
                            aria-label={t("settings.users.tableLabel")}
                          >
                            <caption className="sr-only">
                              {t("settings.users.tableCaption")}
                            </caption>
                            <thead>
                              <tr>
                                <th scope="col">
                                  {t("settings.users.column.name")}
                                </th>
                                <th scope="col">
                                  {t("settings.users.column.email")}
                                </th>
                                <th scope="col">
                                  {t("settings.users.column.role")}
                                </th>
                                <th scope="col">
                                  {t("settings.users.column.created")}
                                </th>
                                <th scope="col">
                                  {t("settings.users.column.actions")}
                                </th>
                              </tr>
                            </thead>
                            <tbody>
                              {filteredUsers.map((entry) => {
                                const mappedRole =
                                  mapBackendRole(entry.role) ?? "collector";
                                const isSelf = entry.id === user?.id;
                                const isNew = entry.id === newlyCreatedUserId;
                                return (
                                  <tr
                                    key={entry.id}
                                    className={
                                      isNew ? "settings-row-new" : undefined
                                    }
                                  >
                                    <td>
                                      <div className="settings-user-name-cell">
                                        <strong>{entry.name}</strong>
                                        {isSelf && (
                                          <StatusBadge tone="info">
                                            {t("settings.users.youBadge")}
                                          </StatusBadge>
                                        )}
                                      </div>
                                    </td>
                                    <td>
                                      <bdi dir="ltr">{entry.email}</bdi>
                                    </td>
                                    <td title={t(backendRoleDescKeys[entry.role])}>
                                      <StatusBadge tone={roleTones[mappedRole]}>
                                        {t(roleLabelKeys[mappedRole])}
                                      </StatusBadge>
                                    </td>
                                    <td>
                                      <bdi>{displayDate(entry.created_at)}</bdi>
                                    </td>
                                    <td className="disputed-actions-cell">
                                      <button
                                        type="button"
                                        className="policies-action-btn settings-action-min"
                                        onClick={() => startEditUser(entry)}
                                      >
                                        {t("settings.users.editAction")}
                                      </button>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      )}
                    </section>

                    {editingUser && (
                      <section
                        ref={editSectionRef}
                        className="le-card settings-edit-card"
                      >
                        <header className="le-card-header">
                          <div>
                            <h2 className="le-card-title">
                              {t("settings.users.editTitle")}:{" "}
                              {editingUser.name}
                            </h2>
                          </div>
                        </header>
                        <form
                          className="le-card-body"
                          onSubmit={handleUpdateUser}
                        >
                          {editingUser.id === user?.id && (
                            <div className="policies-edit-warning" role="note">
                              {t("settings.users.selfEditConfirm")}
                            </div>
                          )}

                          <div className="settings-grid-2">
                            <div className="settings-field">
                              <label
                                htmlFor="edit-user-name"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.name")}
                              </label>
                              <input
                                id="edit-user-name"
                                type="text"
                                value={editName}
                                onChange={(event) =>
                                  setEditName(event.target.value)
                                }
                              />
                            </div>
                            <div className="settings-field">
                              <label
                                htmlFor="edit-user-email"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.email")}
                              </label>
                              <input
                                id="edit-user-email"
                                type="email"
                                dir="ltr"
                                value={editEmail}
                                onChange={(event) =>
                                  setEditEmail(event.target.value)
                                }
                              />
                            </div>
                            <div className="settings-field">
                              <label
                                htmlFor="edit-user-role"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.role")}
                              </label>
                              <select
                                id="edit-user-role"
                                value={editRole}
                                onChange={(event) =>
                                  setEditRole(
                                    event.target.value as BackendRole,
                                  )
                                }
                              >
                                <option value="OWNER">
                                  {t("auth.role.owner")}
                                </option>
                                <option value="FINANCE_MANAGER">
                                  {t("auth.role.finance_manager")}
                                </option>
                                <option value="COLLECTOR">
                                  {t("auth.role.collector")}
                                </option>
                              </select>
                              <p className="settings-field-hint">
                                {t(backendRoleDescKeys[editRole])}
                              </p>
                            </div>
                            <div className="settings-field">
                              <label
                                htmlFor="edit-user-password"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.newPassword")}
                              </label>
                              <div className="settings-password-wrap">
                                <input
                                  id="edit-user-password"
                                  type={showEditPassword ? "text" : "password"}
                                  minLength={8}
                                  placeholder={t(
                                    "settings.users.form.passwordHint",
                                  )}
                                  value={editPassword}
                                  onChange={(event) =>
                                    setEditPassword(event.target.value)
                                  }
                                />
                                <button
                                  type="button"
                                  className="le-btn-secondary le-btn-sm"
                                  onClick={() =>
                                    setShowEditPassword((prev) => !prev)
                                  }
                                >
                                  {t(
                                    showEditPassword
                                      ? "settings.users.passwordHide"
                                      : "settings.users.passwordShow",
                                  )}
                                </button>
                              </div>
                              {editStrength && (
                                <div className="settings-strength-row">
                                  <span className="settings-strength-bar">
                                    <span
                                      className="settings-strength-fill"
                                      data-strength={editStrength}
                                    />
                                  </span>
                                  <span>
                                    {t(
                                      `settings.users.strength.${editStrength}` as TranslationKey,
                                    )}
                                  </span>
                                </div>
                              )}
                              <p className="settings-field-hint">
                                {t("settings.users.form.passwordHint")}
                              </p>
                            </div>
                          </div>
                          <div className="workspace-actions">
                            <button type="submit" disabled={isUpdatingUser}>
                              {t(
                                isUpdatingUser
                                  ? "settings.users.form.saving"
                                  : "settings.users.form.saveSubmit",
                              )}
                            </button>
                            <button
                              type="button"
                              className="le-btn-secondary"
                              disabled={isUpdatingUser}
                              onClick={() => {
                                setEditingUser(null);
                                setEditPassword("");
                                setShowEditPassword(false);
                              }}
                            >
                              {t("settings.users.form.cancel")}
                            </button>
                          </div>
                        </form>
                      </section>
                    )}

                    {showAddUserForm && (
                      <section className="le-card settings-edit-card">
                        <header className="le-card-header">
                          <h2 className="le-card-title">
                            {t("settings.users.createTitle")}
                          </h2>
                          <button
                            type="button"
                            className="le-btn-secondary le-btn-sm"
                            onClick={() => setShowAddUserForm(false)}
                          >
                            {t("settings.users.form.cancel")}
                          </button>
                        </header>
                        <form
                          className="le-card-body"
                          onSubmit={handleCreateUser}
                        >
                          <div className="settings-grid-2">
                            <div className="settings-field">
                              <label
                                htmlFor="create-user-name"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.name")}
                              </label>
                              <input
                                id="create-user-name"
                                type="text"
                                value={createName}
                                onChange={(event) =>
                                  setCreateName(event.target.value)
                                }
                              />
                            </div>
                            <div className="settings-field">
                              <label
                                htmlFor="create-user-email"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.email")}
                              </label>
                              <input
                                id="create-user-email"
                                type="email"
                                dir="ltr"
                                value={createEmail}
                                onChange={(event) =>
                                  setCreateEmail(event.target.value)
                                }
                              />
                            </div>
                            <div className="settings-field">
                              <label
                                htmlFor="create-user-password"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.password")}
                              </label>
                              <div className="settings-password-wrap">
                                <input
                                  id="create-user-password"
                                  type={
                                    showCreatePassword ? "text" : "password"
                                  }
                                  minLength={8}
                                  value={createPassword}
                                  onChange={(event) =>
                                    setCreatePassword(event.target.value)
                                  }
                                />
                                <button
                                  type="button"
                                  className="le-btn-secondary le-btn-sm"
                                  onClick={() =>
                                    setShowCreatePassword((prev) => !prev)
                                  }
                                >
                                  {t(
                                    showCreatePassword
                                      ? "settings.users.passwordHide"
                                      : "settings.users.passwordShow",
                                  )}
                                </button>
                              </div>
                              {createStrength && (
                                <div className="settings-strength-row">
                                  <span className="settings-strength-bar">
                                    <span
                                      className="settings-strength-fill"
                                      data-strength={createStrength}
                                    />
                                  </span>
                                  <span>
                                    {t(
                                      `settings.users.strength.${createStrength}` as TranslationKey,
                                    )}
                                  </span>
                                </div>
                              )}
                              <p className="settings-field-hint">
                                {t("settings.users.form.passwordHint")}
                              </p>
                            </div>
                            <div className="settings-field">
                              <label
                                htmlFor="create-user-role"
                                className="settings-field-label"
                              >
                                {t("settings.users.form.role")}
                              </label>
                              <select
                                id="create-user-role"
                                value={createRole}
                                onChange={(event) =>
                                  setCreateRole(
                                    event.target.value as BackendRole,
                                  )
                                }
                              >
                                <option value="COLLECTOR">
                                  {t("auth.role.collector")}
                                </option>
                                <option value="FINANCE_MANAGER">
                                  {t("auth.role.finance_manager")}
                                </option>
                                <option value="OWNER">
                                  {t("auth.role.owner")}
                                </option>
                              </select>
                              <p className="settings-field-hint">
                                {t(backendRoleDescKeys[createRole])}
                              </p>
                            </div>
                          </div>
                          <div className="workspace-actions">
                            <button type="submit" disabled={isCreatingUser}>
                              {t(
                                isCreatingUser
                                  ? "settings.users.form.creating"
                                  : "settings.users.form.createSubmit",
                              )}
                            </button>
                          </div>
                        </form>
                      </section>
                    )}
                  </>
                )}
              </div>
            )}
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
