import sqlite3
from datetime import datetime

from llm_deal_radar.domain import EvidenceKind
from llm_deal_radar.domain.exploration import PROMISING_LINK_KINDS, OutgoingLink
from llm_deal_radar.storage.db import StorageError, immediate_transaction
from llm_deal_radar.storage.records import format_time

EVIDENCE_INSERT_WITHOUT_ID = "evidence insert did not return id"
EVIDENCE_ROW_INCOMPLETE = "latest evidence row is incomplete"


def latest_evidence(
    connection: sqlite3.Connection,
    source_id: int,
) -> tuple[int, str] | None:
    row = connection.execute(
        """
        SELECT id, content_hash FROM evidence
        WHERE source_id = ?
        ORDER BY fetched_at DESC, id DESC
        LIMIT 1
        """,
        (source_id,),
    ).fetchone()
    if row is None:
        return None
    evidence_id = row["id"]
    content_hash = row["content_hash"]
    if not isinstance(evidence_id, int) or not isinstance(content_hash, str):
        raise StorageError(EVIDENCE_ROW_INCOMPLETE)
    return evidence_id, content_hash


def insert_evidence(
    connection: sqlite3.Connection,
    source_id: int,
    url: str,
    fetched_at: datetime,
    content_hash: str,
    content_text: str,
) -> int:
    existing = connection.execute(
        "SELECT id FROM evidence WHERE url = ? AND content_hash = ?",
        (url, content_hash),
    ).fetchone()
    if existing is not None and isinstance(existing["id"], int):
        return existing["id"]
    with immediate_transaction(connection) as transaction:
        cursor = transaction.execute(
            """
            INSERT INTO evidence (
                source_id, kind, url, fetched_at, content_hash, content_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                EvidenceKind.DOCUMENTATION.value,
                url,
                format_time(fetched_at),
                content_hash,
                content_text,
                format_time(fetched_at),
            ),
        )
    evidence_id = cursor.lastrowid
    if evidence_id is None:
        raise StorageError(EVIDENCE_INSERT_WITHOUT_ID)
    return int(evidence_id)


def insert_evidence_links(
    connection: sqlite3.Connection,
    evidence_id: int,
    links: tuple[OutgoingLink, ...],
    at: datetime,
) -> int:
    if not links:
        return 0
    with immediate_transaction(connection) as transaction:
        cursor = transaction.executemany(
            """
            INSERT INTO evidence_links (evidence_id, url, anchor, link_kind, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (evidence_id, url) DO NOTHING
            """,
            [
                (evidence_id, link.url, link.anchor, link.kind.value, format_time(at))
                for link in links
            ],
        )
    return cursor.rowcount if cursor.rowcount >= 0 else 0


def promising_evidence_links(connection: sqlite3.Connection) -> tuple[sqlite3.Row, ...]:
    kinds = tuple(sorted(kind.value for kind in PROMISING_LINK_KINDS))
    rows = connection.execute(
        """
        SELECT DISTINCT evidence_links.url, evidence_links.anchor, evidence_links.link_kind,
               evidence.url AS evidence_url
        FROM evidence_links
        JOIN evidence ON evidence.id = evidence_links.evidence_id
        WHERE evidence_links.link_kind IN (?, ?, ?, ?)
        ORDER BY evidence_links.id DESC
        """,
        kinds,
    ).fetchall()
    return tuple(rows)
