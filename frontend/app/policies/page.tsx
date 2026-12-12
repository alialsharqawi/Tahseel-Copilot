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
import { PaginationControls } from "../components/pagination";
import { StatusBadge, type BadgeTone } from "../components/ui/badge";
import { ChevronInlineIcon } from "../components/ui/icons";
import { InfoTip } from "../components/ui/info-tip";
import {
  formatDocumentCount,
  formatRuleCount,
} from "../components/ui/plurals";
import { CustomerPageFrame } from "../customers/customer-page-frame";
import type { TranslationKey } from "../i18n/dictionaries";
import { formatDate, formatNumber } from "../i18n/formatters";
import { useLocale } from "../i18n/locale-provider";
import {
  BffApiError,
  isRecord,
  parseDateTimeForDisplay,
  parseIsoDateForDisplay,
  readCsrfToken,
  requestBffJson,
} from "../lib/bff-client";
import {
  conditionRowsToJson,
  defaultConditionRows,
  defaultOutcomeState,
  describeConditionChips,
  describeOutcomeChips,
  isNumericConditionField,
  jsonToConditionRows,
  jsonToOutcomeState,
  nextConditionRowId,
  NUMERIC_OPS,
  outcomeStateToJson,
  STRING_OPS,
  type ConditionField,
  type ConditionOp,
  type ConditionRow,
  type OutcomeState,
} from "./rule-builder";

type PolicyDocumentType =
  | "credit_policy"
  | "collection_policy"
  | "payment_terms"
  | "template"
  | "contract"
  | "other";

type RuleType = "escalation" | "grace_period" | "limit" | "review_required";

type PolicyDocument = {
  id: string;
  tenant_id: string;
  name: string;
  type: PolicyDocumentType;
  effective_date: string | null;
  chunk_count: number;
  sections: string[];
  created_at: string | null;
};

type PolicyRule = {
  id: string;
  tenant_id: string;
  name: string;
  rule_type: RuleType;
  condition: Record<string, unknown>;
  outcome: Record<string, unknown>;
  source_document_id: string;
  source_section: string;
  confirmed_by: string | null;
  confirmed_by_name: string | null;
  confirmed_at: string | null;
  active: boolean;
};

type DocumentChunkItem = {
  id: string;
  section: string | null;
  page: number | null;
  text: string;
};

type DocumentChunksPayload = {
  document_id: string;
  document_name: string;
  document_type: PolicyDocumentType;
  effective_date: string | null;
  chunks: DocumentChunkItem[];
};

type LoadState =
  | { status: "loading" }
  | { status: "loaded"; documents: PolicyDocument[]; rules: PolicyRule[] }
  | { status: "error"; messageKey: TranslationKey };

type WorkspaceTab = "rules" | "documents";
type RuleStatusFilter = "all" | "active" | "draft";

const DOCUMENT_TYPES: readonly PolicyDocumentType[] = [
  "collection_policy",
  "credit_policy",
  "payment_terms",
  "template",
  "contract",
  "other",
];

const RULE_TYPES: readonly RuleType[] = [
  "escalation",
  "grace_period",
  "limit",
  "review_required",
];

const DOC_TYPE_KEYS: Record<PolicyDocumentType, TranslationKey> = {
  credit_policy: "policies.docType.credit_policy",
  collection_policy: "policies.docType.collection_policy",
  payment_terms: "policies.docType.payment_terms",
  template: "policies.docType.template",
  contract: "policies.docType.contract",
  other: "policies.docType.other",
};

const DOC_TYPE_TONES: Record<PolicyDocumentType, BadgeTone> = {
  credit_policy: "info",
  collection_policy: "strategic",
  payment_terms: "low",
  template: "neutral",
  contract: "medium",
  other: "neutral",
};

const RULE_TYPE_KEYS: Record<RuleType, TranslationKey> = {
  escalation: "policies.rules.type.escalation",
  grace_period: "policies.rules.type.grace_period",
  limit: "policies.rules.type.limit",
  review_required: "policies.rules.type.review_required",
};

const RULE_TYPE_TONES: Record<RuleType, BadgeTone> = {
  escalation: "high",
  grace_period: "low",
  limit: "medium",
  review_required: "info",
};

const CONDITION_FIELDS: readonly ConditionField[] = [
  "days_overdue",
  "overdue_amount",
  "total_outstanding",
  "disputed_outstanding",
  "customer_tier",
];

const CONDITION_FIELD_KEYS: Record<ConditionField, TranslationKey> = {
  days_overdue: "policies.builder.field.days_overdue",
  overdue_amount: "policies.builder.field.overdue_amount",
  total_outstanding: "policies.builder.field.total_outstanding",
  disputed_outstanding: "policies.builder.field.disputed_outstanding",
  customer_tier: "policies.builder.field.customer_tier",
};

const CONDITION_OP_KEYS: Record<ConditionOp, TranslationKey> = {
  gte: "policies.builder.op.gte",
  gt: "policies.builder.op.gt",
  eq: "policies.builder.op.eq",
  ne: "policies.builder.op.ne",
  lte: "policies.builder.op.lte",
  lt: "policies.builder.op.lt",
};

const DEFAULT_CONDITION_JSON = JSON.stringify(
  { days_overdue: { gte: 60 } },
  null,
  2,
);
const DEFAULT_OUTCOME_JSON = JSON.stringify(
  { requires_manager_review: true },
  null,
  2,
);
const PAGE_SIZE = 10;

function isPolicyDocumentType(value: unknown): value is PolicyDocumentType {
  return (
    typeof value === "string" &&
    DOCUMENT_TYPES.includes(value as PolicyDocumentType)
  );
}

function isRuleType(value: unknown): value is RuleType {
  return typeof value === "string" && RULE_TYPES.includes(value as RuleType);
}

function parsePolicyDocument(value: unknown): PolicyDocument | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.tenant_id !== "string" ||
    typeof value.name !== "string" ||
    !isPolicyDocumentType(value.type) ||
    typeof value.chunk_count !== "number"
  ) {
    return null;
  }
  const sections = Array.isArray(value.sections)
    ? value.sections.filter((entry): entry is string => typeof entry === "string")
    : [];
  return {
    id: value.id,
    tenant_id: value.tenant_id,
    name: value.name,
    type: value.type,
    effective_date:
      typeof value.effective_date === "string" ? value.effective_date : null,
    chunk_count: value.chunk_count,
    sections,
    created_at: typeof value.created_at === "string" ? value.created_at : null,
  };
}

function parsePolicyRule(value: unknown): PolicyRule | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    typeof value.tenant_id !== "string" ||
    typeof value.name !== "string" ||
    !isRuleType(value.rule_type) ||
    !isRecord(value.condition) ||
    !isRecord(value.outcome) ||
    typeof value.source_document_id !== "string" ||
    typeof value.source_section !== "string" ||
    typeof value.active !== "boolean"
  ) {
    return null;
  }

  return {
    id: value.id,
    tenant_id: value.tenant_id,
    name: value.name,
    rule_type: value.rule_type,
    condition: value.condition,
    outcome: value.outcome,
    source_document_id: value.source_document_id,
    source_section: value.source_section,
    confirmed_by:
      typeof value.confirmed_by === "string" ? value.confirmed_by : null,
    confirmed_by_name:
      typeof value.confirmed_by_name === "string"
        ? value.confirmed_by_name
        : null,
    confirmed_at:
      typeof value.confirmed_at === "string" ? value.confirmed_at : null,
    active: value.active,
  };
}

function parseChunksPayload(value: unknown): DocumentChunksPayload | null {
  if (
    !isRecord(value) ||
    typeof value.document_id !== "string" ||
    typeof value.document_name !== "string" ||
    !isPolicyDocumentType(value.document_type) ||
    !Array.isArray(value.chunks)
  ) {
    return null;
  }
  const chunks: DocumentChunkItem[] = [];
  for (const raw of value.chunks) {
    if (
      !isRecord(raw) ||
      typeof raw.id !== "string" ||
      typeof raw.text !== "string"
    ) {
      return null;
    }
    chunks.push({
      id: raw.id,
      section: typeof raw.section === "string" ? raw.section : null,
      page: typeof raw.page === "number" ? raw.page : null,
      text: raw.text,
    });
  }
  return {
    document_id: value.document_id,
    document_name: value.document_name,
    document_type: value.document_type,
    effective_date:
      typeof value.effective_date === "string" ? value.effective_date : null,
    chunks,
  };
}

function uploadErrorKey(error: unknown): TranslationKey {
  if (error instanceof BffApiError) {
    if (error.code === "csrf_invalid") {
      return "policies.error.csrf";
    }
    if (error.status === 401) {
      return "policies.error.unauthorized";
    }
    if (error.status === 403) {
      return "policies.documents.error.forbidden";
    }
    if (error.status === 409) {
      return "policies.documents.error.duplicate";
    }
    if (error.status === 413) {
      return "policies.documents.error.tooLarge";
    }
    if (error.status === 415) {
      return "policies.documents.error.unsupported";
    }
    if (error.status === 400 || error.status === 422) {
      return "policies.documents.error.invalid";
    }
    if (error.status === 502 || error.status === 503) {
      return "policies.documents.error.unavailable";
    }
  }
  return "policies.documents.error.generic";
}

function ruleErrorKey(error: unknown): TranslationKey {
  if (error instanceof BffApiError) {
    if (error.code === "csrf_invalid") {
      return "policies.error.csrf";
    }
    if (error.status === 401) {
      return "policies.error.unauthorized";
    }
    if (error.status === 403) {
      return "policies.rules.error.forbidden";
    }
    if (error.status === 404) {
      return "policies.rules.error.notFound";
    }
    if (error.status === 400 || error.status === 422) {
      return "policies.rules.error.validation";
    }
  }
  return "policies.rules.error.generic";
}

