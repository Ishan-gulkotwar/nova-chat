"""Conversations: CRUD, search, and streaming a reply that gets saved.

Routes (all under /api/conversations):
    GET    /                         list, newest first; ?q= searches titles and messages
    POST   /                         create
    GET    /{id}                     one conversation with all its messages
    PATCH  /{id}                     rename / change system prompt / model
    DELETE /{id}                     delete it and its messages
    POST   /{id}/messages/stream     send a message, stream the reply (SSE)

SSE events from the stream endpoint:
    sources     -> {"sources": [...]}   citations to ADD: document excerpts, then web pages/results from tools
    warning     -> {"message": str}     e.g. documents couldn't be searched; the answer continues without them
    tool_call   -> {"id", "name", "arguments"}       the model started using a tool
    tool_result -> {"id", "name", "ok", "summary"}   ...and what came back
    token       -> {"content": str}
    error -> {"message": str, "message_id": int}   (sent after the partial reply is saved)
    done  -> {"message_id": int, "sources": [...]} (sent after the reply is saved; `sources` is the
             final list: only what the answer cited)
"""

import logging
from collections.abc import AsyncIterator, Sequence
from datetime import timedelta
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlmodel import col, delete, exists, func, or_, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.providers import RegistryDep
from app.api.sse import sse_event
from app.auth import CurrentUser
from app.config import Settings
from app.db import SessionDep, SessionMaker
from app.models import (
    DEFAULT_TITLE,
    Conversation,
    Document,
    DocumentChunk,
    DocumentStatus,
    Message,
    MessageStatus,
    User,
    UserRole,
    utcnow,
)
from app.providers import ChatMessage, ProviderError
from app.providers.registry import UnknownProviderError
from app.rag.citations import keep_cited
from app.rag.embeddings import Embedder
from app.rag.service import context_prompt, retrieve, to_sources
from app.schemas import (
    ConversationCreate,
    ConversationDetail,
    ConversationRead,
    ConversationUpdate,
    MessageRead,
    SendMessageRequest,
    ToolInfo,
)
from app.tools.base import Tool, ToolContext
from app.tools.loop import TOOLS_SYSTEM_PROMPT, TextDelta, ToolFinished, ToolStarted, run_agent

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/conversations", tags=["conversations"])


def get_embedder(request: Request) -> Embedder:
    """Dependency: the embedding model used for document search. Tests override it."""
    embedder: Embedder = request.app.state.embedder
    return embedder


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]


def get_tools(request: Request) -> dict[str, Tool]:
    """Dependency: the tools this server offers. Tests override it."""
    tools: dict[str, Tool] = request.app.state.tools
    return tools


ToolsDep = Annotated[dict[str, Tool], Depends(get_tools)]

TITLE_MAX_CHARS = 60


async def get_conversation_or_404(session: AsyncSession, conversation_id: str, user: User) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    # Someone else's chat gets the same 404 as a missing one, so ids can't be probed.
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return conversation


async def get_messages(session: AsyncSession, conversation_id: str) -> Sequence[Message]:
    result = await session.exec(
        select(Message).where(Message.conversation_id == conversation_id).order_by(col(Message.id))
    )
    return result.all()


def title_from_message(content: str) -> str:
    """A quick automatic title: the first line of the first message, shortened."""
    first_line = " ".join(content.strip().split("\n", 1)[0].split())
    if len(first_line) <= TITLE_MAX_CHARS:
        return first_line or DEFAULT_TITLE
    return first_line[: TITLE_MAX_CHARS - 1].rstrip() + "…"


def build_prompt(
    conversation: Conversation, history: Sequence[Message], context: str | None = None
) -> list[ChatMessage]:
    """System prompt (if any), document context (if any), then every usable earlier turn."""
    prompt = []
    if conversation.system_prompt.strip():
        prompt.append(ChatMessage(role="system", content=conversation.system_prompt))
    if context:
        prompt.append(ChatMessage(role="system", content=context))
    prompt += [
        ChatMessage(role=m.role, content=m.content)  # type: ignore[arg-type]
        for m in history
        if m.status != MessageStatus.ERROR and m.content
    ]
    return prompt


# ---- CRUD -------------------------------------------------------------------


