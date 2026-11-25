"""Bounded tracker connectivity check using the app transport; fetches no media."""

import json
import secrets
import socket
from urllib.parse import quote_from_bytes

from media_platform.config import load_settings
from media_platform.http_transfer import _connect, network_deadline
from media_platform.storage import DownloadError
from media_platform.torrent_meta import decode, tracker_settings
from media_platform.torrent_tracker import announce

try:
    peers, interval = announce(
        "http://tr.libria.fun:2710/announce",
        "c37c5f78b7194b036d984565902ddfefe3583581",
        b"-MP0700-" + secrets.token_hex(6).encode(),
        49152,
        0,
        0,
        3586798309,
        load_settings(),
        "stopped",
    )
    print(
        json.dumps(
            {"status": "reachable", "permitted_peer_count": len(peers), "interval": interval}
        )
    )
    connected = 0
    for peer in peers[:3]:
        try:
            with socket.create_connection(peer, timeout=2):
                connected += 1
        except OSError:
            pass
    print(
        json.dumps(
            {
                "ipv4_peers": sum(":" not in host for host, port in peers),
                "ipv6_peers": sum(":" in host for host, port in peers),
                "tcp_connected_of_first_three": connected,
            }
        )
    )
except DownloadError as error:
    print(json.dumps({"status": "failed", "code": error.code}))
    settings = load_settings()
    with network_deadline(settings.download_socket_timeout):
        url = (
            "http://tr.libria.fun:2710/announce?info_hash="
            + quote_from_bytes(bytes.fromhex("c37c5f78b7194b036d984565902ddfefe3583581"), safe="")
            + "&peer_id=-MP0700-012345678901&port=49152&uploaded=0&downloaded=0&left=3586798309&compact=1&event=stopped"
        )
        conn, response = _connect(url, tracker_settings(settings), {}, allow_public_http=True)
        try:
            print(
                json.dumps(
                    {
                        "http_status": response.status,
                        "length": response.getheader("Content-Length"),
                        "encoding": response.getheader("Content-Encoding"),
                        "transfer_encoding": response.getheader("Transfer-Encoding"),
                        "type": response.getheader("Content-Type"),
                    }
                )
            )
            body = response.read(262145)
            try:
                value = decode(body)
                print(
                    json.dumps(
                        {
                            "bencode_keys": [k.decode("ascii", "replace") for k in value],
                            "failure": value.get(b"failure reason", b"").decode("ascii", "replace")[
                                :200
                            ],
                        }
                    )
                )
            except Exception:
                print(json.dumps({"bencoded": False, "bytes": len(body)}))
        finally:
            conn.close()
