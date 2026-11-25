"""Read-only Linux inventory; omits hostnames, addresses, disk serials and credentials."""

import argparse
import datetime as dt
import json
import platform
import subprocess
from pathlib import Path


def command(*args):
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=15, check=False
        )
        return {
            "exit_code": result.returncode,
            "stdout": result.stdout.strip(),
            "stderr": result.stderr.strip(),
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"unavailable": type(exc).__name__}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if platform.system() != "Linux":
        parser.error("Run this inventory inside Linux")
    kernel = platform.release()
    result = {
        "observed_at_utc": dt.datetime.now(dt.UTC).isoformat(),
        "kernel": kernel,
        "is_wsl": "microsoft" in kernel.lower(),
        "os_release": platform.freedesktop_os_release(),
        "cpu": command("lscpu", "--json"),
        "memory": command("free", "--bytes"),
        "block_devices": command(
            "lsblk",
            "--json",
            "--bytes",
            "-o",
            "NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,ROTA,MODEL",
        ),
        "pci_devices": command("lspci", "-nn"),
        "systemd_pid1": command("ps", "-p", "1", "-o", "comm="),
        "systemd_health": command("systemctl", "is-system-running"),
        "failed_units": command("systemctl", "--failed", "--no-legend", "--no-pager"),
        "native_packages": command(
            "dpkg-query",
            "-W",
            "python3",
            "python3-libtorrent",
            "postgresql",
            "postgresql-18",
            "ffmpeg",
            "systemd",
        ),
        "limitations": "Read-only inventory does not test disk health, RAID cache/battery, reboot recovery, firmware compatibility, or playback performance.",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Inventory saved to {args.output}; WSL={result['is_wsl']}")


if __name__ == "__main__":
    main()
