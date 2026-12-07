from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

SUPPORTED_POLICY_SUFFIXES = frozenset({".md", ".txt"})
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_SECTION_REFERENCE = re.compile(r"§\s*[\w.-]+", re.UNICODE)
_POLICY_CODE = re.compile(r"^([A-Z]{2,}-\d{2,})\b")
_METADATA_LINE = re.compile(r"^\*\*[A-Za-z][^:*]*:\*\*")
_CONFLICT_NOTE = re.compile(r"\bconflicts?\s+with\b", re.IGNORECASE)
_LANGUAGE_HEADINGS = frozenset({"english", "العربية", "arabic"})
_PUNCT_WHITESPACE = re.compile(r"([.!?؟۔])(\s+)")
_ABBREVIATIONS = frozenset(
    {
        "e.g.",
        "i.e.",
        "etc.",
        "vs.",
        "dr.",
        "mr.",
        "mrs.",
        "ms.",
        "no.",
        "sec.",
        "art.",
        "fig.",
        "inc.",
        "ltd.",
        "co.",
        "corp.",
        "st.",
        "l.e.",
        "egp.",
        "ج.م.",
        "د.",
        "م.",
        "أ.",
    }
)
_SINGLE_CHAR_ABBREV = re.compile(r"^(?:[A-Za-z\u0621-\u064a]\.)+$")
_NUMBERED_PREFIX = re.compile(r"^\d+\.$")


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

    lines = cleaned.splitlines()
    has_subheadings = any(
        (match := _HEADING.match(line)) is not None and len(match.group(1)) >= 2
        for line in lines
    )

    passages: list[PolicyPassage] = []
    # Each stack item: [level, title, emitted_own_body]
    heading_stack: list[list[object]] = []
    current_body: list[str] = []
    doc_conflict_notes: list[str] = []
    fallback_blocks: list[tuple[list[tuple[int, str]], list[str]]] = []

    def _current_section_label() -> str | None:
        if not heading_stack:
            return None
        leaf_title = str(heading_stack[-1][1])
        leaf_ref = _SECTION_REFERENCE.search(leaf_title)
        leaf_label = leaf_ref.group(0) if leaf_ref else (leaf_title or None)

        parent_parts: list[str] = []
        language_tag: str | None = None
        for _level, title, emitted in heading_stack[:-1]:
            if emitted:
                continue
            title_str = str(title).strip()
            if not title_str:
                continue
            if title_str.casefold() in _LANGUAGE_HEADINGS:
                language_tag = title_str
                continue
            code_match = _POLICY_CODE.match(title_str)
            if code_match:
                parent_parts.append(code_match.group(1))
            else:
                ref_match = _SECTION_REFERENCE.search(title_str)
                parent_parts.append(ref_match.group(0) if ref_match else title_str)

        parts = [*parent_parts]
        if leaf_label:
            parts.append(leaf_label)
        base = " — ".join(parts) if parts else None
        if base and language_tag:
            return f"{base} ({language_tag})"
        return base or language_tag

    def _is_metadata_only(body_lines: Sequence[str]) -> bool:
        non_empty = [line for line in body_lines if line.strip()]
        if not non_empty:
            return True
        return all(
            line.startswith(">") or _METADATA_LINE.match(line) is not None
            for line in non_empty
        )

    def _container_title_prefix() -> str | None:
        if len(heading_stack) < 2:
            return None
        # Only prepend an unemitted top-level H1 document title (cleaned of doc code).
        top_level, top_title, top_emitted = heading_stack[0]
        if int(top_level) != 1 or top_emitted:
            return None
        raw_title = str(top_title).strip()
        cleaned_title = re.sub(r"^[A-Z]{2,}-\d{2,}\s*[—–-]\s*", "", raw_title).strip()
        if not cleaned_title:
            return None
        if " / " in cleaned_title:
            left_part, right_part = cleaned_title.split(" / ", 1)
            language_tag = next(
                (
                    str(h[1]).strip()
                    for h in heading_stack[1:-1]
                    if str(h[1]).strip().casefold() in _LANGUAGE_HEADINGS
                ),
                None,
            )
            if language_tag and language_tag == "العربية":
                return right_part.strip() or cleaned_title
            if language_tag and language_tag.casefold() == "english":
                return left_part.strip() or cleaned_title
        return cleaned_title

    def flush(*, is_eof: bool = False) -> None:
        non_empty_body = [line for line in current_body if line.strip()]
        if not heading_stack:
            passage_text = "\n".join(current_body).strip()
            if passage_text:
                passages.append(PolicyPassage(passage_text, None))
            return

        leaf_level = int(heading_stack[-1][0])
        leaf_title = str(heading_stack[-1][1])

        if not non_empty_body:
            # Bare heading (e.g. "## English" or "## العربية") — never emit as a chunk.
            fallback_blocks.append(
                ([(int(h[0]), str(h[1])) for h in heading_stack], [])
            )
            return

        # Top-level document banner with only metadata lines before subheadings.
        if (
            leaf_level == 1
            and len(heading_stack) == 1
            and has_subheadings
            and not is_eof
            and _is_metadata_only(non_empty_body)
        ):
            for line in non_empty_body:
                stripped_note = line.lstrip("> ").strip()
                if stripped_note and _CONFLICT_NOTE.search(stripped_note):
                    doc_conflict_notes.append(stripped_note)
            fallback_blocks.append(
                ([(int(h[0]), str(h[1])) for h in heading_stack], list(non_empty_body))
            )
            return

        heading_stack[-1][2] = True
        section = _current_section_label()
        body_text = "\n".join(current_body).strip()
        title_prefix = _container_title_prefix()
        header_line = (
            f"{title_prefix} — {leaf_title}"
            if title_prefix and title_prefix.casefold() not in leaf_title.casefold()
            else leaf_title
        )
        parts = [header_line, body_text]
        if doc_conflict_notes:
            parts.extend(doc_conflict_notes)
        passage_text = "\n".join(part for part in parts if part).strip()
        if passage_text:
            passages.append(PolicyPassage(passage_text, section))

    for line in lines:
        heading = _HEADING.match(line)
        if heading:
            flush(is_eof=False)
            current_body.clear()
            level = len(heading.group(1))
            title = heading.group(2).strip()
            while heading_stack and int(heading_stack[-1][0]) >= level:
                heading_stack.pop()
            heading_stack.append([level, title, False])
        else:
            current_body.append(line)
    flush(is_eof=True)

    if not passages and fallback_blocks:
        for stack, body in fallback_blocks:
            title = stack[-1][1]
            ref = _SECTION_REFERENCE.search(title)
            section = ref.group(0) if ref else title or None
            text_parts = [title, *body]
            passage_text = "\n".join(part for part in text_parts if part).strip()
            if passage_text:
                passages.append(PolicyPassage(passage_text, section))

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
        if token_count(passage.text) <= max_tokens:
            chunks.append(passage)
            continue

        units = _sentence_units(passage.text)
        expanded_units: list[str] = []
        for unit in units:
            expanded_units.extend(_split_oversized_unit(unit, token_count, max_tokens))

        prefix_units: list[str] = []
        index = 0
        total_units = len(expanded_units)
        while index < total_units:
            # Ensure prefix_units + expanded_units[index] fits within max_tokens.
            while (
                prefix_units
                and token_count(_join_units([*prefix_units, expanded_units[index]]))
                > max_tokens
            ):
                prefix_units.pop(0)

            # Binary search for the largest end in [index + 1, total_units] that fits.
            lo = index + 1
            hi = total_units
            best = lo
            if (
                token_count(_join_units([*prefix_units, *expanded_units[index:hi]]))
                <= max_tokens
            ):
                best = hi
            else:
                while lo <= hi:
                    mid = (lo + hi) // 2
                    if (
                        token_count(
                            _join_units([*prefix_units, *expanded_units[index:mid]])
                        )
                        <= max_tokens
                    ):
                        best = mid
                        lo = mid + 1
                    else:
                        hi = mid - 1

            chunk_units = [*prefix_units, *expanded_units[index:best]]
            chunks.append(
                PolicyPassage(_join_units(chunk_units), passage.section, passage.page)
            )
            index = best
            if index < total_units:
                prefix_units = _overlap_tail(chunk_units, token_count, overlap_tokens)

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


