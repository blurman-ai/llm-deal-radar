"""Таблица урожайности направлений разведки."""

import sqlite3
from dataclasses import dataclass

from llm_deal_radar.domain import EXPLORATION_TRIAL_TERMINAL_STATES
from llm_deal_radar.domain.exploration import verified_per_cent


@dataclass(frozen=True)
class YieldRow:
    arm_key: str
    kind: str
    origin: str
    state: str
    value: str
    trials: int
    leads: int
    verified: int
    cost_usd: float

    @property
    def verified_per_cent(self) -> float:
        return verified_per_cent(self.verified, self.cost_usd)


def exploration_yield_rows(connection: sqlite3.Connection) -> tuple[YieldRow, ...]:
    terminal_states = tuple(sorted(state.value for state in EXPLORATION_TRIAL_TERMINAL_STATES))
    rows = connection.execute(
        """
        SELECT
            a.arm_key,
            a.kind,
            a.origin,
            a.state,
            a.value,
            COUNT(t.id) AS trials,
            COALESCE(SUM(t.leads_count), 0) AS leads,
            COALESCE(SUM(t.verified_count), 0) AS verified,
            COALESCE(SUM(t.cost_usd), 0.0) AS cost_usd
        FROM exploration_arms a
        LEFT JOIN exploration_trials t
          ON t.arm_id = a.id
         AND t.state IN (?, ?, ?)
        GROUP BY a.id
        ORDER BY verified DESC, cost_usd ASC, a.id ASC
        """,
        terminal_states,
    ).fetchall()
    return tuple(
        YieldRow(
            arm_key=str(row["arm_key"]),
            kind=str(row["kind"]),
            origin=str(row["origin"]),
            state=str(row["state"]),
            value=str(row["value"]),
            trials=int(row["trials"]),
            leads=int(row["leads"]),
            verified=int(row["verified"]),
            cost_usd=float(row["cost_usd"]),
        )
        for row in rows
    )


def render_yield_table(rows: tuple[YieldRow, ...], *, max_value_chars: int = 72) -> str:
    header = (
        "kind        origin          state     trials  leads  verified  cost_usd  ver/cent  value"
    )
    lines = [header, "-" * len(header)]
    for row in rows:
        value = row.value
        if len(value) > max_value_chars:
            value = value[: max_value_chars - 1] + "…"
        lines.append(
            f"{row.kind:<11} {row.origin:<15} {row.state:<9} "
            f"{row.trials:>6} {row.leads:>6} {row.verified:>8} "
            f"{row.cost_usd:>9.4f} {row.verified_per_cent:>8.2f}  {value}"
        )
    return "\n".join(lines)
