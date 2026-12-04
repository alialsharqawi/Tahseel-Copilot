from __future__ import annotations

from pathlib import Path

import pytest

from services.policy_documents import (
    PolicyDocumentError,
    PolicyPassage,
    chunk_policy_passages,
    parse_policy_document,
)

POLICY_DIRECTORY = Path(__file__).resolve().parents[2] / "data" / "policies"


def test_parse_markdown_preserves_arabic_sections_and_cleans_extraction_artifacts():
    passages = parse_policy_document(
        "policy.md",
        (
            "# Collection Policy\r\n"
            "   Text   with   extra spaces.\x01\r\n\r\n"
            "### §4.2 Manager review\r\n"
            "تتم مراجعة الحساب عند تجاوز الحد.\r\n"
        ).encode(),
    )

    assert passages == [
        PolicyPassage(
            "Collection Policy\nText with extra spaces.", "Collection Policy"
        ),
        PolicyPassage("§4.2 Manager review\nتتم مراجعة الحساب عند تجاوز الحد.", "§4.2"),
    ]


def test_document_conflict_declaration_is_retained_in_each_section() -> None:
    passages = parse_policy_document(
        "policy.md",
        (
            "# Policy\n"
            "> SYNTHETIC DEMO SAMPLE — deliberately conflicts with SD-005.\n"
            "## §4.1 Grace period\n"
            "A grace period applies after the due date.\n"
            "## §4.2 Review\n"
            "A manager reviews the account.\n"
        ).encode(),
    )

    section_passages = [
        passage
        for passage in passages
        if passage.section and passage.section.startswith("§")
    ]

    assert len(section_passages) == 2
    assert all(
        "deliberately conflicts with SD-005" in passage.text
        for passage in section_passages
    )


def test_chunking_repeats_conflict_declaration_within_each_chunk_limit() -> None:
    declaration = "> SYNTHETIC DEMO SAMPLE — deliberately conflicts with SD-005."
    passage = PolicyPassage(
        declaration
        + "\n"
        + " ".join(f"Sentence {index} has content." for index in range(8)),
        "§4.1",
    )

    chunks = chunk_policy_passages(
        [passage],
        token_count=lambda value: len(value.split()),
        max_tokens=14,
        overlap_tokens=0,
    )

    assert len(chunks) > 1
    assert all(declaration in chunk.text for chunk in chunks)
    assert all(len(chunk.text.split()) <= 14 for chunk in chunks)


@pytest.mark.parametrize(
    ("filename", "content", "message"),
    [
        ("policy.pdf", b"not supported", "Only Markdown"),
        ("policy.md", b"\xff", "valid UTF-8"),
        ("policy.md", b"binary\x00content", "Binary documents"),
        ("policy.txt", b" \n\t ", "no readable text"),
        ("policy.txt", b"", "empty"),
    ],
)
def test_parse_rejects_unsupported_or_unreadable_documents(
    filename: str, content: bytes, message: str
) -> None:
    with pytest.raises(PolicyDocumentError, match=message):
        parse_policy_document(filename, content)


def test_all_synthetic_policy_documents_parse_without_losing_text() -> None:
    policy_files = sorted(POLICY_DIRECTORY.glob("SD-*.md"))

    assert len(policy_files) == 20
    for policy_file in policy_files:
        passages = parse_policy_document(policy_file.name, policy_file.read_bytes())
        assert passages
        assert all(passage.text.strip() for passage in passages)


def test_chunking_respects_token_limit_overlap_and_section_metadata() -> None:
    passage = PolicyPassage(
        "One two three. Four five six. Seven eight nine. Ten eleven twelve.",
        "§2.1",
    )
    chunks = chunk_policy_passages(
        [passage],
        token_count=lambda value: len(value.split()),
        max_tokens=6,
        overlap_tokens=3,
    )

    assert [chunk.text for chunk in chunks] == [
        "One two three. Four five six.",
        "Four five six. Seven eight nine.",
        "Seven eight nine. Ten eleven twelve.",
    ]
    assert all(chunk.section == "§2.1" for chunk in chunks)
    assert all(len(chunk.text.split()) <= 6 for chunk in chunks)


def test_chunking_keeps_short_paragraphs_whole_and_splits_long_sentences() -> None:
    passages = [
        PolicyPassage("A short paragraph.", "Overview"),
        PolicyPassage(" ".join(f"term{i}" for i in range(10)), "Details"),
    ]

    chunks = chunk_policy_passages(
        passages,
        token_count=lambda value: len(value.split()),
        max_tokens=4,
        overlap_tokens=0,
    )

    assert chunks[0] == PolicyPassage("A short paragraph.", "Overview")
    assert [chunk.text for chunk in chunks[1:]] == [
        "term0 term1 term2 term3",
        "term4 term5 term6 term7",
        "term8 term9",
    ]


def test_chunking_applies_overlap_when_a_sentence_exceeds_the_limit() -> None:
    chunks = chunk_policy_passages(
        [PolicyPassage("one two three four five six seven eight nine ten.")],
        token_count=lambda value: len(value.split()),
        max_tokens=4,
        overlap_tokens=2,
    )

    assert [chunk.text for chunk in chunks] == [
        "one two three four",
        "three four five six",
        "five six seven eight",
        "seven eight nine ten.",
    ]


def test_chunking_preserves_arabic_text_with_prefix_and_special_token_budget() -> None:
    words = [f"كلمة{i}" for i in range(700)]
    source = " ".join(words)

    def token_count(value: str) -> int:
        return len("passage:".split()) + len(value.split()) + 2

    chunks = chunk_policy_passages(
        [PolicyPassage(source, "§4.1")],
        token_count=token_count,
        max_tokens=512,
        overlap_tokens=48,
    )

    assert chunks
    assert all(chunk.text.split() for chunk in chunks)
    assert all(chunk.section == "§4.1" for chunk in chunks)
    assert all(token_count(chunk.text) <= 512 for chunk in chunks)

    combined = " ".join(chunk.text for chunk in chunks)
    assert all(word in combined for word in words)
