"""Смерть предложения: свежее извлечение страницы не содержит то, что было.

Семантика первой версии строгая: промах считается только для предложения,
у которого ЕДИНСТВЕННЫЙ подтверждающий источник — эта самая страница, и только
когда извлечение прошло успешно и непусто (пустое — непоказательно, мало ли
что случилось со страницей или моделью). Первый промах — снимок НЕ ПРОВЕРЕНА,
второй подряд — НЕДОСТУПНА. Ложный промах самоисцеляется: следующее удачное
извлечение вернёт предложение обычным статусом.
"""

import sqlite3
from dataclasses import dataclass
from datetime import datetime

import structlog

from llm_deal_radar.domain import ChangeStatus
from llm_deal_radar.storage.offers import insert_snapshot_values


@dataclass(frozen=True)
class DisappearanceSummary:
    unchecked: int
    unavailable: int


def offers_verified_only_on(
    connection: sqlite3.Connection, source_id: int
) -> dict[str, tuple[int, str, str]]:
    """offer_key → (offer_id, payload_json, последний change_status) для предложений,
    чьи подтверждённые утверждения живут только на этом источнике."""
    rows = connection.execute(
        """
        SELECT offers.id AS offer_id, offers.offer_key,
               COUNT(DISTINCT evidence.source_id) AS source_count,
               MIN(evidence.source_id) AS only_source
        FROM offers
        JOIN assertions ON assertions.offer_id = offers.id AND assertions.state = 'verified'
        JOIN evidence ON evidence.id = assertions.evidence_id
        GROUP BY offers.id
        HAVING source_count = 1 AND only_source = ?
        """,
        (source_id,),
    ).fetchall()
    result: dict[str, tuple[int, str, str]] = {}
    for row in rows:
        snap = connection.execute(
            """
            SELECT payload_json, change_status FROM offer_snapshots
            WHERE offer_id = ? ORDER BY id DESC LIMIT 1
            """,
            (row["offer_id"],),
        ).fetchone()
        if snap is None:
            continue
        result[str(row["offer_key"])] = (
            int(row["offer_id"]),
            str(snap["payload_json"]),
            str(snap["change_status"]),
        )
    return result


def mark_missing_offers(
    connection: sqlite3.Connection,
    run_id: int,
    source_id: int,
    evidence_id: int,
    found_keys: frozenset[str],
    at: datetime,
) -> DisappearanceSummary:
    """Промахи свежего извлечения — по контуру НЕ ПРОВЕРЕНА → НЕДОСТУПНА."""
    tracked = offers_verified_only_on(connection, source_id)
    unchecked = 0
    unavailable = 0
    for key, (offer_id, payload_json, last_status) in tracked.items():
        if key in found_keys:
            continue
        if last_status == ChangeStatus.UNCHECKED.value:
            status = ChangeStatus.UNAVAILABLE
            unavailable += 1
        elif last_status == ChangeStatus.UNAVAILABLE.value:
            continue  # уже мертво, не множим записи
        else:
            status = ChangeStatus.UNCHECKED
            unchecked += 1
        insert_snapshot_values(
            connection=connection,
            offer_id=offer_id,
            run_id=run_id,
            evidence_id=evidence_id,
            change_status=status,
            payload_json=payload_json,
            at=at,
            input_price=None,
            output_price=None,
            source_price_unit=None,
            source_input_price=None,
            source_output_price=None,
        )
    if unchecked or unavailable:
        structlog.get_logger(__name__).info(
            "offers_fading",
            run_id=run_id,
            source_id=source_id,
            unchecked=unchecked,
            unavailable=unavailable,
        )
    return DisappearanceSummary(unchecked=unchecked, unavailable=unavailable)
