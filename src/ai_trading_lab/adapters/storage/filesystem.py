"""Crash-conscious standard-library filesystem storage for immutable SHA-256-addressed bytes."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from ai_trading_lab.domain.data import ContentIdentity


class ContentAddressCollisionError(ValueError):
    """Equal advertised content identity concealed byte-for-byte inequality."""


class FilesystemContentAddressedByteStore:
    """No-clobber content storage using same-directory hard-link publication.

    Atomic no-clobber publication requires hard links on the target filesystem. Filesystems that do
    not support them fail closed instead of falling back to overwrite-capable replacement. Directory
    metadata is fsynced where the operating system supports opening and syncing directories.
    """

    def __init__(self, root: Path) -> None:
        if not isinstance(root, Path):
            raise TypeError("root must be a pathlib.Path")
        anchored_root = root.resolve(strict=False)
        if anchored_root.exists() and not anchored_root.is_dir():
            raise ValueError("root must be a directory path")
        self._root = anchored_root

    def put(self, content: bytes) -> ContentIdentity:
        """Durably publish *content* without overwriting an already-published address."""
        identity = ContentIdentity.from_bytes(content)
        target = self._path_for(identity)
        self._ensure_directory(target.parent)
        self._fsync_directory_chain(target.parent)

        if target.exists():
            self._verify_existing_content(target, content, identity)
            self._fsync_directory(target.parent)
            return identity

        temporary_path: Path | None = None
        try:
            with NamedTemporaryFile(mode="xb", dir=target.parent, delete=False) as temporary_file:
                temporary_path = Path(temporary_file.name)
                temporary_file.write(content)
                temporary_file.flush()
                os.fsync(temporary_file.fileno())
            self._publish_no_clobber(temporary_path, target, identity)
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                finally:
                    self._fsync_directory(target.parent)

        return identity

    def get(self, content: ContentIdentity) -> bytes:
        """Return bytes only after validating their expected length and SHA-256 digest."""
        if not isinstance(content, ContentIdentity):
            raise TypeError("content must be a ContentIdentity")
        stored_content = self._path_for(content).read_bytes()
        if len(stored_content) != content.byte_length:
            raise ValueError("stored content does not match its expected byte length")
        if ContentIdentity.from_bytes(stored_content) != content:
            raise ValueError("stored content does not match its SHA-256 identity")
        return stored_content

    def _publish_no_clobber(
        self, temporary_path: Path, target: Path, identity: ContentIdentity
    ) -> None:
        """Atomically link a complete temporary file, or verify an already published equivalent."""
        try:
            os.link(temporary_path, target)
        except FileExistsError:
            self._verify_existing_content(target, temporary_path.read_bytes(), identity)
            self._fsync_directory(target.parent)
            return
        except OSError as error:
            raise RuntimeError(
                "atomic no-clobber publication requires same-filesystem hard-link support"
            ) from error
        self._fsync_directory(target.parent)

    def _verify_existing_content(
        self, target: Path, submitting_content: bytes, identity: ContentIdentity
    ) -> None:
        """Validate stored identity and exact bytes; digest and length alone are insufficient."""
        stored_content = target.read_bytes()
        if len(stored_content) != identity.byte_length:
            raise ValueError("stored content does not match its expected byte length")
        if ContentIdentity.from_bytes(stored_content) != identity:
            raise ValueError("stored content does not match its SHA-256 identity")
        if stored_content != submitting_content:
            raise ContentAddressCollisionError(
                "stored bytes differ despite an equal SHA-256 content identity and byte length"
            )

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        """Flush directory entries when the platform supports directory fsync semantics."""
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            descriptor = os.open(directory, flags)
        except OSError as error:
            if error.errno in {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
                return
            raise
        try:
            try:
                os.fsync(descriptor)
            except OSError as error:
                if error.errno not in {errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP}:
                    raise
        finally:
            os.close(descriptor)

    def _ensure_directory(self, directory: Path) -> None:
        """Create missing path components and flush every newly created parent entry."""
        if directory.exists():
            if not directory.is_dir():
                raise ValueError("content-store path component must be a directory")
            self._fsync_directory(directory.parent)
            self._fsync_directory(directory)
            return
        parent = directory.parent
        if parent == directory:
            raise ValueError("content-store path must have an existing filesystem ancestor")
        self._ensure_directory(parent)
        try:
            directory.mkdir()
        except FileExistsError:
            if not directory.is_dir():
                raise ValueError("content-store path component must be a directory") from None
            self._fsync_directory(parent)
            self._fsync_directory(directory)
            return
        self._fsync_directory(parent)
        self._fsync_directory(directory)

    def _fsync_directory_chain(self, leaf: Path) -> None:
        """Independently observe every content-directory entry from root parent to *leaf*."""
        root_parent = self._root.parent
        try:
            relative_leaf = leaf.relative_to(root_parent)
        except ValueError as error:
            raise ValueError("content-store directory must remain below its root parent") from error
        current = root_parent
        self._fsync_directory(current)
        for part in relative_leaf.parts:
            current = current / part
            if not current.is_dir():
                raise ValueError("content-store path component must be a directory")
            self._fsync_directory(current)

    def _path_for(self, identity: ContentIdentity) -> Path:
        """Return the deterministic local path for a validated content identity."""
        if not isinstance(identity, ContentIdentity):
            raise TypeError("identity must be a ContentIdentity")
        return (
            self._root
            / identity.content_hash.algorithm.value
            / identity.content_hash.digest[:2]
            / identity.content_hash.digest
        )
