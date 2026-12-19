"""Adversarial tests for crash-conscious filesystem content-addressed storage."""

import errno
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any, cast

import pytest

from ai_trading_lab.adapters.storage.filesystem import (
    ContentAddressCollisionError,
    FilesystemContentAddressedByteStore,
)
from ai_trading_lab.application.ports.data import ContentAddressedByteStore
from ai_trading_lab.domain.data import ContentIdentity


def test_filesystem_store_is_a_content_addressed_port_and_deduplicates_exact_bytes(
    tmp_path: Path,
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")

    first_identity = store.put(b"immutable fixture")
    second_identity = store.put(b"immutable fixture")
    target = (
        tmp_path
        / "raw-bytes"
        / "sha256"
        / first_identity.content_hash.digest[:2]
        / first_identity.content_hash.digest
    )

    assert isinstance(store, ContentAddressedByteStore)
    assert first_identity == second_identity
    assert store.get(first_identity) == b"immutable fixture"
    assert target.read_bytes() == b"immutable fixture"
    assert tuple(path for path in (tmp_path / "raw-bytes").rglob("*") if path.is_file()) == (
        target,
    )


def test_filesystem_store_get_supports_the_port_keyword_signature(tmp_path: Path) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    content = b"keyword-compatible fixture"
    identity = store.put(content)

    assert store.get(content=identity) == content


def test_filesystem_store_anchors_relative_root_at_construction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    construction_directory = tmp_path / "construction-directory"
    later_directory = tmp_path / "later-directory"
    construction_directory.mkdir()
    later_directory.mkdir()
    monkeypatch.chdir(construction_directory)
    store = FilesystemContentAddressedByteStore(Path("raw-bytes"))
    first_identity = store.put(b"before cwd change")

    monkeypatch.chdir(later_directory)
    second_identity = store.put(b"after cwd change")

    assert store.get(first_identity) == b"before cwd change"
    assert store.get(second_identity) == b"after cwd change"
    assert (construction_directory / "raw-bytes").is_dir()
    assert not (later_directory / "raw-bytes").exists()


def test_filesystem_store_concurrent_writers_publish_exactly_one_verified_file(
    tmp_path: Path,
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")

    with ThreadPoolExecutor(max_workers=8) as executor:
        identities = tuple(executor.map(store.put, (b"concurrent fixture",) * 16))

    identity = identities[0]
    assert all(candidate == identity for candidate in identities)
    assert store.get(identity) == b"concurrent fixture"
    assert tuple(path for path in (tmp_path / "raw-bytes").rglob("*") if path.is_file()) == (
        store._path_for(identity),
    )


def test_filesystem_store_fsyncs_every_new_directory_entry_before_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "raw-bytes"
    store = FilesystemContentAddressedByteStore(root)
    flushed: list[Path] = []

    monkeypatch.setattr(store, "_fsync_directory", flushed.append)

    identity = store.put(b"directory durability")
    prefix = root / "sha256"
    shard = prefix / identity.content_hash.digest[:2]

    assert {tmp_path, root, prefix, shard}.issubset(set(flushed))


def test_filesystem_store_rejects_invalid_inputs_and_detects_digest_and_length_corruption(
    tmp_path: Path,
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    identity = store.put(b"integrity check")
    target = store._path_for(identity)

    with pytest.raises(TypeError, match="bytes"):
        store.put(cast(Any, bytearray(b"integrity check")))
    with pytest.raises(TypeError, match="ContentIdentity"):
        store.get(cast(Any, "sha256:invalid"))
    with pytest.raises(FileNotFoundError):
        store.get(ContentIdentity.from_bytes(b"missing"))

    target.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="expected byte length"):
        store.get(identity)

    target.write_bytes(b"integrity check")
    forged_length = ContentIdentity(identity.content_hash, identity.byte_length + 1)
    with pytest.raises(ValueError, match="expected byte length"):
        store.get(forged_length)


def test_filesystem_store_refuses_to_accept_corrupt_existing_publication(tmp_path: Path) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    identity = ContentIdentity.from_bytes(b"immutable fixture")
    target = store._path_for(identity)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"corrupt")

    with pytest.raises(ValueError, match="expected byte length"):
        store.put(b"immutable fixture")


def test_filesystem_store_cleans_temporary_file_when_publication_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    identity = ContentIdentity.from_bytes(b"fixture")
    temporary: list[Path] = []
    fsync_observations: list[tuple[Path, bool]] = []

    def fail_publish(temporary_path: Path, target: Path, published: ContentIdentity) -> None:
        temporary.append(temporary_path)
        assert temporary_path.exists()
        assert target == store._path_for(published)
        raise OSError("injected publication failure")

    original_fsync = store._fsync_directory

    def observe_fsync(directory: Path) -> None:
        original_fsync(directory)
        fsync_observations.append((directory, temporary[0].exists() if temporary else False))

    monkeypatch.setattr(store, "_publish_no_clobber", fail_publish)
    monkeypatch.setattr(store, "_fsync_directory", observe_fsync)

    with pytest.raises(OSError, match="injected publication failure"):
        store.put(b"fixture")

    assert not store._path_for(identity).exists()
    assert not tuple((tmp_path / "raw-bytes").rglob("tmp*"))
    assert fsync_observations[-1] == (store._path_for(identity).parent, False)


def test_filesystem_store_rejects_same_length_sha256_collision_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    colliding_identity = ContentIdentity.from_bytes(b"aaaa")

    def forced_collision(cls: type[ContentIdentity], content: bytes) -> ContentIdentity:
        del cls, content
        return colliding_identity

    monkeypatch.setattr(ContentIdentity, "from_bytes", classmethod(forced_collision))

    assert store.put(b"aaaa") == colliding_identity
    with pytest.raises(ContentAddressCollisionError, match="stored bytes differ"):
        store.put(b"bbbb")


def test_two_forced_colliding_writers_cannot_both_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    colliding_identity = ContentIdentity.from_bytes(b"aaaa")
    publication_barrier = Barrier(2)
    original_publish = store._publish_no_clobber

    def forced_collision(cls: type[ContentIdentity], content: bytes) -> ContentIdentity:
        del cls, content
        return colliding_identity

    def synchronized_publish(temporary_path: Path, target: Path, identity: ContentIdentity) -> None:
        publication_barrier.wait()
        original_publish(temporary_path, target, identity)

    monkeypatch.setattr(ContentIdentity, "from_bytes", classmethod(forced_collision))
    monkeypatch.setattr(store, "_publish_no_clobber", synchronized_publish)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = tuple(executor.submit(store.put, content) for content in (b"aaaa", b"bbbb"))
        outcomes: list[ContentIdentity | BaseException] = []
        for future in futures:
            try:
                outcomes.append(future.result())
            except BaseException as error:
                outcomes.append(error)

    assert sum(isinstance(value, ContentIdentity) for value in outcomes) == 1
    assert sum(isinstance(value, ContentAddressCollisionError) for value in outcomes) == 1


def test_existing_target_observer_independently_fsyncs_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    identity = store.put(b"existing target")
    target = store._path_for(identity)
    original_verify = store._verify_existing_content
    events: list[tuple[str, Path]] = []

    def observe_verification(
        candidate: Path, submitting_content: bytes, expected_identity: ContentIdentity
    ) -> None:
        original_verify(candidate, submitting_content, expected_identity)
        events.append(("verified", candidate))

    def observe_fsync(directory: Path) -> None:
        events.append(("fsync", directory))

    monkeypatch.setattr(store, "_verify_existing_content", observe_verification)
    monkeypatch.setattr(store, "_fsync_directory", observe_fsync)

    assert store.put(b"existing target") == identity
    verification_index = events.index(("verified", target))
    assert ("fsync", target.parent) in events[verification_index + 1 :]


def test_file_exists_publication_race_verifies_bytes_and_fsyncs_before_return(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    identity = store.put(b"race target")
    target = store._path_for(identity)
    real_exists = Path.exists
    hide_target_once = True
    temporary: list[Path] = []
    flushed: list[tuple[Path, bool]] = []
    original_publish = store._publish_no_clobber

    def raced_exists(path: Path) -> bool:
        nonlocal hide_target_once
        if path == target and hide_target_once:
            hide_target_once = False
            return False
        return real_exists(path)

    def remember_temporary(
        temporary_path: Path, destination: Path, published: ContentIdentity
    ) -> None:
        temporary.append(temporary_path)
        original_publish(temporary_path, destination, published)

    def observe_fsync(directory: Path) -> None:
        flushed.append((directory, temporary[0].exists() if temporary else False))

    monkeypatch.setattr(Path, "exists", raced_exists)
    monkeypatch.setattr(store, "_publish_no_clobber", remember_temporary)
    monkeypatch.setattr(store, "_fsync_directory", observe_fsync)

    assert store.put(b"race target") == identity
    assert flushed[-1] == (target.parent, False)


def test_directory_creation_observer_race_fsyncs_new_entry_independently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "raw-bytes"
    store = FilesystemContentAddressedByteStore(root)
    real_mkdir = Path.mkdir
    raced = False
    flushed: list[Path] = []

    def raced_mkdir(
        path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
    ) -> None:
        nonlocal raced
        if path == root and not raced:
            raced = True
            real_mkdir(path, mode=mode, parents=parents, exist_ok=exist_ok)
            raise FileExistsError
        real_mkdir(path, mode=mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "mkdir", raced_mkdir)
    monkeypatch.setattr(store, "_fsync_directory", flushed.append)

    store.put(b"directory observer race")

    assert raced
    assert tmp_path in flushed
    assert root in flushed


def test_complete_directory_chain_observer_race_fsyncs_every_ancestor_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "raw-bytes"
    store = FilesystemContentAddressedByteStore(root)
    content = b"complete observer chain"
    identity = ContentIdentity.from_bytes(content)
    prefix = root / "sha256"
    shard = prefix / identity.content_hash.digest[:2]
    real_exists = Path.exists
    raced = False
    flushed: list[Path] = []

    def full_chain_appears(path: Path) -> bool:
        nonlocal raced
        if path == shard and not raced:
            raced = True
            shard.mkdir(parents=True)
            return True
        return real_exists(path)

    monkeypatch.setattr(Path, "exists", full_chain_appears)
    monkeypatch.setattr(store, "_fsync_directory", flushed.append)

    assert store.put(content) == identity

    assert raced
    assert {root.parent, root, prefix, shard}.issubset(set(flushed))


def test_successful_temporary_unlink_is_followed_by_directory_fsync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")
    temporary: list[Path] = []
    observations: list[tuple[Path, bool]] = []
    original_publish = store._publish_no_clobber

    def remember_temporary(temporary_path: Path, target: Path, identity: ContentIdentity) -> None:
        temporary.append(temporary_path)
        original_publish(temporary_path, target, identity)

    def observe_fsync(directory: Path) -> None:
        observations.append((directory, temporary[0].exists() if temporary else False))

    monkeypatch.setattr(store, "_publish_no_clobber", remember_temporary)
    monkeypatch.setattr(store, "_fsync_directory", observe_fsync)

    identity = store.put(b"durable cleanup")

    assert observations[-1] == (store._path_for(identity).parent, False)


def test_filesystem_store_fails_closed_when_hard_links_are_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemContentAddressedByteStore(tmp_path / "raw-bytes")

    def unsupported_link(source: Path, destination: Path) -> None:
        del source, destination
        raise OSError(errno.EOPNOTSUPP, "hard links unavailable")

    monkeypatch.setattr("ai_trading_lab.adapters.storage.filesystem.os.link", unsupported_link)

    with pytest.raises(RuntimeError, match="hard-link support"):
        store.put(b"fixture")

    assert not store._path_for(ContentIdentity.from_bytes(b"fixture")).exists()


def test_filesystem_store_requires_a_path_directory_root(tmp_path: Path) -> None:
    file_path = tmp_path / "not-a-directory"
    file_path.write_bytes(b"fixture")

    with pytest.raises(TypeError, match=r"pathlib\.Path"):
        FilesystemContentAddressedByteStore(cast(Any, str(tmp_path)))
    with pytest.raises(ValueError, match="directory"):
        FilesystemContentAddressedByteStore(file_path)
