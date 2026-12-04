#!/usr/bin/env python3
# ведомый файл baseline: template/bin/specs-check.py; правка — в dgtls/baseline, здесь затирается накатом
"""Форма спек: шапка, непустое «Открыто» и ни слова о состоянии задач.

    .agents/bin/specs-check.py              отчёт по specs/ проекта; код 1, если есть строки
    .agents/bin/specs-check.py <каталог>    то же для другого каталога
    .agents/bin/specs-check.py --selftest   контрольные случаи, в сеть не ходит

Правило — `.agents/rules/14-specs.md`. `doctor.sh` печатает число строк отчёта и
на нём не краснеет: форма накопленных спек чинится правкой текста, а красный
doctor заслонил бы то, что сломано на самом деле.

Состояние задачи ищется в пределах одного абзаца, пункта списка или строки
таблицы: ссылка на задачу и слово состояния рядом. Порознь они законны — «открыто
или только метки» в разделе «Открыто» не про задачу, а ссылка без слова
состояния и есть то, что правило требует.

Каталог сценариев проверяется, если проект назвал его `ACCEPTANCE_SCENARIOS_DIR`
в `.agents/guards.conf` (модуль `acceptance`): критерий спеки называет сценарий,
сценарий в шапке называет задачу и пункт спеки. Названный, но отсутствующий
сценарий и сценарий без задачи или спеки — строки отчёта: по такому сценарию
задача не закроется никогда, и никто этого не заметит.

Происхождение проверяется, если в проекте есть `docs/incoming/index.yaml`:
каждый входящий файл записан в индексе и каждая запись называет файл, поля и
статус из объявленных ниже, `distilled` ведёт в существующую спеку или решение,
указанный `origin.sha256` совпадает с файлом; спека называет источники в шапке,
а сущность из таблицы доменов `specs/README.md` принадлежит одной спеке. Проект
без индекса этих строк не получает.

Ничего, кроме чтения файлов, прибор не делает.
"""

from __future__ import annotations

import hashlib
import re
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import yaml

HEADER_LINES = 15
README = "README.md"

# Происхождение: поля записи индекса и допустимые статусы — одно объявление,
# его читают и проверка, и правило.
INCOMING = Path("docs/incoming")
INDEX = INCOMING / "index.yaml"
REQUIRED = ("path", "received", "source", "status")
STATUSES = ("incoming", "reviewed", "distilled", "rejected", "superseded")
TRACE = ("distilled_into", "decisions")
ORIGIN = ("repo", "commit", "path", "sha256")
SPEC_SOURCES = re.compile(r"Источники\W*:")

# Ссылка — только явная: `org/repo#12`, `#12`, `app-0171`. Слово «задача» ссылкой
# не считается: «отметь, что задача закрыта» — пример из текста, а не состояние.
# Регистр значим: `B-005` и `CF-076` — идентификаторы поведения, не задачи.
TASK_REF = re.compile(r"[\w.-]*#\d+|\b[a-z][a-z0-9_]*-\d{3,4}\b")
STATE = re.compile(
    r"\b(?:открыт[аоы]?|закрыт[аоы]?|заведен[аоы]?\s+\d{2}\.\d{2}|слит[аоы]?|в\s+работе)\b",
    re.IGNORECASE,
)
# «Не заведена» бывает только про задачу, и ссылки при нём нет по определению.
# Способ реализации в спеке (правило 10): требование к коду и ссылка на правила
# разработки. Словарь узкий — слово «транзакция» без «той же/одной» не ловится.
IMPLEMENTATION = re.compile(
    r"\.agents/|хранимое\s+поле|функци[яи]\s+записи|один\s+модуль"
    r"|(?:в\s+(?:той\s+же|одной)\s+транзакции|одной\s+транзакцией)"
    r"|объявлен[а-я]*\s+(?:в\s+коде\s+)?один\s+раз|подлож(?:ен)?н",
    re.IGNORECASE,
)
STATE_ALONE = re.compile(r"\bне\s+завед[её]н[аоы]?\b", re.IGNORECASE)
UNIT_START = re.compile(r"(?:[-*]|\d+\.)\s|\|")

# Задача в шапке сценария и в записи прогона — только полной ссылкой: запись
# читают из другого репозитория, и `#12` разрешился бы там в чужую задачу.
FULL_TASK = r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+#\d+"
# Шапка пишется теми же именами, что поля записи, в любом синтаксисе файла:
# `# task: org/repo#5` в скрипте, `"task": "org/repo#5"` в JSON.
HEADER_TASK = re.compile(rf"\btask\"?\s*[:=]\s*\"?({FULL_TASK})")
HEADER_SPEC = re.compile(r"\bspec\"?\s*[:=]\s*\"?(specs/[^\s\"#,]+\.md)")
CONF_SCENARIOS = re.compile(r"^\s*ACCEPTANCE_SCENARIOS_DIR=['\"]?([^'\"\n#]*)", re.M)


