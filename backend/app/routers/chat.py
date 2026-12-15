"""Chat API: conversations, flows, settings and the AI test. Reads the chat tables; sending is
the chat worker's job (app.chat_worker)."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import chat_ai
from app.api_models import (
    AiTestIn,
    AiTestOut,
    ChatConfigOut,
    ContactDetail,
    ContactPatch,
    ContactsPage,
    FlowOut,
    ReplyIn,
)
from app.chat import enqueue_outbox, start_human_mode
from app.db import utcnow
from app.errors import ApiError
from app.flows import (
    ChatConfig,
    FlowInput,
    FlowStep,
    active_flows,
    apply_flow,
    clean_tags,
    load_chat_config,
    save_chat_config,
    soft_delete_flow,
)
from app.meta.limits import MESSAGING_WINDOW
from app.models import (
    Account,
    ChatMessage,
    ChatOutbox,
    ChatSource,
    Contact,
    Flow,
    MatchMode,
    OutboxKind,
    OutboxStatus,
)
from app.openrouter import OpenRouterClient, OpenRouterError
from app.queries import chat_usage, contact_detail, contacts_page, find_contact
from app.routers.admin import require_admin
from app.routers.public import SessionFactoryDep, SettingsDep

router = APIRouter(prefix="/api/v1/chat", dependencies=[Depends(require_admin)])


def _wake(request: Request) -> None:
    event: asyncio.Event | None = getattr(request.app.state, "chat_wake", None)
    if event is not None:
        event.set()


# ---- conversations -----------------------------------------------------------------------


@router.get("/contacts")
async def contacts(
    session_factory: SessionFactoryDep,
    search: Annotated[str | None, Query(max_length=64)] = None,
    tag: Annotated[str | None, Query(max_length=32)] = None,
    view: Annotated[str, Query(pattern="^(all|open|human)$")] = "all",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ContactsPage:
    """People who wrote to the account, the most recent conversation first."""
    return await contacts_page(
        session_factory, search=search, tag=tag, view=view, offset=offset, limit=limit
    )


async def _get_contact(session: AsyncSession, contact_id: int) -> Contact:
    contact = await find_contact(session, contact_id)
    if contact is None:
        raise ApiError(404, "contact not found")
    return contact


@router.get("/contacts/{contact_id}")
async def contact(contact_id: int, session_factory: SessionFactoryDep) -> ContactDetail:
    async with session_factory() as session:
        return await contact_detail(session, await _get_contact(session, contact_id))


@router.patch("/contacts/{contact_id}")
async def patch_contact(
    contact_id: int, body: ContactPatch, session_factory: SessionFactoryDep
) -> ContactDetail:
    """Edit the tags, or pause (human: true) and resume (human: false) the automation."""
    async with session_factory() as session, session.begin():
        found = await _get_contact(session, contact_id)
        if body.tags is not None:
            try:
                found.tags = clean_tags(body.tags)
            except ValueError as exc:
                raise ApiError(422, str(exc)) from None
        if body.human is True:
            config = await load_chat_config(session)
            await start_human_mode(session, found, config.handoff_hours, "panel", utcnow())
        elif body.human is False:
            found.human_until, found.human_reason = None, None
    async with session_factory() as session:
        return await contact_detail(session, await _get_contact(session, contact_id))


@router.post("/contacts/{contact_id}/messages", status_code=202)
async def reply(
    contact_id: int, body: ReplyIn, request: Request, session_factory: SessionFactoryDep
) -> ContactDetail:
    """Send a message typed in the panel. It pauses the automation for this person, like a
    reply typed in the Instagram app. Only inside the 24 h window."""
    now = utcnow()
    async with session_factory() as session, session.begin():
        found = await _get_contact(session, contact_id)
        if found.last_inbound_at is None or now - found.last_inbound_at >= MESSAGING_WINDOW:
            raise ApiError(
                409,
                "the 24 h window is closed: Meta only allows a reply after the person writes again",
            )
        config = await load_chat_config(session)
        await start_human_mode(session, found, config.handoff_hours, "panel_reply", now)
        await enqueue_outbox(
            session,
            found,
            OutboxKind.TEXT,
            {"text": body.text.strip(), "source": ChatSource.OWNER},
            f"panel:{found.id}:{now.timestamp()}",
            now,
        )
    _wake(request)
    async with session_factory() as session:
        return await contact_detail(session, await _get_contact(session, contact_id))


@router.delete("/outbox/{outbox_id}", status_code=204)
async def cancel_scheduled(outbox_id: int, session_factory: SessionFactoryDep) -> Response:
    """Cancel one message that has not gone out yet."""
    async with session_factory() as session, session.begin():
        row = await session.get(ChatOutbox, outbox_id)
        if row is None:
            raise ApiError(404, "message not found")
        if row.status != OutboxStatus.PENDING:
            raise ApiError(409, "only a message still waiting can be cancelled")
        row.status, row.error = OutboxStatus.CANCELLED, "cancelled in the panel"
    return Response(status_code=204)


# ---- flows -------------------------------------------------------------------------------


async def _flow_out(session: AsyncSession, flow: Flow) -> FlowOut:
    stats = await session.execute(
        select(func.count(), func.count(distinct(ChatMessage.contact_id))).where(
            ChatMessage.flow_id == flow.id,
            ChatMessage.source.in_((ChatSource.FLOW, ChatSource.FOLLOWUP)),
        )
    )
    sent, people = stats.one()
    return FlowOut(
        id=flow.id,
        name=flow.name,
        is_active=flow.is_active,
        keywords=list(flow.keywords),
        match_mode=MatchMode(flow.match_mode),
        steps=[FlowStep.model_validate(s) for s in flow.steps],
        created_at=flow.created_at,
        updated_at=flow.updated_at,
        sent=int(sent or 0),
        people=int(people or 0),
    )


async def _get_flow(session: AsyncSession, flow_id: int) -> Flow:
    flow = await session.get(Flow, flow_id)
    if flow is None or flow.deleted_at is not None:
        raise ApiError(404, "flow not found")
    return flow


@router.get("/flows")
async def flows(session_factory: SessionFactoryDep) -> list[FlowOut]:
    async with session_factory() as session:
        rows = await session.scalars(
            select(Flow).where(Flow.deleted_at.is_(None)).order_by(Flow.id)
        )
        return [await _flow_out(session, f) for f in rows]


async def _check_keywords(session: AsyncSession, data: FlowInput, own_id: int | None) -> None:
    """Two active flows with the same keyword would make the older one win silently."""
    if not data.is_active or not data.keywords:
        return
    mine = {k.lower() for k in data.keywords}
    for other in await active_flows(session):
        if other.id != own_id and mine & {k.lower() for k in other.keywords}:
            raise ApiError(409, f"keyword already used by the flow '{other.name}'")


@router.post("/flows", status_code=201)
async def create_flow(body: FlowInput, session_factory: SessionFactoryDep) -> FlowOut:
    async with session_factory() as session, session.begin():
        await _check_keywords(session, body, None)
        flow = Flow()
        apply_flow(flow, body)
        session.add(flow)
        await session.flush()
        return await _flow_out(session, flow)


@router.get("/flows/{flow_id}")
async def get_flow(flow_id: int, session_factory: SessionFactoryDep) -> FlowOut:
    async with session_factory() as session:
        return await _flow_out(session, await _get_flow(session, flow_id))


@router.put("/flows/{flow_id}")
async def update_flow(flow_id: int, body: FlowInput, session_factory: SessionFactoryDep) -> FlowOut:
    async with session_factory() as session, session.begin():
        flow = await _get_flow(session, flow_id)
        await _check_keywords(session, body, flow.id)
        apply_flow(flow, body)
        flow.updated_at = utcnow()
        await session.flush()
        return await _flow_out(session, flow)


@router.delete("/flows/{flow_id}", status_code=204)
async def delete_flow(flow_id: int, session_factory: SessionFactoryDep) -> Response:
    """Soft delete: the messages it sent keep pointing at it. Waiting steps are cancelled."""
    async with session_factory() as session, session.begin():
        flow = await _get_flow(session, flow_id)
        await soft_delete_flow(session, flow)
        config = await load_chat_config(session)
        if config.welcome_flow_id == flow.id:
            await save_chat_config(session, config.model_copy(update={"welcome_flow_id": None}))
    return Response(status_code=204)


# ---- settings and the AI -----------------------------------------------------------------


@router.get("/config")
async def get_config(
    request: Request, settings: SettingsDep, session_factory: SessionFactoryDep
) -> ChatConfigOut:
    async with session_factory() as session:
        return ChatConfigOut(
            config=await load_chat_config(session),
            ai_available=request.app.state.integrations.openrouter is not None,
            default_model=settings.chat_ai_model,
            usage=await chat_usage(session),
        )


@router.put("/config")
async def put_config(
    body: ChatConfig, request: Request, settings: SettingsDep, session_factory: SessionFactoryDep
) -> ChatConfigOut:
    ai_available = request.app.state.integrations.openrouter is not None
    async with session_factory() as session, session.begin():
        if body.welcome_flow_id is not None:
            await _get_flow(session, body.welcome_flow_id)
        if body.ai_enabled and not ai_available:
            raise ApiError(
                409, "OpenRouter is not connected: the AI cannot be switched on (see Settings)"
            )
        await save_chat_config(session, body)
        if not body.ai_enabled:
            # Switching the AI off also drops the answers it was about to write.
            pending = await session.scalars(
                select(ChatOutbox).where(
                    ChatOutbox.kind == OutboxKind.AI_REPLY,
                    ChatOutbox.status == OutboxStatus.PENDING,
                )
            )
            for row in pending:
                row.status, row.error = OutboxStatus.CANCELLED, "AI switched off"
    async with session_factory() as session:
        return ChatConfigOut(
            config=await load_chat_config(session),
            ai_available=ai_available,
            default_model=settings.chat_ai_model,
            usage=await chat_usage(session),
        )


@router.post("/ai/test")
async def test_ai(
    body: AiTestIn, request: Request, settings: SettingsDep, session_factory: SessionFactoryDep
) -> AiTestOut:
    """What the AI would answer to this message, with the saved (or the given) settings.
    Nothing is sent and nothing is stored. Billed by OpenRouter like a real answer."""
    client: OpenRouterClient | None = request.app.state.integrations.openrouter
    if client is None:
        raise ApiError(409, "OpenRouter is not connected (see Settings)")
    async with session_factory() as session:
        config = body.config or await load_chat_config(session)
        flows = await active_flows(session)
        account = await session.get(Account, 1)
    probe = ChatMessage(direction="IN", source=ChatSource.USER, text=body.message)
    messages = chat_ai.build_messages(config, account.username if account else "", flows, [probe])
    model = config.ai_model or settings.chat_ai_model
    try:
        result = await chat_ai.generate(client, model, messages)
    except OpenRouterError as exc:
        raise ApiError(502, str(exc)) from None
    return AiTestOut(
        reply=result.text,
        handoff=result.handoff,
        sent_text=config.handoff_message if result.handoff else result.text,
        model=model,
        cost_usd=result.cost_usd,
    )
