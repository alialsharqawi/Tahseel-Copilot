from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import UUID

from services.policy_documents import SUPPORTED_POLICY_SUFFIXES

logger = logging.getLogger(__name__)


class DocumentStorage:
    """Stores original policy files beneath a configured persistent directory."""

    def __init__(self, root: Path) -> None:
        self._root = root.expanduser().resolve()

    def save(
        self,
        tenant_id: UUID,
        document_id: UUID,
        filename: str,
        content: bytes,
        *,
        on_created: Callable[[str], None] | None = None,
    ) -> str:
        suffix = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
        if suffix not in SUPPORTED_POLICY_SUFFIXES:
            raise ValueError("Unsupported policy document suffix.")

        relative_path = PurePosixPath(str(tenant_id), f"{document_id}{suffix}")
        tenant_directory = self._root / str(tenant_id)
        resolved_tenant_directory = tenant_directory.resolve()
        try:
            resolved_tenant_directory.relative_to(self._root)
        except ValueError as exc:
            raise ValueError(
                "Storage paths must remain beneath the configured root."
            ) from exc
        if resolved_tenant_directory != tenant_directory:
            raise ValueError("Tenant storage directories must not be symlinks.")
        resolved_tenant_directory.mkdir(parents=True, exist_ok=True)
        destination = resolved_tenant_directory / f"{document_id}{suffix}"
        created = False
        try:
            with destination.open("xb") as stored_file:
                created = True
                if on_created is not None:
                    on_created(relative_path.as_posix())
                stored_file.write(content)
        except OSError:
            if created:
                try:
                    destination.unlink(missing_ok=True)
                except OSError:
                    logger.exception(
                        "Unable to remove a partially written policy source file",
                        extra={"storage_path": relative_path.as_posix()},
                    )
            raise
        return relative_path.as_posix()

    def delete(self, storage_path: str) -> None:
        relative_path = Path(storage_path)
        windows_path = PureWindowsPath(storage_path)
        if (
            relative_path.is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or windows_path.root
            or ".." in relative_path.parts
            or ".." in windows_path.parts
        ):
            raise ValueError("Storage paths must remain beneath the configured root.")
        destination = (self._root / relative_path).resolve()
        try:
            destination.relative_to(self._root)
        except ValueError as exc:
            raise ValueError(
                "Storage paths must remain beneath the configured root."
            ) from exc
        try:
            destination.unlink()
        except FileNotFoundError:
            return