def units(text: str) -> Iterator[tuple[int, str]]:
    """Абзацы, пункты списка и строки таблицы с номером первой строки."""
    cur: list[str] = []
    start = 0
    fence = False
    for no, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if s.startswith("```"):
            fence = not fence
            continue
        boundary = fence or not s or s.startswith("#") or UNIT_START.match(s)
        if boundary and cur:
            yield start, " ".join(cur)
            cur = []
        if fence or not s or s.startswith("#"):
            continue
        if not cur:
            start = no
        cur.append(s)
    if cur:
        yield start, " ".join(cur)


def open_section_filled(lines: list[str]) -> bool | None:
    """None — раздела нет; False — есть, но пуст."""
    for i, line in enumerate(lines):
        if re.match(r"^##\s+Открыто\s*$", line):
            for rest in lines[i + 1 :]:
                if rest.startswith("#"):
                    return False
                if rest.strip():
                    return True
            return False
    return None


def check_file(path: Path, shown: str) -> list[str]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    out: list[str] = []
    if path.name != README:
        head = "\n".join(lines[:HEADER_LINES])
        if not re.search(r"статус", head, re.IGNORECASE):
            out.append(f"{shown}:1: в шапке нет статуса")
        if not re.search(r"владелец дельт", head, re.IGNORECASE):
            out.append(f"{shown}:1: в шапке нет владельца дельт")
        filled = open_section_filled(lines)
        if filled is None:
            out.append(f"{shown}: нет раздела «Открыто»")
        elif not filled:
            out.append(f"{shown}: раздел «Открыто» пуст")
    for no, unit in units(text):
        impl = IMPLEMENTATION.search(unit) if path.name != README else None
        if impl:
            out.append(f"{shown}:{no}: способ реализации в спеке — «{impl.group(0)}» (правило 10)")
        state = STATE_ALONE.search(unit)
        if not state and TASK_REF.search(unit):
            state = STATE.search(unit)
        if state:
            word = " ".join(state.group(0).split())
            out.append(f"{shown}:{no}: состояние задачи в спеке — «{word}»")
    return out


def scenarios_dir(root: Path) -> str:
    """Каталог сценариев от корня проекта; пусто — проект его не назвал."""
    conf = root / ".agents" / "guards.conf"
    if not conf.is_file():
        return ""
    m = CONF_SCENARIOS.search(conf.read_text(encoding="utf-8"))
    return m.group(1).strip().strip("/") if m else ""


def scenario_headers(root: Path, rel: str) -> list[tuple[str, str | None, str | None]]:
    """(путь от корня, задача, спека) по каждому сценарию каталога.

    Сценарий — любой файл каталога, кроме README, скрытых, лежащих в скрытом каталоге
    (локальные записи и кэш прогонов) и в `lib/`:
    общий код проигрывателя сценарием не является.
    """
    base = root / rel
    found = []
    for path in sorted(p for p in base.rglob("*") if p.is_file()):
        parts = path.relative_to(base).parts
        hidden = any(part.startswith(".") for part in parts)
        if path.name.startswith("README") or hidden or "lib" in parts[:-1]:
            continue
        try:
            head = "\n".join(path.read_text(encoding="utf-8").splitlines()[:HEADER_LINES])
        except (UnicodeDecodeError, OSError):
            continue
        task = HEADER_TASK.search(head)
        spec = HEADER_SPEC.search(head)
        found.append((
            str(path.relative_to(root)),
            task.group(1) if task else None,
            spec.group(1) if spec else None,
        ))
    return found


def check_scenarios(root: Path, specs: Path, rel: str) -> list[str]:
    if not (root / rel).is_dir():
        return [f"{rel}: каталога сценариев нет, а ACCEPTANCE_SCENARIOS_DIR его называет"]
    out: list[str] = []
    named = re.compile(rf"(?<![\w/.-]){re.escape(rel)}/[\w./-]*[\w-]")
    for path in sorted(specs.glob("*.md")) if specs.is_dir() else []:
        shown = str(path.relative_to(root))
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in named.finditer(line):
                if not (root / m.group(0)).exists():
                    out.append(f"{shown}:{no}: названный сценарий {m.group(0)} отсутствует")
    for shown, task, spec in scenario_headers(root, rel):
        if task is None:
            out.append(f"{shown}:1: в шапке сценария нет task: org/repo#N")
        if spec is None:
            out.append(f"{shown}:1: в шапке сценария нет spec: specs/<файл>.md")
        elif not (root / spec).is_file():
            out.append(f"{shown}:1: spec называет {spec}, такой спеки нет")
    return out


