# MESH FORGE

Расширение Blender (один ZIP), которое открывает типизированные операции моделирования для **Claude Code** через
локальный MCP-сервер. Claude не получает произвольный доступ к `bpy`: он вызывает зарегистрированные операции
со схемой параметров, каждая мутация проходит проверку схемы, выполняется в главном потоке Blender внутри
транзакции и откатывается при ошибке.

Никаких внешних генераторов (Tripo, Meshy, Hunyuan, ComfyUI) и сторонних LLM. Расширение не запрашивает API-ключ:
с Anthropic общается сам Claude Code.

## Текущее состояние (честно)

Версия **0.1.0**, разработка не завершена. Актуальный статус этапов — в [PROJECT_STATUS.md](PROJECT_STATUS.md);
при расхождении с этим файлом прав PROJECT_STATUS.md.

* Проверено тестами (PASS в PROJECT_STATUS): P00 аудит, P01 расширение (чистый профиль), P02 MCP
  (реальная сессия Claude Code → MCP → Blender), P03 реестр/транзакции/отмена.
* В работе (P04–P18): модули операций. На момент генерации справочника в живом реестре 146 операций в 22 категориях
  и 23 MCP-инструмента — см. [docs/OPERATIONS.md](docs/OPERATIONS.md) (генерируется из кода).
* Не начато: P19–P23 (автономный цикл brief→export, бенчмарки B01–B10, стабильность, релиз).
* Модуль `uv_pro` (собственный упаковщик UV, `uv.pack_pro`, `uv.auto`) — в работе: операции зарегистрированы,
  приёмка не завершена. Модули `organic` и `environment` добавлены недавно и также не приняты.
* Не реализовано: фоновый worker-режим и stdio-транспорт из docs/ARCHITECTURE.md; `scripts/run_benchmarks.ps1`.
* Качество «уровня художника» не заявляется: визуальные результаты должны подтверждаться реальными рендерами
  (см. `reports/`), а не метриками.

## Требования

* Blender **4.5 LTS** (тестировалось на 4.5.17), Windows 11 x64. В манифесте указано `blender_version_min = "4.2.0"`,
  но на 4.2–4.4 расширение не тестировалось. Другие ОС не тестировались.
* Claude Code (CLI или десктоп-приложение) с выполненным входом.
* GPU не обязателен: рендер по умолчанию EEVEE Next с откатом на Workbench / Cycles CPU.
* Сторонние Python-пакеты не нужны: используется Python и numpy, встроенные в Blender.

## Скачать

