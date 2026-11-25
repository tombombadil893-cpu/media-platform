"""Offline metainfo check only; no media acquisition or network activation."""

import base64
import json
import sys
import tempfile
import time
from pathlib import Path

from media_platform.config import Settings
from media_platform.torrent_engine import native
from media_platform.torrent_meta import decode, encode, parse
from media_platform.torrent_tracker import announce

raw = Path("/home/media-dev/media-platform-research/release.torrent").read_bytes()
meta = parse(base64.b64encode(raw).decode())
lt = native()
with tempfile.TemporaryDirectory(
    prefix="offline-torrent-check-", dir="/home/media-dev"
) as temporary:
    session = lt.session(
        {
            "listen_interfaces": "127.0.0.1:0",
            "enable_dht": False,
            "enable_lsd": False,
            "enable_upnp": False,
            "enable_natpmp": False,
            "enable_incoming_tcp": False,
            "enable_incoming_utp": False,
            "enable_outgoing_tcp": False,
            "enable_outgoing_utp": False,
            "alert_mask": lt.alert.category_t.all_categories,
        }
    )
    params = lt.add_torrent_params()
    params.ti = lt.torrent_info(encode({b"info": decode(raw)[b"info"]}))
    params.save_path = temporary
    params.file_priorities = [4 if i == 6 else 0 for i in range(len(meta.sizes))]
    params.renamed_files = {i: f"file-{i:04d}.data" for i in range(len(meta.sizes))}
    for name in params.renamed_files.values():
        (Path(temporary) / name).touch(mode=0o600)
    params.flags &= ~(
        lt.torrent_flags.auto_managed | lt.torrent_flags.paused | lt.torrent_flags.seed_mode
    )
    params.flags |= (
        lt.torrent_flags.disable_pex | lt.torrent_flags.disable_dht | lt.torrent_flags.disable_lsd
    )
    params.flags |= lt.torrent_flags.upload_mode  # Diagnostic never requests media pieces.
    handle = session.add_torrent(params)
    handle.force_recheck()
    if "--peer-check" in sys.argv:
        config = Settings(
            torrent_enabled=True,
            torrent_allow_public_peers=True,
            torrent_allow_http_trackers=True,
            torrent_tracker_origins=["http://tr.libria.fun:2710"],
        )
        peers, _ = announce(
            "http://tr.libria.fun:2710/announce",
            meta.info_hash,
            b"-MP0700-012345678901",
            49152,
            0,
            0,
            sum(meta.sizes),
            config,
            "stopped",
        )
        session.apply_settings({"enable_outgoing_tcp": True})
        for peer in peers:
            handle.connect_peer(peer)
    for i in range(6):
        time.sleep(1)
        s = handle.status()
        print(
            json.dumps(
                {
                    "state": str(s.state),
                    "paused": s.paused,
                    "error": s.errc.value(),
                    "wanted": s.total_wanted,
                    "peers": s.num_peers,
                    "payload_downloaded": s.total_payload_download,
                    "alerts": [
                        {
                            "type": type(a).__name__,
                            "what": a.what(),
                            "error": a.error.message() if hasattr(a, "error") else None,
                        }
                        for a in session.pop_alerts()
                        if type(a).__name__
                        not in {"log_alert", "torrent_log_alert", "peer_log_alert"}
                    ],
                }
            ),
            flush=True,
        )
        assert s.total_payload_download == 0
    handle.pause()
    session.pause()
    session.remove_torrent(handle)
    handle = session = None
