from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

SUPPORTED_POLICY_SUFFIXES = frozenset({".md", ".txt"})
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
_SECTION_REFERENCE = re.compile(r"§\s*[\w.-]+", re.UNICODE)
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?؟۔])\s+|\n+")
_CONFLICT_DECLARATION = re.compile(
    r"\bdeliberately\s+conflicts\s+with\s+SD-\d{3}\b", re.IGNORECASE
)


class PolicyDocumentError(ValueError):
    """Raised when an uploaded policy document cannot be parsed safely."""


@dataclass(frozen=True)
class PolicyPassage:
    text: str
    section: str | None = None
    page: int | None = None


def parse_policy_document(filename: str, content: bytes) -> list[PolicyPassage]:
    """Parse UTF-8 Markdown or plain text into cleaned, section-aware passages."""
    normalized_name = filename.replace("\\", "/")
    suffix = PurePosixPath(normalized_name).suffix.lower()
    if suffix not in SUPPORTED_POLICY_SUFFIXES:
        raise PolicyDocumentError("Only Markdown and UTF-8 text files are supported.")
    if not content:
        raise PolicyDocumentError("The uploaded document is empty.")
    if b"\x00" in content:
        raise PolicyDocumentError("Binary documents are not supported.")

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PolicyDocumentError("The document must be valid UTF-8 text.") from exc

    cleaned = _clean_text(text)
    if not cleaned:
        raise PolicyDocumentError("The document contains no readable text.")

    passages: list[PolicyPassage] = []
    current_lines: list[str] = []
    current_section: str | None = None
    conflict_declarations: list[str] = []
    section_content_started = False

    def flush() -> None:
        passage_text = "\n".join(current_lines).strip()
        if passage_text:
            if current_section is not None and conflict_declarations:
                passage_text = "\n".join([*conflict_declarations, passage_text])
            passages.append(PolicyPassage(passage_text, current_section))

    for line in cleaned.splitlines():
        if not section_content_started and _CONFLICT_DECLARATION.search(line):
            conflict_declarations.append(line)
        heading = _HEADING.match(line)
        if heading:
            flush()
            current_lines.clear()
            title = heading.group(1).strip()
            section_reference = _SECTION_REFERENCE.search(title)
            if section_reference:
                section_content_started = True
            current_section = (
                section_reference.group(0) if section_reference else title or None
            )
            current_lines.append(title)
        else:
            current_lines.append(line)
    flush()

    if not passages:
        raise PolicyDocumentError("The document contains no readable text.")
    return passages


def chunk_policy_passages(
    passages: Sequence[PolicyPassage],
    token_count: Callable[[str], int],
    *,
    max_tokens: int = 480,
    overlap_tokens: int = 64,
) -> list[PolicyPassage]:
    """Split passages at sentence boundaries while retaining section metadata."""
    if max_tokens < 1:
        raise ValueError("max_tokens must be positive.")
    if overlap_tokens < 0 or overlap_tokens >= max_tokens:
        raise ValueError(
            "overlap_tokens must be non-negative and less than max_tokens."
        )

    chunks: list[PolicyPassage] = []
    for passage in passages:
        conflict_declarations = [
            line
            for line in passage.text.splitlines()
            if _CONFLICT_DECLARATION.search(line)
        ]
        body = "\n".join(
            line
            for line in passage.text.splitlines()
            if line not in conflict_declarations
        )
        include_declarations = bool(
            conflict_declarations and _SECTION_REFERENCE.search(passage.section or "")
        )

        def render_chunk(text: str) -> str:
            if include_declarations:
                return "\n".join([*conflict_declarations, text])
            return text

        def chunk_token_count(text: str) -> int:
            return token_count(render_chunk(text))

        units = _sentence_units(body)
        expanded_units: list[str] = []
        for unit in units:
            expanded_units.extend(
                _split_oversized_unit(unit, chunk_token_count, max_tokens)
            )

        def append_chunk(text: str) -> None:
            chunks.append(
                PolicyPassage(render_chunk(text), passage.section, passage.page)
            )

        current: list[str] = []
        for unit in expanded_units:
            candidate = _join_units([*current, unit])
            if chunk_token_count(candidate) <= max_tokens:
                current.append(unit)
                continue

            if current:
                append_chunk(_join_units(current))
            current = _overlap_tail(current, chunk_token_count, overlap_tokens)
            while (
                current
                and chunk_token_count(_join_units([*current, unit])) > max_tokens
            ):
                current.pop(0)
            current.append(unit)

        if current:
            append_chunk(_join_units(current))

    return chunks


def _clean_text(text: str) -> str:
    normalized = unicodedata.normalize("NFC", text)
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n")
    normalized = "".join(
        character
        for character in normalized
        if character in "\t\n" or unicodedata.category(character) != "Cc"
    )
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in normalized.split("\n")]
    cleaned_lines: list[str] = []
    previous_blank = False
    for line in lines:
        if not line:
            if cleaned_lines and not previous_blank:
                cleaned_lines.append("")
            previous_blank = True
            continue
        cleaned_lines.append(line)
        previous_blank = False
    return "\n".join(cleaned_lines).strip()


def _sentence_units(text: str) -> list[str]:
    return [unit.strip() for unit in _SENTENCE_BOUNDARY.split(text) if unit.strip()]


def _split_oversized_unit(
    unit: str,
    token_count: Callable[[str], int],
    max_tokens: int,
) -> list[str]:
    if token_count(unit) <= max_tokens:
        return [unit]

    words = unit.split()
    for word in words:
        if token_count(word) > max_tokens:
            raise PolicyDocumentError(
                "A single token exceeds the configured embedding chunk size."
            )
    return words


def _overlap_tail(
    units: Sequence[str],
    token_count: Callable[[str], int],
    overlap_tokens: int,
) -> list[str]:
    if overlap_tokens == 0:
        return []

    tail: list[str] = []
    for unit in reversed(units):
        for word in reversed(unit.split()):
            candidate = [word, *tail]
            if token_count(_join_units(candidate)) > overlap_tokens:
                return tail
            tail = candidate
    return tail


def _join_units(units: Sequence[str]) -> str:
    return " ".join(units)
