"""Owned flat torrent workspaces; no source-controlled filesystem names."""

import os
import stat
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from media_platform.models import TorrentTask
from media_platform.storage import DownloadError, open_file, write_all


def data_name(index: int) -> str:
    return f"file-{index:04d}.data"


def allowed_names(task: TorrentTask) -> set[str]:
    return {
        "owner",
        "metadata",
        "resume",
        "resume.new",
        "finished",
        "finished.new",
        "metadata.new",
        f".{task.info_hash}.parts",
    } | {data_name(i) for i in range(task.file_count)}


def atomic_write(fd: int, name: str, data: bytes) -> None:
    temporary = name + ".new"
    file = open_file(fd, temporary, os.O_RDWR | os.O_CREAT)
    try:
        if os.fstat(file).st_nlink != 1:
            raise DownloadError("unsafe_torrent_hardlink")
        os.ftruncate(file, 0)
        write_all(file, data)
        os.fsync(file)
    finally:
        os.close(file)
    # Replacement only targets an owned regular file, if one already exists.
    try:
        previous = open_file(fd, name)
    except FileNotFoundError:
        pass
    else:
        os.close(previous)
    os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
    os.fsync(fd)


@contextmanager
def directory(stage_fd: int, task: TorrentTask, create: bool = False) -> Iterator[int]:
    name = "torrent-" + str(task.transfer_id)
    created = False
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=stage_fd)
            created = True
            os.fsync(stage_fd)
        except FileExistsError:
            pass
    fd = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=stage_fd)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise DownloadError("unsafe_torrent_directory")
        expected = f"{task.transfer_id}:{task.info_hash}:{task.file_index}".encode("ascii")
        # Recover a crash between mkdir and the marker write, but never adopt a
        # nonempty directory whose ownership marker is missing.
        if created or (create and not os.listdir(fd)):
            marker = open_file(fd, "owner", os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                write_all(marker, expected)
                os.fsync(marker)
            finally:
                os.close(marker)
            os.fsync(fd)
        marker = open_file(fd, "owner")
        try:
            if os.read(marker, 256) != expected:
                raise DownloadError("torrent_workspace_changed")
        finally:
            os.close(marker)
        check_files(fd, task)
        yield fd
    finally:
        os.close(fd)


def check_files(fd: int, task: TorrentTask) -> None:
    permitted = allowed_names(task)
    for name in os.listdir(fd):
        if name not in permitted:
            raise DownloadError("unexpected_torrent_file")
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise DownloadError("unsafe_torrent_file")


def clear(stage_fd: int, task: TorrentTask) -> None:
    name = "torrent-" + str(task.transfer_id)
    try:
        probe = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY, dir_fd=stage_fd)
    except FileNotFoundError:
        return
    try:
        info = os.fstat(probe)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise DownloadError("unsafe_torrent_directory")
        empty = not os.listdir(probe)
    finally:
        os.close(probe)
    if not empty:
        try:
            workspace = directory(stage_fd, task)
            fd = workspace.__enter__()
        except FileNotFoundError:
            raise DownloadError("torrent_workspace_changed") from None
        try:
            # Validate the entire directory before deleting any of its owned entries.
            names = os.listdir(fd)
            for entry in names:
                if entry != "owner":
                    os.unlink(entry, dir_fd=fd)
            os.fsync(fd)
            os.unlink("owner", dir_fd=fd)
            os.fsync(fd)
        finally:
            workspace.__exit__(None, None, None)
    # An empty private directory also covers a crash after unlinking the marker.
    os.rmdir(name, dir_fd=stage_fd)
    os.fsync(stage_fd)


def placeholder(transfer_id: uuid.UUID, info_hash: str, index: int, count: int) -> TorrentTask:
    return TorrentTask(
        transfer_id=transfer_id, info_hash=info_hash, file_index=index, file_count=count
    )
