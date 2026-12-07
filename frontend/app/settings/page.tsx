"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";

import { useAuth } from "../components/auth-provider";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatDate, formatDateTime, formatNumber } from "../i18n/formatters";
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
  grace_period_days: null,
  reminder_cap: null,
  tone_defaults_by_tier: null,
};

const roleLabelKeys: Record<Role, TranslationKey> = {
  owner: "auth.role.owner",
  finance_manager: "auth.role.finance_manager",
  collector: "auth.role.collector",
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
  graceStrategic: string;
  graceRegular: string;
  reminderCapCount: string;
  reminderCapPeriod: string;
  toneStrategic: "" | Tone;
  toneRegular: "" | Tone;
};

function settingsToFormValues(settings: TenantSettingsPayload): SettingsFormValues {
  const grace = settings.grace_period_days;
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
    graceStrategic:
      grace && typeof grace.strategic === "number" ? String(grace.strategic) : "",
    graceRegular:
      grace && typeof grace.regular === "number" ? String(grace.regular) : "",
    reminderCapCount: settings.reminder_cap
      ? String(settings.reminder_cap.count)
      : "",
    reminderCapPeriod: settings.reminder_cap
      ? String(settings.reminder_cap.period_days)
      : "",
    toneStrategic: settings.tone_defaults_by_tier?.strategic ?? "",
    toneRegular: settings.tone_defaults_by_tier?.regular ?? "",
  };
}

function parseTone(value: unknown): Tone | null {
  return value === "formal" || value === "friendly" || value === "firm"
    ? value
    : null;
}