def as_list(value: object) -> list[str]:
    if value is None:
        return []
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]


def check_entry(root: Path, no: int, entry: object) -> list[str]:
    if not isinstance(entry, dict):
        return [f"{INDEX}: запись {no} — не словарь"]
    where = f"{INDEX}: {entry.get('path') or f'запись {no}'}"
    out = [f"{where}: нет поля {f}" for f in REQUIRED if not entry.get(f)]
    status = entry.get("status")
    if status and status not in STATUSES:
        out.append(f"{where}: статус «{status}» не из {', '.join(STATUSES)}")
    path = root / str(entry.get("path", ""))
    if entry.get("path") and not path.is_file():
        out.append(f"{where}: файла нет")
    traced = [t for f in TRACE for t in as_list(entry.get(f))]
    if status == "distilled" and not traced:
        out.append(f"{where}: distilled без {' или '.join(TRACE)}")
    for target in traced:
        if not (root / target.split("#")[0]).is_file():
            out.append(f"{where}: {target} не существует")
    origin = entry.get("origin")
    if origin is not None:
        if not isinstance(origin, dict) or set(origin) - set(ORIGIN):
            out.append(f"{where}: origin — словарь из {', '.join(ORIGIN)}")
        elif origin.get("sha256") and path.is_file():
            if hashlib.sha256(path.read_bytes()).hexdigest() != str(origin["sha256"]).lower():
                out.append(f"{where}: sha256 не совпадает с файлом")
    return out