export default function PoliciesPage() {
  const { status: authStatus, user, refreshSession } = useAuth();
  const { locale, t } = useLocale();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const builderSectionRef = useRef<HTMLElement | null>(null);

  const isManager =
    user?.role === "owner" || user?.role === "finance_manager";

  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [reloadTick, setReloadTick] = useState(0);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("rules");

  // Filters & Pagination
  const [ruleSearch, setRuleSearch] = useState("");
  const [ruleStatusFilter, setRuleStatusFilter] =
    useState<RuleStatusFilter>("all");
  const [ruleTypeFilter, setRuleTypeFilter] = useState<RuleType | "all">(
    "all",
  );
  const [rulesPage, setRulesPage] = useState(1);

  const [docSearch, setDocSearch] = useState("");
  const [docTypeFilter, setDocTypeFilter] = useState<
    PolicyDocumentType | "all"
  >("all");
  const [unlinkedOnly, setUnlinkedOnly] = useState(false);
  const [docsPage, setDocsPage] = useState(1);
  const [docsPageSize, setDocsPageSize] = useState<number>(PAGE_SIZE);

  // Document Upload State
  const [showUploadPanel, setShowUploadPanel] = useState(false);
  const [isDraggingFile, setIsDraggingFile] = useState(false);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [documentType, setDocumentType] =
    useState<PolicyDocumentType>("collection_policy");
  const [effectiveDate, setEffectiveDate] = useState("");
  const [isUploading, setIsUploading] = useState(false);
  const [uploadSuccess, setUploadSuccess] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<TranslationKey | null>(null);

  // Rule Builder State
  const [isBuilderOpen, setIsBuilderOpen] = useState(false);
  const [editingRuleId, setEditingRuleId] = useState<string | null>(null);
  const [editingWasActive, setEditingWasActive] = useState(false);
  const [ruleName, setRuleName] = useState("");
  const [ruleType, setRuleType] = useState<RuleType>("escalation");
  const [sourceDocumentId, setSourceDocumentId] = useState("");
  const [sourceSection, setSourceSection] = useState("");
  const [conditionRows, setConditionRows] = useState<ConditionRow[]>(() =>
    defaultConditionRows(),
  );
  const [hasCustomCondition, setHasCustomCondition] = useState(false);
  const [outcomeState, setOutcomeState] = useState<OutcomeState>(() =>
    defaultOutcomeState(),
  );
  const [conditionJsonText, setConditionJsonText] = useState(
    DEFAULT_CONDITION_JSON,
  );
  const [outcomeJsonText, setOutcomeJsonText] = useState(DEFAULT_OUTCOME_JSON);
  const [isJsonManualOverride, setIsJsonManualOverride] = useState(false);

  const [isSavingRule, setIsSavingRule] = useState(false);
  const [busyRuleId, setBusyRuleId] = useState<string | null>(null);
  const [ruleSuccess, setRuleSuccess] = useState<TranslationKey | null>(null);
  const [ruleError, setRuleError] = useState<TranslationKey | null>(null);
  const [ruleErrorDetail, setRuleErrorDetail] = useState<string | null>(null);

  // Document Chunks Preview Modal State
  const [previewDocId, setPreviewDocId] = useState<string | null>(null);
  const [previewState, setPreviewState] = useState<
    | { status: "idle" }
    | { status: "loading" }
    | { status: "loaded"; payload: DocumentChunksPayload }
    | { status: "error"; messageKey: TranslationKey }
  >({ status: "idle" });

  // Read optional deep-link query params (?tab=documents&doc=...)
  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    let active = true;
    const params = new URLSearchParams(window.location.search);
    const tabParam = params.get("tab");
    const docParam = params.get("doc");
    if (tabParam === "documents" || tabParam === "rules" || docParam) {
      queueMicrotask(() => {
        if (!active) {
          return;
        }
        if (tabParam === "documents" || tabParam === "rules") {
          setActiveTab(tabParam);
        }
        if (docParam) {
          setDocSearch(docParam);
          setActiveTab("documents");
        }
      });
    }
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (authStatus !== "authenticated" || !isManager) {
      return;
    }

    const controller = new AbortController();

    async function loadPolicies() {
      try {
        const [rawDocuments, rawRules] = await Promise.all([
          requestBffJson("/bff/documents", {
            method: "GET",
            signal: controller.signal,
          }),
          requestBffJson("/bff/policy-rules", {
            method: "GET",
            signal: controller.signal,
          }),
        ]);

        if (!Array.isArray(rawDocuments) || !Array.isArray(rawRules)) {
          setState({ status: "error", messageKey: "policies.error.load" });
          return;
        }

        const documents = rawDocuments
          .map(parsePolicyDocument)
          .filter((doc): doc is PolicyDocument => doc !== null);
        const rules = rawRules
          .map(parsePolicyRule)
          .filter((rule): rule is PolicyRule => rule !== null);

        if (
          documents.length !== rawDocuments.length ||
          rules.length !== rawRules.length
        ) {
          setState({ status: "error", messageKey: "policies.error.load" });
          return;
        }

        setState({ status: "loaded", documents, rules });
        setSourceDocumentId((current) => {
          if (current && documents.some((doc) => doc.id === current)) {
            return current;
          }
          return documents[0]?.id ?? "";
        });
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession();
          if (controller.signal.aborted) {
            return;
          }
          setState({
            status: "error",
            messageKey: "policies.error.unauthorized",
          });
          return;
        }
        setState({ status: "error", messageKey: "policies.error.load" });
      }
    }

    void loadPolicies();
    return () => controller.abort();
  }, [authStatus, isManager, refreshSession, reloadTick]);

  // Close chunks modal on Escape
  useEffect(() => {
    if (!previewDocId) {
      return;
    }
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setPreviewDocId(null);
      }
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [previewDocId]);

  // Keep clean derived documents map
  const docsMap = useMemo(() => {
    const map = new Map<string, PolicyDocument>();
    if (state.status === "loaded") {
      for (const doc of state.documents) {
        map.set(doc.id, doc);
      }
    }
    return map;
  }, [state]);

  const linkedRuleCountByDoc = useMemo(() => {
    const counts = new Map<string, number>();
    if (state.status !== "loaded") {
      return counts;
    }
    for (const rule of state.rules) {
      counts.set(
        rule.source_document_id,
        (counts.get(rule.source_document_id) ?? 0) + 1,
      );
    }
    return counts;
  }, [state]);

  const kpis = useMemo(() => {
    if (state.status !== "loaded") {
      return {
        docCount: 0,
        chunkCount: 0,
        activeRules: 0,
        draftRules: 0,
        linkedDocs: 0,
        uncoveredDocs: 0,
        avgChunksPerDoc: 0,
      };
    }
    const chunkCount = state.documents.reduce(
      (sum, doc) => sum + doc.chunk_count,
      0,
    );
    const activeRules = state.rules.filter((rule) => rule.active).length;
    const draftRules = state.rules.length - activeRules;
    const linkedDocs = state.documents.filter(
      (doc) => (linkedRuleCountByDoc.get(doc.id) ?? 0) > 0,
    ).length;
    const uncoveredDocs = state.documents.length - linkedDocs;
    const avgChunksPerDoc =
      state.documents.length > 0
        ? Math.round((chunkCount / state.documents.length) * 10) / 10
        : 0;
    return {
      docCount: state.documents.length,
      chunkCount,
      activeRules,
      draftRules,
      linkedDocs,
      uncoveredDocs,
      avgChunksPerDoc,
    };
  }, [linkedRuleCountByDoc, state]);

  const duplicateDocNames = useMemo(() => {
    const counts = new Map<string, number>();
    const dupes = new Set<string>();
    if (state.status !== "loaded") {
      return dupes;
    }
    for (const doc of state.documents) {
      counts.set(doc.name, (counts.get(doc.name) ?? 0) + 1);
    }
    for (const [name, count] of counts.entries()) {
      if (count > 1) {
        dupes.add(name);
      }
    }
    return dupes;
  }, [state]);

  const firstUncoveredDoc = useMemo(() => {
    if (state.status !== "loaded") {
      return null;
    }
    return (
      state.documents.find(
        (doc) => (linkedRuleCountByDoc.get(doc.id) ?? 0) === 0,
      ) ?? null
    );
  }, [linkedRuleCountByDoc, state]);

  const docTypeCounts = useMemo(() => {
    const counts: Record<PolicyDocumentType, number> = {
      credit_policy: 0,
      collection_policy: 0,
      payment_terms: 0,
      template: 0,
      contract: 0,
      other: 0,
    };
    if (state.status !== "loaded") {
      return counts;
    }
    for (const doc of state.documents) {
      counts[doc.type] += 1;
    }
    return counts;
  }, [state]);

  const filteredRules = useMemo(() => {
    if (state.status !== "loaded") {
      return [];
    }
    const query = ruleSearch.trim().toLocaleLowerCase();
    return state.rules.filter((rule) => {
      if (ruleStatusFilter === "active" && !rule.active) {
        return false;
      }
      if (ruleStatusFilter === "draft" && rule.active) {
        return false;
      }
      if (ruleTypeFilter !== "all" && rule.rule_type !== ruleTypeFilter) {
        return false;
      }
      if (!query) {
        return true;
      }
      const docName =
        docsMap.get(rule.source_document_id)?.name.toLocaleLowerCase() ?? "";
      return (
        rule.name.toLocaleLowerCase().includes(query) ||
        rule.source_section.toLocaleLowerCase().includes(query) ||
        docName.includes(query)
      );
    });
  }, [docsMap, ruleSearch, ruleStatusFilter, ruleTypeFilter, state]);

  const filteredDocuments = useMemo(() => {
    if (state.status !== "loaded") {
      return [];
    }
    const query = docSearch.trim().toLocaleLowerCase();
    return state.documents.filter((doc) => {
      if (docTypeFilter !== "all" && doc.type !== docTypeFilter) {
        return false;
      }
      if (unlinkedOnly && (linkedRuleCountByDoc.get(doc.id) ?? 0) > 0) {
        return false;
      }
      if (!query) {
        return true;
      }
      const sectionsMatch = doc.sections.some((sec) =>
        sec.toLocaleLowerCase().includes(query),
      );
      return (
        doc.name.toLocaleLowerCase().includes(query) ||
        sectionsMatch
      );
    });
  }, [docSearch, docTypeFilter, linkedRuleCountByDoc, state, unlinkedOnly]);

  const rulesTotalPages = Math.max(
    1,
    Math.ceil(filteredRules.length / PAGE_SIZE),
  );
  const safeRulesPage = Math.min(rulesPage, rulesTotalPages);
  const pagedRules = useMemo(
    () =>
      filteredRules.slice(
        (safeRulesPage - 1) * PAGE_SIZE,
        safeRulesPage * PAGE_SIZE,
      ),
    [filteredRules, safeRulesPage],
  );

  const docsTotalPages = Math.max(
    1,
    Math.ceil(filteredDocuments.length / docsPageSize),
  );
  const safeDocsPage = Math.min(docsPage, docsTotalPages);
  const pagedDocuments = useMemo(
    () =>
      filteredDocuments.slice(
        (safeDocsPage - 1) * docsPageSize,
        safeDocsPage * docsPageSize,
      ),
    [docsPageSize, filteredDocuments, safeDocsPage],
  );

  const selectedSourceDocument = useMemo(
    () => (sourceDocumentId ? docsMap.get(sourceDocumentId) ?? null : null),
    [docsMap, sourceDocumentId],
  );

  // Sync visual builder -> JSON text unless manual JSON override is active
  const syncConditionFromRows = useCallback((rows: ConditionRow[]) => {
    setConditionRows(rows);
    setHasCustomCondition(false);
    setIsJsonManualOverride(false);
    setConditionJsonText(JSON.stringify(conditionRowsToJson(rows), null, 2));
  }, []);

  const syncOutcomeFromState = useCallback((next: OutcomeState) => {
    setOutcomeState(next);
    setIsJsonManualOverride(false);
    setOutcomeJsonText(JSON.stringify(outcomeStateToJson(next), null, 2));
  }, []);

  const openNewRuleBuilder = useCallback(
    (presetDocId?: string, presetSection?: string) => {
      setRuleError(null);
      setRuleErrorDetail(null);
      setRuleSuccess(null);
      setEditingRuleId(null);
      setEditingWasActive(false);
      setRuleName("");
      setRuleType("escalation");
      const targetDocId =
        presetDocId ??
        (state.status === "loaded" ? state.documents[0]?.id ?? "" : "");
      setSourceDocumentId(targetDocId);
      setSourceSection(presetSection ?? "");
      const initialRows = defaultConditionRows();
      const initialOutcome = defaultOutcomeState();
      setConditionRows(initialRows);
      setOutcomeState(initialOutcome);
      setHasCustomCondition(false);
      setIsJsonManualOverride(false);
      setConditionJsonText(
        JSON.stringify(conditionRowsToJson(initialRows), null, 2),
      );
      setOutcomeJsonText(
        JSON.stringify(outcomeStateToJson(initialOutcome), null, 2),
      );
      setActiveTab("rules");
      setIsBuilderOpen(true);
      if (typeof window !== "undefined") {
        window.requestAnimationFrame(() => {
          builderSectionRef.current?.scrollIntoView?.({
            behavior: "smooth",
            block: "nearest",
          });
        });
      }
    },
    [state],
  );

  const resetRuleBuilder = useCallback(() => {
    setIsBuilderOpen(false);
    setEditingRuleId(null);
    setEditingWasActive(false);
    setRuleName("");
    setRuleType("escalation");
    setSourceSection("");
    const initialRows = defaultConditionRows();
    const initialOutcome = defaultOutcomeState();
    setConditionRows(initialRows);
    setOutcomeState(initialOutcome);
    setHasCustomCondition(false);
    setIsJsonManualOverride(false);
    setConditionJsonText(DEFAULT_CONDITION_JSON);
    setOutcomeJsonText(DEFAULT_OUTCOME_JSON);
  }, []);

  const handleOpenPreview = useCallback(
    async (documentId: string) => {
      setPreviewDocId(documentId);
      setPreviewState({ status: "loading" });
      try {
        const raw = await requestBffJson(
          `/bff/documents/${documentId}/chunks`,
          { method: "GET" },
        );
        const parsed = parseChunksPayload(raw);
        if (!parsed) {
          setPreviewState({
            status: "error",
            messageKey: "policies.documents.chunksError",
          });
          return;
        }
        setPreviewState({ status: "loaded", payload: parsed });
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setPreviewState({
          status: "error",
          messageKey: "policies.documents.chunksError",
        });
      }
    },
    [refreshSession],
  );

  const handleUploadSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setUploadError(null);
      setUploadSuccess(null);

      if (!selectedFile) {
        setUploadError("policies.documents.error.fileRequired");
        return;
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setUploadError("policies.error.csrf");
        return;
      }

      const formData = new FormData();
      formData.append("file", selectedFile);
      formData.append("document_type", documentType);
      if (effectiveDate.trim()) {
        formData.append("effective_date", effectiveDate.trim());
      }

      setIsUploading(true);
      try {
        const raw = await requestBffJson("/bff/documents", {
          method: "POST",
          headers: { "X-CSRF-Token": csrfToken },
          body: formData,
        });
        const uploaded = parsePolicyDocument(raw);
        if (!uploaded) {
          setUploadError("policies.documents.error.generic");
          return;
        }

        setState((prev) => {
          if (prev.status !== "loaded") {
            return prev;
          }
          return {
            ...prev,
            documents: [uploaded, ...prev.documents],
          };
        });
        setSourceDocumentId((current) => current || uploaded.id);
        setSelectedFile(null);
        setEffectiveDate("");
        setShowUploadPanel(false);
        if (fileInputRef.current) {
          fileInputRef.current.value = "";
        }
        setUploadSuccess(
          t("policies.documents.uploadSuccess")
            .replace("{name}", uploaded.name)
            .replace("{count}", formatNumber(uploaded.chunk_count, locale)),
        );
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setUploadError(uploadErrorKey(error));
      } finally {
        setIsUploading(false);
      }
    },
    [documentType, effectiveDate, locale, refreshSession, selectedFile, t],
  );

  const handleRuleSubmit = useCallback(
    async (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setRuleError(null);
      setRuleErrorDetail(null);
      setRuleSuccess(null);

      const trimmedName = ruleName.trim();
      const trimmedSection = sourceSection.trim();
      if (!trimmedName || !sourceDocumentId || !trimmedSection) {
        setRuleError("policies.rules.error.required");
        return;
      }

      let condition: Record<string, unknown>;
      let outcome: Record<string, unknown>;

      if (isJsonManualOverride || hasCustomCondition) {
        let parsedCond: unknown;
        let parsedOut: unknown;
        try {
          parsedCond = JSON.parse(conditionJsonText);
          parsedOut = JSON.parse(outcomeJsonText);
        } catch {
          setRuleError("policies.rules.error.invalidJson");
          return;
        }
        if (!isRecord(parsedCond) || !isRecord(parsedOut)) {
          setRuleError("policies.rules.error.invalidJson");
          return;
        }
        condition = parsedCond;
        outcome = parsedOut;
      } else {
        condition = conditionRowsToJson(conditionRows);
        outcome = outcomeStateToJson(outcomeState);
      }

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setRuleError("policies.error.csrf");
        return;
      }

      setIsSavingRule(true);
      try {
        const isEditing = editingRuleId !== null;
        const path = isEditing
          ? `/bff/policy-rules/${editingRuleId}`
          : "/bff/policy-rules";
        const method = isEditing ? "PATCH" : "POST";
        const raw = await requestBffJson(path, {
          method,
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({
            name: trimmedName,
            rule_type: ruleType,
            condition,
            outcome,
            source_document_id: sourceDocumentId,
            source_section: trimmedSection,
          }),
        });
        const saved = parsePolicyRule(raw);
        if (!saved) {
          setRuleError("policies.rules.error.generic");
          return;
        }

        setState((prev) => {
          if (prev.status !== "loaded") {
            return prev;
          }
          if (isEditing) {
            return {
              ...prev,
              rules: prev.rules.map((entry) =>
                entry.id === saved.id ? saved : entry,
              ),
            };
          }
          return {
            ...prev,
            rules: [...prev.rules, saved],
          };
        });
        resetRuleBuilder();
        setRuleSuccess(
          isEditing
            ? "policies.rules.success.updated"
            : "policies.rules.success.created",
        );
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setRuleError(ruleErrorKey(error));
        if (
          error instanceof BffApiError &&
          error.status === 422 &&
          error.message
        ) {
          setRuleErrorDetail(error.message);
        }
      } finally {
        setIsSavingRule(false);
      }
    },
    [
      conditionJsonText,
      conditionRows,
      editingRuleId,
      hasCustomCondition,
      isJsonManualOverride,
      outcomeJsonText,
      outcomeState,
      refreshSession,
      resetRuleBuilder,
      ruleName,
      ruleType,
      sourceDocumentId,
      sourceSection,
    ],
  );

  const handleConfirmRule = useCallback(
    async (rule: PolicyRule) => {
      setRuleError(null);
      setRuleErrorDetail(null);
      setRuleSuccess(null);

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setRuleError("policies.error.csrf");
        return;
      }

      setBusyRuleId(rule.id);
      try {
        const raw = await requestBffJson(
          `/bff/policy-rules/${rule.id}/confirm`,
          {
            method: "POST",
            headers: { "X-CSRF-Token": csrfToken },
          },
        );
        const confirmed = parsePolicyRule(raw);
        if (!confirmed) {
          setRuleError("policies.rules.error.generic");
          return;
        }
        setState((prev) => {
          if (prev.status !== "loaded") {
            return prev;
          }
          return {
            ...prev,
            rules: prev.rules.map((entry) =>
              entry.id === confirmed.id ? confirmed : entry,
            ),
          };
        });
        setRuleSuccess("policies.rules.success.confirmed");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setRuleError(ruleErrorKey(error));
      } finally {
        setBusyRuleId(null);
      }
    },
    [refreshSession],
  );

  const handleDeactivateRule = useCallback(
    async (rule: PolicyRule) => {
      setRuleError(null);
      setRuleErrorDetail(null);
      setRuleSuccess(null);

      const csrfToken = readCsrfToken();
      if (!csrfToken) {
        setRuleError("policies.error.csrf");
        return;
      }

      setBusyRuleId(rule.id);
      try {
        const raw = await requestBffJson(`/bff/policy-rules/${rule.id}`, {
          method: "PATCH",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": csrfToken,
          },
          body: JSON.stringify({ active: false }),
        });
        const updated = parsePolicyRule(raw);
        if (!updated) {
          setRuleError("policies.rules.error.generic");
          return;
        }
        setState((prev) => {
          if (prev.status !== "loaded") {
            return prev;
          }
          return {
            ...prev,
            rules: prev.rules.map((entry) =>
              entry.id === updated.id ? updated : entry,
            ),
          };
        });
        setRuleSuccess("policies.rules.success.deactivated");
      } catch (error) {
        if (error instanceof BffApiError && error.status === 401) {
          await refreshSession({ preserveOnUnauthorized: true });
        }
        setRuleError(ruleErrorKey(error));
      } finally {
        setBusyRuleId(null);
      }
    },
    [refreshSession],
  );

  function startEditRule(rule: PolicyRule) {
    setRuleError(null);
    setRuleErrorDetail(null);
    setRuleSuccess(null);
    setEditingRuleId(rule.id);
    setEditingWasActive(rule.active);
    setRuleName(rule.name);
    setRuleType(rule.rule_type);
    setSourceDocumentId(rule.source_document_id);
    setSourceSection(rule.source_section);
    const parsedCond = jsonToConditionRows(rule.condition);
    const parsedOut = jsonToOutcomeState(rule.outcome);
    setConditionRows(parsedCond.rows);
    setHasCustomCondition(parsedCond.unsupported);
    setOutcomeState(parsedOut);
    setIsJsonManualOverride(false);
    setConditionJsonText(JSON.stringify(rule.condition, null, 2));
    setOutcomeJsonText(JSON.stringify(rule.outcome, null, 2));
    setActiveTab("rules");
    setIsBuilderOpen(true);
    if (typeof window !== "undefined") {
      window.requestAnimationFrame(() => {
        builderSectionRef.current?.scrollIntoView?.({
          behavior: "smooth",
          block: "nearest",
        });
      });
    }
  }

  function displayNaturalDate(value: string | null): string {
    if (!value) {
      return t("policies.documents.notSet");
    }
    const iso = parseIsoDateForDisplay(value);
    const dt = iso ? parseDateTimeForDisplay(`${iso}T00:00:00Z`) : parseDateTimeForDisplay(value);
    if (!dt) {
      return value;
    }
    try {
      return new Intl.DateTimeFormat(locale === "ar" ? "ar-EG" : "en-US", {
        day: "numeric",
        month: locale === "ar" ? "long" : "short",
        year: "numeric",
        timeZone: "UTC",
      }).format(dt);
    } catch {
      return formatDate(dt, locale);
    }
  }

  return (
    <CustomerPageFrame
      title="navigation.policies"
      subtitle="pageSubtitle.policies"
      authRequiredMessage="policies.authRequired"
    >
      <div className="policies-workspace">
        {authStatus === "authenticated" && !isManager ? (
          <section className="le-card">
            <div className="le-card-body">
              <p className="workspace-notice-error" role="alert">
                {t("policies.noPermission")}
              </p>
            </div>
          </section>
        ) : state.status === "loading" ? (
          <section className="le-card" role="status" aria-live="polite">
            <div className="le-card-body">
              <p className="workspace-subtle">{t("policies.loading")}</p>
            </div>
          </section>
        ) : state.status === "error" ? (
          <section className="le-card">
            <div className="le-card-body">
              <p className="workspace-notice-error" role="alert">
                {t(state.messageKey)}
              </p>
              <div>
                <button
                  type="button"
                  onClick={() => {
                    setState({ status: "loading" });
                    setReloadTick((tick) => tick + 1);
                  }}
                >
                  {t("policies.retry")}
                </button>
              </div>
            </div>
          </section>
        ) : (
          <>
            <div className="policies-explainer">
              <ol className="policies-steps-list">
                <li className="policies-step-item">
                  <span className="policies-step-num" aria-hidden="true">
                    {formatNumber(1, locale)}
                  </span>
                  <button
                    type="button"
                    className="policies-step-btn"
                    onClick={() => {
                      setActiveTab("documents");
                      setShowUploadPanel(true);
                    }}
                  >
                    {t("policies.workflow.step1")}
                  </button>
                </li>
                <li className="policies-step-item">
                  <span className="policies-step-num" aria-hidden="true">
                    {formatNumber(2, locale)}
                  </span>
                  <button
                    type="button"
                    className="policies-step-btn"
                    onClick={() => setActiveTab("rules")}
                  >
                    {t("policies.workflow.step2")}
                  </button>
                </li>
                <li className="policies-step-item">
                  <span className="policies-step-num" aria-hidden="true">
                    {formatNumber(3, locale)}
                  </span>
                  <Link
                    href="/queue?tab=recommendations"
                    className="policies-step-btn"
                  >
                    {t("policies.workflow.step3")}
                  </Link>
                </li>
              </ol>
              <div className="policies-explainer-links">
                <Link
                  href="/queue?tab=recommendations"
                  className="le-btn-secondary le-btn-sm"
                >
                  {t("policies.workflow.linkRecommendations")}
                </Link>
                <Link href="/audit" className="le-btn-secondary le-btn-sm">
                  {t("policies.workflow.linkAudit")}
                </Link>
              </div>
            </div>

            <section
              className="le-kpi-grid-4"
              aria-label={t("navigation.policies")}
            >
              <article className="le-kpi-card" data-accent="neutral">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">
                    {t("policies.kpi.documents")}
                  </h2>
                  <InfoTip
                    label={t("policies.kpi.documentsInfoLabel")}
                    content={t("policies.kpi.documentsInfoText")}
                  />
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">{formatNumber(kpis.docCount, locale)}</bdi>
                </p>
                <p className="le-kpi-sub">
                  {t("policies.kpi.documentsCoverage")
                    .replace("{linked}", formatNumber(kpis.linkedDocs, locale))
                    .replace(
                      "{unlinked}",
                      formatNumber(kpis.uncoveredDocs, locale),
                    )}
                </p>
                <button
                  type="button"
                  className="dashboard-kpi-link queue-kpi-action"
                  onClick={() => setActiveTab("documents")}
                >
                  <span>{t("policies.kpi.documentsAction")}</span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </button>
              </article>

              <article className="le-kpi-card" data-accent="neutral">
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">{t("policies.kpi.chunks")}</h2>
                  <InfoTip
                    label={t("policies.kpi.chunksInfoLabel")}
                    content={t("policies.kpi.chunksInfoText")}
                  />
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">{formatNumber(kpis.chunkCount, locale)}</bdi>
                </p>
                <p className="le-kpi-sub">
                  {t("policies.kpi.chunksPerDoc")
                    .replace(
                      "{docs}",
                      formatDocumentCount(kpis.docCount, locale),
                    )
                    .replace(
                      "{avg}",
                      formatNumber(kpis.avgChunksPerDoc, locale),
                    )}
                </p>
              </article>

              <article
                className="le-kpi-card"
                data-accent={kpis.activeRules > 0 ? "green" : "neutral"}
              >
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">
                    {t("policies.kpi.activeRules")}
                  </h2>
                  <InfoTip
                    label={t("policies.kpi.activeRulesInfoLabel")}
                    content={t("policies.kpi.activeRulesInfoText")}
                  />
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">{formatNumber(kpis.activeRules, locale)}</bdi>
                </p>
                <button
                  type="button"
                  className="dashboard-kpi-link queue-kpi-action"
                  onClick={() => {
                    setActiveTab("rules");
                    setRuleStatusFilter("active");
                    setRulesPage(1);
                  }}
                >
                  <span>{t("policies.kpi.activeRulesAction")}</span>
                  <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                </button>
              </article>

              <article
                className="le-kpi-card"
                data-accent={kpis.draftRules > 0 ? "amber" : "neutral"}
              >
                <div className="customer-kpi-head">
                  <h2 className="le-kpi-label">
                    {t("policies.kpi.draftRules")}
                  </h2>
                  <InfoTip
                    label={t("policies.kpi.draftRulesInfoLabel")}
                    content={t("policies.kpi.draftRulesInfoText")}
                  />
                </div>
                <p className="le-kpi-value">
                  <bdi dir="ltr">{formatNumber(kpis.draftRules, locale)}</bdi>
                </p>
                {kpis.draftRules > 0 ? (
                  <button
                    type="button"
                    className="dashboard-kpi-link queue-kpi-action"
                    onClick={() => {
                      setActiveTab("rules");
                      setRuleStatusFilter("draft");
                      setRulesPage(1);
                    }}
                  >
                    <span>{t("policies.kpi.draftRulesAction")}</span>
                    <ChevronInlineIcon size={13} rtl={locale === "ar"} />
                  </button>
                ) : (
                  <p className="le-kpi-sub">{t("policies.kpi.noDraftsSub")}</p>
                )}
              </article>
            </section>

            <div
              className="le-tabs"
              role="tablist"
              aria-label={t("policies.tabs.label")}
            >
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "rules"}
                className={`le-tab-btn${activeTab === "rules" ? " is-active" : ""}`}
                onClick={() => setActiveTab("rules")}
              >
                <span>{t("policies.tabs.rules")}</span>
                <span className="policies-tab-badge">
                  <bdi dir="ltr">{formatNumber(state.rules.length, locale)}</bdi>
                </span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === "documents"}
                className={`le-tab-btn${activeTab === "documents" ? " is-active" : ""}`}
                onClick={() => setActiveTab("documents")}
              >
                <span>{t("policies.tabs.documents")}</span>
                <span className="policies-tab-badge">
                  <bdi dir="ltr">
                    {formatNumber(state.documents.length, locale)}
                  </bdi>
                </span>
              </button>
            </div>

            {activeTab === "rules" && (
              <>
                {ruleSuccess && (
                  <div className="workspace-notice-success" role="status">
                    {t(ruleSuccess)}
                  </div>
                )}

                {ruleError && (
                  <div className="workspace-notice-error" role="alert">
                    <div>{t(ruleError)}</div>
                    {ruleErrorDetail && (
                      <div className="workspace-cell-meta" dir="auto">
                        {ruleErrorDetail}
                      </div>
                    )}
                  </div>
                )}

                <section className="ds-toolbar-card disputed-toolbar-stack">
                  <div className="policies-pill-group">
                    {(
                      [
                        {
                          id: "all",
                          label: t("policies.rules.filterStatus.all"),
                          count: state.rules.length,
                        },
                        {
                          id: "active",
                          label: t("policies.rules.filterStatus.active"),
                          count: kpis.activeRules,
                        },
                        {
                          id: "draft",
                          label: t("policies.rules.filterStatus.draft"),
                          count: kpis.draftRules,
                        },
                      ] as const
                    ).map((pill) => (
                      <button
                        key={pill.id}
                        type="button"
                        className="disputed-pill-btn"
                        aria-pressed={ruleStatusFilter === pill.id}
                        onClick={() => {
                          setRuleStatusFilter(pill.id);
                          setRulesPage(1);
                        }}
                      >
                        <span>{pill.label}</span>
                        <span className="disputed-pill-count">
                          {formatNumber(pill.count, locale)}
                        </span>
                      </button>
                    ))}
                  </div>

                  <div className="policies-filter-row">
                    <label className="policies-filter-search">
                      <span>{t("policies.rules.searchPlaceholder")}</span>
                      <input
                        type="search"
                        value={ruleSearch}
                        placeholder={t("policies.rules.searchPlaceholder")}
                        onChange={(event) => {
                          setRuleSearch(event.target.value);
                          setRulesPage(1);
                        }}
                      />
                    </label>

                    <label>
                      <span>{t("policies.rules.filterType")}</span>
                      <select
                        value={ruleTypeFilter}
                        onChange={(event) => {
                          setRuleTypeFilter(
                            event.target.value as RuleType | "all",
                          );
                          setRulesPage(1);
                        }}
                      >
                        <option value="all">
                          {t("policies.rules.filterType.all")}
                        </option>
                        {RULE_TYPES.map((type) => (
                          <option key={type} value={type}>
                            {t(RULE_TYPE_KEYS[type])}
                          </option>
                        ))}
                      </select>
                    </label>

                    <div className="disputed-filter-actions">
                      <button
                        type="button"
                        disabled={state.documents.length === 0}
                        onClick={() => openNewRuleBuilder()}
                      >
                        {t("policies.rules.newButton")}
                      </button>
                      {(ruleSearch ||
                        ruleStatusFilter !== "all" ||
                        ruleTypeFilter !== "all") && (
                        <button
                          type="button"
                          className="le-btn-secondary"
                          onClick={() => {
                            setRuleSearch("");
                            setRuleStatusFilter("all");
                            setRuleTypeFilter("all");
                            setRulesPage(1);
                          }}
                        >
                          {t("policies.rules.clearFilters")}
                        </button>
                      )}
                    </div>
                  </div>
                </section>

                {state.documents.length === 0 ? (
                  <div className="le-card">
                    <div className="le-card-body">
                      <p className="workspace-notice">
                        {t("policies.rules.noDocumentsHint")}
                      </p>
                      <div>
                        <button
                          type="button"
                          onClick={() => setActiveTab("documents")}
                        >
                          {t("policies.kpi.documentsAction")}
                        </button>
                      </div>
                    </div>
                  </div>
                ) : (
                  kpis.uncoveredDocs > 0 &&
                  !isBuilderOpen && (
                    <div className="policies-coverage-banner" role="note">
                      <span>
                        {t("policies.rules.coverageNotice")
                          .replace(
                            "{uncovered}",
                            formatDocumentCount(kpis.uncoveredDocs, locale),
                          )
                          .replace(
                            "{total}",
                            formatDocumentCount(kpis.docCount, locale),
                          )}
                      </span>
                      <div className="workspace-actions">
                        <button
                          type="button"
                          className="le-btn-secondary le-btn-sm"
                          onClick={() => {
                            setActiveTab("documents");
                            setUnlinkedOnly(true);
                            setDocTypeFilter("all");
                            setDocsPage(1);
                          }}
                        >
                          {t("policies.rules.browseUncovered")}
                        </button>
                        {firstUncoveredDoc && (
                          <button
                            type="button"
                            className="policies-action-btn"
                            onClick={() =>
                              openNewRuleBuilder(
                                firstUncoveredDoc.id,
                                firstUncoveredDoc.sections[0] ?? "",
                              )
                            }
                          >
                            {t("policies.rules.createFromUncovered")}
                          </button>
                        )}
                      </div>
                    </div>
                  )
                )}

                {isBuilderOpen && state.documents.length > 0 && (
                  <section
                    ref={builderSectionRef}
                    className="policies-builder-card"
                    aria-label={t(
                      editingRuleId
                        ? "policies.builder.titleEdit"
                        : "policies.builder.titleCreate",
                    )}
                  >
                    <header className="le-card-header">
                      <div>
                        <h2 className="le-card-title">
                          {t(
                            editingRuleId
                              ? "policies.builder.titleEdit"
                              : "policies.builder.titleCreate",
                          )}
                        </h2>
                        <p className="le-card-subtitle">
                          {t("policies.rules.description")}
                        </p>
                      </div>
                      <button
                        type="button"
                        className="le-btn-secondary le-btn-sm"
                        onClick={resetRuleBuilder}
                      >
                        {t("policies.builder.close")}
                      </button>
                    </header>

                    <form className="le-card-body" onSubmit={handleRuleSubmit}>
                      {editingWasActive && (
                        <div className="policies-edit-warning" role="note">
                          {t("policies.rules.editActiveWarning")}
                        </div>
                      )}

                      <div className="policies-builder-grid">
                        <div className="policies-builder-field">
                          <label htmlFor="rule-name">
                            {t("policies.rules.form.name")}
                          </label>
                          <input
                            id="rule-name"
                            type="text"
                            value={ruleName}
                            onChange={(event) => setRuleName(event.target.value)}
                          />
                        </div>

                        <div className="policies-builder-field">
                          <label htmlFor="rule-type">
                            {t("policies.rules.form.type")}
                          </label>
                          <select
                            id="rule-type"
                            value={ruleType}
                            onChange={(event) =>
                              setRuleType(event.target.value as RuleType)
                            }
                          >
                            {RULE_TYPES.map((type) => (
                              <option key={type} value={type}>
                                {t(RULE_TYPE_KEYS[type])}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div className="policies-builder-field">
                          <label htmlFor="rule-source-document">
                            {t("policies.rules.form.sourceDocument")}
                          </label>
                          <select
                            id="rule-source-document"
                            value={sourceDocumentId}
                            onChange={(event) => {
                              setSourceDocumentId(event.target.value);
                            }}
                          >
                            <option value="">
                              {t("policies.rules.form.selectDocument")}
                            </option>
                            {state.documents.map((doc) => (
                              <option key={doc.id} value={doc.id}>
                                {doc.name}
                              </option>
                            ))}
                          </select>
                        </div>

                        <div className="policies-builder-field">
                          <label htmlFor="rule-source-section">
                            {t("policies.rules.form.sourceSection")}
                          </label>
                          <input
                            id="rule-source-section"
                            type="text"
                            list="policy-doc-sections"
                            value={sourceSection}
                            placeholder={t(
                              "policies.builder.sectionSelectPlaceholder",
                            )}
                            onChange={(event) =>
                              setSourceSection(event.target.value)
                            }
                          />
                          {selectedSourceDocument &&
                            selectedSourceDocument.sections.length > 0 && (
                              <>
                                <datalist id="policy-doc-sections">
                                  {selectedSourceDocument.sections.map(
                                    (sec) => (
                                      <option key={sec} value={sec} />
                                    ),
                                  )}
                                </datalist>
                                <div className="policies-section-picker">
                                  <span className="workspace-cell-meta">
                                    {t("policies.builder.sectionChipsLabel")}
                                  </span>
                                  {selectedSourceDocument.sections.map(
                                    (sec) => (
                                      <button
                                        key={sec}
                                        type="button"
                                        className={`policies-section-chip${sourceSection === sec ? " is-selected" : ""}`}
                                        onClick={() => setSourceSection(sec)}
                                      >
                                        <bdi dir="ltr">{sec}</bdi>
                                      </button>
                                    ),
                                  )}
                                </div>
                              </>
                            )}
                        </div>
                      </div>

                      <div className="policies-subpanel">
                        <div className="policies-subpanel-head">
                          <h3>{t("policies.builder.conditionsTitle")}</h3>
                          <button
                            type="button"
                            className="le-btn-secondary le-btn-sm"
                            onClick={() => {
                              syncConditionFromRows([
                                ...conditionRows,
                                {
                                  id: nextConditionRowId(),
                                  field: "overdue_amount",
                                  op: "gte",
                                  value: "50000",
                                },
                              ]);
                            }}
                          >
                            {t("policies.builder.addCondition")}
                          </button>
                        </div>

                        {hasCustomCondition && (
                          <p className="policies-edit-warning">
                            {t("policies.builder.customConditionWarning")}
                          </p>
                        )}

                        {conditionRows.map((row, idx) => {
                          const numeric = isNumericConditionField(row.field);
                          const ops = numeric ? NUMERIC_OPS : STRING_OPS;
                          return (
                            <div key={row.id} className="policies-condition-row">
                              <select
                                aria-label={`${t("policies.builder.field")} ${idx + 1}`}
                                value={row.field}
                                onChange={(event) => {
                                  const nextField = event.target
                                    .value as ConditionField;
                                  const nextNumeric =
                                    isNumericConditionField(nextField);
                                  const updated = conditionRows.map((entry) =>
                                    entry.id === row.id
                                      ? {
                                          ...entry,
                                          field: nextField,
                                          op: (nextNumeric
                                            ? "gte"
                                            : "eq") as ConditionOp,
                                          value: nextNumeric
                                            ? nextField === "days_overdue"
                                              ? "30"
                                              : "50000"
                                            : "strategic",
                                        }
                                      : entry,
                                  );
                                  syncConditionFromRows(updated);
                                }}
                              >
                                {CONDITION_FIELDS.map((field) => (
                                  <option key={field} value={field}>
                                    {t(CONDITION_FIELD_KEYS[field])}
                                  </option>
                                ))}
                              </select>

                              <select
                                aria-label={`${t("policies.builder.operator")} ${idx + 1}`}
                                value={row.op}
                                onChange={(event) => {
                                  const nextOp = event.target
                                    .value as ConditionOp;
                                  syncConditionFromRows(
                                    conditionRows.map((entry) =>
                                      entry.id === row.id
                                        ? { ...entry, op: nextOp }
                                        : entry,
                                    ),
                                  );
                                }}
                              >
                                {ops.map((op) => (
                                  <option key={op} value={op}>
                                    {t(CONDITION_OP_KEYS[op])}
                                  </option>
                                ))}
                              </select>

                              {numeric ? (
                                <input
                                  type="number"
                                  min={0}
                                  step={row.field === "days_overdue" ? 1 : 100}
                                  aria-label={`${t("policies.builder.value")} ${idx + 1}`}
                                  value={row.value}
                                  onChange={(event) => {
                                    const nextVal = event.target.value;
                                    syncConditionFromRows(
                                      conditionRows.map((entry) =>
                                        entry.id === row.id
                                          ? { ...entry, value: nextVal }
                                          : entry,
                                      ),
                                    );
                                  }}
                                />
                              ) : (
                                <select
                                  aria-label={`${t("policies.builder.value")} ${idx + 1}`}
                                  value={row.value}
                                  onChange={(event) => {
                                    const nextVal = event.target.value;
                                    syncConditionFromRows(
                                      conditionRows.map((entry) =>
                                        entry.id === row.id
                                          ? { ...entry, value: nextVal }
                                          : entry,
                                      ),
                                    );
                                  }}
                                >
                                  <option value="strategic">
                                    {t("policies.builder.tierStrategic")}
                                  </option>
                                  <option value="regular">
                                    {t("policies.builder.tierRegular")}
                                  </option>
                                </select>
                              )}

                              {conditionRows.length > 1 && (
                                <button
                                  type="button"
                                  className="le-btn-secondary le-btn-sm"
                                  onClick={() => {
                                    syncConditionFromRows(
                                      conditionRows.filter(
                                        (entry) => entry.id !== row.id,
                                      ),
                                    );
                                  }}
                                >
                                  {t("policies.builder.removeCondition")}
                                </button>
                              )}
                            </div>
                          );
                        })}
                      </div>

                      <div className="policies-subpanel">
                        <div className="policies-subpanel-head">
                          <h3>{t("policies.builder.outcomesTitle")}</h3>
                        </div>

                        <div className="policies-outcome-grid">
                          <label className="policies-checkbox-card">
                            <input
                              type="checkbox"
                              checked={outcomeState.requiresManagerReview}
                              onChange={(event) =>
                                syncOutcomeFromState({
                                  ...outcomeState,
                                  requiresManagerReview: event.target.checked,
                                })
                              }
                            />
                            <span>
                              <span className="policies-checkbox-title">
                                {t("policies.builder.requireManagerReview")}
                              </span>
                              <span className="policies-checkbox-hint">
                                {t("policies.builder.requireManagerReviewHint")}
                              </span>
                            </span>
                          </label>

                          <label className="policies-checkbox-card">
                            <input
                              type="checkbox"
                              checked={outcomeState.contactSalesFirst}
                              onChange={(event) =>
                                syncOutcomeFromState({
                                  ...outcomeState,
                                  contactSalesFirst: event.target.checked,
                                })
                              }
                            />
                            <span className="policies-checkbox-title">
                              {t("policies.builder.contactSalesFirst")}
                            </span>
                          </label>

                          <div className="policies-builder-grid">
                            <div className="policies-builder-field">
                              <label htmlFor="outcome-grace-days">
                                {t("policies.builder.gracePeriodDays")}
                              </label>
                              <input
                                id="outcome-grace-days"
                                type="number"
                                min={0}
                                value={outcomeState.gracePeriodDays}
                                onChange={(event) =>
                                  syncOutcomeFromState({
                                    ...outcomeState,
                                    gracePeriodDays: event.target.value,
                                  })
                                }
                              />
                            </div>

                            <div className="policies-builder-field">
                              <label htmlFor="outcome-recommended-action">
                                {t("policies.builder.recommendedAction")}
                              </label>
                              <select
                                id="outcome-recommended-action"
                                value={outcomeState.recommendedAction}
                                onChange={(event) =>
                                  syncOutcomeFromState({
                                    ...outcomeState,
                                    recommendedAction: event.target.value,
                                  })
                                }
                              >
                                <option value="">
                                  {t("policies.builder.actionNone")}
                                </option>
                                <option value="ESCALATE_TO_MANAGER">
                                  {t("policies.builder.actionEscalate")}
                                </option>
                                <option value="TALK_TO_SALES_REP">
                                  {t("policies.builder.actionSales")}
                                </option>
                                <option value="WAIT">
                                  {t("policies.builder.actionWait")}
                                </option>
                              </select>
                            </div>
                          </div>
                        </div>
                      </div>

                      <details
                        className="policies-advanced-json"
                        open={hasCustomCondition}
                      >
                        <summary>{t("policies.builder.advancedJson")}</summary>
                        <p className="workspace-cell-meta">
                          {t("policies.builder.advancedJsonHint")}
                        </p>
                        <div className="policies-advanced-json-body">
                          <div className="policies-builder-field">
                            <label htmlFor="rule-condition">
                              {t("policies.rules.form.condition")}
                            </label>
                            <textarea
                              id="rule-condition"
                              rows={4}
                              dir="ltr"
                              value={conditionJsonText}
                              onChange={(event) => {
                                setIsJsonManualOverride(true);
                                setConditionJsonText(event.target.value);
                              }}
                            />
                          </div>
                          <div className="policies-builder-field">
                            <label htmlFor="rule-outcome">
                              {t("policies.rules.form.outcome")}
                            </label>
                            <textarea
                              id="rule-outcome"
                              rows={4}
                              dir="ltr"
                              value={outcomeJsonText}
                              onChange={(event) => {
                                setIsJsonManualOverride(true);
                                setOutcomeJsonText(event.target.value);
                              }}
                            />
                          </div>
                        </div>
                      </details>

                      <div className="workspace-actions">
                        <button type="submit" disabled={isSavingRule}>
                          {t(
                            isSavingRule
                              ? "policies.rules.form.saving"
                              : editingRuleId
                                ? "policies.rules.form.updateSubmit"
                                : "policies.rules.form.createSubmit",
                          )}
                        </button>
                        <button
                          type="button"
                          className="le-btn-secondary"
                          disabled={isSavingRule}
                          onClick={resetRuleBuilder}
                        >
                          {t("policies.builder.close")}
                        </button>
                      </div>
                    </form>
                  </section>
                )}

                <section className="le-card">
                  <header className="le-card-header">
                    <div className="le-card-title-group">
                      <h2 className="le-card-title">
                        {t("policies.rules.title")}
                      </h2>
                      <span className="disputed-table-meta">
                        {t("policies.rules.showingOf")
                          .replace(
                            "{shown}",
                            formatNumber(pagedRules.length, locale),
                          )
                          .replace(
                            "{total}",
                            formatRuleCount(filteredRules.length, locale),
                          )}
                      </span>
                    </div>
                  </header>

                  {state.rules.length === 0 ? (
                    <div className="le-card-body">
                      <p className="workspace-notice">
                        {t("policies.rules.empty")}
                      </p>
                    </div>
                  ) : filteredRules.length === 0 ? (
                    <div className="le-card-body">
                      <p className="workspace-notice">
                        {t("policies.rules.noMatches")}
                      </p>
                    </div>
                  ) : (
                    <>
                      <div className="workspace-table-scroll" tabIndex={0}>
                        <table
                          className="le-data-table policies-rules-table"
                          aria-label={t("policies.rules.tableLabel")}
                        >
                          <thead>
                            <tr>
                              <th scope="col">{t("policies.rules.name")}</th>
                              <th scope="col">{t("policies.rules.status")}</th>
                              <th scope="col">{t("policies.rules.summary")}</th>
                              <th scope="col">{t("policies.rules.source")}</th>
                              <th scope="col">{t("policies.rules.actions")}</th>
                            </tr>
                          </thead>
                          <tbody>
                            {pagedRules.map((rule) => {
                              const isBusy = busyRuleId === rule.id;
                              const sourceDoc = docsMap.get(
                                rule.source_document_id,
                              );
                              const condChips = describeConditionChips(
                                rule.condition,
                                locale,
                                t,
                              );
                              const outChips = describeOutcomeChips(
                                rule.outcome,
                                locale,
                                t,
                              );
                              return (
                                <tr key={rule.id}>
                                  <td>
                                    <div className="workspace-cell-stack">
                                      <strong>{rule.name}</strong>
                                      <div>
                                        <StatusBadge
                                          tone={RULE_TYPE_TONES[rule.rule_type]}
                                        >
                                          {t(RULE_TYPE_KEYS[rule.rule_type])}
                                        </StatusBadge>
                                      </div>
                                    </div>
                                  </td>
                                  <td>
                                    <div className="workspace-cell-stack">
                                      <div>
                                        <StatusBadge
                                          tone={rule.active ? "low" : "medium"}
                                        >
                                          {t(
                                            rule.active
                                              ? "policies.rules.status.active"
                                              : "policies.rules.status.draft",
                                          )}
                                        </StatusBadge>
                                      </div>
                                      {rule.active && rule.confirmed_at && (
                                        <span className="workspace-cell-meta">
                                          {locale === "ar" ? (
                                            <>
                                              {rule.confirmed_by_name && (
                                                <>
                                                  {t(
                                                    "policies.rules.confirmedBy",
                                                  ).split("{name}")[0]}
                                                  <bdi>
                                                    {rule.confirmed_by_name}
                                                  </bdi>
                                                  {t(
                                                    "policies.rules.confirmedBy",
                                                  ).split("{name}")[1] ?? ""}{" "}
                                                </>
                                              )}
                                              {t(
                                                "policies.rules.confirmedOn",
                                              ).split("{date}")[0]}
                                              <bdi>
                                                {displayNaturalDate(
                                                  rule.confirmed_at,
                                                )}
                                              </bdi>
                                              {t(
                                                "policies.rules.confirmedOn",
                                              ).split("{date}")[1] ?? ""}
                                            </>
                                          ) : (
                                            <>
                                              {rule.confirmed_by_name
                                                ? t(
                                                    "policies.rules.confirmedBy",
                                                  ).replace(
                                                    "{name}",
                                                    rule.confirmed_by_name,
                                                  )
                                                : null}{" "}
                                              {t(
                                                "policies.rules.confirmedOn",
                                              ).replace(
                                                "{date}",
                                                displayNaturalDate(
                                                  rule.confirmed_at,
                                                ),
                                              )}
                                            </>
                                          )}
                                        </span>
                                      )}
                                    </div>
                                  </td>
                                  <td>
                                    <div className="workspace-cell-stack">
                                      <div className="policies-rule-chips">
                                        {condChips.map((chip, idx) => (
                                          <span
                                            key={`${rule.id}-c-${idx}`}
                                            className="policies-chip"
                                          >
                                            {chip}
                                          </span>
                                        ))}
                                      </div>
                                      <div className="policies-rule-chips">
                                        {outChips.map((chip, idx) => (
                                          <span
                                            key={`${rule.id}-o-${idx}`}
                                            className="policies-chip policies-chip-outcome"
                                          >
                                            {chip}
                                          </span>
                                        ))}
                                      </div>
                                      <details className="policies-json-toggle">
                                        <summary>
                                          {t("policies.rules.viewJson")}
                                        </summary>
                                        <pre
                                          className="policies-json-pre"
                                          dir="ltr"
                                        >
                                          {JSON.stringify(
                                            {
                                              condition: rule.condition,
                                              outcome: rule.outcome,
                                            },
                                            null,
                                            2,
                                          )}
                                        </pre>
                                      </details>
                                    </div>
                                  </td>
                                  <td>
                                    <div className="workspace-cell-stack">
                                      {sourceDoc ? (
                                        <button
                                          type="button"
                                          className="policies-doc-link"
                                          onClick={() =>
                                            void handleOpenPreview(sourceDoc.id)
                                          }
                                        >
                                          <bdi
                                            dir="ltr"
                                            className="workspace-code"
                                          >
                                            {sourceDoc.name}
                                          </bdi>
                                        </button>
                                      ) : (
                                        <span className="workspace-code">
                                          {rule.source_document_id}
                                        </span>
                                      )}
                                      <span className="workspace-cell-meta">
                                        <bdi dir="ltr">
                                          {rule.source_section}
                                        </bdi>
                                      </span>
                                    </div>
                                  </td>
                                  <td className="disputed-actions-cell">
                                    <div className="workspace-actions">
                                      {!rule.active && (
                                        <button
                                          type="button"
                                          className="policies-action-btn policies-action-confirm"
                                          disabled={isBusy}
                                          onClick={() =>
                                            void handleConfirmRule(rule)
                                          }
                                        >
                                          {t(
                                            isBusy
                                              ? "policies.rules.confirming"
                                              : "policies.rules.confirm",
                                          )}
                                        </button>
                                      )}
                                      <button
                                        type="button"
                                        className="policies-action-btn"
                                        disabled={isBusy}
                                        onClick={() => startEditRule(rule)}
                                      >
                                        {t("policies.rules.edit")}
                                      </button>
                                      {rule.active && (
                                        <button
                                          type="button"
                                          className="policies-action-btn policies-action-danger"
                                          disabled={isBusy}
                                          onClick={() =>
                                            void handleDeactivateRule(rule)
                                          }
                                        >
                                          {t(
                                            isBusy
                                              ? "policies.rules.deactivating"
                                              : "policies.rules.deactivate",
                                          )}
                                        </button>
                                      )}
                                    </div>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                      {filteredRules.length > PAGE_SIZE && (
                        <div className="le-table-footer">
                          <PaginationControls
                            totalItems={filteredRules.length}
                            currentPage={safeRulesPage}
                            pageSize={PAGE_SIZE}
                            onPageChange={setRulesPage}
                          />
                        </div>
                      )}
                    </>
                  )}
                </section>
              </>
            )}

            {activeTab === "documents" && (
              <>
                {uploadSuccess && (
                  <div className="workspace-notice-success" role="status">
                    {uploadSuccess}
                  </div>
                )}

                {uploadError && (
                  <div className="workspace-notice-error" role="alert">
                    {t(uploadError)}
                  </div>
                )}

                {(showUploadPanel || state.documents.length === 0) && (
                  <section className="le-card">
                    <header className="le-card-header">
                      <div>
                        <h2 className="le-card-title">
                          {t("policies.documents.uploadTitle")}
                        </h2>
                        <p className="le-card-subtitle">
                          {t("policies.documents.description")}
                        </p>
                      </div>
                      {state.documents.length > 0 && (
                        <button
                          type="button"
                          className="le-btn-secondary le-btn-sm"
                          onClick={() => setShowUploadPanel(false)}
                        >
                          {t("policies.documents.uploadClose")}
                        </button>
                      )}
                    </header>

                    <form
                      className="le-card-body"
                      onSubmit={handleUploadSubmit}
                    >
                      <label
                        htmlFor="policy-file-input"
                        className={`policies-upload-dropzone${isDraggingFile ? " is-dragging" : ""}`}
                        onDragOver={(event) => {
                          event.preventDefault();
                          setIsDraggingFile(true);
                        }}
                        onDragLeave={() => setIsDraggingFile(false)}
                        onDrop={(event) => {
                          event.preventDefault();
                          setIsDraggingFile(false);
                          const dropped = event.dataTransfer.files?.[0] ?? null;
                          if (dropped) {
                            setSelectedFile(dropped);
                            setUploadError(null);
                            setUploadSuccess(null);
                          }
                        }}
                      >
                        <span className="sr-only">
                          {t("policies.documents.fileLabel")}
                        </span>
                        <span className="policies-upload-prompt">
                          {t("policies.documents.dropPrompt")}
                        </span>
                        <span className="workspace-cell-meta">
                          {t("policies.documents.fileHint")}
                        </span>
                        <input
                          ref={fileInputRef}
                          id="policy-file-input"
                          aria-label={t("policies.documents.fileLabel")}
                          className="sr-only"
                          type="file"
                          accept=".md,.txt"
                          onChange={(event) => {
                            setSelectedFile(event.target.files?.[0] ?? null);
                            setUploadError(null);
                            setUploadSuccess(null);
                          }}
                        />
                      </label>

                      {selectedFile && (
                        <div className="policies-selected-file">
                          <span>
                            {t("policies.documents.fileSelected")}{" "}
                            <bdi dir="ltr" className="workspace-code">
                              {selectedFile.name}
                            </bdi>
                          </span>
                          <button
                            type="button"
                            className="le-btn-secondary le-btn-sm"
                            onClick={() => {
                              setSelectedFile(null);
                              if (fileInputRef.current) {
                                fileInputRef.current.value = "";
                              }
                            }}
                          >
                            {t("policies.documents.clearFile")}
                          </button>
                        </div>
                      )}

                      <div className="policies-filter-row">
                        <label>
                          <span>{t("policies.documents.typeLabel")}</span>
                          <select
                            value={documentType}
                            onChange={(event) =>
                              setDocumentType(
                                event.target.value as PolicyDocumentType,
                              )
                            }
                          >
                            {DOCUMENT_TYPES.map((type) => (
                              <option key={type} value={type}>
                                {t(DOC_TYPE_KEYS[type])}
                              </option>
                            ))}
                          </select>
                        </label>

                        <label>
                          <span>
                            {t("policies.documents.effectiveDateLabel")}
                          </span>
                          <input
                            type="date"
                            lang={locale === "ar" ? "ar" : "en"}
                            value={effectiveDate}
                            onChange={(event) =>
                              setEffectiveDate(event.target.value)
                            }
                          />
                        </label>
                      </div>

                      <div className="policies-upload-actions">
                        <button
                          type="submit"
                          disabled={!selectedFile || isUploading}
                        >
                          {t(
                            isUploading
                              ? "policies.documents.uploading"
                              : "policies.documents.uploadSubmit",
                          )}
                        </button>
                      </div>
                    </form>
                  </section>
                )}

                <section className="ds-toolbar-card disputed-toolbar-stack">
                  <div className="policies-pill-group">
                    <button
                      type="button"
                      className="disputed-pill-btn"
                      aria-pressed={docTypeFilter === "all" && !unlinkedOnly}
                      onClick={() => {
                        setDocTypeFilter("all");
                        setUnlinkedOnly(false);
                        setDocsPage(1);
                      }}
                    >
                      <span>{t("policies.documents.filterType.all")}</span>
                      <span className="disputed-pill-count">
                        {formatNumber(state.documents.length, locale)}
                      </span>
                    </button>
                    {DOCUMENT_TYPES.filter(
                      (type) =>
                        docTypeCounts[type] > 0 || docTypeFilter === type,
                    ).map((type) => (
                      <button
                        key={type}
                        type="button"
                        className="disputed-pill-btn"
                        aria-pressed={docTypeFilter === type}
                        onClick={() => {
                          setDocTypeFilter(type);
                          setDocsPage(1);
                        }}
                      >
                        <span
                          className="policies-pill-dot"
                          data-tone={DOC_TYPE_TONES[type]}
                          aria-hidden="true"
                        />
                        <span>{t(DOC_TYPE_KEYS[type])}</span>
                        <span className="disputed-pill-count">
                          {formatNumber(docTypeCounts[type], locale)}
                        </span>
                      </button>
                    ))}
                    {kpis.uncoveredDocs > 0 && (
                      <button
                        type="button"
                        className="disputed-pill-btn"
                        aria-pressed={unlinkedOnly}
                        onClick={() => {
                          setUnlinkedOnly((current) => !current);
                          setDocsPage(1);
                        }}
                      >
                        <span>{t("policies.documents.filterUnlinked")}</span>
                        <span className="disputed-pill-count">
                          {formatNumber(kpis.uncoveredDocs, locale)}
                        </span>
                      </button>
                    )}
                  </div>

                  <div className="policies-filter-row">
                    <label className="policies-filter-search">
                      <span>{t("policies.documents.searchPlaceholder")}</span>
                      <input
                        type="search"
                        value={docSearch}
                        placeholder={t("policies.documents.searchPlaceholder")}
                        onChange={(event) => {
                          setDocSearch(event.target.value);
                          setDocsPage(1);
                        }}
                      />
                    </label>
                    <div className="disputed-filter-actions">
                      {state.documents.length > 0 && !showUploadPanel && (
                        <button
                          type="button"
                          onClick={() => setShowUploadPanel(true)}
                        >
                          {t("policies.documents.uploadToggle")}
                        </button>
                      )}
                      {(docSearch ||
                        docTypeFilter !== "all" ||
                        unlinkedOnly) && (
                        <button
                          type="button"
                          className="le-btn-secondary"
                          onClick={() => {
                            setDocSearch("");
                            setDocTypeFilter("all");
                            setUnlinkedOnly(false);
                            setDocsPage(1);
                          }}
                        >
                          {t("policies.rules.clearFilters")}
                        </button>
                      )}
                    </div>
                  </div>
                </section>

                <section className="le-card">
                  <header className="le-card-header">
                    <div className="le-card-title-group">
                      <h2 className="le-card-title">
                        {t("policies.documents.title")}
                      </h2>
                      <span className="disputed-table-meta">
                        {filteredDocuments.length === 0
                          ? formatDocumentCount(0, locale)
                          : t("policies.documents.showingRange")
                              .replace(
                                "{start}",
                                formatNumber(
                                  (safeDocsPage - 1) * docsPageSize + 1,
                                  locale,
                                ),
                              )
                              .replace(
                                "{end}",
                                formatNumber(
                                  (safeDocsPage - 1) * docsPageSize +
                                    pagedDocuments.length,
                                  locale,
                                ),
                              )
                              .replace(
                                "{total}",
                                formatDocumentCount(
                                  filteredDocuments.length,
                                  locale,
                                ),
                              )}
                      </span>
                    </div>
                  </header>

                  {state.documents.length === 0 ? (
                    <div className="le-card-body">
                      <p className="workspace-notice">
                        {t("policies.documents.empty")}
                      </p>
                    </div>
                  ) : filteredDocuments.length === 0 ? (
                    <div className="le-card-body">
                      <p className="workspace-notice">
                        {t("policies.documents.noMatches")}
                      </p>
                    </div>
                  ) : (
                    <>
                      <div
                        className="workspace-table-scroll policies-docs-scroll"
                        tabIndex={0}
                      >
                        <table
                          className="le-data-table policies-documents-table"
                          aria-label={t("policies.documents.tableLabel")}
                        >
                          <thead>
                            <tr>
                              <th scope="col">
                                {t("policies.documents.name")}
                              </th>
                              <th scope="col">
                                {t("policies.documents.type")}
                              </th>
                              <th scope="col">
                                {t("policies.documents.linkedCol")}
                              </th>
                              <th scope="col">
                                {t("policies.documents.effectiveDate")}
                              </th>
                              <th scope="col">
                                {t("policies.documents.chunks")}
                              </th>
                              <th scope="col">
                                {t("policies.documents.uploadedAt")}
                              </th>
                              <th scope="col">
                                {t("policies.rules.actions")}
                              </th>
                            </tr>
                          </thead>
                          <tbody>
                            {pagedDocuments.map((doc) => {
                              const linkedCount =
                                linkedRuleCountByDoc.get(doc.id) ?? 0;
                              const isDupName = duplicateDocNames.has(doc.name);
                              return (
                                <tr key={doc.id}>
                                  <td>
                                    <div className="workspace-cell-stack">
                                      <button
                                        type="button"
                                        className="policies-doc-link"
                                        onClick={() =>
                                          void handleOpenPreview(doc.id)
                                        }
                                      >
                                        <bdi
                                          dir="ltr"
                                          className="workspace-code"
                                        >
                                          {doc.name}
                                        </bdi>
                                      </button>
                                      {isDupName && (
                                        <div>
                                          <StatusBadge tone="medium">
                                            {t(
                                              "policies.documents.duplicateBadge",
                                            )}
                                          </StatusBadge>
                                        </div>
                                      )}
                                    </div>
                                  </td>
                                  <td>
                                    <StatusBadge tone={DOC_TYPE_TONES[doc.type]}>
                                      {t(DOC_TYPE_KEYS[doc.type])}
                                    </StatusBadge>
                                  </td>
                                  <td>
                                    {linkedCount > 0 ? (
                                      <button
                                        type="button"
                                        className="policies-doc-link"
                                        onClick={() => {
                                          setRuleSearch(doc.name);
                                          setRuleStatusFilter("all");
                                          setRuleTypeFilter("all");
                                          setRulesPage(1);
                                          setActiveTab("rules");
                                        }}
                                      >
                                        {formatRuleCount(linkedCount, locale)}
                                      </button>
                                    ) : (
                                      <span className="workspace-cell-meta">
                                        {t("policies.documents.noLinkedRules")}
                                      </span>
                                    )}
                                  </td>
                                  <td>
                                    <bdi>
                                      {displayNaturalDate(doc.effective_date)}
                                    </bdi>
                                  </td>
                                  <td>
                                    <bdi dir="ltr">
                                      {formatNumber(doc.chunk_count, locale)}
                                    </bdi>
                                  </td>
                                  <td>
                                    <bdi>
                                      {displayNaturalDate(doc.created_at)}
                                    </bdi>
                                  </td>
                                  <td className="disputed-actions-cell">
                                    <div className="workspace-actions">
                                      <button
                                        type="button"
                                        className="policies-action-link"
                                        onClick={() =>
                                          void handleOpenPreview(doc.id)
                                        }
                                      >
                                        {t("policies.chunks.previewAction")}
                                      </button>
                                      {linkedCount === 0 ? (
                                        <button
                                          type="button"
                                          className="policies-action-btn"
                                          onClick={() =>
                                            openNewRuleBuilder(
                                              doc.id,
                                              doc.sections[0] ?? "",
                                            )
                                          }
                                        >
                                          {t(
                                            "policies.chunks.createRuleAction",
                                          )}
                                        </button>
                                      ) : (
                                        <details className="policies-row-menu">
                                          <summary
                                            aria-label={t(
                                              "policies.documents.moreActions",
                                            )}
                                          >
                                            ⋯
                                          </summary>
                                          <div className="policies-row-menu-list">
                                            <button
                                              type="button"
                                              onClick={() =>
                                                openNewRuleBuilder(
                                                  doc.id,
                                                  doc.sections[0] ?? "",
                                                )
                                              }
                                            >
                                              {t(
                                                "policies.chunks.createRuleAction",
                                              )}
                                            </button>
                                            <button
                                              type="button"
                                              onClick={() => {
                                                setRuleSearch(doc.name);
                                                setRuleStatusFilter("all");
                                                setRuleTypeFilter("all");
                                                setRulesPage(1);
                                                setActiveTab("rules");
                                              }}
                                            >
                                              {t(
                                                "policies.documents.viewLinkedRules",
                                              )}
                                            </button>
                                          </div>
                                        </details>
                                      )}
                                    </div>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                      <div className="le-table-footer policies-footer-bar">
                        <label className="policies-pagesize-label">
                          <span>{t("policies.documents.pageSizeLabel")}</span>
                          <select
                            value={docsPageSize}
                            onChange={(event) => {
                              setDocsPageSize(Number(event.target.value));
                              setDocsPage(1);
                            }}
                          >
                            <option value={10}>
                              {formatNumber(10, locale)}
                            </option>
                            <option value={25}>
                              {formatNumber(25, locale)}
                            </option>
                          </select>
                        </label>
                        <PaginationControls
                          totalItems={filteredDocuments.length}
                          currentPage={safeDocsPage}
                          pageSize={docsPageSize}
                          onPageChange={setDocsPage}
                        />
                      </div>
                    </>
                  )}
                </section>
              </>
            )}
          </>
        )}

        {previewDocId && (
          <div
            className="policies-modal-backdrop"
            role="dialog"
            aria-modal="true"
            aria-labelledby="policies-chunks-modal-title"
          >
            <div className="policies-modal">
              <header className="le-card-header">
                <div>
                  <h2
                    id="policies-chunks-modal-title"
                    className="le-card-title"
                  >
                    {t("policies.chunks.modalTitle")}
                  </h2>
                  {previewState.status === "loaded" && (
                    <p className="le-card-subtitle workspace-code">
                      {previewState.payload.document_name}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  className="le-btn-secondary le-btn-sm"
                  onClick={() => setPreviewDocId(null)}
                >
                  {t("policies.chunks.close")}
                </button>
              </header>

              <div className="policies-modal-body">
                {previewState.status === "loading" && (
                  <p className="workspace-subtle" role="status">
                    {t("policies.chunks.loading")}
                  </p>
                )}
                {previewState.status === "error" && (
                  <p className="workspace-notice-error" role="alert">
                    {t(previewState.messageKey)}
                  </p>
                )}
                {previewState.status === "loaded" &&
                  previewState.payload.chunks.length === 0 && (
                    <p className="workspace-notice">
                      {t("policies.chunks.empty")}
                    </p>
                  )}
                {previewState.status === "loaded" &&
                  previewState.payload.chunks.length > 0 && (
                    <ul className="policies-chunk-list">
                      {previewState.payload.chunks.map((chunk) => (
                        <li key={chunk.id} className="policies-chunk-item">
                          <div className="policies-chunk-head">
                            <bdi dir="ltr">
                              <StatusBadge tone="info">
                                {chunk.section ??
                                  t("policies.chunks.noSection")}
                              </StatusBadge>
                            </bdi>
                            {chunk.section && (
                              <button
                                type="button"
                                className="policies-action-btn"
                                onClick={() => {
                                  const targetDocId =
                                    previewState.payload.document_id;
                                  const targetSection = chunk.section ?? "";
                                  setPreviewDocId(null);
                                  openNewRuleBuilder(
                                    targetDocId,
                                    targetSection,
                                  );
                                }}
                              >
                                {t("policies.chunks.useSection")}
                              </button>
                            )}
                          </div>
                          <p className="policies-chunk-text" dir="auto">
                            {chunk.text}
                          </p>
                        </li>
                      ))}
                    </ul>
                  )}
              </div>
            </div>
          </div>
        )}
      </div>
    </CustomerPageFrame>
  );
}
