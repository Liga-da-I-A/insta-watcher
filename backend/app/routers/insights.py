"""Insights API. Reads only the tables the insights sync fills, so it never calls Meta."""

import asyncio
import logging
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import String, func, select

from app.api_models import (
    ActivityHour,
    Commenter,
    InsightsActivityOut,
    InsightsOut,
    InsightsSyncStarted,
    KeywordCount,
)
from app.db import utcnow
from app.errors import ApiError
from app.insights import (
    sync_insights,
)
from app.models import (
    Account,
    AccountStatus,
    Delivery,
    InsightComment,
)
from app.queries import insights_view
from app.routers.admin import MetaDep, _aware, require_admin
from app.routers.public import SessionFactoryDep, SettingsDep

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/insights", dependencies=[Depends(require_admin)])

TOP_COMMENTERS = 15
TOP_KEYWORDS = 15


def _running(request: Request) -> bool:
    lock: asyncio.Lock | None = getattr(request.app.state, "insights_lock", None)
    return bool(lock and lock.locked())


@router.get("")
async def insights(
    request: Request, settings: SettingsDep, session_factory: SessionFactoryDep
) -> InsightsOut:
    """Everything the insights page shows, from the last sync. Filters run in the page."""
    return await insights_view(session_factory, settings, running=_running(request))


@router.get("/activity")
async def activity(
    session_factory: SessionFactoryDep,
    since: datetime | None = None,
    until: datetime | None = None,
) -> InsightsActivityOut:
    """When people comment and who comes back, in a time range. Owner's comments excluded."""
    start = _aware(since, "since") or utcnow() - timedelta(days=30)
    end = _aware(until, "until") or utcnow()
    if end <= start:
        raise ApiError(422, "until must be after since")
    in_range = (InsightComment.commented_at >= start, InsightComment.commented_at < end)
    hour = func.substr(InsightComment.commented_at, 1, 13, type_=String())
    async with session_factory() as session:
        hours = (
            await session.execute(
                select(hour, func.count()).where(*in_range).group_by(hour).order_by(hour)
            )
        ).all()
        total = (
            await session.execute(select(func.count()).select_from(InsightComment).where(*in_range))
        ).scalar_one()
        people = (
            await session.execute(
                select(
                    InsightComment.author_id,
                    func.max(InsightComment.username),
                    func.count(),
                    func.count(func.distinct(InsightComment.media_id)),
                    func.max(InsightComment.commented_at),
                )
                .where(*in_range, InsightComment.author_id.is_not(None))
                .group_by(InsightComment.author_id)
                .order_by(func.count().desc())
            )
        ).all()
        keyword_rows = (
            await session.execute(
                select(Delivery.matched_keyword, func.count())
                .where(
                    Delivery.created_at >= start,
                    Delivery.created_at < end,
                    Delivery.matched_keyword.is_not(None),
                )
                .group_by(Delivery.matched_keyword)
                .order_by(func.count().desc())
                .limit(TOP_KEYWORDS)
            )
        ).all()
    return InsightsActivityOut(
        hours=[
            ActivityHour(hour=datetime.fromisoformat(f"{h}:00:00+00:00"), count=n) for h, n in hours
        ],
        total_comments=total,
        unique_commenters=len(people),
        returning_commenters=sum(1 for p in people if p[3] >= 2),
        top_commenters=[
            Commenter(
                username=name,
                comments=n,
                posts=posts,
                last_at=datetime.fromisoformat(last.replace("Z", "+00:00"))
                if isinstance(last, str)
                else last,
            )
            for _, name, n, posts, last in people[:TOP_COMMENTERS]
            if name
        ],
        keywords=[KeywordCount(keyword=k, count=n) for k, n in keyword_rows],
    )


@router.post("/sync", status_code=202)
async def start_sync(
    request: Request, settings: SettingsDep, session_factory: SessionFactoryDep, meta: MetaDep
) -> InsightsSyncStarted:
    """Start a sync now, in the background. It can take a few minutes on the first runs."""
    async with session_factory() as session:
        account = await session.get(Account, 1)
    if account is None or account.status != AccountStatus.ACTIVE:
        raise ApiError(409, "no active account: store a valid token first")
    lock: asyncio.Lock = request.app.state.insights_lock
    if lock.locked():
        return InsightsSyncStarted(started=False)

    async def run() -> None:
        async with lock:
            try:
                await sync_insights(session_factory, settings, meta)
            except Exception:
                logger.exception("insights sync started from the dashboard failed")

    request.app.state.insights_task = asyncio.create_task(run(), name="insights-sync")
    # Let the task take the lock before answering, so a quick second click sees it running.
    await asyncio.sleep(0)
    return InsightsSyncStarted(started=True)