function parseSettingsResponse(
  raw: unknown,
): { settings: TenantSettingsPayload; updatedAt: string | null } | null {
  if (!isRecord(raw) || !isRecord(raw.settings)) {
    return null;
  }
  const s = raw.settings;
  const rw = isRecord(s.risk_weights) ? s.risk_weights : null;
  const rc = isRecord(s.risk_caps) ? s.risk_caps : null;
  if (!rw || !rc) {
    return null;
  }

  const urgencyRaw = isRecord(s.urgency) ? s.urgency : {};
  const urgency: UrgencySettings = {
    broken_promise_multiplier:
      typeof urgencyRaw.broken_promise_multiplier === "number"
        ? urgencyRaw.broken_promise_multiplier
        : DEFAULT_URGENCY.broken_promise_multiplier,
    broken_promise_window_days:
      typeof urgencyRaw.broken_promise_window_days === "number"
        ? urgencyRaw.broken_promise_window_days
        : DEFAULT_URGENCY.broken_promise_window_days,
    escalation_crossing_multiplier:
      typeof urgencyRaw.escalation_crossing_multiplier === "number"
        ? urgencyRaw.escalation_crossing_multiplier
        : DEFAULT_URGENCY.escalation_crossing_multiplier,
    escalation_crossing_window_days:
      typeof urgencyRaw.escalation_crossing_window_days === "number"
        ? urgencyRaw.escalation_crossing_window_days
        : DEFAULT_URGENCY.escalation_crossing_window_days,
    upcoming_promise_multiplier:
      typeof urgencyRaw.upcoming_promise_multiplier === "number"
        ? urgencyRaw.upcoming_promise_multiplier
        : DEFAULT_URGENCY.upcoming_promise_multiplier,
    upcoming_promise_window_days:
      typeof urgencyRaw.upcoming_promise_window_days === "number"
        ? urgencyRaw.upcoming_promise_window_days
        : DEFAULT_URGENCY.upcoming_promise_window_days,
    no_contact_multiplier:
      typeof urgencyRaw.no_contact_multiplier === "number"
        ? urgencyRaw.no_contact_multiplier
        : DEFAULT_URGENCY.no_contact_multiplier,
    follow_up_interval_days:
      typeof urgencyRaw.follow_up_interval_days === "number"
        ? urgencyRaw.follow_up_interval_days
        : DEFAULT_URGENCY.follow_up_interval_days,
    default_multiplier:
      typeof urgencyRaw.default_multiplier === "number"
        ? urgencyRaw.default_multiplier
        : DEFAULT_URGENCY.default_multiplier,
  };

  let gracePeriodDays: Record<string, number> | null = null;
  if (isRecord(s.grace_period_days)) {
    const entries: Record<string, number> = {};
    for (const [key, val] of Object.entries(s.grace_period_days)) {
      if (typeof val === "number") {
        entries[key] = val;
      }
    }
    gracePeriodDays = entries;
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

  const triggers = Array.isArray(s.escalation_trigger_days)
    ? s.escalation_trigger_days.filter(
        (item): item is number => typeof item === "number",
      )
    : DEFAULT_SETTINGS.escalation_trigger_days;

  return {
    settings: {
      risk_weights: {
        days_overdue:
          typeof rw.days_overdue === "number" ? rw.days_overdue : 30,
        historical_payment_delay:
          typeof rw.historical_payment_delay === "number"
            ? rw.historical_payment_delay
            : 25,
        broken_promises:
          typeof rw.broken_promises === "number" ? rw.broken_promises : 25,
        recent_payment_behavior:
          typeof rw.recent_payment_behavior === "number"
            ? rw.recent_payment_behavior
            : 20,
      },
      risk_caps: {
        days_overdue:
          typeof rc.days_overdue === "number" ? rc.days_overdue : 60,
        historical_payment_delay:
          typeof rc.historical_payment_delay === "number"
            ? rc.historical_payment_delay
            : 45,
        broken_promises:
          typeof rc.broken_promises === "number" ? rc.broken_promises : 3,
        recent_payment_behavior:
          typeof rc.recent_payment_behavior === "number"
            ? rc.recent_payment_behavior
            : 30,
      },
      min_history_invoices:
        typeof s.min_history_invoices === "number"
          ? s.min_history_invoices
          : 3,
      insufficient_history_ratio:
        typeof s.insufficient_history_ratio === "number"
          ? s.insufficient_history_ratio
          : 0.4,
      urgency,
      escalation_trigger_days: triggers.length > 0 ? triggers : [30, 60, 90],
      promise_grace_days:
        typeof s.promise_grace_days === "number" ? s.promise_grace_days : 2,
      grace_period_days: gracePeriodDays,
      reminder_cap: reminderCap,
      tone_defaults_by_tier: toneDefaults,
    },
    updatedAt: typeof raw.updated_at === "string" ? raw.updated_at : null,
  };
}

function parseTenantUser(raw: unknown): TenantUser | null {
  if (
    !isRecord(raw) ||
    typeof raw.id !== "string" ||
    typeof raw.tenant_id !== "string" ||
    typeof raw.name !== "string" ||
    typeof raw.email !== "string" ||
    typeof raw.created_at !== "string" ||
    (raw.role !== "OWNER" &&
      raw.role !== "FINANCE_MANAGER" &&
      raw.role !== "COLLECTOR")
  ) {
    return null;
  }
  return {
    id: raw.id,
    tenant_id: raw.tenant_id,
    name: raw.name,
    email: raw.email,
    role: raw.role,
    created_at: raw.created_at,
  };
}

function parseIntStrict(value: string): number | null {
  const trimmed = value.trim();
  if (!/^\d+$/.test(trimmed)) {
    return null;
  }
  return Number.parseInt(trimmed, 10);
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
      if (error.detail && /last owner/i.test(error.detail)) {
        return "settings.users.error.lastOwner";
      }
      return "settings.users.error.duplicateEmail";
    }
    if (error.status === 422) {
      return "settings.users.error.invalid";
    }
  }
  return "settings.users.error.generic";
}

