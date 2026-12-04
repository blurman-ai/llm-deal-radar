import sqlite3
from dataclasses import dataclass
from datetime import datetime

from llm_deal_radar.domain import ChangeStatus, OfferType
from llm_deal_radar.domain.catalogs import CatalogOffer
from llm_deal_radar.storage.db import StorageError, immediate_transaction
from llm_deal_radar.storage.records import format_time

OFFER_INSERT_WITHOUT_ID = "offer upsert did not return id"
SNAPSHOT_INSERT_WITHOUT_ID = "offer snapshot insert did not return id"
OFFER_TYPE_REQUIRED = "offer without type is not persisted"
SUCCESSFUL_STATUSES = (
    ChangeStatus.BASE.value,
    ChangeStatus.NOVELTY_UNKNOWN.value,
    ChangeStatus.NEW.value,
    ChangeStatus.CHANGED.value,
    ChangeStatus.UNCHANGED.value,
)


@dataclass(frozen=True)
class OfferUpsert:
    offer_id: int
    created: bool


@dataclass(frozen=True)
class SnapshotObservation:
    snapshot_id: int
    offer_id: int
    offer_key: str
    payload_json: str
    input_price: float | None
    output_price: float | None
    source_price_unit: str | None
    source_input_price: float | None
    source_output_price: float | None


def upsert_offer(
    connection: sqlite3.Connection,
    offer: CatalogOffer,
    run_id: int,
    at: datetime,
) -> OfferUpsert:
    if offer.offer_type is None:
        raise StorageError(OFFER_TYPE_REQUIRED)
    return upsert_offer_by_key(
        connection,
        offer.offer_key,
        offer.provider,
        offer.model_id,
        offer.product_name,
        offer.offer_type,
        offer.endpoint,
        run_id,
        at,
    )


def upsert_offer_by_key(
    connection: sqlite3.Connection,
    offer_key: str,
    provider: str,
    model_id: str,
    product_name: str,
    offer_type: "OfferType",
    endpoint: str,
    run_id: int,
    at: datetime,
) -> OfferUpsert:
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
                offer_key,
                provider,
                model_id,
                product_name,
                offer_type.value,
                endpoint,
                run_id,
                format_time(at),
            ),
        )
        row = transaction.execute(
            "SELECT id, first_seen_run_id FROM offers WHERE offer_key = ?",
            (offer_key,),
        ).fetchone()
    if row is None or not isinstance(row["id"], int):
        raise StorageError(OFFER_INSERT_WITHOUT_ID)
    return OfferUpsert(
        offer_id=int(row["id"]),
        created=isinstance(row["first_seen_run_id"], int) and row["first_seen_run_id"] == run_id,
    )


def insert_snapshot_values(
    connection: sqlite3.Connection,
    offer_id: int,
    run_id: int,
    evidence_id: int | None,
    change_status: ChangeStatus,
    payload_json: str,
    at: datetime,
    input_price: float | None,
    output_price: float | None,
    source_price_unit: str | None,
    source_input_price: float | None,
    source_output_price: float | None,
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
                change_status.value,
                payload_json,
                format_time(at),
                input_price,
                output_price,
                source_price_unit,
                source_input_price,
                source_output_price,
            ),
        )
    snapshot_id = cursor.lastrowid
    if snapshot_id is None:
        raise StorageError(SNAPSHOT_INSERT_WITHOUT_ID)
    return int(snapshot_id)


def insert_offer_snapshot(
    connection: sqlite3.Connection,
    offer_id: int,
    run_id: int,
    evidence_id: int,
    offer: CatalogOffer,
    at: datetime,
    change_status: ChangeStatus,
) -> int:
    return insert_snapshot_values(
        connection=connection,
        offer_id=offer_id,
        run_id=run_id,
        evidence_id=evidence_id,
        change_status=change_status,
        payload_json=offer.payload(),
        at=at,
        input_price=float(offer.input_price) if offer.input_price is not None else None,
        output_price=float(offer.output_price) if offer.output_price is not None else None,
        source_price_unit=offer.source_price_unit,
        source_input_price=float(offer.source_input_price)
        if offer.source_input_price is not None
        else None,
        source_output_price=float(offer.source_output_price)
        if offer.source_output_price is not None
        else None,
    )


def observation_from_row(row: sqlite3.Row) -> SnapshotObservation:
    return SnapshotObservation(
        snapshot_id=int(row["snapshot_id"]),
        offer_id=int(row["offer_id"]),
        offer_key=str(row["offer_key"]),
        payload_json=str(row["payload_json"]),
        input_price=row["input_price_usd_per_million"],
        output_price=row["output_price_usd_per_million"],
        source_price_unit=row["source_price_unit"],
        source_input_price=row["source_input_price"],
        source_output_price=row["source_output_price"],
    )


