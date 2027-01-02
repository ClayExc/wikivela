"""问答（SSE 流式主入口 + 薄同步入口）与会话历史路由。"""

from __future__ import annotations

import json
from typing import Iterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from backend.core.deps import AppContainer, get_container, get_current_user
from backend.schemas.qa import ChatRequest, ChatResponse, SessionDetailResponse
from backend.storage.auth_repo import UserRecord

router = APIRouter(prefix="/api/v1", tags=["chat"])


def _sse_encode(event_name: str, payload: dict) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/chat/stream")
def chat_stream(
    payload: ChatRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> StreamingResponse:
    # 先在生成器外校验权限与基础请求，确保 403/400 作为标准 HTTP 状态码返回而非 200 SSE
    iterator = container.qa_service.stream_chat(
        user=user,
        query=payload.query,
        kb_ids=payload.kb_ids,
        document_ids=payload.document_ids,
        folder_id=payload.folder_id,
        apply_date=payload.apply_date,
        as_of_time=payload.as_of_time,
        recipient_user_id=payload.recipient_user_id,
        recipient_scope=payload.recipient_scope,
        session_id=payload.session_id,
        enable_graph=payload.enable_graph,
    )
    first_event = next(iterator)

    def event_generator() -> Iterator[str]:
        yield _sse_encode(first_event["event"], first_event["data"])
        for evt in iterator:
            yield _sse_encode(evt["event"], evt["data"])

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat", response_model=ChatResponse)
def chat_sync(
    payload: ChatRequest,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> ChatResponse:
    result = container.qa_service.chat(
        user=user,
        query=payload.query,
        kb_ids=payload.kb_ids,
        document_ids=payload.document_ids,
        folder_id=payload.folder_id,
        apply_date=payload.apply_date,
        as_of_time=payload.as_of_time,
        recipient_user_id=payload.recipient_user_id,
        recipient_scope=payload.recipient_scope,
        session_id=payload.session_id,
        enable_graph=payload.enable_graph,
    )
    return ChatResponse(**result)


@router.get("/sessions")
def list_sessions(
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> list[dict]:
    return container.qa_service.list_sessions(user)


@router.get("/sessions/{session_id}", response_model=SessionDetailResponse)
def get_session(
    session_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> SessionDetailResponse:
    detail = container.qa_service.get_session_detail(
        user=user, session_id=session_id
    )
    return SessionDetailResponse(**detail)


@router.delete("/sessions/{session_id}")
def delete_session(
    session_id: str,
    user: UserRecord = Depends(get_current_user),
    container: AppContainer = Depends(get_container),
) -> dict:
    container.qa_service.delete_session(user=user, session_id=session_id)
    return {"ok": True}
