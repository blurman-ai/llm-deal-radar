"""task-0004: состояние меняет один модуль на сущность, и это видно по коду.

Контракт импортов имя `UPDATE runs SET state` не ловит, поэтому сторож — тест на
само имя (`.agents/rules/16-clean-contour.md`, принцип 5).
"""

from __future__ import annotations

from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "llm_deal_radar"

# Кто имеет право писать состояние. Вторая запись здесь — уже расхождение.
WRITERS = {
    "UPDATE runs SET": {"pipeline/run_state.py"},
    "UPDATE source_checks SET": {"pipeline/source_check.py"},
}


def python_files() -> list[Path]:
    return sorted(PACKAGE.rglob("*.py"))


def test_state_is_written_by_one_module_task_0004() -> None:
    offenders: list[str] = []
    for path in python_files():
        text = path.read_text(encoding="utf-8")
        relative = str(path.relative_to(PACKAGE))
        for pattern, allowed in WRITERS.items():
            if pattern in text and relative not in allowed:
                offenders.append(f"{relative}: {pattern}")
    assert offenders == [], f"состояние пишут снаружи писателя: {offenders}"


def test_every_writer_still_exists_task_0004() -> None:
    """Тест-сторож не должен остаться без предмета: писатель на месте."""
    present = {
        str(path.relative_to(PACKAGE))
        for path in python_files()
        if any(pattern in path.read_text(encoding="utf-8") for pattern in WRITERS)
    }
    assert present == {name for names in WRITERS.values() for name in names}
