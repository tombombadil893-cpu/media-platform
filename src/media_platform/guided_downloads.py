"""Paginated history and reviewed transfer controls for guided chat."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from media_platform.catalogue import conflict
from media_platform.download_schemas import TransferAction
from media_platform.errors import AppError
from media_platform.models import (
    CatalogueEpisode,
    CataloguePart,
    CatalogueTitle,
    DownloadPlan,
    Job,
    TelegramBinding,
    Transfer,
)
from media_platform.security import Principal

if TYPE_CHECKING:
    from media_platform.guided_chat import GuidedChat


class GuidedDownloads:
    def __init__(self, guided: GuidedChat):
        self.guided = guided

    async def screen(
        self,
        session: AsyncSession,
        binding: TelegramBinding,
        current: Principal,
        action: dict[str, Any],
    ) -> tuple[str, list[tuple[str, dict[str, Any]]], int]:
        op, offset = action["op"], action.get("offset", 0)
        query = (
            select(Transfer, CatalogueTitle.name, CataloguePart, CatalogueEpisode)
            .join(DownloadPlan, Transfer.plan_id == DownloadPlan.id)
            .join(CatalogueEpisode, DownloadPlan.episode_id == CatalogueEpisode.id)
            .join(CataloguePart, CatalogueEpisode.part_id == CataloguePart.id)
            .join(CatalogueTitle, CatalogueEpisode.title_id == CatalogueTitle.id)
            .outerjoin(Job, Job.id == Transfer.job_id)
            .where(Transfer.profile_id == binding.profile_id)
        )
        options: list[tuple[str, dict[str, Any]]] = []
        if op == "downloads":
            if action.get("filter"):
                query = (
                    query.where(
                        or_(
                            Transfer.state == "failed",
                            (Job.state == "failed")
                            & Transfer.state.notin_(["completed", "cancelled", "paused"]),
                        )
                    )
                    if action["filter"] == "failed"
                    else query.where(Transfer.state == action["filter"])
                )
            rows = list(
                (
                    await session.execute(
                        query.order_by(Transfer.created_at.desc(), Transfer.id)
                        .offset(offset)
                        .limit(7)
                    )
                ).all()
            )
            for row, title, part, episode in rows[:6]:
                options.append(
                    (
                        f"{title[:36]} · S{part.season} E{episode.number} · {row.state}",
                        {"op": "download", "transfer_id": str(row.id)},
                    )
                )
            if offset:
                options.append(("Newer downloads", {**action, "offset": max(0, offset - 6)}))
            if len(rows) > 6:
                options.append(("Older downloads", {**action, "offset": offset + 6}))
            for state in [
                None,
                "completed",
                "failed",
                "paused",
                "cancelled",
                "queued",
                "downloading",
            ]:
                options.append(("Show " + (state or "all"), {"op": "downloads", "filter": state}))
            return (
                "Download history for this profile. Choose a download for progress, errors and controls.",
                options,
                15,
            )
        found = (
            await session.execute(query.where(Transfer.id == uuid.UUID(action["transfer_id"])))
        ).first()
        if not found:
            raise AppError(404, "not_found", "Download not found.")
        row, title, part, episode = found
        view = await self.guided.batches.downloads.view(session, row)
        text = f"{title[:100]} / {part.name[:60]} / episode {episode.number}\n{view.state}; {view.bytes_downloaded}/{view.size_bytes} bytes; version {view.version}.\nCreated {row.created_at.isoformat()}."
        text += f"\nProgress: {100 * view.bytes_downloaded / max(1, view.size_bytes):.1f}%; recorded rate {view.bytes_per_second} bytes/s."
        if view.waiting_for_label:
            text += "\nWaiting for " + view.waiting_for_label + "."
        if view.error_code:
            text += "\nError: " + view.error_code
        if view.job_state:
            text += "\nWorker job: " + view.job_state
        if op in {"download_review", "download_save"}:
            batch = None
            if action.get("batch_id"):
                batch, _, _, _ = await self.guided.batches.owned(
                    session, uuid.UUID(action["batch_id"]), current
                )
                if (
                    batch.profile_id != binding.profile_id
                    or batch.version != action["batch_version"]
                ):
                    raise conflict("batch_review_stale")
            if row.version != action["version"]:
                raise conflict("download_review_stale")
            control = action["control"]
            if op == "download_save":
                result = await self.guided.batches.downloads.action(
                    row.id,
                    TransferAction(action=control, version=row.version),
                    current,
                    existing=session,
                )
                if batch:
                    return await self.guided.screen(
                        session,
                        binding,
                        current,
                        {"op": "batch", "batch_id": str(batch.id)},
                        "download-control",
                    )
                return (
                    f"{title[:100]} / episode {episode.number}: {result.state}; version {result.version}. Library media is preserved.",
                    [("Refresh download", {"op": "download", "transfer_id": str(row.id)})],
                    15,
                )
            return (
                text
                + f"\nReview {control}. This acts on the shared transfer used by any overlapping batches. Cancelling or pausing holds later episodes until resumed or explicitly skipped. Library media and retained partial data are preserved. No change yet.",
                [
                    (f"Confirm {control}", {**action, "op": "download_save"}),
                    ("Back", {"op": "download", "transfer_id": str(row.id)}),
                ],
                2,
            )
        if row.state not in {"completed", "cancelled"}:
            controls = [
                "resume"
                if row.state in {"paused", "failed"} or view.job_state == "failed"
                else "pause",
                "cancel",
            ]
            for control in controls:
                options.append(
                    (
                        control.title(),
                        {
                            "op": "download_review",
                            "transfer_id": str(row.id),
                            "version": row.version,
                            "control": control,
                        },
                    )
                )
        options.extend(
            [
                ("Refresh", {"op": "download", "transfer_id": str(row.id)}),
                ("History", {"op": "downloads"}),
            ]
        )
        return text, options, 15
