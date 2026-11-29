from __future__ import annotations

from pathlib import Path, PurePosixPath, PureWindowsPath
from uuid import UUID

from services.policy_documents import SUPPORTED_POLICY_SUFFIXES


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
    ) -> str:
        suffix = PurePosixPath(filename.replace("\\", "/")).suffix.lower()
        if suffix not in SUPPORTED_POLICY_SUFFIXES:
            raise ValueError("Unsupported policy document suffix.")

        relative_path = PurePosixPath(str(tenant_id), f"{document_id}{suffix}")
        destination = self._root.joinpath(*relative_path.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        created = False
        try:
            with destination.open("xb") as stored_file:
                created = True
                stored_file.write(content)
        except OSError as write_error:
            if created:
                try:
                    destination.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    raise cleanup_error from write_error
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
