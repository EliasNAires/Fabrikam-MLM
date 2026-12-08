import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.services.templates import ParsedTemplateDraft

DEFAULT_DRAFT_TTL_SECONDS = 30 * 60
_MAX_EXPIRED_HISTORY = 500


class DraftNotFoundError(Exception):
    """Raised when a draft_id does not exist."""


class DraftExpiredError(Exception):
    """Raised when a draft_id existed but exceeded its 30-minute TTL."""


class DraftForbiddenError(Exception):
    """Raised when a user other than the uploader accesses a draft."""


@dataclass(frozen=True)
class StoredDraft:
    draft_id: str
    docx_bytes: bytes
    file_name: str
    version_number: int
    active_version_number: int
    uploaded_by: uuid.UUID
    parsed: "ParsedTemplateDraft"
    expires_at: float
    base_active_id: uuid.UUID | None = None


class DraftStore:
    """Ephemeral in-memory template draft store (owner-scoped, 30-minute TTL)."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_DRAFT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._drafts: dict[str, StoredDraft] = {}
        self._expired_owners: dict[str, uuid.UUID] = {}

    def _prune_expired(self) -> None:
        now = self._clock()
        expired_ids = [
            draft_id for draft_id, draft in self._drafts.items() if draft.expires_at <= now
        ]
        for draft_id in expired_ids:
            draft = self._drafts.pop(draft_id)
            self._remember_expired(draft_id, draft.uploaded_by)

    def _remember_expired(self, draft_id: str, owner_id: uuid.UUID) -> None:
        self._expired_owners[draft_id] = owner_id
        while len(self._expired_owners) > _MAX_EXPIRED_HISTORY:
            oldest = next(iter(self._expired_owners))
            self._expired_owners.pop(oldest, None)

    def put(
        self,
        *,
        docx_bytes: bytes,
        file_name: str,
        version_number: int,
        active_version_number: int,
        uploaded_by: uuid.UUID,
        parsed: "ParsedTemplateDraft",
        base_active_id: uuid.UUID | None = None,
    ) -> str:
        self._prune_expired()
        draft_id = str(uuid.uuid4())
        self._drafts[draft_id] = StoredDraft(
            draft_id=draft_id,
            docx_bytes=docx_bytes,
            file_name=file_name,
            version_number=version_number,
            active_version_number=active_version_number,
            uploaded_by=uploaded_by,
            parsed=parsed,
            expires_at=self._clock() + self._ttl_seconds,
            base_active_id=base_active_id,
        )
        return draft_id

    def get(self, draft_id: str, *, owner_id: uuid.UUID) -> StoredDraft:
        self._prune_expired()
        draft = self._drafts.get(draft_id)
        if draft is not None:
            if draft.uploaded_by != owner_id:
                raise DraftForbiddenError(
                    "Only the Manager who uploaded this draft can access it."
                )
            return draft

        expired_owner = self._expired_owners.get(draft_id)
        if expired_owner is not None:
            if expired_owner != owner_id:
                raise DraftForbiddenError(
                    "Only the Manager who uploaded this draft can access it."
                )
            raise DraftExpiredError("This template draft expired. Please upload the .docx again.")

        raise DraftNotFoundError("Template draft not found.")

    def evict(self, draft_id: str) -> None:
        self._drafts.pop(draft_id, None)
        self._expired_owners.pop(draft_id, None)

    def delete(self, draft_id: str, *, owner_id: uuid.UUID) -> None:
        self.get(draft_id, owner_id=owner_id)
        self.evict(draft_id)

    def clear(self) -> None:
        self._drafts.clear()
        self._expired_owners.clear()
