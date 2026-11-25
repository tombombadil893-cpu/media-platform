"""One isolated native session per selected file; discovery and implicit seeding are disabled."""

import importlib.util
import os
import secrets
import sysconfig
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from media_platform.config import Settings
from media_platform.models import TorrentTask
from media_platform.schedule import allowed, limits
from media_platform.storage import DownloadError, open_file
from media_platform.torrent_meta import Metainfo, decode, encode, peer_allowed
from media_platform.torrent_storage import atomic_write, check_files, data_name


@lru_cache(maxsize=1)
def native() -> Any:
    # Load only Ubuntu's ABI-matched extension, not its entire Python package directory.
    path = Path("/usr/lib/python3/dist-packages") / (
        "libtorrent" + sysconfig.get_config_var("EXT_SUFFIX")
    )
    spec = importlib.util.spec_from_file_location("libtorrent", path)
    if spec is None or spec.loader is None:
        raise DownloadError("native_torrent_unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if module.__version__ != "2.0.12.0":
        raise DownloadError("native_torrent_version_unverified")
    return module


class Engine:
    def __init__(self, fd: int, task: TorrentTask, meta: Metainfo, settings: Settings):
        self.fd, self.task, self.meta, self.settings = fd, task, meta, settings
        self.peer_id = b"-MP0600-" + secrets.token_hex(6).encode("ascii")
        self.ready = threading.Event()
        self.finished = threading.Event()
        self.activate = threading.Event()
        self.deferred = threading.Event()
        self.stop = threading.Event()
        self.remove = threading.Event()
        self.exited = threading.Event()
        self.mutex = threading.Lock()
        self.peers: set[tuple[str, int]] = set()
        self.progress = {
            "bytes": 0,
            "speed": 0,
            "uploaded": 0,
            "resumed": 0,
            "hash_failures": 0,
            "port": 0,
        }
        self.error: str | None = None
        self.thread = threading.Thread(
            target=self.run, name="torrent-completion-guard", daemon=True
        )

    def start(self) -> None:
        self.thread.start()

    def add_peers(self, peers: list[tuple[str, int]]) -> None:
        with self.mutex:
            for peer in peers:
                if peer_allowed(*peer, self.settings) and len(self.peers) < 200:
                    self.peers.add(peer)

    def snapshot(self) -> dict[str, int]:
        if self.error:
            raise DownloadError(
                self.error, self.error in {"torrent_engine_failed", "torrent_disk_error"}
            )
        with self.mutex:
            return dict(self.progress)

    def close(self, imported: bool = False) -> None:
        if imported:
            self.remove.set()
        self.stop.set()
        self.thread.join(timeout=15)
        if not self.exited.is_set():
            # The caller must not touch engine-owned files while native I/O is still live.
            raise DownloadError("torrent_engine_shutdown_timeout", True)

    def run(self) -> None:
        session = handle = None
        try:
            lt = native()
            check_files(self.fd, self.task)
            for name in [data_name(i) for i in range(self.task.file_count)] + [
                f".{self.task.info_hash}.parts"
            ]:
                file = open_file(self.fd, name, os.O_CREAT | os.O_RDWR)
                os.close(file)
            ti = lt.torrent_info(encode({b"info": decode(self.meta.raw)[b"info"]}))
            if str(ti.info_hash()) != self.task.info_hash:
                raise DownloadError("native_torrent_identity_mismatch")
            session = lt.session(
                {
                    "enable_dht": False,
                    "enable_lsd": False,
                    "enable_upnp": False,
                    "enable_natpmp": False,
                    "listen_interfaces": "127.0.0.1:0",
                    "enable_incoming_tcp": False,
                    "enable_incoming_utp": False,
                    "enable_outgoing_utp": False,
                    "enable_outgoing_tcp": False,
                    "alert_mask": lt.alert.category_t.all_categories,
                    "allow_multiple_connections_per_ip": True,
                    "user_agent": "MediaPlatform/0.6",
                    "download_rate_limit": self.settings.torrent_download_limit,
                    "connections_limit": 40,
                    "active_downloads": 1,
                    "active_seeds": 0,
                }
            )
            session.set_peer_id(lt.sha1_hash(self.peer_id))
            # Apply the same bandwidth budget to loopback/LAN peers as public peers.
            classes = lt.ip_filter()
            classes.add_rule("0.0.0.0", "255.255.255.255", 1 << lt.session.global_peer_class_id)
            classes.add_rule(
                "::",
                "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
                1 << lt.session.global_peer_class_id,
            )
            session.set_peer_class_filter(classes)
            params = lt.add_torrent_params()
            params.ti, params.save_path = ti, f"/proc/self/fd/{self.fd}"
            params.file_priorities = [
                4 if i == self.task.file_index else 0 for i in range(self.task.file_count)
            ]
            params.renamed_files = {i: data_name(i) for i in range(self.task.file_count)}
            params.flags &= ~(
                lt.torrent_flags.auto_managed | lt.torrent_flags.paused | lt.torrent_flags.seed_mode
            )
            params.flags |= (
                lt.torrent_flags.disable_pex
                | lt.torrent_flags.disable_dht
                | lt.torrent_flags.disable_lsd
            )
            handle = session.add_torrent(params)
            # Every restart rechecks local pieces with networking disabled. Resume files are
            # recovery receipts, never authority to skip hashing or choose paths/peers.
            handle.force_recheck()
            checked, pausing, paused, flush_requested = False, False, False, False
            active, last_resume, last_connect = False, time.monotonic(), 0.0
            peers_filter = lt.ip_filter()
            peers_filter.add_rule("0.0.0.0", "255.255.255.255", 1)
            peers_filter.add_rule("::", "ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", 1)
            known: set[tuple[str, int]] = set()
            applied_limits = None
            session.set_ip_filter(peers_filter)
            while not self.stop.is_set():
                alerts = session.pop_alerts()
                status = handle.status()
                if checked and status.is_finished and not pausing:
                    # This guard is independent of DB/network requests in the runner thread.
                    handle.pause()
                    session.pause()
                    pausing = True
                for alert in alerts:
                    if alert.what() == "session_error":
                        # This binding exposes session_error_alert as a base alert.
                        # In particular, a denied netlink socket must not become a silent stall.
                        raise DownloadError("torrent_network_initialization_failed")
                    if isinstance(alert, lt.torrent_checked_alert):
                        checked = True
                        with self.mutex:
                            self.progress["resumed"] = int(handle.status().total_wanted_done)
                        self.ready.set()
                    elif isinstance(alert, lt.torrent_finished_alert) and not pausing:
                        handle.pause()
                        session.pause()
                        pausing = True
                    elif isinstance(alert, lt.torrent_paused_alert):
                        paused = True
                    elif isinstance(alert, lt.hash_failed_alert):
                        with self.mutex:
                            self.progress["hash_failures"] += 1
                    elif isinstance(alert, (lt.file_error_alert, lt.torrent_error_alert)):
                        raise DownloadError("torrent_disk_error")
                    elif isinstance(alert, lt.save_resume_data_alert):
                        atomic_write(
                            self.fd, "resume", bytes(lt.write_resume_data_buf(alert.params))
                        )
                        if pausing and paused and flush_requested:
                            self.finished.set()
                    elif isinstance(alert, lt.save_resume_data_failed_alert) and pausing:
                        raise DownloadError("torrent_resume_write_failed")
                if pausing and paused and not flush_requested:
                    handle.save_resume_data(lt.torrent_handle.flush_disk_cache)
                    flush_requested = True
                if not pausing:
                    if not allowed(self.settings.download_operations):
                        handle.pause()
                        session.pause()
                        self.deferred.set()
                        break
                    down, up = limits(self.settings.download_operations)
                    caps = [v for v in (down, self.settings.torrent_download_limit) if v]
                    current_limits = (min(caps) if caps else 0, up)
                    if current_limits != applied_limits:
                        handle.set_download_limit(current_limits[0])
                        handle.set_upload_limit(current_limits[1])
                        session.apply_settings(
                            {
                                "download_rate_limit": current_limits[0],
                                "upload_rate_limit": current_limits[1],
                            }
                        )
                        applied_limits = current_limits
                if checked and self.activate.is_set() and not pausing and not active:
                    # Recheck status in the same thread before enabling any networking.
                    if handle.status().is_finished:
                        continue
                    session.apply_settings({"enable_outgoing_tcp": True})
                    active = True
                with self.mutex:
                    peers = set(self.peers)
                    self.progress.update(
                        bytes=int(status.total_wanted_done),
                        speed=int(status.download_payload_rate),
                        uploaded=int(status.total_payload_upload),
                        port=int(session.listen_port()),
                    )
                if active and not pausing and time.monotonic() - last_connect >= 2:
                    for host, port in peers:
                        if (host, port) not in known:
                            peers_filter.add_rule(host, host, 0)
                            known.add((host, port))
                    session.set_ip_filter(peers_filter)
                    for peer in peers:
                        handle.connect_peer(peer)
                    last_connect = time.monotonic()
                if checked and not pausing and time.monotonic() - last_resume >= 2:
                    handle.save_resume_data(lt.torrent_handle.flush_disk_cache)
                    last_resume = time.monotonic()
                time.sleep(0.05)
        except Exception as error:
            self.error = error.code if isinstance(error, DownloadError) else "torrent_engine_failed"
        finally:
            if handle is not None and session is not None:
                try:
                    handle.pause()
                    session.pause()
                    handle.save_resume_data(lt.torrent_handle.flush_disk_cache)
                    end = time.monotonic() + 5
                    while time.monotonic() < end:
                        saved = False
                        for alert in session.pop_alerts():
                            if isinstance(alert, lt.save_resume_data_alert):
                                atomic_write(
                                    self.fd, "resume", bytes(lt.write_resume_data_buf(alert.params))
                                )
                                saved = True
                        if saved:
                            break
                        time.sleep(0.05)
                    if self.remove.is_set():
                        session.remove_torrent(handle)  # Deliberately no delete_files flag.
                        end = time.monotonic() + 5
                        while time.monotonic() < end and handle.in_session():
                            time.sleep(0.05)
                except Exception:
                    self.error = self.error or "torrent_engine_shutdown_failed"
            handle = None
            session = None  # Destruction joins libtorrent's threads before workspace cleanup.
            self.exited.set()
