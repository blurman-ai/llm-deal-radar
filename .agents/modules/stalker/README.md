# stalker — «сталкер»

Структурное чтение интерфейса и действия агента через `window.stalker`.
Модуль входит в обычный накат `agent-init`; подключение к приложению явное.
Нужен DOM-браузер, runtime не зависит от React, Mantine или сервера.

Runtime — канон [agent-braille](https://github.com/blurman-ai/agent-braille):
`runtime/` здесь лежит байт в байт тем, что кладёт `braille install`, и правится
в каноне, а не в копии. До v2 мост звался `window.__agent`, модуль —
`frontend-agent`, флаг — `VITE_AGENT_API`. `window.__agent` и сейчас указывает на
тот же объект, что `window.stalker`: на нём ещё сидят проигрыватели
проектов, не накативших канон.

## Подключение

```bash
python3 .agents/modules/stalker/check.py --install --frontend frontend
```

`check.py` не держит свой эталон: он находит канон и передаёт ему
`braille install <frontend>` / `check-runtime <frontend>` /
`check-build <dist> enabled|disabled`. Канон ищется по `--braille <каталог>`,
затем `$BRAILLE_HOME`, затем `<дом>/projects/agent-braille` и
`<дом>/projects/idealab/agent-braille`. Не найден — check.py называет, где
искал, и выходит с кодом 1; своего runtime он не подставляет.
Копию, положенную раньше самим baseline (заголовок `// Managed by baseline:`),
`--install` снимает и кладёт на её место копию канона; файлы приложения рядом
(например, свой `overlay.ts`) остаются.

В точке входа Vite-приложения до первого запроса к серверу:

```ts
import { maybeInstallStalker } from "./shared/stalker/bootstrap";
maybeInstallStalker();
```

Точка входа дожидается установки, чтобы начальные запросы попали в диагностику.

Локально / на стенде: `VITE_STALKER=1 npm run dev` либо
`VITE_STALKER=1 npx vite build`. Prod собирается без флага. Одинаковый артефакт
нельзя одновременно считать продовым и инструментированным: флаг — сборочный.

Канон проверен на Vite. Для другого сборщика условие динамического импорта
задаёт адаптер приложения: в сборке без флага модуль либо не импортируется,
либо импорт заменяется пустым. В Next-проекте накат идёт с `--adapter next`:
Vite-bootstrap и браузерные тесты runtime в `src/` не кладутся. Проверка сборки
читает статические JS-файлы каталога с `--expect enabled|disabled`.

Сборка берёт файлы из `src/shared/stalker`, поэтому Docker-контекст frontend
остаётся самостоятельным. Проверка в CI ловит расхождение с каноном:

```bash
python3 .agents/modules/stalker/check.py --frontend frontend
python3 .agents/modules/stalker/check.py --dist frontend/dist --expect disabled
# После отдельной сборки с VITE_STALKER=1:
python3 .agents/modules/stalker/check.py --dist frontend/dist --expect enabled
python3 .agents/modules/stalker/check.py --selftest
```

`check.py` также кладёт `scripts/check-stalker-build.mjs` — обёртку для npm-скрипта
приложения (`node scripts/check-stalker-build.mjs <dist> enabled|disabled`).
Её сверка — своя, не канонная: файл принадлежит baseline.

## Состояния экрана

Словарь объявлен один раз, в `runtime/screenState.ts`:
`loading`, `ready`, `empty`, `error`. Других значений быть не должно.

```ts
import { queryScreenState, screenRootProps } from "./shared/stalker/screenState";

<main {...screenRootProps("people", queryScreenState(query))}>
<span {...screenFactProps("count", items.length)} />
```

`queryScreenState({status, isEmpty})` переводит состояние запроса в состояние
экрана: `pending` → `loading`, `error` → `error`, пустой результат → `empty`,
иначе `ready`. `combineScreenStates(states)` складывает состояния частей экрана:
ошибка важнее загрузки, `empty` — только когда пусты все. `screenRootProps`
ставит `data-testid="screen.<имя>"`, `data-state` и `aria-busy` на время
загрузки; `screenFactProps` — `data-fact` / `data-fact-value` для того, чего не
видно на экране.

## Контракт экрана

Мост — единственный путь сценария к экрану. Проигрыватель не ходит в DOM мимо
`window.stalker` (`document.querySelector`, клавиатура и мышь Playwright), продукт
не получает `data-testid` ради обхода ограничения моста, экранное действие не
подменяется HTTP-шагом. Не хватает команды — она добавляется в каноне
`agent-braille`, с контрольным случаем, и приезжает сюда `check.py --install`.

Корень страницы: `data-testid="screen.<имя>"`, `data-state` из перечисленных выше
состояний. Кнопки и поля доступны по роли и имени; `data-testid` делает цель
действия однозначной.

```js
window.stalker.screen() // имя, состояние, elements, facts, overlays, alerts, URL
window.stalker.busy()   // незаконченные дела страницы; пустой объект — покой
window.stalker.data()   // снимки слоя данных приложения (registerDataSource)
window.stalker.find({ role: "button", name: "Сохранить" })
window.stalker.impl()   // счётчики data-impl: live/mock/stub и кто без метки
window.stalker.text()   // видимый текст экрана; text("testid") — одного элемента
window.stalker.page()   // scroll/client размеры документа и overflowX
window.stalker.act("save", "click")                  // строка — data-testid
window.stalker.act({ role: "button", name: "Сохранить" }, "click")
window.stalker.act({ testid: "editor.name" }, "type", "Документ")
window.stalker.act({ testid: "editor.role" }, "select", "owner")
window.stalker.layout("save", "cancel")
window.stalker.errors({ clear: true })
window.stalker.tools // описания функций для инструмента браузера
```

`act` поддерживает click/focus/type/select/clear; type заменяет значение
целиком. Цель — testid строкой или тот же запрос, что у `find`; больше одного
видимого совпадения — `ambiguous`, молча первый не нажимается. Нет цели —
`not_found`, выключенный элемент — `disabled`, перекрытый — `occluded` с
перекрывающим элементом, неподходящий ввод — `unsupported`; поле `readonly`
на type/select/clear тоже отвечает `unsupported`. Нажатия клавиш и загрузка
файлов — шаги исполнителя (`press`, `upload`), Playwright, а не мост.
DOM-события ввода доходят до контролируемых полей React.
Выбор из списка, кроме нативного `select`: `click` по полю, затем `click` по
элементу с `role="option"` — пункты открытого списка и меню входят в `find`;
пункты закрытого списка видны с нулевым прямоугольником.
Имя элемента считается без частей под `aria-hidden` (звёздочка обязательного
поля в имя не входит); `find({name})` сравнивает имя точно, а
`contains: true` переводит сравнение на подстроку без учёта регистра.
У поля нулевого размера рамка берётся по связанной подписи; перекрытие
проверяется по центру и углам рамки, `clipped` означает обрезку предком с
`overflow` (`hidden`, `auto`, `scroll`, `clip`).
`screen().facts` читает `data-fact` и `data-fact-value`, `overlays` — видимые
диалоги, меню и списки. `tools` описывает девять функций моста;
если браузер предоставляет `navigator.modelContext`, модуль регистрирует их там.

Значение поля пароля или поля с секретным именем (`парол`, `password`, `secret`,
`token`, `cookie`, `api-key`) канон не отдаёт ни в `find`, ни в `screen`.
HTTP-ошибка fetch или XMLHttpRequest
содержит статус, метод, путь без query и только `detail.code`; полный ответ
сервера не сохраняется. `errors()` возвращает также ошибки console, исключения
и unhandled rejection и переживает переход: у записи есть `path` и `at`.
Приложение отвечает за отсутствие секретов в этих сообщениях.

Туры и подсказки выключаются самим исполнителем:
`agentTurnedOff("onboarding")` из `runtime/switches.ts` читает
`localStorage["agent.off"]` и всегда `false` в сборке без флага.

## Решения и происхождение

- Runtime, словарь состояний и исполнитель сценариев живут в каноне
  `agent-braille`; здесь лежит его копия и обёртка. Расхождение с каноном
  ловится `check-runtime`, а не сверкой двух наших редакций.
- Общий DOM-контракт сохраняет подход работающих интерфейсов приёмки двух
  проектов команды. Источники и замер — `docs/sources.md` в baseline.
- Включение флагом и проверка обеих сборок сохраняют инструмент на стенде,
  исключая его из обычного продового артефакта.
- Модуль поставляется всем проектам; ни стек, ни каталог приложения накат не
  угадывает.
- Скриншоты остаются отдельной проверкой визуального оформления; этот API
  сообщает структуру, состояния и геометрию, но не оценивает дизайн.

`check.py --selftest` имеет положительные и отрицательные случаи для наката,
дрейфа, защиты чужих файлов, старой копии, наличия сборки и утечки API в prod.
Случаи канона идут, когда канон найден; копия `runtime/` сверяется с ним байт в
байт. Браузерные контрольные случаи runtime едут вместе с накатом
(`busy.test.ts`, `inspect.test.ts`, `install.test.ts`, `switches.test.ts`).
Их запускает Vitest Browser с Playwright: `npm run test:browser -- src/shared/stalker`.
