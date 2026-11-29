# Архитектура единого расширения
Claude Code → MCP stdio или Streamable HTTP → gateway → очередь команд → Blender main thread / background worker → артефакты → Claude.

Один installable ZIP с blender_manifest.toml в корне и зарегистрированными модулями. Упакуй совместимые wheels и лицензии по правилам Blender Extensions. Нативные библиотеки при необходимости вынести в управляемый локальный процесс с проверенным ABI. Никаких отдельных add-on установок вручную. При недоступной зависимости честно отключить соответствующую capability, а не всю систему. Основной профиль работает без сети после установки (за исключением самого Claude Code).

Модули: mcp, bridge, registry, jobs, transactions, recovery, security, geometry, hard_surface, cad, surfaces, procedural, sculpt, organic, topology, retopology, uv, materials, textures, baking, rigging, animation, kitbash, asset_library, environment, rendering, references, quality, optimization, exporters, meshdsl, ui, workers.

Live mode: отдельная коллекция проекта, стабильные UUID, revision checks. Worker: копия сцены или новая сцена, timeout/cancel, checkpoint, импорт только после проверки. Храни пользовательские данные вне директории расширения. Не передавай произвольные bpy вызовы по сети. Разрешённые нестандартные скрипты — только по явному согласию в рабочем процессе с ограниченными путями; это не песочница.

UI N-panel: start/stop/restart MCP, configure Claude Code, copy configuration, diagnostics, connection status, job progress, cancel, history, asset library, validation, export, dependencies. Реальные состояния вместо фиктивного прогресса. Установка skills с согласия пользователя. Не перезаписывай существующий .mcp.json: merge и backup.

Сборка: build.ps1, install.ps1, uninstall.ps1, configure_claude.ps1, test_connection.ps1, run_tests.ps1, run_benchmarks.ps1; dist/MESH_FORGE.zip; отдельный чистый профиль Blender для smoke test.
