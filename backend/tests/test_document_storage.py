from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from services.document_storage import DocumentStorage


def test_save_does_not_remove_an_existing_document_on_name_collision(
    tmp_path: Path,
) -> None:
    root = tmp_path / "documents"
    tenant_id = uuid4()
    document_id = uuid4()
    destination = root / str(tenant_id) / f"{document_id}.md"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"existing document")
    storage = DocumentStorage(root)

    with pytest.raises(FileExistsError):
        storage.save(tenant_id, document_id, "policy.md", b"new document")

    assert destination.read_bytes() == b"existing document"


def test_delete_rejects_windows_style_traversal(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    outside_file = tmp_path / "outside.md"
    outside_file.write_bytes(b"keep")
    storage = DocumentStorage(root)

    with pytest.raises(ValueError, match="beneath"):
        storage.delete(r"..\outside.md")

    assert outside_file.read_bytes() == b"keep"
