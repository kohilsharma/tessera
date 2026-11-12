"""Port of `backend/src/storage/*`: the seam routes use for files, so none of them touches a path.

ADR-0015: local disk under `UPLOADS_DIR`. A key is a bare file name; the same keys resolve to the same files as under Express,
so a restored `uploads/` directory serves unchanged.
"""

from pathlib import Path, PurePosixPath
from typing import Protocol

from tessera.lib.logging import log


class FileStorageProvider(Protocol):
    def save(self, key: str, data: bytes, content_type: str) -> None: ...

    def read(self, key: str) -> bytes | None:
        """None for a key that is not there, so a route can 404 rather than treat a missing file as a fault."""

    def delete(self, key: str) -> None:
        """Best effort: the caller is replacing or dropping a key and does not need this to fail loudly."""


class LocalDiskFileStorageProvider:
    def __init__(self, uploads_dir: str | None) -> None:
        # Express: `process.env.UPLOADS_DIR ?? join(cwd, "uploads")`, so an empty value is used as given.
        self.root = Path(uploads_dir) if uploads_dir is not None else Path.cwd() / "uploads"

    def _path_for(self, key: str) -> Path | None:
        """`basename(key)` under the root. Node's `basename("..")` is `".."`, so this also refuses the names that would
        leave the directory: the reference's confinement stops at path separators."""
        name = PurePosixPath(key).name
        return None if name in ("", ".", "..") else self.root / name

    def save(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path_for(key)
        if path is None:
            raise ValueError(f"not a storable key: {key!r}")
        self.root.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def read(self, key: str) -> bytes | None:
        path = self._path_for(key)
        try:
            return path.read_bytes() if path else None
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            return None

    def delete(self, key: str) -> None:
        if path := self._path_for(key):
            path.unlink(missing_ok=True)


def delete_quietly(storage: FileStorageProvider, key: str) -> None:
    """Cleanup after a database write that already committed: an orphan file is not worth failing the request over."""
    try:
        storage.delete(key)
    except OSError as exc:
        log("warn", "storage.delete_failed", key=key, error=str(exc))