def domain_owners(readme: Path) -> list[str]:
    """Сущность из таблицы «Домены» в двух строках — два владельца."""
    if not readme.is_file():
        return []
    owner: dict[str, str] = {}
    out = []
    section = False
    for no, line in enumerate(readme.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("## "):
            section = line.strip() == "## Домены"
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not section or len(cells) < 3 or set(cells[0]) <= set("-: ") or cells[0] == "Спека":
            continue
        spec = cells[0]
        for name in (n.strip(" `*") for n in cells[2].split(",")):
            key = name.casefold()
            if not key:
                continue
            if key in owner and owner[key] != spec:
                out.append(f"specs/{README}:{no}: «{name}» объявлена в {owner[key]} и {spec}")
            owner.setdefault(key, spec)
    return out


def check_incoming(root: Path, specs: Path) -> list[str]:
    try:
        entries = yaml.safe_load((root / INDEX).read_text(encoding="utf-8")) or []
    except yaml.YAMLError as exc:
        return [f"{INDEX}: не читается — {exc}"]
    if not isinstance(entries, list):
        return [f"{INDEX}: не список записей"]
    out = [line for no, e in enumerate(entries, 1) for line in check_entry(root, no, e)]
    listed = {str(e.get("path")) for e in entries if isinstance(e, dict)}
    for path in sorted(p for p in (root / INCOMING).rglob("*") if p.is_file()):
        rel = str(path.relative_to(root))
        if rel not in listed and path.name != README and path != root / INDEX:
            out.append(f"{rel}: нет в {INDEX}")
    for path in sorted(specs.glob("*.md")) if specs.is_dir() else []:
        head = "\n".join(path.read_text(encoding="utf-8").splitlines()[:HEADER_LINES])
        if path.name != README and not SPEC_SOURCES.search(head):
            out.append(f"{path.relative_to(root)}:1: в шапке нет «Источники:»")
    return out + domain_owners(specs / README)


def check(specs: Path) -> list[str]:
    base = specs.parent
    out = []
    if specs.is_dir():
        out = [
            line
            for path in sorted(specs.glob("*.md"))
            for line in check_file(path, str(path.relative_to(base)))
        ]
    rel = scenarios_dir(base)
    if rel:
        out += check_scenarios(base, specs, rel)
    if (base / INDEX).is_file():
        out += check_incoming(base, specs)
    return out


GOOD = """# Спека: ядро

> **Статус: provisional.** Владелец дельт: техлид.

Сущность ведёт [a#12](x) *(дельта 01.09)*.

## Открыто

- Название в поиске: открыто или только метки.
"""

CASES: dict[str, tuple[str, set[str]]] = {
    "good.md": (GOOD, set()),
    "no-open.md": (GOOD.split("## Открыто")[0], {"нет раздела"}),
    "empty-open.md": (GOOD.split("## Открыто")[0] + "## Открыто\n\n## Дальше\n\nтекст\n", {"пуст"}),
    "no-owner.md": (GOOD.replace(" Владелец дельт: техлид.", ""), {"владельца дельт"}),
    "no-status.md": (GOOD.replace("**Статус: provisional.** ", ""), {"статуса"}),
    "impl.md": (
        GOOD.replace(
            "Сущность ведёт",
            "Статус — хранимое поле, меняет одна функция записи\n"
            "([контур](../.agents/rules/16.md)).\n\nПубликация и замена — в той же транзакции.\n\n"
            "Проверка падает на подложенном браке.\n\nОплата — транзакция банка.\n\nСущность ведёт",
        ),
        {"«хранимое поле»", "«в той же транзакции»", "«подложенн»"},
    ),
    README: (
        "# Спеки\n\n1. Доступ — [a#171](x); события — [a#173](x).\n"
        "   Все три открыты, все три — до цепочек.\n\n"
        "4. Показ ленты — [a#189](x), заведена\n   28.08.2026.\n\n"
        "- Позиция в порядке не названа — открыто.\n\n"
        "- Экстренная ситуация — работает (B-005). Сценарий после —\n  открыт.\n\n"
        "«Отметь, что задача закрыта» — договорённость, которую держит робот.\n\n"
        "```\n#5 закрыта\n```\n\n"
        "| Что | Где |\n|---|---|\n| Память | решено 28.08, задача не заведена |\n",
        {"«открыты»", "«заведена 28.08»", "«не заведена»"},
    ),
}

# Каталог сценариев: файл → что отчёт обязан о нём сказать. Пустое множество —
# обязан промолчать.
SCENARIOS: dict[str, tuple[str, set[str]]] = {
    "scenarios/01-good.sh": ("#!/bin/sh\n# task: org/app#5\n# spec: specs/good.md#1\n", set()),
    "scenarios/ui/02-good.json": ('{\n  "task": "org/app#6",\n  "spec": "specs/good.md"\n}\n', set()),
    "scenarios/03-no-task.sh": ("#!/bin/sh\n# spec: specs/good.md\n", {"нет task"}),
    "scenarios/04-bare-task.sh": ("#!/bin/sh\n# task: #7\n# spec: specs/good.md\n", {"нет task"}),
    "scenarios/05-no-spec.sh": ("#!/bin/sh\n# task: org/app#8\n", {"нет spec"}),
    "scenarios/06-lost-spec.sh": ("#!/bin/sh\n# task: org/app#9\n# spec: specs/gone.md\n", {"такой спеки нет"}),
    "scenarios/lib/stand.sh": ("# общий код, не сценарий\n", set()),
    "scenarios/.cache/rec.json": ('{"content": "запись прогона, не сценарий"}\n', set()),
    "scenarios/README.md": ("# Сценарии\n", set()),
}
SPEC_NAMING = GOOD + "\n1. Принято, когда проходит `scenarios/01-good.sh` и scenarios/99-gone.sh.\n"


def scenario_selftest() -> int:
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "specs").mkdir()
        (root / "specs" / "good.md").write_text(SPEC_NAMING, encoding="utf-8")
        for rel, (text, _) in SCENARIOS.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")

        silent = check(root / "specs")
        if silent:
            failed += 1
            print(f"✗ без ACCEPTANCE_SCENARIOS_DIR каталог сценариев проверен: {silent}")

        (root / ".agents").mkdir()
        (root / ".agents" / "guards.conf").write_text("ACCEPTANCE_SCENARIOS_DIR='scenarios'\n", encoding="utf-8")
        report = check(root / "specs")
        for rel, (_, expected) in SCENARIOS.items():
            got = [line for line in report if line.startswith(f"{rel}:")]
            missing = {e for e in expected if not any(e in line for line in got)}
            extra = [line for line in got if not any(e in line for e in expected)]
            if missing or extra:
                failed += 1
                print(f"✗ {rel}: не найдено {sorted(missing)}, лишнее {extra}")
        spec_lines = [line for line in report if line.startswith("specs/good.md")]
        if spec_lines != ["specs/good.md:11: названный сценарий scenarios/99-gone.sh отсутствует"]:
            failed += 1
            print(f"✗ спека, называющая сценарии: {spec_lines}")

        (root / ".agents" / "guards.conf").write_text("ACCEPTANCE_SCENARIOS_DIR='нет'\n", encoding="utf-8")
        if not any("каталога сценариев нет" in line for line in check(root / "specs")):
            failed += 1
            print("✗ названный, но отсутствующий каталог сценариев не замечен")
    return failed


