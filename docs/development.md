# Windows and WSL development

The project uses the dedicated `MediaPlatform-Dev` WSL 2 distribution, running Ubuntu 26.04.1 LTS. The default Linux user in this distribution is `media-dev`, a non-administrative account with password login locked. Windows can enter the distribution as root for package management. Docker Desktop remains a separate, untouched environment.

## Open the environment

From PowerShell:

```powershell
wsl.exe -d MediaPlatform-Dev -u media-dev
```

Use an explicit distribution name for every command. `wsl` alone still selects the existing Docker Desktop default. Do not run `wsl --shutdown`; it would stop unrelated distributions.

The repository remains at `C:\Users\tombo\Documents\ChatGPT\Media Server`. Linux tools can read it at `/mnt/c/Users/tombo/Documents/ChatGPT/Media Server`. Use Windows Git for this checkout. Keep virtual environments, databases and generated media on ext4 inside WSL, because cross-filesystem permissions and performance differ. [Microsoft filesystem guidance](https://learn.microsoft.com/en-us/windows/wsl/filesystems)

Current runtime locations:

| Purpose | Linux path |
|---|---|
| Preflight virtual environment | `/home/media-dev/.venvs/media-platform-preflight` |
| Foundation development environment | `/home/media-dev/.venvs/media-platform` |
| Installed application | `/opt/media-platform/current` |
| Isolated foundation database tests | `/home/media-dev/media-platform-tests/run-*` |
| Generated preflight runs | `/home/media-dev/media-platform-preflight/run-*` |
| Native PostgreSQL development cluster | `/var/lib/postgresql/18/main` |

The WSL virtual disk's apparent free capacity is not physical free space on C:. Capacity checks must account for both. Windows sleep and WSL shutdown interrupt development services; this environment is not the household's always-on server.

## Installed dependencies

Ubuntu packages: `python3-venv`, `python3-pip`, `python3-libtorrent`, `postgresql`, `ffmpeg`, and `ca-certificates`, plus their dependencies. The observed native versions are recorded in [restart evidence](evidence/wsl-restart.json).

The preflight virtual environment uses `--system-site-packages` to load Ubuntu's Python 3.14 libtorrent binding. Its [local package pins](../tools/preflight/requirements.lock) and [complete visible Python package inventory](evidence/python-environment.json) describe the tested environment; the pins alone do not include the Ubuntu-provided packages. This is a compatibility environment, not the application's dependency lock. Milestone 1.2 uses isolated environments without system-site-packages and separate [runtime](../requirements.lock) and [development](../requirements-dev.lock) locks. Milestone 1.7 loads only Ubuntu's verified ABI-matched libtorrent extension into isolated transfer processes, without enabling system-site-packages. The installer validates binding version 2.0.12.0; the original foundation itself starts no torrent engine.

SQLAlchemy needs the `asyncio` extra, which supplies `greenlet`. The compatibility probe verifies this with a real asynchronous PostgreSQL query.

APT initially stalled against the image's HTTP mirror addresses. The dedicated distribution now uses HTTPS for the same official Ubuntu archive and security hosts, preserving signature verification. The original source definition is backed up as `/etc/apt/sources.list.d/ubuntu.sources.pre-media-platform`.

## Reproduce the compatibility check

Run inside the Ubuntu shell as `media-dev`:

```bash
python3 -m venv --system-site-packages /home/media-dev/.venvs/media-platform-preflight
/home/media-dev/.venvs/media-platform-preflight/bin/python -m pip install --only-binary=:all: -r '/mnt/c/Users/tombo/Documents/ChatGPT/Media Server/tools/preflight/requirements.lock'
/home/media-dev/.venvs/media-platform-preflight/bin/python '/mnt/c/Users/tombo/Documents/ChatGPT/Media Server/tools/preflight/check_linux.py' --workdir /home/media-dev/media-platform-preflight --output '/mnt/c/Users/tombo/Documents/ChatGPT/Media Server/.local/linux-preflight.json'
```

The probe uses an in-process ASGI request, generates original test media, checks container/streams and decoding, creates private trackerless torrent metadata without a peer session, and starts a separate temporary PostgreSQL cluster. The temporary database accepts only local peer authentication through a private socket directory, has no TCP listener, and stops in the probe's cleanup path.

Each run keeps its files in a new private directory for inspection. Failed runs are retained for diagnosis. No library media is touched. Do not treat language tags on the generated tones as proof of spoken language.

The installed system PostgreSQL cluster starts through systemd and listens on `127.0.0.1:5432`. Milestone 1.2 adds the `media_platform` database owned by the unprivileged `media-platform` role, accessed through local peer authentication. The [foundation guide](foundation.md) covers installation, services, accounts and isolated tests. WSL systemd support enables native service checks, but production boot and physical storage recovery remain separate acceptance tests. [Microsoft systemd guidance](https://learn.microsoft.com/en-us/windows/wsl/systemd)

The live Milestone 1.8 run also confirmed that enabled systemd units alone do not keep this WSL distribution alive when its host session becomes idle. Keep a `wsl.exe -d MediaPlatform-Dev` shell open during sustained development downloads, or use an explicitly bounded host keepalive for a test session. Do not globally shut down WSL or change another distribution. This development limitation is separate from native Ubuntu service startup on the future physical server.

## Provider probes

From PowerShell in the repository:

```powershell
python tools/preflight/probe_providers.py --live --output .local/provider-probe.json
```

Without `--live`, the script refuses all external requests. It makes at most three fixed public documentation/metadata requests per invocation and never retrieves media, torrents or credentials. Use `--only kitsu_catalogue` to recheck only Kitsu. A nonzero exit reports a failed request; the JSON report preserves the outcome.

Keep routine live checks opt-in and infrequent. Source permissions and attribution are tracked separately in [provider assessment](providers.md).

## Inventory the production server later

Copy the read-only `tools/preflight/inventory_linux.py` script to the Ubuntu server and run:

```bash
python3 inventory_linux.py --output server-inventory.json
```

It records OS, CPU capabilities, memory, disks/mounts, PCI devices where available, and service/package state. It omits hostnames, network addresses, disk serials and credentials. Review paths before sharing the report. Firmware, RAID battery/cache status, actual disk health, backup destination, LAN restrictions and physical reboot recovery still require dedicated checks.
