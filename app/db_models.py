"""Row types for the tables in infra/schema.sql.

Field names match column names, so a row from db.connection() (dict_row)
converts directly: Document(**row). Columns the database fills in
(bigserial ids, DEFAULT now()) default to None until the row is inserted.
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

DocumentStatus = Literal['pending', 'processing', 'ready', 'failed', 'retired']
ChatRole = Literal['user', 'assistant']


@dataclass
class Document:
    id: UUID
    tenant_id: str
    title: str
    owner_sub: str
    allowed_groups: list[str]
    s3_key: str
    status: DocumentStatus
    current_version: int = 1
    created_at: datetime | None = None


@dataclass
class Feedback:
    tenant_id: str
    actor: str
    rating: int  # -1, 0 or 1 (CHECK constraint)
    note: str
    id: int | None = None
    created_at: datetime | None = None


@dataclass
class AuditEvent:
    actor: str
    tenant_id: str
    action: str
    detail: dict[str, Any] = field(default_factory=dict)  # jsonb
    id: int | None = None
    created_at: datetime | None = None


@dataclass
class Approval:
    tenant_id: str
    requester: str
    question: str
    status: str = 'pending'
    reviewer: str | None = None
    id: UUID | None = None
    created_at: datetime | None = None
    reviewed_at: datetime | None = None


@dataclass
class ChatMessage:
    tenant_id: str
    conversation_id: UUID
    role: ChatRole
    content: str
    id: int | None = None
    created_at: datetime | None = None