SNAPSHOT = "снимок как получен\n"
SOURCED = GOOD.replace("техлид.", "техлид.\n> Источники: docs/incoming/a.md.")
DOMAINS = "# Спеки\n\n## Домены\n\n| Спека | Хранит | Ключевые сущности |\n|---|---|---|\n| core.md | ядро | Организация, `Роль` |\n"


def incoming_index(**over: object) -> str:
    entry: dict[str, object] = {
        "path": "docs/incoming/a.md", "received": "2026-09-16", "source": "владелец продукта",
        "status": "distilled", "distilled_into": ["specs/core.md"],
        "origin": {"repo": "org/app", "commit": "abc1234", "path": "a.md",
                   "sha256": hashlib.sha256(SNAPSHOT.encode()).hexdigest()},
    }
    entry.update(over)
    return yaml.safe_dump([{k: v for k, v in entry.items() if v is not None}], allow_unicode=True)


PROVENANCE_OK: dict[str, str] = {
    "specs/core.md": SOURCED,
    "specs/README.md": DOMAINS,
    "docs/incoming/a.md": SNAPSHOT,
    "docs/incoming/README.md": "# Входящие\n",
    str(INDEX): incoming_index(),
}
# Каждый дефект отдельно: что поменять в корректном проекте → что отчёт обязан сказать.
PROVENANCE: dict[str, tuple[dict[str, str | None], str]] = {
    "файл вне индекса": ({"docs/incoming/b.md": "новое\n"}, "b.md: нет в"),
    "запись без файла": ({"docs/incoming/a.md": None}, "файла нет"),
    "distilled без следа": ({str(INDEX): incoming_index(distilled_into=None)}, "distilled без"),
    "след в пустоту": ({str(INDEX): incoming_index(distilled_into=["specs/gone.md"])}, "gone.md не существует"),
    "спека без источников": ({"specs/core.md": GOOD}, "нет «Источники:»"),
    "два владельца": ({"specs/README.md": DOMAINS + "| roles.md | роли | роль |\n"}, "объявлена в core.md и roles.md"),
    "чужой sha256": ({"docs/incoming/a.md": "переписан\n"}, "sha256 не совпадает"),
    "неизвестный статус": ({str(INDEX): incoming_index(status="accepted")}, "статус «accepted»"),
    "нет обязательного поля": ({str(INDEX): incoming_index(source=None)}, "нет поля source"),
}


def provenance_selftest() -> int:
    def run(files: dict[str, str | None]) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, text in files.items():
                if text is not None:
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_text(text, encoding="utf-8")
            return check(root / "specs")

    failed = 0
    if report := run(PROVENANCE_OK):
        failed += 1
        print(f"✗ корректный проект с индексом дал отчёт: {report}")
    if report := run({**PROVENANCE_OK, str(INDEX): None, "specs/core.md": GOOD}):
        failed += 1
        print(f"✗ проект без индекса получил строки происхождения: {report}")
    for name, (over, expected) in PROVENANCE.items():
        report = run({**PROVENANCE_OK, **over})
        if not any(expected in line for line in report):
            failed += 1
            print(f"✗ {name}: нет «{expected}» в {report}")
    return failed


def selftest() -> int:
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        specs = Path(tmp) / "specs"
        specs.mkdir()
        for name, (text, _) in CASES.items():
            (specs / name).write_text(text, encoding="utf-8")
        report = check(specs)
        for name, (_, expected) in CASES.items():
            got = [line for line in report if line.startswith(f"specs/{name}")]
            missing = {e for e in expected if not any(e in line for line in got)}
            extra = [line for line in got if not any(e in line for e in expected)]
            if missing or extra:
                failed += 1
                print(f"✗ {name}: не найдено {sorted(missing)}, лишнее {extra}")
        if check(Path(tmp) / "нет") != []:
            failed += 1
            print("✗ проект без specs/ дал отчёт")
    failed += scenario_selftest()
    failed += provenance_selftest()
    total = len(CASES) + 1 + len(SCENARIOS) + 3 + len(PROVENANCE) + 2
    if failed:
        print(f"specs-check: провалено {failed} из {total}")
        return 1
    print(f"✓ specs-check: {total} контрольных случаев")
    return 0


def main(argv: list[str]) -> int:
    if argv[1:2] == ["--selftest"]:
        return selftest()
    root = Path(__file__).resolve().parents[2]
    specs = Path(argv[1]) if len(argv) > 1 else root / "specs"
    report = check(specs)
    for line in report:
        print(line)
    return 1 if report else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