def latest_successful_snapshot(
    connection: sqlite3.Connection,
    offer_id: int,
    before_run_id: int,
) -> SnapshotObservation | None:
    row = connection.execute(
        """
        SELECT offer_snapshots.id AS snapshot_id, offer_snapshots.offer_id, offers.offer_key,
               offer_snapshots.payload_json,
               offer_snapshots.input_price_usd_per_million,
               offer_snapshots.output_price_usd_per_million,
               offer_snapshots.source_price_unit,
               offer_snapshots.source_input_price,
               offer_snapshots.source_output_price
        FROM offer_snapshots
        JOIN offers ON offers.id = offer_snapshots.offer_id
        WHERE offer_snapshots.offer_id = ?
          AND offer_snapshots.run_id < ?
          AND offer_snapshots.change_status IN (?, ?, ?, ?, ?)
        ORDER BY offer_snapshots.run_id DESC, offer_snapshots.id DESC
        LIMIT 1
        """,
        (offer_id, before_run_id, *SUCCESSFUL_STATUSES),
    ).fetchone()
    return None if row is None else observation_from_row(row)


def successful_snapshot_count_before(connection: sqlite3.Connection, run_id: int) -> int:
    row = connection.execute(
        """
        SELECT COUNT(*) AS count FROM offer_snapshots
        WHERE run_id < ?
          AND change_status IN (?, ?, ?, ?, ?)
        """,
        (run_id, *SUCCESSFUL_STATUSES),
    ).fetchone()
    return int(row["count"])


def latest_source_observations(
    connection: sqlite3.Connection,
    source_id: int,
    before_run_id: int,
) -> tuple[SnapshotObservation, ...]:
    rows = connection.execute(
        """
        SELECT offer_snapshots.id AS snapshot_id, offer_snapshots.offer_id, offers.offer_key,
               offer_snapshots.payload_json,
               offer_snapshots.input_price_usd_per_million,
               offer_snapshots.output_price_usd_per_million,
               offer_snapshots.source_price_unit,
               offer_snapshots.source_input_price,
               offer_snapshots.source_output_price,
               offer_snapshots.run_id
        FROM offer_snapshots
        JOIN offers ON offers.id = offer_snapshots.offer_id
        JOIN evidence ON evidence.id = offer_snapshots.evidence_id
        WHERE evidence.source_id = ?
          AND offer_snapshots.run_id < ?
          AND offer_snapshots.change_status IN (?, ?, ?, ?, ?)
        ORDER BY offer_snapshots.offer_id, offer_snapshots.run_id DESC, offer_snapshots.id DESC
        """,
        (source_id, before_run_id, *SUCCESSFUL_STATUSES),
    ).fetchall()
    latest: dict[int, SnapshotObservation] = {}
    for row in rows:
        observation = observation_from_row(row)
        if observation.offer_id not in latest:
            latest[observation.offer_id] = observation
    return tuple(latest.values())


def insert_change_once(
    connection: sqlite3.Connection,
    offer_id: int,
    run_id: int,
    change_status: ChangeStatus,
    summary: str,
    at: datetime,
) -> None:
    with immediate_transaction(connection) as transaction:
        transaction.execute(
            """
            INSERT INTO changes (offer_id, run_id, change_status, summary, created_at)
            SELECT ?, ?, ?, ?, ?
            WHERE NOT EXISTS (
                SELECT 1 FROM changes WHERE offer_id = ? AND run_id = ? AND change_status = ?
            )
            """,
            (
                offer_id,
                run_id,
                change_status.value,
                summary,
                format_time(at),
                offer_id,
                run_id,
                change_status.value,
            ),
        )


def copy_observation_snapshot(
    connection: sqlite3.Connection,
    observation: SnapshotObservation,
    run_id: int,
    evidence_id: int | None,
    change_status: ChangeStatus,
    at: datetime,
) -> int:
    return insert_snapshot_values(
        connection=connection,
        offer_id=observation.offer_id,
        run_id=run_id,
        evidence_id=evidence_id,
        change_status=change_status,
        payload_json=observation.payload_json,
        at=at,
        input_price=observation.input_price,
        output_price=observation.output_price,
        source_price_unit=observation.source_price_unit,
        source_input_price=observation.source_input_price,
        source_output_price=observation.source_output_price,
    )