@router.get("", response_model=list[ConversationRead])
async def list_conversations(
    session: SessionDep,
    user: CurrentUser,
    q: str | None = Query(default=None, max_length=200, description="Search titles and message text"),
    limit: int = Query(default=100, ge=1, le=500),
) -> Sequence[Conversation]:
    statement = (
        select(Conversation)
        .where(Conversation.user_id == user.id)  # only the caller's own chats
        .order_by(col(Conversation.updated_at).desc())
        .limit(limit)
    )
    if q and q.strip():
        term = q.strip()
        # A conversation matches if its title or any of its messages contains the term.
        matching_messages = select(Message.conversation_id).where(
            col(Message.content).icontains(term, autoescape=True)
        )
        statement = statement.where(
            or_(
                col(Conversation.title).icontains(term, autoescape=True),
                col(Conversation.id).in_(matching_messages),
            )
        )
    result = await session.exec(statement)
    return result.all()


@router.post("", response_model=ConversationRead, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: ConversationCreate, session: SessionDep, user: CurrentUser
) -> Conversation:
    conversation = Conversation(
        user_id=user.id,
        title=body.title or DEFAULT_TITLE,
        model=body.model,
        provider=body.provider,
        system_prompt=body.system_prompt,
    )
    session.add(conversation)
    await session.commit()
    return conversation


@router.get("/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: str, session: SessionDep, user: CurrentUser
) -> ConversationDetail:
    conversation = await get_conversation_or_404(session, conversation_id, user)
    messages = await get_messages(session, conversation_id)
    return ConversationDetail(
        **ConversationRead.model_validate(conversation).model_dump(),
        messages=[MessageRead.model_validate(m) for m in messages],
    )


@router.patch("/{conversation_id}", response_model=ConversationRead)
async def update_conversation(
    conversation_id: str, body: ConversationUpdate, session: SessionDep, user: CurrentUser
) -> Conversation:
    conversation = await get_conversation_or_404(session, conversation_id, user)
    # exclude_unset: a field left out of the request body is left unchanged.
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(conversation, field, value)
    conversation.updated_at = utcnow()
    session.add(conversation)
    await session.commit()
    return conversation


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(conversation_id: str, session: SessionDep, user: CurrentUser) -> Response:
    conversation = await get_conversation_or_404(session, conversation_id, user)
    # Delete children explicitly too, so this works even if the database
    # doesn't enforce ON DELETE CASCADE.
    await session.exec(delete(Message).where(col(Message.conversation_id) == conversation_id))
    await session.exec(delete(DocumentChunk).where(col(DocumentChunk.conversation_id) == conversation_id))
    await session.exec(delete(Document).where(col(Document.conversation_id) == conversation_id))
    await session.delete(conversation)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---- Streaming --------------------------------------------------------------


async def save_reply(
    sessionmaker: SessionMaker,
    conversation_id: str,
    model: str,
    provider: str,
    content: str,
    status_: MessageStatus,
    error: str | None,
    sources: list[dict[str, Any]] | None,
    tool_calls: list[dict[str, Any]] | None,
) -> int | None:
    async with sessionmaker() as session:
        message = Message(
            conversation_id=conversation_id,
            role="assistant",
            content=content,
            model=model,
            provider=provider,
            status=status_,
            error=error,
            sources=sources or None,
            tool_calls=tool_calls or None,
        )
        session.add(message)
        conversation = await session.get(Conversation, conversation_id)
        if conversation is not None:
            conversation.updated_at = utcnow()
            session.add(conversation)
        await session.commit()
        return message.id


async def enforce_daily_limit(session: AsyncSession, user: User, limit: int) -> None:
    """Regular users may send `limit` messages per rolling 24 hours (0 = no limit)."""
    if limit <= 0 or user.role == UserRole.ADMIN:
        return
    since = utcnow() - timedelta(hours=24)
    sent = (
        await session.exec(
            select(func.count())
            .select_from(Message)
            .join(Conversation, col(Message.conversation_id) == col(Conversation.id))
            .where(
                Conversation.user_id == user.id,
                Message.role == "user",
                col(Message.created_at) >= since,
            )
        )
    ).one()
    if sent >= limit:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"You've reached the limit of {limit} messages per day on this demo. Please try again tomorrow.",
        )


