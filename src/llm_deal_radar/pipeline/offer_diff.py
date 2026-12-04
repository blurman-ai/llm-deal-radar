import sqlite3
from datetime import datetime

from llm_deal_radar.domain import ChangeStatus, SourceCheckState
from llm_deal_radar.storage.offers import (
    SnapshotObservation,
    insert_change_once,
    insert_snapshot_values,
    latest_source_observations,
    latest_successful_snapshot,
    successful_snapshot_count_before,
)


def observation_status(
    connection: sqlite3.Connection,
    offer_id: int,
    *,
    created: bool,
    run_id: int,
    payload_json: str,
    source_has_history: bool,
) -> tuple[ChangeStatus, SnapshotObservation | None]:
    previous = latest_successful_snapshot(connection, offer_id, run_id)
    if previous is None:
        if not created:
            return ChangeStatus.NOVELTY_UNKNOWN, None
        if successful_snapshot_count_before(connection, run_id) == 0:
            return ChangeStatus.BASE, None
        if not source_has_history:
            return ChangeStatus.NOVELTY_UNKNOWN, None
        return ChangeStatus.NEW, None
    if previous.payload_json == payload_json:
        return ChangeStatus.UNCHANGED, previous
    return ChangeStatus.CHANGED, previous


def price_decrease_summary(
    previous: SnapshotObservation,
    input_price: float | None,
    output_price: float | None,
) -> str | None:
    decreases: list[str] = []
    if (
        previous.input_price is not None
        and input_price is not None
        and input_price < previous.input_price
    ):
        decreases.append(f"input {previous.input_price} -> {input_price}")
    if (
        previous.output_price is not None
        and output_price is not None
        and output_price < previous.output_price
    ):
        decreases.append(f"output {previous.output_price} -> {output_price}")
    if not decreases:
        return None
    return "price_decrease: " + "; ".join(decreases)


def record_observation_change(
    connection: sqlite3.Connection,
    offer_id: int,
    run_id: int,
    status: ChangeStatus,
    previous: SnapshotObservation | None,
    input_price: float | None,
    output_price: float | None,
    at: datetime,
) -> None:
    if status is ChangeStatus.NEW:
        insert_change_once(connection, offer_id, run_id, status, "offer appeared", at)
    if status is not ChangeStatus.CHANGED or previous is None:
        return
    decrease = price_decrease_summary(previous, input_price, output_price)
    insert_change_once(
        connection,
        offer_id,
        run_id,
        status,
        decrease if decrease is not None else "snapshot changed",
        at,
    )


def mark_missing_offers_unavailable(
    connection: sqlite3.Connection,
    source_id: int,
    run_id: int,
    evidence_id: int,
    present_offer_keys: set[str],
    at: datetime,
) -> int:
    missing = 0
    for observation in latest_source_observations(connection, source_id, run_id):
        if observation.offer_key in present_offer_keys:
            continue
        insert_snapshot_values(
            connection=connection,
            offer_id=observation.offer_id,
            run_id=run_id,
            evidence_id=evidence_id,
            change_status=ChangeStatus.UNAVAILABLE,
            payload_json=observation.payload_json,
            at=at,
            input_price=observation.input_price,
            output_price=observation.output_price,
            source_price_unit=observation.source_price_unit,
            source_input_price=observation.source_input_price,
            source_output_price=observation.source_output_price,
        )
        insert_change_once(
            connection,
            observation.offer_id,
            run_id,
            ChangeStatus.UNAVAILABLE,
            "offer missing from full official source",
            at,
        )
        missing += 1
    return missing


def mark_source_offers_unchecked(
    connection: sqlite3.Connection,
    source_id: int,
    run_id: int,
    at: datetime,
) -> int:
    unchecked = 0
    for observation in latest_source_observations(connection, source_id, run_id):
        insert_snapshot_values(
            connection=connection,
            offer_id=observation.offer_id,
            run_id=run_id,
            evidence_id=None,
            change_status=ChangeStatus.UNCHECKED,
            payload_json=observation.payload_json,
            at=at,
            input_price=observation.input_price,
            output_price=observation.output_price,
            source_price_unit=observation.source_price_unit,
            source_input_price=observation.source_input_price,
            source_output_price=observation.source_output_price,
        )
        unchecked += 1
    return unchecked


def source_has_successful_check_before(
    connection: sqlite3.Connection,
    source_id: int,
    run_id: int,
) -> bool:
    row = connection.execute(
        """
        SELECT 1 FROM source_checks
        WHERE source_id = ? AND run_id < ? AND state IN (?, ?)
        LIMIT 1
        """,
        (source_id, run_id, SourceCheckState.OK.value, SourceCheckState.UNCHANGED.value),
    ).fetchone()
    return row is not None
