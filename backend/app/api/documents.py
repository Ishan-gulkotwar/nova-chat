"""Documents attached to a chat (RAG).

    POST   /api/conversations/{id}/documents          upload (PDF, TXT, MD); processed in the background
    GET    /api/conversations/{id}/documents          list with status (processing / ready / error)
    DELETE /api/conversations/{id}/documents/{doc}    remove it and its chunks
"""

from collections.abc import Sequence

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, UploadFile, status
from sqlmodel import col, delete, select

from app.api.conversations import EmbedderDep, get_conversation_or_404
from app.auth import CurrentUser
from app.config import Settings
from app.db import SessionDep
from app.models import Document, DocumentChunk
from app.rag.extract import SUPPORTED_EXTENSIONS, file_extension
from app.rag.service import ingest_document
from app.schemas import DocumentRead

router = APIRouter(prefix="/conversations", tags=["documents"])


@router.post(
    "/{conversation_id}/documents", response_model=DocumentRead, status_code=status.HTTP_201_CREATED
)
async def upload_document(
    conversation_id: str,
    file: UploadFile,
    background_tasks: BackgroundTasks,
    request: Request,
    session: SessionDep,
    user: CurrentUser,
    embedder: EmbedderDep,
) -> Document:
    await get_conversation_or_404(session, conversation_id, user)
    settings: Settings = request.app.state.settings

    filename = (file.filename or "document").replace("\\", "/").rsplit("/", 1)[-1][:255]
    if file_extension(filename) not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            "Unsupported file type. Upload PDF, TXT or Markdown files.",
        )
    max_bytes = settings.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)  # read at most one byte past the limit
    if len(data) > max_bytes:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"File is larger than {settings.max_upload_mb} MB."
        )
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The file is empty.")

    document = Document(
        conversation_id=conversation_id, user_id=user.id, filename=filename, size_bytes=len(data)
    )
    session.add(document)
    await session.commit()

    # Respond right away; extraction + embedding continue after the response is sent.
    background_tasks.add_task(
        ingest_document, request.app.state.sessionmaker, embedder, settings, document.id, data
    )
    return document


@router.get("/{conversation_id}/documents", response_model=list[DocumentRead])
async def list_documents(conversation_id: str, session: SessionDep, user: CurrentUser) -> Sequence[Document]:
    await get_conversation_or_404(session, conversation_id, user)
    statement = (
        select(Document)
        .where(Document.conversation_id == conversation_id)
        .order_by(col(Document.created_at))
    )
    return (await session.exec(statement)).all()


@router.delete("/{conversation_id}/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    conversation_id: str, document_id: str, session: SessionDep, user: CurrentUser
) -> Response:
    await get_conversation_or_404(session, conversation_id, user)
    document = await session.get(Document, document_id)
    if document is None or document.conversation_id != conversation_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    await session.exec(delete(DocumentChunk).where(col(DocumentChunk.document_id) == document_id))
    await session.delete(document)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
