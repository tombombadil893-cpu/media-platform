"""Linux dirfd-relative storage. Workers never create or silently re-enrol a root."""

import errno
import fcntl
import hashlib
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from media_platform.config import Settings
from media_platform.models import StorageRoot


class DownloadError(Exception):
    def __init__(self, code: str, retryable: bool = False):
        super().__init__(code)
        self.code, self.retryable = code, retryable


def storage_error(error: OSError) -> DownloadError:
    return DownloadError(
        {
            errno.ENOSPC: "disk_full",
            errno.EDQUOT: "disk_quota",
            errno.EROFS: "storage_read_only",
        }.get(error.errno or 0, "storage_unavailable")
    )


def open_directory(path: Path) -> int:
    if not path.is_absolute() or ".." in path.parts:
        raise DownloadError("invalid_storage_path")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            child = os.open(component, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def safe_name(name: str) -> None:
    if not name or name in {".", ".."} or "/" in name or "\\" in name or "\0" in name:
        raise DownloadError("invalid_storage_name")


def open_file(root_fd: int, name: str, flags: int = os.O_RDONLY) -> int:
    safe_name(name)
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=root_fd)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        os.close(fd)
        raise DownloadError("unsafe_storage_file")
    return fd


def write_all(fd: int, data: bytes) -> None:
    remaining = memoryview(data)
    while remaining:
        count = os.write(fd, remaining)
        if count <= 0:
            raise DownloadError("storage_write_failed")
        remaining = remaining[count:]


def hash_file(fd: int) -> str:
    os.lseek(fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    while chunk := os.read(fd, 1024 * 1024):
        digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def file_lock(root_fd: int, name: str) -> Iterator[None]:
    fd = open_file(root_fd, name, os.O_RDWR | os.O_CREAT)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DownloadError("transfer_busy", True) from None
        yield
    finally:
        os.close(fd)


class Storage:
    def __init__(self, settings: Settings):
        self.settings = settings

    def path(self, kind: str) -> Path:
        return (
            self.settings.download_staging_dir
            if kind == "staging"
            else self.settings.download_library_dir
        )

    @contextmanager
    def root(self, row: StorageRoot) -> Iterator[int]:
        if row.path != str(self.path(row.kind)):
            raise DownloadError("storage_configuration_changed")
        try:
            fd = open_directory(Path(row.path))
            try:
                info = os.fstat(fd)
                if (str(os.fstatvfs(fd).f_fsid), info.st_ino) != (row.filesystem_id, row.inode):
                    raise DownloadError("storage_identity_changed")
                if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                    raise DownloadError("unsafe_storage_root")
                marker = open_file(fd, ".media-platform-root")
                try:
                    if os.read(marker, 128).decode("ascii") != row.marker:
                        raise DownloadError("storage_identity_changed")
                finally:
                    os.close(marker)
                yield fd
            finally:
                os.close(fd)
        except OSError as error:
            raise storage_error(error) from None

    def enrol(self, kind: str, marker: str) -> tuple[str, int]:
        path = self.path(kind)
        # This explicit administration operation creates only the requested final directory.
        parent = open_directory(path.parent)
        try:
            try:
                os.mkdir(path.name, 0o700, dir_fd=parent)
                os.fsync(parent)
            except FileExistsError:
                pass
        finally:
            os.close(parent)
        fd = open_directory(path)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise DownloadError("unsafe_storage_root")
            contents = os.listdir(fd)
            if contents:
                # Resume an interrupted enrollment only with the exact pre-recorded marker.
                if contents != [".media-platform-root"]:
                    raise DownloadError("storage_root_not_empty")
                file = open_file(fd, ".media-platform-root")
                try:
                    if os.read(file, 128).decode("ascii") != marker:
                        raise DownloadError("storage_root_not_empty")
                finally:
                    os.close(file)
            else:
                file = open_file(fd, ".media-platform-root", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
                try:
                    write_all(file, marker.encode("ascii"))
                    os.fsync(file)
                finally:
                    os.close(file)
                os.fsync(fd)
            return str(os.fstatvfs(fd).f_fsid), info.st_ino
        finally:
            os.close(fd)

    def secret_write(self, root: StorageRoot, name: str, value: str) -> str:
        payload = value.encode("ascii")
        with self.root(root) as fd:
            file = open_file(fd, name, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
            try:
                write_all(file, payload)
                os.fsync(file)
            finally:
                os.close(file)
            os.fsync(fd)
        return hashlib.sha256(payload).hexdigest()

    def secret_read(
        self, root: StorageRoot, name: str, expected: str, max_bytes: int = 8192
    ) -> str:
        with self.root(root) as fd:
            file = open_file(fd, name)
            try:
                with os.fdopen(os.dup(file), "rb") as source:
                    value = source.read(max_bytes + 1)
            finally:
                os.close(file)
        if len(value) > max_bytes or hashlib.sha256(value).hexdigest() != expected:
            raise DownloadError("resource_secret_changed")
        return value.decode("ascii")