export default function SettingsPage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();

  const isManager = user?.role === "owner" || user?.role === "finance_manager";
  const isOwner = user?.role === "owner";

  const [activeTab, setActiveTab] = useState<"credit_control" | "users">(
    "credit_control",
  );

  // Credit control settings state
  const [settingsLoadState, setSettingsLoadState] = useState<
    "loading" | "loaded" | "error"
  >("loading");
  const [settingsError, setSettingsError] = useState<TranslationKey | null>(
    null,
  );
  const [settingsSuccess, setSettingsSuccess] = useState<TranslationKey | null>(
    null,
  );
  const [usingDefaults, setUsingDefaults] = useState(false);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);
  const [preservedUrgency, setPreservedUrgency] =
    useState<UrgencySettings>(DEFAULT_URGENCY);
  const [preservedExtraGrace, setPreservedExtraGrace] = useState<
    Record<string, number>
  >({});
  const [form, setForm] = useState<SettingsFormValues>(() =>
    settingsToFormValues(DEFAULT_SETTINGS),
  );
  const [isSavingSettings, setIsSavingSettings] = useState(false);
  const [settingsReloadTick, setSettingsReloadTick] = useState(0);

  // Users & roles state (Owner only)
  const [usersLoadState, setUsersLoadState] = useState<
    "idle" | "loading" | "loaded" | "error"
  >("idle");
  const [users, setUsers] = useState<TenantUser[]>([]);
  const [usersError, setUsersError] = useState<TranslationKey | null>(null);
  const [usersSuccess, setUsersSuccess] = useState<TranslationKey | null>(null);
  const [usersReloadTick, setUsersReloadTick] = useState(0);

  // Create user form state
  const [newName, setNewName] = useState("");
  const [newEmail, setNewEmail] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<BackendRole>("COLLECTOR");
  const [isCreatingUser, setIsCreatingUser] = useState(false);

  // Edit user form state
  const [editingUser, setEditingUser] = useState<TenantUser | null>(null);
  const [editName, setEditName] = useState("");
  const [editEmail, setEditEmail] = useState("");
  const [editPassword, setEditPassword] = useState("");
  const [editRole, setEditRole] = useState<BackendRole>("COLLECTOR");
  const [isUpdatingUser, setIsUpdatingUser] = useState(false);

  useEffect(() => {
    if (authStatus !== "authenticated" || !isManager) {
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
          setSettingsLoadState("error");
          setSettingsError("settings.error.load");
          return;
        }
        setUsingDefaults(false);
        setUpdatedAt(parsed.updatedAt);
        setPreservedUrgency(parsed.settings.urgency);
        const extraGrace: Record<string, number> = {};
        if (parsed.settings.grace_period_days) {
          for (const [tier, days] of Object.entries(
            parsed.settings.grace_period_days,
          )) {
            if (tier !== "strategic" && tier !== "regular") {
              extraGrace[tier] = days;
            }
          }
        }
        setPreservedExtraGrace(extraGrace);
        setForm(settingsToFormValues(parsed.settings));
        setSettingsLoadState("loaded");
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof BffApiError && error.status === 404) {
          setUsingDefaults(true);
          setUpdatedAt(null);
          setPreservedUrgency(DEFAULT_URGENCY);
          setPreservedExtraGrace({});
          setForm(settingsToFormValues(DEFAULT_SETTINGS));
          setSettingsLoadState("loaded");
          return;
        }
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
          setSettingsLoadState("error");
          setSettingsError("settings.error.unauthorized");
          return;
        }
        setSettingsLoadState("error");
        setSettingsError("settings.error.load");
      }
    }

    void loadSettings();
    return () => controller.abort();
  }, [authStatus, isManager, refreshSession, settingsReloadTick]);

  useEffect(() => {
    if (
      authStatus !== "authenticated" ||
      !isOwner ||
      activeTab !== "users"
    ) {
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
          setUsersLoadState("error");
          setUsersError("settings.users.error.load");
          return;
        }
        const parsed = raw
          .map(parseTenantUser)
          .filter((entry): entry is TenantUser => entry !== null);
        setUsers(parsed);
        setUsersLoadState("loaded");
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
          setUsersLoadState("error");
          setUsersError("settings.error.unauthorized");
          return;
        }
        setUsersLoadState("error");
        setUsersError(
          error instanceof BffApiError && error.status === 403
            ? "settings.users.error.forbidden"
            : "settings.users.error.load",
        );
      }
    }

    void loadUsers();
    return () => controller.abort();
  }, [activeTab, authStatus, isOwner, refreshSession, usersReloadTick]);

  const weightSum =
    (parseIntStrict(form.wDaysOverdue) ?? 0) +
    (parseIntStrict(form.wHistoricalDelay) ?? 0) +
    (parseIntStrict(form.wBrokenPromises) ?? 0) +
    (parseIntStrict(form.wRecentBehavior) ?? 0);

  const weightsValid =
    parseIntStrict(form.wDaysOverdue) !== null &&
    parseIntStrict(form.wHistoricalDelay) !== null &&
    parseIntStrict(form.wBrokenPromises) !== null &&
    parseIntStrict(form.wRecentBehavior) !== null &&
    weightSum === 100;

  const handleSaveSettings = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setSettingsError(null);
      setSettingsSuccess(null);

      const wDays = parseIntStrict(form.wDaysOverdue);
      const wHist = parseIntStrict(form.wHistoricalDelay);
      const wBroken = parseIntStrict(form.wBrokenPromises);
      const wRecent = parseIntStrict(form.wRecentBehavior);

      if (
        wDays === null ||
        wHist === null ||
        wBroken === null ||
        wRecent === null ||
        wDays + wHist + wBroken + wRecent !== 100
      ) {
        setSettingsError("settings.error.weightsSum");
        return;
      }

      const cDays = parseIntStrict(form.cDaysOverdue);
      const cHist = parseIntStrict(form.cHistoricalDelay);
      const cBroken = parseIntStrict(form.cBrokenPromises);
      const cRecent = parseIntStrict(form.cRecentBehavior);
      const minHistory = parseIntStrict(form.minHistoryInvoices);
      const promiseGrace = parseIntStrict(form.promiseGraceDays);
      const insufficientRatio = Number(form.insufficientHistoryRatio.trim());

      if (
        cDays === null ||
        cDays <= 0 ||
        cHist === null ||
        cHist <= 0 ||
        cBroken === null ||
        cBroken <= 0 ||
        cRecent === null ||
        cRecent <= 0 ||
        minHistory === null ||
        minHistory <= 0 ||
        promiseGrace === null ||
        !Number.isFinite(insufficientRatio) ||
        insufficientRatio < 0 ||
        insufficientRatio > 1
      ) {
        setSettingsError("settings.error.numbers");
        return;
      }

      const triggerParts = form.escalationTriggers
        .split(",")
        .map((part) => part.trim())
        .filter(Boolean);
      const triggers: number[] = [];
      for (const part of triggerParts) {
        const parsed = parseIntStrict(part);
        if (parsed === null || parsed <= 0) {
          setSettingsError("settings.error.escalationTriggers");
          return;
        }
        if (triggers.length > 0 && parsed <= triggers[triggers.length - 1]) {
          setSettingsError("settings.error.escalationTriggers");
          return;
        }
        triggers.push(parsed);
      }
      if (triggers.length === 0) {
        setSettingsError("settings.error.escalationTriggers");
        return;
      }

      let gracePeriodDays: Record<string, number> | null = null;
      const graceMap: Record<string, number> = { ...preservedExtraGrace };
      if (form.graceStrategic.trim()) {
        const parsed = parseIntStrict(form.graceStrategic);
        if (parsed === null) {
          setSettingsError("settings.error.numbers");
          return;
        }
        graceMap.strategic = parsed;
      }
      if (form.graceRegular.trim()) {
        const parsed = parseIntStrict(form.graceRegular);
        if (parsed === null) {
          setSettingsError("settings.error.numbers");
          return;
        }
        graceMap.regular = parsed;
      }
      if (Object.keys(graceMap).length > 0) {
        gracePeriodDays = graceMap;
      }

      let reminderCap: { count: number; period_days: number } | null = null;
      const hasCapCount = form.reminderCapCount.trim() !== "";
      const hasCapPeriod = form.reminderCapPeriod.trim() !== "";
      if (hasCapCount !== hasCapPeriod) {
        setSettingsError("settings.error.reminderCapPair");
        return;
      }
      if (hasCapCount && hasCapPeriod) {
        const count = parseIntStrict(form.reminderCapCount);
        const periodDays = parseIntStrict(form.reminderCapPeriod);
        if (count === null || count <= 0 || periodDays === null || periodDays <= 0) {
          setSettingsError("settings.error.numbers");
          return;
        }
        reminderCap = { count, period_days: periodDays };
      }

      let toneDefaults: { strategic: Tone; regular: Tone } | null = null;
      const hasStrategicTone = form.toneStrategic !== "";
      const hasRegularTone = form.toneRegular !== "";
      if (hasStrategicTone !== hasRegularTone) {
        setSettingsError("settings.error.tonePair");
        return;
      }
      if (hasStrategicTone && hasRegularTone) {
        toneDefaults = {
          strategic: form.toneStrategic as Tone,
          regular: form.toneRegular as Tone,
        };
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setSettingsError("settings.error.csrf");
        return;
      }

      const payload: TenantSettingsPayload = {
        risk_weights: {
          days_overdue: wDays,
          historical_payment_delay: wHist,
          broken_promises: wBroken,
          recent_payment_behavior: wRecent,
        },
        risk_caps: {
          days_overdue: cDays,
          historical_payment_delay: cHist,
          broken_promises: cBroken,
          recent_payment_behavior: cRecent,
        },
        min_history_invoices: minHistory,
        insufficient_history_ratio: insufficientRatio,
        urgency: preservedUrgency,
        escalation_trigger_days: triggers,
        promise_grace_days: promiseGrace,
        grace_period_days: gracePeriodDays,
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
          setForm(settingsToFormValues(parsed.settings));
          setUpdatedAt(parsed.updatedAt);
          setUsingDefaults(false);
        }
        setSettingsSuccess("settings.success.saved");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
          setSettingsError("settings.error.unauthorized");
        } else if (error instanceof BffApiError && error.code === "csrf_invalid") {
          setSettingsError("settings.error.csrf");
        } else if (
          error instanceof BffApiError &&
          (error.status === 400 || error.status === 422)
        ) {
          setSettingsError("settings.error.invalid");
        } else {
          setSettingsError("settings.error.generic");
        }
      } finally {
        setIsSavingSettings(false);
      }
    },
    [form, preservedExtraGrace, preservedUrgency, refreshSession],
  );

  const handleCreateUser = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setUsersError(null);
      setUsersSuccess(null);

      const trimmedName = newName.trim();
      const trimmedEmail = newEmail.trim();
      if (!trimmedName || !trimmedEmail || !newPassword) {
        setUsersError("settings.users.error.required");
        return;
      }
      if (newPassword.length < 8 || newPassword.trim() !== newPassword) {
        setUsersError("settings.users.error.passwordLength");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setUsersError("settings.error.csrf");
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
            password: newPassword,
            role: newRole,
          }),
        });
        const created = parseTenantUser(raw);
        if (created) {
          setUsers((prev) => [...prev, created]);
        }
        setNewName("");
        setNewEmail("");
        setNewPassword("");
        setNewRole("COLLECTOR");
        setUsersSuccess("settings.users.success.created");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setUsersError(userMutationErrorKey(error));
      } finally {
        setIsCreatingUser(false);
      }
    },
    [newEmail, newName, newPassword, newRole, refreshSession],
  );

  const startEditUser = useCallback((target: TenantUser) => {
    setUsersError(null);
    setUsersSuccess(null);
    setEditingUser(target);
    setEditName(target.name);
    setEditEmail(target.email);
    setEditPassword("");
    setEditRole(target.role);
  }, []);

  const handleUpdateUser = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (!editingUser) {
        return;
      }
      setUsersError(null);
      setUsersSuccess(null);

      const patch: Record<string, string> = {};
      const trimmedName = editName.trim();
      const trimmedEmail = editEmail.trim();

      if (trimmedName && trimmedName !== editingUser.name) {
        patch.name = trimmedName;
      }
      if (trimmedEmail && trimmedEmail !== editingUser.email) {
        patch.email = trimmedEmail;
      }
      if (editRole !== editingUser.role) {
        patch.role = editRole;
      }
      if (editPassword !== "") {
        if (editPassword.length < 8 || editPassword.trim() !== editPassword) {
          setUsersError("settings.users.error.passwordLength");
          return;
        }
        patch.password = editPassword;
      }

      if (Object.keys(patch).length === 0) {
        setUsersError("settings.users.error.noChanges");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setUsersError("settings.error.csrf");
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
        const updated = parseTenantUser(raw);
        if (updated) {
          setUsers((prev) =>
            prev.map((item) => (item.id === updated.id ? updated : item)),
          );
        }
        setEditingUser(null);
        setEditPassword("");
        setUsersSuccess("settings.users.success.updated");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setUsersError(userMutationErrorKey(error));
      } finally {
        setIsUpdatingUser(false);
      }
    },
    [editEmail, editName, editPassword, editRole, editingUser, refreshSession],
  );

  function formatTimestamp(value: string): string {
    const dt = parseDateTimeForDisplay(value);
    return dt ? formatDateTime(dt, locale) : value;
  }

  function formatCreatedDate(value: string): string {
    const dt = parseDateTimeForDisplay(value);
    return dt ? formatDate(dt, locale) : value;
  }

  function displayRole(backendRole: BackendRole): string {
    const mapped = mapBackendRole(backendRole);
    return mapped ? t(roleLabelKeys[mapped]) : backendRole;
  }

  return (
    <CustomerPageFrame
      title="navigation.settings"
      authRequiredMessage="settings.authRequired"
    >
      <div className="workspace-page">
        {!isManager ? (
          <section className="workspace-panel">
            <p className="workspace-notice-error" role="alert">
              {t("settings.noPermission")}
            </p>
          </section>
        ) : (
          <>
            <div
              className="workspace-tabs"
              role="tablist"
              aria-label={t("settings.tabs.label")}
            >
              <button
                type="button"
                role="tab"
                className="workspace-tab"
                aria-selected={activeTab === "credit_control"}
                onClick={() => setActiveTab("credit_control")}
              >
                {t("settings.tabs.creditControl")}
              </button>
              {isOwner && (
                <button
                  type="button"
                  role="tab"
                  className="workspace-tab"
                  aria-selected={activeTab === "users"}
                  onClick={() => {
                    if (usersLoadState === "idle") {
                      setUsersLoadState("loading");
                    }
                    setActiveTab("users");
                  }}
                >
                  {t("settings.tabs.users")}
                </button>
              )}
            </div>

            {activeTab === "credit_control" && (
              <section className="workspace-panel" role="tabpanel">
                {settingsLoadState === "loading" ? (
                  <p role="status" aria-live="polite">
                    {t("settings.loading")}
                  </p>
                ) : settingsLoadState === "error" ? (
                  <div>
                    <p className="workspace-notice-error" role="alert">
                      {t(settingsError ?? "settings.error.load")}
                    </p>
                    <button
                      type="button"
                      onClick={() => {
                        setSettingsLoadState("loading");
                        setSettingsError(null);
                        setSettingsReloadTick((tick) => tick + 1);
                      }}
                    >
                      {t("settings.retry")}
                    </button>
                  </div>
                ) : (
                  <form
                    className="workspace-form"
                    onSubmit={handleSaveSettings}
                    aria-busy={isSavingSettings}
                  >
                    {usingDefaults && (
                      <p className="workspace-notice">
                        {t("settings.defaultsNotice")}
                      </p>
                    )}

                    {updatedAt && (
                      <p className="workspace-subtle">
                        {t("settings.savedAt")} {formatTimestamp(updatedAt)}
                      </p>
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

                    <div>
                      <h2>{t("settings.section.riskWeights")}</h2>
                      <p className="workspace-subtle">
                        {t("settings.section.riskWeightsHint")}
                      </p>
                      <div className="workspace-form-grid">
                        <div className="workspace-field">
                          <label htmlFor="weight-days-overdue">
                            {t("settings.field.daysOverdue")}
                          </label>
                          <input
                            id="weight-days-overdue"
                            type="number"
                            min={0}
                            max={100}
                            required
                            value={form.wDaysOverdue}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                wDaysOverdue: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="weight-historical-delay">
                            {t("settings.field.historicalDelay")}
                          </label>
                          <input
                            id="weight-historical-delay"
                            type="number"
                            min={0}
                            max={100}
                            required
                            value={form.wHistoricalDelay}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                wHistoricalDelay: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="weight-broken-promises">
                            {t("settings.field.brokenPromises")}
                          </label>
                          <input
                            id="weight-broken-promises"
                            type="number"
                            min={0}
                            max={100}
                            required
                            value={form.wBrokenPromises}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                wBrokenPromises: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="weight-recent-behavior">
                            {t("settings.field.recentBehavior")}
                          </label>
                          <input
                            id="weight-recent-behavior"
                            type="number"
                            min={0}
                            max={100}
                            required
                            value={form.wRecentBehavior}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                wRecentBehavior: event.target.value,
                              }))
                            }
                          />
                        </div>
                      </div>
                      <p
                        className="workspace-weight-total"
                        role="status"
                        aria-live="polite"
                      >
                        <span>
                          {t("settings.riskWeights.total")}{" "}
                          {formatNumber(weightSum, locale)}
                        </span>
                        <span
                          className={`workspace-badge ${
                            weightsValid
                              ? "workspace-badge-active"
                              : "workspace-badge-warn"
                          }`}
                        >
                          {t(
                            weightsValid
                              ? "settings.riskWeights.valid"
                              : "settings.riskWeights.invalid",
                          )}
                        </span>
                      </p>
                    </div>

                    <div>
                      <h2>{t("settings.section.riskCaps")}</h2>
                      <div className="workspace-form-grid">
                        <div className="workspace-field">
                          <label htmlFor="cap-days-overdue">
                            {t("settings.field.capDaysOverdue")}
                          </label>
                          <input
                            id="cap-days-overdue"
                            type="number"
                            min={1}
                            required
                            value={form.cDaysOverdue}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                cDaysOverdue: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="cap-historical-delay">
                            {t("settings.field.capHistoricalDelay")}
                          </label>
                          <input
                            id="cap-historical-delay"
                            type="number"
                            min={1}
                            required
                            value={form.cHistoricalDelay}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                cHistoricalDelay: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="cap-broken-promises">
                            {t("settings.field.capBrokenPromises")}
                          </label>
                          <input
                            id="cap-broken-promises"
                            type="number"
                            min={1}
                            required
                            value={form.cBrokenPromises}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                cBrokenPromises: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="cap-recent-behavior">
                            {t("settings.field.capRecentBehavior")}
                          </label>
                          <input
                            id="cap-recent-behavior"
                            type="number"
                            min={1}
                            required
                            value={form.cRecentBehavior}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                cRecentBehavior: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="min-history-invoices">
                            {t("settings.field.minHistoryInvoices")}
                          </label>
                          <input
                            id="min-history-invoices"
                            type="number"
                            min={1}
                            required
                            value={form.minHistoryInvoices}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                minHistoryInvoices: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="insufficient-history-ratio">
                            {t("settings.field.insufficientHistoryRatio")}
                          </label>
                          <input
                            id="insufficient-history-ratio"
                            type="number"
                            min={0}
                            max={1}
                            step="0.05"
                            required
                            value={form.insufficientHistoryRatio}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                insufficientHistoryRatio: event.target.value,
                              }))
                            }
                          />
                        </div>
                      </div>
                    </div>

                    <div>
                      <h2>{t("settings.section.escalation")}</h2>
                      <div className="workspace-form-grid">
                        <div className="workspace-field">
                          <label htmlFor="escalation-triggers">
                            {t("settings.field.escalationTriggers")}
                          </label>
                          <input
                            id="escalation-triggers"
                            type="text"
                            dir="ltr"
                            required
                            value={form.escalationTriggers}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                escalationTriggers: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="promise-grace-days">
                            {t("settings.field.promiseGraceDays")}
                          </label>
                          <input
                            id="promise-grace-days"
                            type="number"
                            min={0}
                            required
                            value={form.promiseGraceDays}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                promiseGraceDays: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="grace-strategic">
                            {t("settings.field.graceStrategic")}
                          </label>
                          <input
                            id="grace-strategic"
                            type="number"
                            min={0}
                            value={form.graceStrategic}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                graceStrategic: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="grace-regular">
                            {t("settings.field.graceRegular")}
                          </label>
                          <input
                            id="grace-regular"
                            type="number"
                            min={0}
                            value={form.graceRegular}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                graceRegular: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="reminder-cap-count">
                            {t("settings.field.reminderCapCount")}
                          </label>
                          <input
                            id="reminder-cap-count"
                            type="number"
                            min={1}
                            value={form.reminderCapCount}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                reminderCapCount: event.target.value,
                              }))
                            }
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="reminder-cap-period">
                            {t("settings.field.reminderCapPeriod")}
                          </label>
                          <input
                            id="reminder-cap-period"
                            type="number"
                            min={1}
                            value={form.reminderCapPeriod}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                reminderCapPeriod: event.target.value,
                              }))
                            }
                          />
                        </div>
                      </div>
                    </div>

                    <div>
                      <h2>{t("settings.section.tones")}</h2>
                      <div className="workspace-form-grid">
                        <div className="workspace-field">
                          <label htmlFor="tone-strategic">
                            {t("settings.field.toneStrategic")}
                          </label>
                          <select
                            id="tone-strategic"
                            value={form.toneStrategic}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                toneStrategic: event.target.value as "" | Tone,
                              }))
                            }
                          >
                            <option value="">{t("settings.tone.none")}</option>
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
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="tone-regular">
                            {t("settings.field.toneRegular")}
                          </label>
                          <select
                            id="tone-regular"
                            value={form.toneRegular}
                            onChange={(event) =>
                              setForm((prev) => ({
                                ...prev,
                                toneRegular: event.target.value as "" | Tone,
                              }))
                            }
                          >
                            <option value="">{t("settings.tone.none")}</option>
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
                        </div>
                      </div>
                    </div>

                    <div className="workspace-actions">
                      <button
                        type="submit"
                        disabled={isSavingSettings || !weightsValid}
                      >
                        {t(
                          isSavingSettings
                            ? "settings.saving"
                            : "settings.save",
                        )}
                      </button>
                    </div>
                  </form>
                )}
              </section>
            )}

            {activeTab === "users" && isOwner && (
              <section className="workspace-panel" role="tabpanel">
                <h2>{t("settings.users.title")}</h2>
                <p className="workspace-subtle">
                  {t("settings.users.description")}
                </p>

                {usersSuccess && (
                  <div className="workspace-notice-success" role="status">
                    {t(usersSuccess)}
                  </div>
                )}

                {usersError && (
                  <div className="workspace-notice-error" role="alert">
                    {t(usersError)}
                  </div>
                )}

                {usersLoadState === "loading" ? (
                  <p role="status" aria-live="polite">
                    {t("settings.users.loading")}
                  </p>
                ) : usersLoadState === "error" ? (
                  <div>
                    <button
                      type="button"
                      onClick={() => {
                        setUsersLoadState("loading");
                        setUsersError(null);
                        setUsersReloadTick((tick) => tick + 1);
                      }}
                    >
                      {t("settings.retry")}
                    </button>
                  </div>
                ) : (
                  <>
                    {users.length === 0 ? (
                      <p className="workspace-notice">
                        {t("settings.users.empty")}
                      </p>
                    ) : (
                      <div className="workspace-table-scroll">
                        <table
                          className="workspace-table"
                          aria-label={t("settings.users.tableLabel")}
                        >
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
                            {users.map((entry) => (
                              <tr key={entry.id}>
                                <td>{entry.name}</td>
                                <td>
                                  <span className="workspace-code" dir="ltr">
                                    {entry.email}
                                  </span>
                                </td>
                                <td>
                                  <span className="workspace-badge workspace-badge-info">
                                    {displayRole(entry.role)}
                                  </span>
                                </td>
                                <td>{formatCreatedDate(entry.created_at)}</td>
                                <td>
                                  <button
                                    type="button"
                                    className="workspace-btn-secondary workspace-btn-small"
                                    onClick={() => startEditUser(entry)}
                                  >
                                    {t("settings.users.editAction")}
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}

                    {editingUser && (
                      <form
                        className="workspace-form"
                        onSubmit={handleUpdateUser}
                        aria-busy={isUpdatingUser}
                      >
                        <h3>
                          {t("settings.users.editTitle")}: {editingUser.name}
                        </h3>
                        <div className="workspace-form-grid">
                          <div className="workspace-field">
                            <label htmlFor="edit-user-name">
                              {t("settings.users.form.name")}
                            </label>
                            <input
                              id="edit-user-name"
                              type="text"
                              required
                              value={editName}
                              onChange={(event) =>
                                setEditName(event.target.value)
                              }
                            />
                          </div>
                          <div className="workspace-field">
                            <label htmlFor="edit-user-email">
                              {t("settings.users.form.email")}
                            </label>
                            <input
                              id="edit-user-email"
                              type="email"
                              required
                              value={editEmail}
                              onChange={(event) =>
                                setEditEmail(event.target.value)
                              }
                            />
                          </div>
                          <div className="workspace-field">
                            <label htmlFor="edit-user-password">
                              {t("settings.users.form.newPassword")}
                            </label>
                            <input
                              id="edit-user-password"
                              type="password"
                              autoComplete="new-password"
                              value={editPassword}
                              onChange={(event) =>
                                setEditPassword(event.target.value)
                              }
                            />
                          </div>
                          <div className="workspace-field">
                            <label htmlFor="edit-user-role">
                              {t("settings.users.form.role")}
                            </label>
                            <select
                              id="edit-user-role"
                              value={editRole}
                              onChange={(event) =>
                                setEditRole(event.target.value as BackendRole)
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
                            className="workspace-btn-secondary"
                            disabled={isUpdatingUser}
                            onClick={() => setEditingUser(null)}
                          >
                            {t("settings.users.form.cancel")}
                          </button>
                        </div>
                      </form>
                    )}

                    <form
                      className="workspace-form"
                      onSubmit={handleCreateUser}
                      aria-busy={isCreatingUser}
                    >
                      <h3>{t("settings.users.createTitle")}</h3>
                      <div className="workspace-form-grid">
                        <div className="workspace-field">
                          <label htmlFor="create-user-name">
                            {t("settings.users.form.name")}
                          </label>
                          <input
                            id="create-user-name"
                            type="text"
                            required
                            value={newName}
                            onChange={(event) => setNewName(event.target.value)}
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="create-user-email">
                            {t("settings.users.form.email")}
                          </label>
                          <input
                            id="create-user-email"
                            type="email"
                            required
                            value={newEmail}
                            onChange={(event) => setNewEmail(event.target.value)}
                          />
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="create-user-password">
                            {t("settings.users.form.password")}
                          </label>
                          <input
                            id="create-user-password"
                            type="password"
                            autoComplete="new-password"
                            required
                            value={newPassword}
                            onChange={(event) =>
                              setNewPassword(event.target.value)
                            }
                          />
                          <span className="workspace-subtle">
                            {t("settings.users.form.passwordHint")}
                          </span>
                        </div>
                        <div className="workspace-field">
                          <label htmlFor="create-user-role">
                            {t("settings.users.form.role")}
                          </label>
                          <select
                            id="create-user-role"
                            value={newRole}
                            onChange={(event) =>
                              setNewRole(event.target.value as BackendRole)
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
                  </>
                )}
              </section>
            )}
          </>
        )}
      </div>
    </CustomerPageFrame>
  );
}
