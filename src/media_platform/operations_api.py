import uuid
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query
from sqlalchemy import select

from media_platform.errors import AppError
from media_platform.models import Job, LibraryScan
from media_platform.operations import Operations
from media_platform.schedule import status
from media_platform.security import Principal


def scan_state(scan: LibraryScan, job: Job | None) -> tuple[str, str | None]:
    if scan.state != "completed" and job and job.state in {"failed", "cancelled"}:
        return job.state, scan.error_code or job.error_code
    return scan.state, scan.error_code


def add_operations_routes(app: FastAPI, operations: Operations, admin: Callable[..., Any]) -> None:
    Admin = Annotated[Principal, Depends(admin)]
    prefix = "/api/v1/operations"

    @app.get(prefix + "/downloads")
    async def configuration(current: Admin) -> Any:
        return status(operations.settings.download_operations)

    @app.get(prefix + "/storage")
    async def storage(current: Admin) -> Any:
        return await operations.storage_status()

    @app.post(prefix + "/scans", status_code=202)
    async def request_scan(current: Admin) -> Any:
        scan = await operations.request_scan(current.user.id)
        return {"id": scan.id, "job_id": scan.job_id, "state": scan.state}

    @app.get(prefix + "/scans")
    async def scans(current: Admin, limit: Annotated[int, Query(ge=1, le=100)] = 20) -> Any:
        async with operations.db.sessions() as session:
            rows = (
                await session.execute(
                    select(LibraryScan, Job)
                    .outerjoin(Job, Job.id == LibraryScan.job_id)
                    .order_by(LibraryScan.created_at.desc())
                    .limit(limit)
                )
            ).all()
            return [
                {
                    "id": s.id,
                    "state": scan_state(s, job)[0],
                    "created_at": s.created_at,
                    "finished_at": s.finished_at,
                    "error_code": scan_state(s, job)[1],
                    "counts": s.summary.get("counts", {}),
                }
                for s, job in rows
            ]

    @app.get(prefix + "/scans/{scan_id}")
    async def scan(scan_id: uuid.UUID, current: Admin) -> Any:
        async with operations.db.sessions() as session:
            row = await session.get(LibraryScan, scan_id)
            if row is None:
                raise AppError(404, "not_found", "Scan not found.")
            job = await session.get(Job, row.job_id)
            return {
                "id": row.id,
                "state": scan_state(row, job)[0],
                "job_state": job.state if job else None,
                "created_at": row.created_at,
                "started_at": row.started_at,
                "finished_at": row.finished_at,
                "error_code": scan_state(row, job)[1],
                "summary": row.summary,
            }