* **Плагин:** [MESH_FORGE.zip](https://github.com/haiqon/MeshForge/raw/main/dist/MESH_FORGE.zip) — ставится в Blender как есть
  (последняя сборка из ветки `main`; стабильные версии — на странице [Releases](https://github.com/haiqon/MeshForge/releases)).
* **Набор для друзей** (плагин + инструкция на русском + готовые промпты + шаблон проекта для Claude):
  [MeshForge_for_friends.zip](https://github.com/haiqon/MeshForge/raw/main/dist/MeshForge_for_friends.zip).

## Установка

1. Соберите ZIP (или возьмите готовый `dist/MESH_FORGE.zip`): `scripts\build.ps1`.
2. Blender → Edit → Preferences → **Get Extensions** → меню (стрелка справа вверху) → **Install from Disk…** →
   выберите `dist/MESH_FORGE.zip`.
   Либо из PowerShell: `scripts\install.ps1` (ставит в репозиторий `user_default` и включает).
3. Расширение запросит разрешения из манифеста: сеть (только локальный loopback-сервер) и файлы
   (чекпойнты, рендеры и экспорт в папке пользовательских данных).

Скрипты по умолчанию ищут Blender в `C:\Steam\steamapps\common\Blender\blender.exe`; другой путь —
параметр `-Blender "C:\...\blender.exe"`.

Удаление: Preferences → Get Extensions → MESH FORGE → Uninstall, либо `scripts\uninstall.ps1`.
**Внимание:** Blender при удалении расширения удаляет и его папку пользовательских данных (чекпойнты, outputs,
библиотека, токен) — сохраните нужные файлы заранее. (Комментарий в `scripts/uninstall.ps1` утверждает обратное;
это расхождение с кодом Blender 4.5, тестом не проверено.)

## Запуск MCP-сервера

3D Viewport → `N` → вкладка **MESH FORGE** → **Start**. Панель показывает `Running: http://127.0.0.1:55470/mcp`,
число сессий, запросов, задач в очереди и отклонённых неавторизованных запросов. Кнопки **Stop** / **Restart**
появляются, когда сервер запущен.

* Порт по умолчанию **55470** (Preferences → Add-ons → MESH FORGE → Port). Если порт занят, сервер пробует
  следующие девять (55471…55479) — смотрите фактический адрес в панели.
* Автозапуск: опция «Start MCP server with Blender» в настройках расширения (по умолчанию выключена).
* При первом запуске создаётся токен `mcp_token.secret` в папке пользовательских данных.

## Подключение Claude Code

**Вариант A — кнопка «Configure Claude Code»** (с подтверждением). Выполняет через найденный Claude CLI:

```
claude mcp add --transport http --scope user meshforge http://127.0.0.1:55470/mcp --header "Authorization: Bearer <TOKEN>"
```

(перед этим удаляет прежнюю запись `meshforge` в user scope). Если CLI не найден — кнопка сообщит об ошибке;
используйте **«Copy configuration»**: она кладёт эту же команду **с настоящим токеном** в буфер обмена
(не вставляйте её в чаты и логи). То же из PowerShell: `scripts\configure_claude.ps1 [-Port 55470]`.

**Вариант B — проектный `.mcp.json`.** Укажите «Claude project folder» в настройках и нажмите
**«Write project .mcp.json»**: запись `meshforge` вливается в существующий файл (делается бэкап
`.mcp.json.bak-<дата>`), токен записывается как ссылка `${MESHFORGE_TOKEN}` — задайте эту переменную окружения
перед запуском Claude Code. Кнопка берёт порт из настроек, а не фактический порт работающего сервера.

> **Предупреждение.** Если вы пишете `.mcp.json` вручную с реальным токеном в заголовке `Authorization`,
> файл содержит секрет: держите его вне git. В этом репозитории `.mcp.json` уже в `.gitignore`.

После настройки перезапустите сессию Claude Code (или переподключите сервер через `/mcp`) и проверьте:
`scripts\test_connection.ps1 <путь к mcp-config.json>` либо просто попросите Claude вызвать `meshforge_ping`.

## Первые запросы

Скилл `.claude/skills/meshforge/SKILL.md` подхватывается автоматически, когда Claude Code открыт в этой папке.
Примеры:

* «Проверь соединение с MESH FORGE и покажи доступные возможности».
* «Создай ящик 0.4×0.3×0.2 м с фаской 1 см, отрендери контактный лист и покажи».
* «Сделай корпус прибора: лофт по трём сечениям, вырез под экран, фаски; профиль small_prop, экспорт GLB для Godot».
* «Проверь топологию объекта Body, почини дубликаты и нормали, покажи метрики до/после».
* «Сделай UV, упакуй с отступом 8 px для 2048, назначь металл с потёртостями, запеки карты».
* «Создай чекпойнт before_arms, затем добавь шарниры; если силуэт стал хуже — откати».

Полный процесс и смысл каждого шага — в [docs/USER_GUIDE_RU.md](docs/USER_GUIDE_RU.md).

## Где лежат результаты

Все пользовательские данные — в папке данных расширения (вне каталога с кодом). Точный путь показан в
Preferences → Add-ons → MESH FORGE → строка «User data». Для установки в `user_default` на Windows это обычно

```
%APPDATA%\Blender Foundation\Blender\4.5\extensions\.user\user_default\meshforge\
```

| Путь | Содержимое |
|---|---|
| `outputs/<asset>/` | рабочая папка ассета: `brief.json` (создаёт `meshforge_create_asset`), `qa.json`, `export_last.json`, текстовые артефакты (`asset.save_file`: recipe.json, журнал итераций) |
| `outputs/renders/<timestamp>/` | контактные листы по умолчанию |
| `outputs/qa/<asset>/qa.json` | QA-отчёт, если у ассета нет рабочей папки с `brief.json` |
| `outputs/…` | экспорт с относительным путём |
| `checkpoints/` | постоянные чекпойнты (`.blend` + `.json`) |
| `tx/`, `tmp/` | временные снимки транзакций и рендеров |
| `library/<name>/` | локальная библиотека ассетов |
| `mcp_token.secret` | токен сервера |
| `diagnostics.json` | результат кнопки **Diagnostics** |

Переменные окружения: `MESHFORGE_HOME` переопределяет папку данных; `MESHFORGE_ALLOWED_PATHS` (список через `;`)
добавляет разрешённые корни для записи. Запись вне разрешённых корней отклоняется (`path_not_allowed`).
Если расширение установлено как legacy add-on, папка — `%LOCALAPPDATA%\MeshForge`.

## Модель безопасности

* Сервер слушает только `127.0.0.1`; проверяются заголовки `Host` и `Origin` (защита от DNS rebinding).
* Каждый запрос требует `Authorization: Bearer <token>` (сравнение за постоянное время); без токена — `401`.
  Токен не пишется в логи; вывод CLI маскируется.
* Тело запроса ограничено 2 МБ, только `application/json`, без batch-запросов.
* По сети нельзя передать произвольный Python/`bpy`: нет инструментов `exec`/`eval`; доступны только
  зарегистрированные операции, параметры проверяются по схеме до любой мутации, неизвестные параметры отклоняются.
* Операции изменяют только объекты управляемой коллекции **`MESHFORGE`**. Пользовательские объекты вне её не
  трогаются; чтобы работать с ними, их копируют внутрь операцией `scene.adopt`.
* Мутации транзакционны: снимок коллекции → выполнение → откат при ошибке или отмене.
* Сетевые потоки не обращаются к `bpy`: вызовы ставятся в очередь и выполняются таймером в главном потоке.
* **Это не песочница.** Расширение работает с правами вашего пользователя внутри процесса Blender; любой локальный
  процесс, знающий токен, может вызывать операции (включая запись файлов в разрешённые папки и запуск рендера,
  а `export.godot_smoke` запускает найденный исполняемый файл Godot). Ограничения — это аутентификация,
  схема и allowlist путей, а не изоляция.

Сменить токен: остановите сервер, удалите `mcp_token.secret`, нажмите Start и заново выполните
«Configure Claude Code» (отдельной кнопки ротации в интерфейсе нет).

## Устранение неполадок

| Симптом | Причина и действие |
|---|---|
| Сервер поднялся на 55471+ или ошибка `cannot bind MCP server near port …` | Порт 55470 занят (часто — вторым экземпляром Blender). Закройте его или смените Port в настройках; после смены порта повторите «Configure Claude Code». |
| `401 unauthorized`, в панели растёт «Rejected unauthorized requests» | Токен в Claude Code не совпадает с `mcp_token.secret` (другой профиль/версия Blender, токен пересоздан, не задана `MESHFORGE_TOKEN`). Повторите настройку. |
| `403 invalid Host header` / `origin not allowed` | Обращайтесь по `http://127.0.0.1:<port>/mcp`, не через прокси или внешнее имя хоста. |
| `404`/`400 unknown or missing Mcp-Session-Id` | Сервер перезапускался — сессии сброшены. Переподключите сервер в Claude Code (`/mcp`) или перезапустите сессию. |
| Инструмент вернул `status: queued`, `job_id`, «waiting for Blender main thread» | Главный поток Blender занят: модальный оператор, открытый диалог, рендер, длинная операция. Завершите действие в Blender; опрашивайте `meshforge_get_job_status` или отмените `meshforge_cancel_job`. `meshforge_ping` показывает `main_thread_responsive`. |
| Отмена не срабатывает мгновенно | Отмена кооперативная: задача в очереди не запустится, выполняющаяся остановится на ближайшей проверке и откатится. |
| Инструменты `meshforge_*` отсутствуют в Claude | Сервер не запущен либо не зарегистрирован; часть инструментов не показывается, если их операция не загрузилась. Нажмите **Diagnostics** — в `diagnostics.json` список операций и недоступных модулей. |
| Фоновый режим (`blender -b`) | Таймеры Blender без цикла событий не работают, автозапуск отключён; используйте `tools/serve_headless.py`, который сам прокачивает очередь. В фоне нет шага Undo и нет панели. `export.godot_smoke` возвращает `NOT_RUN`, если Godot не установлен. |
| `path_not_allowed` | Путь вне папки данных. Используйте относительный путь или добавьте корень в `MESHFORGE_ALLOWED_PATHS`. |

## Разработка

```powershell
scripts\run_tests.ps1                 # все тесты внутри Blender, отчёт work\test_report.json
scripts\run_tests.ps1 -Filter uv      # подмножество (-k)
scripts\build.ps1                     # dist\MESH_FORGE.zip через `blender --command extension build` + validate
scripts\clean_profile_test.ps1        # установка/включение/MCP/удаление в изолированном профиле
blender -b --factory-startup --python tools/gen_operations_doc.py -- docs/OPERATIONS.md   # справочник операций
blender -b --factory-startup --python tools/serve_headless.py -- --port 55470 --config-out work/e2e/mcp_config.json
```

Тесты — `tests/blender/test_*.py`, запускаются `tools/run_blender_tests.py` в `blender -b --factory-startup`
с временной `MESHFORGE_HOME`. Каталог `tests/unit` пуст. Новая операция — функция с декоратором `@operation`
в `src/meshforge/ops/<module>.py` (контракт: `src/meshforge/core/registry.py`, docs/DEV_CONTRACT.md).

Документация: [docs/USER_GUIDE_RU.md](docs/USER_GUIDE_RU.md), [docs/OPERATIONS.md](docs/OPERATIONS.md),
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/MCP.md](docs/MCP.md), [docs/SBOM.md](docs/SBOM.md),
[CHANGELOG.md](CHANGELOG.md).

## Авторы

* **haiqon** ([@mongijurd1337](https://github.com/mongijurd1337)) — автор проекта, постановка задач, тестирование.
* **Claude** (Anthropic, через Claude Code) — разработка вместе с автором: код, тесты, бенчмарки, документация.
  В коммитах указан как соавтор (`Co-Authored-By: Claude`).

Полный список — в [AUTHORS.md](AUTHORS.md).

## Лицензия

GPL-3.0-or-later — см. [LICENSE](LICENSE). Сторонний код в ZIP не включён — см.
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). © 2026 MESH FORGE contributors.
