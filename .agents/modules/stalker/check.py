#!/usr/bin/env python3
"""Установка runtime и проверка сборки: обёртка над agent-braille.

Runtime не редактируется здесь: `install`, `check-runtime` и `check-build`
исполняет канон `agent-braille` (github.com/blurman-ai/agent-braille), а этот
файл только находит канон, снимает копию прежнего имени и передаёт команду.
Копия в `runtime/` — байт в байт то, что кладёт канон; --selftest это сверяет.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRAILLE = Path("bin/braille.mjs")
BRAILLE_ENV = "BRAILLE_HOME"
# Где канон лежит на машинах команды по умолчанию: сначала аргумент --braille,
# потом BRAILLE_HOME, потом эти два места.
DEFAULT_BRAILLE = (Path.home() / "projects/agent-braille", Path.home() / "projects/idealab/agent-braille")

HEADER = "// Managed by baseline:".encode()
LEGACY_HEADER = "// Ведомый файл baseline:".encode()
HELPER = HERE / "scripts/check-stalker-build.mjs"
HELPER_TARGET = Path("scripts/check-stalker-build.mjs")

# Копия v5, положенная самим baseline: канон узнаёт только свой заголовок и такую
# копию не перезапишет. Файлы приложения рядом (свой overlay.ts) не трогаются.
V5_DIR = Path("src/shared/stalker")
# Где копия лежала до v5, пока модуль назывался frontend-agent (dgtls/baseline#210).
RETIRED = [Path("src/shared/agent") / name for name in (
    "actions.ts", "agent.browser.test.ts", "bootstrap.ts", "busy.ts", "errors.ts",
    "inspect.ts", "install.ts", "tools.ts")] + [Path("scripts/check-agent-build.mjs")]


def braille_at(path: Path) -> Path | None:
    return path.resolve() if (path / BRAILLE).is_file() else None


def find_braille(explicit: Path | None) -> Path | None:
    """Названный канон не подменяется умолчанием: опечатка в пути иначе ищет не там."""
    if explicit:
        return braille_at(explicit)
    if os.environ.get(BRAILLE_ENV):
        return braille_at(Path(os.environ[BRAILLE_ENV]))
    for candidate in DEFAULT_BRAILLE:
        found = braille_at(candidate)
        if found:
            return found
    return None


def braille_missing(explicit: Path | None) -> list[str]:
    if explicit:
        return [f"{explicit}: не канон agent-braille — там нет {BRAILLE}"]
    tried = [f"${BRAILLE_ENV}"] if os.environ.get(BRAILLE_ENV) else []
    tried += [str(path) for path in DEFAULT_BRAILLE]
    return [f"канона agent-braille нет: искали {', '.join(tried)}; "
            f"укажите --braille <каталог> или {BRAILLE_ENV}"]


def run_braille(braille: Path, args: list[str], echo: bool = True) -> int:
    """Ответ канона как есть: его код возврата решает, зелёный ли случай."""
    node = shutil.which("node")
    if not node:
        if echo:
            print("node не найден: канон agent-braille — скрипт на Node")
        return 1
    done = subprocess.run([node, str(braille / BRAILLE), *args], capture_output=True, text=True)
    if echo:
        if done.stdout:
            print(done.stdout, end="")
        if done.stderr:
            print(done.stderr, end="", file=sys.stderr)
    return done.returncode


# --- своя прежняя копия -------------------------------------------------------

def retire_own_runtime(frontend: Path, install: bool) -> list[str]:
    """Снимает файлы runtime со своим заголовком: их место занимает копия канона."""
    directory = frontend / V5_DIR
    if not directory.is_dir():
        return []
    problems = []
    for path in sorted(directory.glob("*.ts")):
        if not path.read_bytes().startswith((HEADER, LEGACY_HEADER)):
            continue
        if install:
            path.unlink()
        else:
            problems.append(f"{path}: копия runtime от baseline — check.py --install заменит её копией канона")
    return problems


# --- копия прежнего имени ----------------------------------------------------

def retire_old_copy(frontend: Path, install: bool) -> list[str]:
    """Снимает ведомые файлы, положенные baseline до v5. Чужие файлы не трогает."""
    problems = []
    for relative in RETIRED:
        old = frontend / relative
        if not old.is_file() or not old.read_bytes().startswith((HEADER, LEGACY_HEADER)):
            continue
        if install:
            old.unlink()
        else:
            problems.append(f"{old}: старая копия frontend-agent — check.py --install снимет её, импорт перевести на src/shared/stalker")
    if install:
        for directory in {(frontend / relative).parent for relative in RETIRED}:
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
    return problems


# --- сборка приложения -------------------------------------------------------

def check_helper(frontend: Path, install: bool) -> list[str]:
    """Скрипт проверки сборки, который кладёт baseline: канон его не ставит."""
    dest = frontend / HELPER_TARGET
    if dest.is_file() and dest.read_bytes() == HELPER.read_bytes():
        return []
    if install and (not dest.exists() or dest.read_bytes().startswith((HEADER, LEGACY_HEADER))):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(HELPER, dest)
        return []
    return [f"{dest}: {HELPER_TARGET.name} разошёлся с baseline или отсутствует"]


def frontend_problems(braille: Path, frontend: Path, install: bool, echo: bool = True, adapter: str = "vite") -> list[str]:
    own = retire_own_runtime(frontend, install)
    # Копия baseline: канон назвал бы каждый файл по отдельности, а чинится это
    # одним накатом. Показываем причину, а не список следствий.
    if own and not install:
        return own + check_helper(frontend, install)
    problems = own + retire_old_copy(frontend, install)
    if install:
        code = run_braille(braille, ["install", str(frontend), "--adapter", adapter], echo)
        if code:
            problems.append(f"{frontend}: канон не установил runtime (код {code})")
        else:
            code = run_braille(braille, ["check-runtime", str(frontend), "--adapter", adapter], echo)
            if code:
                problems.append(f"{frontend}: после установки runtime не совпал с каноном (код {code})")
    else:
        code = run_braille(braille, ["check-runtime", str(frontend), "--adapter", adapter], echo)
        if code:
            problems.append(f"{frontend}: runtime разошёлся с каноном agent-braille (код {code})")
    problems += check_helper(frontend, install)
    return problems


def dist_problems(braille: Path, dist: Path, expect: str, echo: bool = True) -> list[str]:
    code = run_braille(braille, ["check-build", str(dist), expect], echo)
    return [] if not code else [f"{dist}: сборка не совпала с ожиданием {expect} (код {code})"]


# --- самопроверка ------------------------------------------------------------

def selftest(braille: Path | None) -> None:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        assert braille_missing(root / "nowhere"), "отсутствие канона обязано быть названо"
        old_root = root / "old"
        old_runtime = old_root / "src/shared/agent/install.ts"
        old_runtime.parent.mkdir(parents=True)
        old_runtime.write_text("// Managed by baseline: update through frontend-agent/check.py --install.\n")
        own = old_root / "src/shared/agent/own.ts"
        own.write_text("// своё приложение\n")
        assert retire_old_copy(old_root, False), "старая ведомая копия обязана быть красной"
        assert not retire_old_copy(old_root, True)
        assert not old_runtime.exists(), "накат обязан снять старую ведомую копию"
        assert own.exists(), "свой файл в старом каталоге накат не трогает"
        helper_root = root / "helper"
        assert check_helper(helper_root, False), "без скрипта сборки frontend обязан быть красным"
        assert not check_helper(helper_root, True)
        assert not check_helper(helper_root, False)
        (helper_root / HELPER_TARGET).write_text("// чужой скрипт\n")
        assert check_helper(helper_root, True), "чужой файл нельзя затереть"
        assert (helper_root / HELPER_TARGET).read_text() == "// чужой скрипт\n"

        if braille is None:
            print("stalker selftest: копия прежнего имени, скрипт сборки — ok; "
                  f"случаи канона пропущены: {braille_missing(None)[0]}")
            return

        mirror = HERE / "runtime"
        canon = braille / "runtime"
        spread = sorted(name for name in os.listdir(mirror) if name.endswith(".ts"))
        assert spread == sorted(name for name in os.listdir(canon) if name.endswith(".ts")), \
            "в копии runtime другой список файлов, чем у канона"
        for name in spread:
            assert (mirror / name).read_bytes() == (canon / name).read_bytes(), f"runtime/{name} разошёлся с каноном"

        quiet = False
        front = root / "frontend"
        assert frontend_problems(braille, front, False, quiet), "пустой frontend обязан быть красным"
        own = front / V5_DIR / "install.ts"
        own.parent.mkdir(parents=True)
        own.write_text("// Managed by baseline: update through stalker/check.py --install.\n")
        kept = front / V5_DIR / "overlay.ts"
        kept.write_text("// своя ручка приложения\n")
        found = frontend_problems(braille, front, False, quiet)
        assert any("копия runtime от baseline" in one for one in found), f"копия baseline обязана быть красной: {found}"
        assert not frontend_problems(braille, front, True, quiet), "накат канона обязан заменить копию baseline"
        assert "agent-braille" in own.read_text(), "накат обязан положить копию канона"
        assert kept.read_text() == "// своя ручка приложения\n", "свой файл рядом накат не трогает"
        assert not frontend_problems(braille, front, False, quiet), "установленный runtime обязан совпадать"
        installed = front / "src/shared/stalker/bootstrap.ts"
        installed.write_bytes(installed.read_bytes() + b"\n// drift\n")
        assert frontend_problems(braille, front, False, quiet), "дрейф обязан быть красным"
        assert not frontend_problems(braille, front, True, quiet)
        installed.write_text("// чужой код\n")
        assert frontend_problems(braille, front, True, quiet), "чужой файл нельзя затереть"
        assert installed.read_text() == "// чужой код\n"

        next_root = root / "next"
        assert not frontend_problems(braille, next_root, True, quiet, adapter="next")
        assert not (next_root / "src/shared/stalker/bootstrap.ts").exists(), "next не должен получать vite-bootstrap"
        assert not list((next_root / "src/shared/stalker").glob("*.test.ts")), "next не должен получать browser-тесты в src"
        assert not frontend_problems(braille, next_root, False, quiet, adapter="next")
        assert frontend_problems(braille, next_root, False, quiet), "копию next проверка vite обязана краснить"

        dist = root / "dist"
        assert dist_problems(braille, dist, "disabled", quiet), "отсутствие сборки не доказывает исключение API"
        dist.mkdir()
        (dist / "main.js").write_bytes(b"console.log('app')")
        assert not dist_problems(braille, dist, "disabled", quiet)
        assert dist_problems(braille, dist, "enabled", quiet)
        marker = (canon / "install.ts").read_text()
        marker = marker.split('version: "')[1].split('"')[0].encode()
        (dist / "stalker.js").write_bytes(marker)
        assert not dist_problems(braille, dist, "enabled", quiet)
        assert dist_problems(braille, dist, "disabled", quiet), "утечка API в prod обязана быть красной"

    print("stalker selftest: копия runtime, установка, замена копии baseline, дрейф, чужие файлы, старая копия, обе сборки — ok")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--braille", type=Path, help=f"каталог канона agent-braille (или ${BRAILLE_ENV})")
    parser.add_argument("--frontend", type=Path, help="путь к frontend с src/")
    parser.add_argument("--adapter", choices=("vite", "next"), default="vite", help="адаптер установки канона")
    parser.add_argument("--install", action="store_true", help="положить или обновить runtime из канона")
    parser.add_argument("--dist", type=Path, help="проверить собранный frontend")
    parser.add_argument("--expect", choices=("enabled", "disabled"))
    args = parser.parse_args()
    if args.selftest:
        selftest(find_braille(args.braille))
        return 0
    if not args.frontend and not args.dist:
        parser.error("нужен --frontend или --dist")
    if args.dist and not args.expect:
        parser.error("для --dist нужен --expect enabled|disabled")
    braille = find_braille(args.braille)
    if not braille:
        print("\n".join(braille_missing(args.braille)))
        return 1
    problems = frontend_problems(braille, args.frontend, args.install, adapter=args.adapter) if args.frontend else []
    if args.dist:
        problems += dist_problems(braille, args.dist, args.expect)
    for problem in problems:
        print(problem)
    if not problems:
        print("stalker: ok")
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