def _is_non_breaking_period(line: str, period_pos: int) -> bool:
    start = period_pos
    while start > 0 and not line[start - 1].isspace():
        start -= 1
    token = line[start : period_pos + 1].lstrip("([{\"'«")
    lower = token.casefold()
    if lower in _ABBREVIATIONS:
        return True
    if _SINGLE_CHAR_ABBREV.fullmatch(token):
        return True
    if _NUMBERED_PREFIX.fullmatch(token):
        return True
    return False


def _sentence_units(text: str) -> list[str]:
    units: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        start = 0
        for match in _PUNCT_WHITESPACE.finditer(line):
            punct = match.group(1)
            punct_pos = match.start(1)
            if punct == "." and _is_non_breaking_period(line, punct_pos):
                continue
            segment = line[start : punct_pos + 1].strip()
            if segment:
                units.append(segment)
            start = match.end()
        tail = line[start:].strip()
        if tail:
            units.append(tail)
    return units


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

    words: list[str] = []
    for unit in units:
        words.extend(unit.split())
    if not words:
        return []

    # Binary search for the longest suffix of `words` that fits within `overlap_tokens`.
    lo = 1
    hi = len(words)
    best = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if token_count(_join_units(words[-mid:])) <= overlap_tokens:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return words[-best:] if best else []


def _join_units(units: Sequence[str]) -> str:
    return " ".join(units)
