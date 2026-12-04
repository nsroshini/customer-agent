"""Tamper-evident audit log: an HMAC hash chain over AuditLog rows (Phase 9).

Each sealed row stores
    chain_seq  1, 2, 3 ... (contiguous, in sealing order)
    prev_hash  row_hash of the previous row (GENESIS for the first)
    row_hash   HMAC-SHA256(key, canonical(row fields + chain_seq + prev_hash))

`verify()` recomputes the chain and detects:
  - an edited row (its hash no longer matches),
  - a deleted or reordered row (sequence gap or prev_hash mismatch),
  - a forged row inserted without the key (hash mismatch),
  - truncation of the newest rows ONLY when compared with an anchor recorded elsewhere
    (`anchor_seq`/`anchor_hash`); see limitations in docs/THREAT_MODEL.md.

Why sealing is a separate step: rows can be added inside a larger transaction
(`audit.record(..., commit=False)`), and parallel requests must not both extend the same chain
head. Sealing runs after commit, under a process-wide lock, and assigns sequence numbers in one
place. A crash before sealing leaves rows unsealed (not lost); the next seal picks them up.
Single-process assumption: a second process sealing at the same time hits the UNIQUE
constraint on chain_seq, rolls back, and leaves the work to the other process.
"""

import hmac
import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.models import AuditLog
from app.security.keys import derive_key

logger = logging.getLogger(__name__)

GENESIS = "0" * 64
_LABEL = "audit-chain-v1"
_lock = threading.Lock()


def _canonical(row: AuditLog, seq: int, prev_hash: str) -> bytes:
    created = row.created_at.isoformat() if row.created_at else None
    return json.dumps(
        [
            seq,
            prev_hash,
            row.id,
            created,
            row.actor_user_id,
            row.action,
            row.resource_type,
            row.resource_id,
            row.outcome,
            row.details_json,
        ],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode()


def compute_hash(row: AuditLog, seq: int, prev_hash: str) -> str:
    return hmac.new(derive_key(_LABEL), _canonical(row, seq, prev_hash), "sha256").hexdigest()


def seal(db: Session, *, batch: int = 500) -> int:
    """Chain every committed-but-unsealed row. Returns how many rows were sealed."""
    sealed = 0
    with _lock:
        try:
            head = db.scalars(
                select(AuditLog)
                .where(AuditLog.chain_seq.is_not(None))
                .order_by(AuditLog.chain_seq.desc())
                .limit(1)
            ).first()
            seq, prev = (head.chain_seq, head.row_hash) if head else (0, GENESIS)
            while True:
                pending = list(
                    db.scalars(
                        select(AuditLog)
                        .where(AuditLog.chain_seq.is_(None))
                        .order_by(AuditLog.id)
                        .limit(batch)
                    )
                )
                if not pending:
                    break
                for row in pending:
                    db.refresh(row)  # hash what is stored, not an in-memory variant
                    seq += 1
                    row.chain_seq, row.prev_hash = seq, prev
                    row.row_hash = prev = compute_hash(row, seq, prev)
                db.commit()
                sealed += len(pending)
        except (IntegrityError, OperationalError):
            db.rollback()  # another process sealed concurrently, or the DB is busy: retry later
            logger.warning("audit chain: sealing deferred")
    return sealed


@dataclass
class ChainReport:
    ok: bool
    checked: int
    unsealed: int
    head_seq: int | None
    head_hash: str | None
    problems: list[dict[str, Any]] = field(default_factory=list)


def verify(
    db: Session,
    *,
    anchor_seq: int | None = None,
    anchor_hash: str | None = None,
    max_problems: int = 50,
) -> ChainReport:
    """Recompute the whole chain in sealing order (streamed in batches, low memory)."""
    problems: list[dict[str, Any]] = []
    expected_seq, prev = 1, GENESIS
    checked = 0
    anchor_seen = anchor_seq is None
    head_seq = head_hash = None

    def problem(kind: str, row: AuditLog | None, **extra: Any) -> None:
        if len(problems) < max_problems:
            problems.append({"problem": kind, "seq": row.chain_seq if row else None,
                             "id": row.id if row else None, **extra})  # fmt: skip

    stmt = (
        select(AuditLog)
        .where(AuditLog.chain_seq.is_not(None))
        .order_by(AuditLog.chain_seq)
        .execution_options(yield_per=500)
    )
    for row in db.scalars(stmt):
        checked += 1
        if row.chain_seq != expected_seq:
            problem("sequence_gap", row, expected=expected_seq)  # deleted or reordered rows
        if row.prev_hash != prev:
            problem("broken_link", row)
        if not hmac.compare_digest(
            row.row_hash or "", compute_hash(row, row.chain_seq, row.prev_hash or "")
        ):
            problem("hash_mismatch", row)  # edited row, or forged without the key
        if anchor_seq is not None and row.chain_seq == anchor_seq:
            anchor_seen = True
            if not hmac.compare_digest(row.row_hash or "", anchor_hash or ""):
                problem("anchor_mismatch", row)
        expected_seq, prev = row.chain_seq + 1, row.row_hash or ""
        head_seq, head_hash = row.chain_seq, row.row_hash
    if not anchor_seen:
        problem("anchor_missing", None, anchor_seq=anchor_seq)  # newest rows were removed
    unsealed = (
        db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.chain_seq.is_(None)))
        or 0
    )
    return ChainReport(not problems, checked, unsealed, head_seq, head_hash, problems)
