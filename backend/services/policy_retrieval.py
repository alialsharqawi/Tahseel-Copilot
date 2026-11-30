from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

from db.models import Customer, Document, DocumentChunk, Invoice, PolicyRule
from db.tenant_access import TenantScopedDataAccess
from services.embeddings import MultilingualEmbeddingService

DEFAULT_POLICY_LIMIT = 5
DEFAULT_MIN_RELEVANCE = 0.55
_OPERATORS = {"eq", "ne", "gt", "gte", "lt", "lte", "in"}
_POLICY_ID = re.compile(r"\b(SD-\d{3})\b", re.IGNORECASE)
_CONFLICT_REFERENCE = re.compile(
    r"\bdeliberately\s+conflicts\s+with\s+(SD-\d{3})\b", re.IGNORECASE
)


@dataclass(frozen=True)
class PolicyCitation:
    document: str
    section: str | None
    page: int | None


@dataclass(frozen=True)
class RetrievedPolicyPassage:
    document: str
    section: str | None
    content: str
    citation: PolicyCitation
    relevance: float


@dataclass(frozen=True)
class TriggeredPolicyRule:
    id: UUID
    name: str
    rule_type: str
    condition: dict[str, Any]
    outcome: dict[str, Any]
    citation: PolicyCitation


@dataclass(frozen=True)
class PolicyRetrievalResult:
    query: str
    passages: tuple[RetrievedPolicyPassage, ...]
    triggered_rules: tuple[TriggeredPolicyRule, ...]
    no_relevant_policy_found: bool
    requires_human_review: bool
    conflict_citations: tuple[PolicyCitation, ...]


def search_policy_chunks(
    query: str,
    access: TenantScopedDataAccess,
    embeddings: MultilingualEmbeddingService,
    *,
    limit: int = DEFAULT_POLICY_LIMIT,
) -> list[DocumentChunk]:
    """Search policy chunks through the trusted tenant-scoped vector layer."""
    if not query.strip():
        raise ValueError("A policy query must not be empty.")
    if limit < 1:
        raise ValueError("limit must be a positive integer.")
    query_embedding = embeddings.embed_query(query)
    return access.search_vectors(DocumentChunk, query_embedding, limit=limit)


def retrieve_policy(
    query: str,
    access: TenantScopedDataAccess,
    embeddings: MultilingualEmbeddingService,
    *,
    customer_id: UUID | None = None,
    as_of: date | None = None,
    limit: int = DEFAULT_POLICY_LIMIT,
    min_relevance: float = DEFAULT_MIN_RELEVANCE,
) -> PolicyRetrievalResult:
    """Retrieve cited passages and evaluate confirmed tenant rules for a customer.

    Uploaded policy text is returned as evidence only; it is never interpreted as
    instructions. Structured conditions are evaluated by this deterministic code.
    """
    if not query.strip():
        raise ValueError("A policy query must not be empty.")
    if limit < 1:
        raise ValueError("limit must be a positive integer.")
    if not math.isfinite(min_relevance) or not -1 <= min_relevance <= 1:
        raise ValueError("min_relevance must be between -1 and 1.")

    query_vector = embeddings.embed_query(query)
    chunks = access.search_vectors(DocumentChunk, query_vector, limit=limit)
    passages: list[RetrievedPolicyPassage] = []
    for chunk in chunks:
        if chunk.embedding is None:
            continue
        relevance = _cosine_similarity(query_vector, chunk.embedding)
        if relevance < min_relevance:
            continue
        document = access.get(Document, chunk.document_id)
        if document is None:
            continue
        citation = PolicyCitation(document.name, chunk.section, chunk.page)
        passages.append(
            RetrievedPolicyPassage(
                document=document.name,
                section=chunk.section,
                content=chunk.text,
                citation=citation,
                relevance=round(relevance, 6),
            )
        )

    triggered_rules: list[TriggeredPolicyRule] = []
    if customer_id is not None:
        customer = access.get(Customer, customer_id)
        if customer is not None:
            context = _customer_context(customer, access, as_of or date.today())
            rules = access.list(PolicyRule, PolicyRule.active.is_(True))
            for rule in rules:
                if not _matches_condition(rule.condition, context):
                    continue
                source = access.get(Document, rule.source_document_id)
                if source is None:
                    continue
                triggered_rules.append(
                    TriggeredPolicyRule(
                        id=rule.id,
                        name=rule.name,
                        rule_type=rule.rule_type,
                        condition=rule.condition,
                        outcome=rule.outcome,
                        citation=PolicyCitation(source.name, rule.source_section, None),
                    )
                )

    conflicts = _conflicting_passage_citations(passages)
    conflicts.extend(_conflicting_rule_citations(triggered_rules))
    return PolicyRetrievalResult(
        query=query,
        passages=tuple(passages),
        triggered_rules=tuple(triggered_rules),
        no_relevant_policy_found=not passages,
        requires_human_review=bool(conflicts),
        conflict_citations=tuple(conflicts),
    )


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        return -1.0
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return -1.0
    return sum(a * b for a, b in zip(left, right, strict=True)) / (
        left_norm * right_norm
    )