@router.post("/{conversation_id}/messages/stream")
async def send_message(
    conversation_id: str,
    body: SendMessageRequest,
    request: Request,
    session: SessionDep,
    registry: RegistryDep,
    user: CurrentUser,
    embedder: EmbedderDep,
    tools: ToolsDep,
) -> StreamingResponse:
    conversation = await get_conversation_or_404(session, conversation_id, user)
    settings: Settings = request.app.state.settings
    await enforce_daily_limit(session, user, settings.daily_message_limit)
    try:
        # The model can change mid-conversation; each request names its provider.
        provider = registry.get(body.provider).provider
    except UnknownProviderError:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Provider '{body.provider}' isn't available. Check that it's enabled in Settings.",
        ) from None

    # 1. Save the user's message right away, so it's never lost.
    session.add(Message(conversation_id=conversation_id, role="user", content=body.content))
    if conversation.title == DEFAULT_TITLE:
        conversation.title = title_from_message(body.content)
    conversation.model = body.model
    conversation.provider = body.provider
    conversation.updated_at = utcnow()
    session.add(conversation)
    await session.commit()

    history = await get_messages(session, conversation_id)
    has_documents = (
        await session.exec(
            select(
                exists().where(
                    Document.conversation_id == conversation_id, Document.status == DocumentStatus.READY
                )
            )
        )
    ).one()
    sessionmaker: SessionMaker = request.app.state.sessionmaker

    async def event_stream() -> AsyncIterator[str]:
        parts: list[str] = []
        reply_status = MessageStatus.DONE
        error: str | None = None
        message_id: int | None = None
        sources: list[dict[str, Any]] = []
        tool_records: list[dict[str, Any]] = []

        # 2. If the chat has documents, find the passages most relevant to this message.
        context = None
        if has_documents:
            try:
                chunks = await retrieve(
                    sessionmaker, embedder, conversation_id, body.content, settings.retrieval_top_k
                )
            except ProviderError as exc:
                yield sse_event("warning", {"message": f"Couldn't search your documents: {exc}"})
            else:
                if chunks:
                    sources = to_sources(chunks)
                    context = context_prompt(chunks)
                    yield sse_event("sources", {"sources": sources})

        # 3. Build the prompt: system prompt, document excerpts, then the saved history.
        prompt = build_prompt(conversation, history, context)
        enabled_tools = tools if body.use_tools else {}
        if enabled_tools:
            prompt.insert(0, ChatMessage(role="system", content=TOOLS_SYSTEM_PROMPT))
        # Web citations continue the numbering after any document sources.
        tool_context = ToolContext(next_source_index=len(sources) + 1)
        try:
            # 4. Generate, running any tools the model asks for (bounded rounds).
            async for event in run_agent(
                provider, body.model, prompt, enabled_tools, settings.tools_max_rounds, tool_context
            ):
                if await request.is_disconnected():
                    reply_status = MessageStatus.STOPPED
                    logger.info("Client disconnected; stopping generation")
                    return
                if isinstance(event, TextDelta):
                    parts.append(event.text)
                    yield sse_event("token", {"content": event.text})
                elif isinstance(event, ToolStarted):
                    call = event.call
                    yield sse_event(
                        "tool_call", {"id": call.id, "name": call.name, "arguments": call.arguments}
                    )
                elif isinstance(event, ToolFinished):
                    call, result = event.call, event.result
                    tool_records.append(
                        {
                            "id": call.id,
                            "name": call.name,
                            "arguments": call.arguments,
                            "ok": event.ok,
                            "summary": result.summary,
                        }
                    )
                    if result.sources:
                        sources.extend(result.sources)
                        yield sse_event("sources", {"sources": result.sources})
                    yield sse_event(
                        "tool_result",
                        {"id": call.id, "name": call.name, "ok": event.ok, "summary": result.summary},
                    )
        except ProviderError as exc:
            reply_status, error = MessageStatus.ERROR, str(exc)
        except BaseException:
            # Includes cancellation when the client disconnects mid-write.
            reply_status = MessageStatus.STOPPED
            raise
        else:
            # A finished answer keeps only the sources it cites. (A stopped or failed one
            # can't be judged that way, so it keeps them all.)
            sources = keep_cited("".join(parts), sources)
        finally:
            # 5. Save the reply, even a partial one. Shielded, because this can
            # run while the request is being cancelled, and we still want the
            # write to finish.
            with anyio.CancelScope(shield=True):
                message_id = await save_reply(
                    sessionmaker,
                    conversation_id,
                    body.model,
                    body.provider,
                    "".join(parts),
                    reply_status,
                    error,
                    sources,
                    tool_records,
                )
        # The final event goes out only after the reply is saved, so a client
        # that reloads the conversation right away always sees it.
        if error is not None:
            yield sse_event("error", {"message": error, "message_id": message_id})
        else:
            yield sse_event("done", {"message_id": message_id, "sources": sources})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


tools_router = APIRouter(prefix="/tools", tags=["tools"])


@tools_router.get("", response_model=list[ToolInfo])
async def list_tools(tools: ToolsDep, _user: CurrentUser) -> list[ToolInfo]:
    """The tools the model can use on this server (web_search appears only with a Tavily key)."""
    return [ToolInfo(name=t.name, description=t.description) for t in tools.values()]
