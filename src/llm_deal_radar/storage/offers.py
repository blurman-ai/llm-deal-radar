import sqlite3
from datetime import datetime

from llm_deal_radar.domain import ChangeStatus
from llm_deal_radar.domain.catalogs import CatalogOffer
from llm_deal_radar.storage.db import StorageError, immediate_transaction
from llm_deal_radar.storage.records import format_time

OFFER_INSERT_WITHOUT_ID = "offer upsert did not return id"
SNAPSHOT_INSERT_WITHOUT_ID = "offer snapshot insert did not return id"
OFFER_TYPE_REQUIRED = "offer without type is not persisted"


def upsert_offer(
    connection: sqlite3.Connection,
    offer: CatalogOffer,
    run_id: int,
    at: datetime,
) -> int:
    if offer.offer_type is None:
        raise StorageError(OFFER_TYPE_REQUIRED)
    with immediate_transaction(connection) as transaction:
        transaction.execute(
            """
            INSERT INTO offers (
                offer_key, provider, model_id, product_name, offer_type, endpoint,
                first_seen_run_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(offer_key) DO NOTHING
            """,
            (
                offer.offer_key,
                offer.provider,
                offer.model_id,
                offer.product_name,
                offer.offer_type.value,
                offer.endpoint,
                run_id,
                format_time(at),
            ),
        )
        row = transaction.execute(
            "SELECT id FROM offers WHERE offer_key = ?",
            (offer.offer_key,),
        ).fetchone()
    if row is None or not isinstance(row["id"], int):
        raise StorageError(OFFER_INSERT_WITHOUT_ID)
    return int(row["id"])


def insert_offer_snapshot(
    connection: sqlite3.Connection,
    offer_id: int,
    run_id: int,
    evidence_id: int,
    offer: CatalogOffer,
    at: datetime,
) -> int:
    with immediate_transaction(connection) as transaction:
        cursor = transaction.execute(
            """
            INSERT INTO offer_snapshots (
                offer_id, run_id, evidence_id, change_status, payload_json, checked_at,
                input_price_usd_per_million, output_price_usd_per_million,
                source_price_unit, source_input_price, source_output_price
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                offer_id,
                run_id,
                evidence_id,
                ChangeStatus.BASE.value,
                offer.payload(),
                format_time(at),
                float(offer.input_price) if offer.input_price is not None else None,
                float(offer.output_price) if offer.output_price is not None else None,
                offer.source_price_unit,
                float(offer.source_input_price) if offer.source_input_price is not None else None,
                float(offer.source_output_price) if offer.source_output_price is not None else None,
            ),
        )
    snapshot_id = cursor.lastrowid
    if snapshot_id is None:
        raise StorageError(SNAPSHOT_INSERT_WITHOUT_ID)
    return int(snapshot_id)
