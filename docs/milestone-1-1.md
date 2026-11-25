# Milestone 1.1 environment and provider validation

As of 23 November 2026, development compatibility checks pass on Ubuntu 26.04.1 LTS under WSL 2. The production server is unavailable, so physical server readiness remains unverified. Provider connectivity is established for AniLiberty documentation/status and one Kitsu metadata request; live acquisition remains disabled pending source permissions.

## Development environment results

| Check | Result |
|---|---|
| Windows host | Windows 11 Pro, Intel Core i5-8350U, 4 cores / 8 threads, approximately 16 GiB RAM |
| Initial WSL state | WSL 2 installed; only Docker Desktop's internal distribution existed |
| Dedicated environment | Installed `MediaPlatform-Dev`, Ubuntu 26.04.1 LTS, WSL 2 |
| Runtime user | `media-dev`, UID 1000, no sudo grant, locked password login |
| Service manager | systemd is PID 1; no failed units observed |
| Python | 3.14.4 |
| PostgreSQL | 18.6; native system service, loopback listener |
| FFmpeg / FFprobe | 8.0.1 |
| Libtorrent | Ubuntu binding 2.0.12.0 |
| Filesystem | Runtime and fixture checks executed on WSL ext4 |
| Targeted restart | Only the new WSL distribution was terminated; PostgreSQL started automatically afterward and answered a local query |
| Existing environment | Docker Desktop was not used or shut down; it remains the default WSL distribution |

Evidence: [development host](evidence/development-host.json), [native compatibility checks](evidence/linux-preflight.json), [targeted restart and native package versions](evidence/wsl-restart.json), and [visible Python package versions](evidence/python-environment.json).

## Compatibility checks that passed

1. FastAPI, Pydantic and HTTPX exchange a validated response through an in-process ASGI transport. No application listener was started.
2. FFmpeg generates a three-second original H.264/AAC Matroska fixture. FFprobe identifies two separately tagged audio streams and a separate subtitle stream; FFmpeg decodes the video and both audio streams without errors.
3. Libtorrent creates and reads private trackerless torrent metadata with the correct file size. No torrent session, peers, upload or download was started.
4. Two PostgreSQL connections claim different rows using `FOR UPDATE SKIP LOCKED` while one row remains locked.
5. SQLAlchemy performs an asynchronous query through Psycopg against a real temporary PostgreSQL instance.
6. The temporary PostgreSQL instance shuts down cleanly after the checks.

The first compatibility run exposed SQLAlchemy's missing `greenlet` dependency. `SQLAlchemy[asyncio]` is now explicit. The probe uses HTTPX's ASGI transport rather than Starlette's deprecated HTTPX TestClient path.

These checks establish dependency compatibility. They do not implement or certify download recovery, authentication, DUB detection, storage import logic, or the eventual API.

## Provider results

AniLiberty's OpenAPI and status endpoint returned HTTP 200. The recorded contract lists the expected catalogue, episode, schedule, contributor, torrent and RSS surfaces. It declares bearer security globally even though the observed status request needed no credentials. Other operations need individual validation.

Kitsu returned HTTP 406 for a generic JSON Accept header, then HTTP 200 with its documented `application/vnd.api+json` header. One record supplied title, synopsis and episode-count fields. This is a bounded connectivity check, not catalogue coverage or English-language completeness validation.

The [provider assessment](providers.md) records supported evidence and unresolved terms/access issues for all proposed sources. No credentials were requested or stored. No commercial title's media was acquired.

## Approved torrent policy

Stop uploading at download completion. Verify and import the media, then remove the application-managed torrent task and its temporary metadata without deleting the media. Keep paused recovery information when verification/import fails. Sources requiring post-completion seeding are incompatible. The full rule is in [approved decisions](decisions.md).

## Remaining acceptance work

| Open item | Why it remains open | What can proceed |
|---|---|---|
| Exact Gen8 model, CPUs, disks/controller, GPU and network | Physical server is unavailable | API, database and worker foundation in WSL |
| Ubuntu support for production storage/controller and firmware | WSL does not expose the Gen8 hardware | Linux user-space development and controlled filesystem tests |
| Media roots, real capacity, backup destination | Production storage is not accessible | Configurable path interfaces and test fixtures |
| Physical restart, mount-loss and LAN access validation | Requires the actual server/network | Targeted WSL and controlled failure tests, clearly scoped |
| Metadata reuse/caching and acquisition permissions | Public access alone does not establish intended-use permission | Adapter contracts and synthetic fixtures; keep acquisition disabled |
| TMDB / official MAL credentialed checks | No application credentials configured | Source-independent catalogue and profile foundations |
| SHIZA, AniDUB and AnimeVost supported integration contracts | No verified public automation contract established | Document optional capabilities; do not assume scrape/download support |
| Real release/DUB coverage | Not established by a status endpoint or one metadata record | Curated mapping/policy tests with fixtures |

Development prerequisites are ready for Milestone 1.2 within the already approved Phase 1. Do not close the production or provider acceptance items until their evidence exists. Phase 2 and later still require separate approval.