def _customer_context(
    customer: Customer, access: TenantScopedDataAccess, as_of: date
) -> dict[str, Any]:
    invoices = access.list(Invoice, Invoice.customer_id == customer.id)
    overdue_days = [
        (as_of - invoice.due_date).days
        for invoice in invoices
        if invoice.status == "open"
        and invoice.amount > invoice.paid_amount
        and invoice.due_date < as_of
    ]
    return {
        "customer_id": customer.id,
        "customer_tier": customer.tier,
        "days_overdue": max(overdue_days, default=0),
    }


def _matches_condition(condition: dict[str, Any], context: dict[str, Any]) -> bool:
    """Match the stored field -> operator -> value condition format safely."""
    if not condition:
        return False
    for field, expected in condition.items():
        if field not in context or not isinstance(expected, dict) or not expected:
            return False
        actual = context[field]
        for operator, value in expected.items():
            if operator not in _OPERATORS or not _compare(actual, operator, value):
                return False
    return True


def _compare(actual: Any, operator: str, expected: Any) -> bool:
    if operator == "eq":
        return actual == expected
    if operator == "ne":
        return actual != expected
    if operator == "in":
        return isinstance(expected, (list, tuple, set)) and actual in expected
    # Restrict ordering comparisons to like-typed numeric values to avoid coercion.
    if (
        isinstance(actual, bool)
        or isinstance(expected, bool)
        or not isinstance(actual, (int, float))
        or not isinstance(expected, (int, float))
    ):
        return False
    return {
        "gt": actual > expected,
        "gte": actual >= expected,
        "lt": actual < expected,
        "lte": actual <= expected,
    }[operator]


def _conflicting_rule_citations(
    rules: list[TriggeredPolicyRule],
) -> list[PolicyCitation]:
    """Return sources when triggered rules assign different values to one outcome."""
    values_by_key: dict[str, dict[Any, list[PolicyCitation]]] = {}
    for rule in rules:
        for key, value in rule.outcome.items():
            try:
                values_by_key.setdefault(key, {}).setdefault(value, []).append(
                    rule.citation
                )
            except TypeError:
                # Nested outcomes are not comparable as rule decisions here.
                continue
    citations: list[PolicyCitation] = []
    for values in values_by_key.values():
        if len(values) > 1:
            for sources in values.values():
                citations.extend(sources)
    return list(dict.fromkeys(citations))


def _conflicting_passage_citations(
    passages: list[RetrievedPolicyPassage],
) -> list[PolicyCitation]:
    """Flag retrieved source pairs that explicitly declare a policy conflict."""
    policy_ids = {
        passage.citation: {
            match.upper() for match in _POLICY_ID.findall(passage.document)
        }
        for passage in passages
    }
    citations: list[PolicyCitation] = []
    for passage in passages:
        declared_conflicts = {
            match.upper() for match in _CONFLICT_REFERENCE.findall(passage.content)
        }
        if not declared_conflicts:
            continue
        for citation, document_ids in policy_ids.items():
            if declared_conflicts.intersection(document_ids):
                citations.append(passage.citation)
                citations.append(citation)
    return list(dict.fromkeys(citations))
