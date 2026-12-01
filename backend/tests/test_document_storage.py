from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from core.config import DEFAULT_DOCUMENT_STORAGE_DIR, get_document_storage_dir
from services.document_storage import DocumentStorage


@pytest.mark.parametrize("configured", ["", "  "])
def test_empty_document_storage_setting_uses_external_default(
    monkeypatch: pytest.MonkeyPatch,
    configured: str,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", configured)

    assert (
        get_document_storage_dir()
        == Path(DEFAULT_DOCUMENT_STORAGE_DIR).expanduser().resolve()
    )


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


def test_save_rejects_tenant_directory_symlink_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    outside = tmp_path / "outside"
    outside.mkdir()
    tenant_id = uuid4()
    (root / str(tenant_id)).parent.mkdir(parents=True)
    (root / str(tenant_id)).symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="beneath the configured root"):
        DocumentStorage(root).save(
            tenant_id,
            uuid4(),
            "policy.md",
            b"policy",
        )

    assert list(outside.iterdir()) == []


def test_save_removes_partial_file_when_write_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "documents"
    tenant_id = uuid4()
    document_id = uuid4()
    destination = root / str(tenant_id) / f"{document_id}.md"
    original_open = Path.open
    created_paths: list[str] = []

    class FailingWriter:
        def __init__(self, file) -> None:
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            self.file.close()

        def write(self, content: bytes) -> None:
            self.file.write(content[:1])
            raise OSError("simulated write failure")

    def open_with_write_failure(path: Path, *args, **kwargs):
        file = original_open(path, *args, **kwargs)
        if path == destination:
            return FailingWriter(file)
        return file

    monkeypatch.setattr(Path, "open", open_with_write_failure)

    with pytest.raises(OSError, match="simulated write failure"):
        DocumentStorage(root).save(
            tenant_id,
            document_id,
            "policy.md",
            b"partial content",
            on_created=created_paths.append,
        )

    assert created_paths == [f"{tenant_id}/{document_id}.md"]
    assert not destination.exists()


def test_save_logs_cleanup_failure_without_masking_write_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path / "documents"
    tenant_id = uuid4()
    document_id = uuid4()
    destination = root / str(tenant_id) / f"{document_id}.md"
    original_open = Path.open
    original_unlink = Path.unlink
    created_paths: list[str] = []
    storage_logger = Mock()
    monkeypatch.setattr("services.document_storage.logger", storage_logger)

    class FailingWriter:
        def __init__(self, file) -> None:
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            self.file.close()

        def write(self, content: bytes) -> None:
            self.file.write(content[:1])
            raise OSError("simulated write failure")

    def open_with_write_failure(path: Path, *args, **kwargs):
        file = original_open(path, *args, **kwargs)
        if path == destination:
            return FailingWriter(file)
        return file

    def fail_destination_unlink(path: Path, *args, **kwargs):
        if path == destination:
            raise OSError("simulated cleanup failure")
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_with_write_failure)
    monkeypatch.setattr(Path, "unlink", fail_destination_unlink)

    with pytest.raises(OSError, match="simulated write failure"):
        DocumentStorage(root).save(
            tenant_id,
            document_id,
            "policy.md",
            b"partial content",
            on_created=created_paths.append,
        )

    assert created_paths == [f"{tenant_id}/{document_id}.md"]
    storage_logger.exception.assert_called_once()
    with original_open(destination, "rb") as stored_file:
        assert stored_file.read() == b"p"


def test_delete_rejects_windows_style_traversal(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    outside_file = tmp_path / "outside.md"
    outside_file.write_bytes(b"keep")
    storage = DocumentStorage(root)

    with pytest.raises(ValueError, match="beneath"):
        storage.delete(r"..\outside.md")

    assert outside_file.read_bytes() == b"keep"
