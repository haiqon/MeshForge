# MESH FORGE — руководство пользователя

Руководство описывает, как Claude Code ведёт ассет от брифа до экспорта и какие инструменты MCP и операции
при этом используются. Точные параметры каждой операции — в [OPERATIONS.md](OPERATIONS.md) (генерируется из кода).
Статус готовности модулей — в [../PROJECT_STATUS.md](../PROJECT_STATUS.md): этапы P04–P18 в работе, сквозной
автономный цикл (P19) и бенчмарки (P21) не приняты, поэтому описанный процесс — рабочий порядок действий,
а не гарантия результата.

## 0. Как это устроено

* Вы пишете запрос в Claude Code. Скилл `meshforge` (`.claude/skills/meshforge/SKILL.md`) задаёт процесс;
  требования качества берутся из `quality/QUALITY_STANDARD.md` и `quality/ART_DIRECTION.md` — повторять их не нужно.
* Claude вызывает инструменты `meshforge_*`. Универсальные: `meshforge_execute_operation` (одна операция),
  `meshforge_execute_recipe` (рецепт MeshDSL), `meshforge_edit_geometry` (тот же контракт, что у
  `execute_operation`). Часть операций имеет собственные инструменты (рендер, QA, экспорт, чекпойнты и т. д.).
* Всё создаётся в коллекции **`MESHFORGE`**. У каждого объекта стабильный UUID (`mf_uuid`) и ревизия; на объект
  можно ссылаться по UUID или имени. Ваши объекты вне коллекции не изменяются; чтобы редактировать существующий
  объект, Claude копирует его внутрь операцией `scene.adopt`.
* Единицы: метры и радианы, если в описании операции не сказано иное (UV-операции — пиксели).
* Ответ каждой операции — конверт: `status` (`ok` / `invalid` / `failed` / `cancelled` / `valid` для dry run),
  результаты шагов, `warnings`, `artifacts` (пути файлов), `scene_revision`, `elapsed`, `job_id`.
* Долгие вызовы: если операция не успела за `wait_seconds` (по умолчанию 120 с), возвращается `job_id`;
  дальше `meshforge_get_job_status` / `meshforge_cancel_job`. Прогресс и кнопка отмены есть и в N-панели (блок Jobs).

Проверка связи в начале сессии: `meshforge_ping` → `meshforge_status` → `meshforge_list_capabilities`;
перед незнакомой операцией — `meshforge_describe_operation`.

## 1. Бриф

Инструмент `meshforge_create_asset` (операция `asset.create`): создаёт `outputs/<asset>/brief.json` с брифом,
профилем и целевым движком.

* Профили: `small_prop`, `large_prop`, `hero_mech`, `stylized_character`, `environment_module`, `ps1`, `custom`.
  Бюджеты треугольников и размер текстур по профилю задаёт QA (`environment_module` и `ps1` — допущения проекта,
  в стандарте их нет).
* Целевой движок по умолчанию — Godot (GLB).
* `asset.activate` делает ассет активным: новые объекты попадают в его подколлекцию `MF_<asset>`, а рендер и QA
  по умолчанию берут объекты активного ассета; `asset.objects` перечисляет их.
* В брифе Claude фиксирует назначение, стиль, габариты в метрах, бюджет, потребность в риге/LOD/коллизии и
  **сделанные допущения**.

## 2. Блокинг

Цель — силуэт и пропорции, без деталей.

* `geometry.primitive`, `geometry.mesh_from_data`, `scene.transform`, `geometry.mirror`.
* Сечения и объёмы: `surface.profile`, `surface.loft`, `surface.sweep`, `surface.revolve`,
  `cad.sketch_extrude`, `cad.revolve_profile`.
* При неоднозначном брифе — 2–3 варианта силуэта, рендер каждого и выбор с объяснением.

Рекомендуемая форма — **рецепт MeshDSL**: JSON `{"meshdsl": 1, "name": …, "vars": {…}, "steps": [{"id", "op",
"params", "repeat"}]}`. `$имя` подставляет переменную, `@id` ссылается на результат более раннего шага,
`repeat` ограничен 64 значениями; `eval`/`exec` нет. **Лимит: не более 256 шагов в одном рецепте, считая после
развёртки `repeat`** (repeat по N значениям = N шагов). Рецепт длиннее отклоняется при проверке (`invalid_recipe`,
ничего не выполняется) — большую сборку делите на несколько рецептов: объекты сохраняются между рецептами, на них
ссылаются по имени.
`meshforge_validate_recipe` проверяет рецепт без выполнения, `meshforge_execute_recipe` выполняет его атомарно:
ошибка на любом шаге откатывает весь рецепт. `meshforge_validate_recipe` (и `dry_run`) возвращает
`status: "valid"`, а не `ok`, потому что ничего не выполнялось; в любом ответе рецепта есть булевы поля `valid` и
`executed`. Каждая ошибка называет шаг: `step` (`steps[N]`), `index`, `id` шага и `op`, они же в тексте `message`;
при сбое выполнения — ещё `failed_step_id`, `failed_op` и `error.step.object`. Рецепт сохраняется как `recipe.json` в папке ассета операцией `asset.save_file` — так ассет
воспроизводим.

## 3. Рендер и визуальная проверка

Инструмент `meshforge_render` (операция `render.contact_sheet`) рендерит один PNG-лист: front, back, side, top,
3/4, clay, wireframe, material, UV checker, плюс опциональные крупные планы (`detail_crops`) и ячейки «до»
(`before_views`). Изображение возвращается в ответе MCP как картинка и сохраняется на диск
(`<asset_dir>/renders` или `outputs/renders/<timestamp>/`).

Как работает визуальная проверка:

1. Claude **смотрит на само изображение**, а не на метрики, и разбирает его по рубрике: силуэт, пропорции,
   иерархия форм, функциональная правдоподобность, поверхность/шейдинг, распределение деталей, контраст
   материалов, соответствие референсу.
2. По каждому критерию — `PASS` / `REVISE` / `UNCERTAIN` с видимым доказательством и конкретной правкой.
   Числовых «оценок качества» нет.
3. Для сравнения «до/после» используется та же камера: параметр `cameras` из результата предыдущего листа.
4. По умолчанию до трёх проходов доработки.

Дополнительно: `render.view` — один кадр (clay / material / wireframe / uv_checker / normals) с именованного или
своего ракурса; `meshforge_compare_reference` (`render.compare_reference`) — тот же ракурс в пропорциях
референса, IoU силуэтов и оверлей.

Ограничения: движок `auto` = EEVEE Next с откатом на Workbench, затем Cycles CPU (причина отката сообщается);
деформационные позы на листе не рендерятся; по отчёту reports/P08/E2E.md ортовиды кадрируются по отдельности
(масштаб между видами может отличаться), а ячейка UV checker неинформативна для меша без UV.

## 4. Доработка формы и моделирование

* Правки меша: `geometry.extrude`, `inset`, `bridge`, `bevel`, `loop_cut`, `bisect`, `subdivide`, `split`,
  `dissolve`, `weld`, `grid_fill`, `solidify`, `boolean`, `join`, `separate`, `transform_elements`,
  `apply_transform`, `set_shading`, `geometry.modifier` (жизненный цикл модификаторов).
* Выбор элементов — **селекторы** (по области, нормали, углу, атрибуту), а не индексы: индексы меша нестабильны.
  `meshforge_query_geometry` (`geometry.query`) проверяет селектор без изменений;
  `geometry.store_selection` сохраняет выбор как именованный атрибут, переживающий правки топологии.
* Hard surface: `hard.panel_lines`, `recess`, `support_loops`, `housing`, `armor_plate`, `vent`, `joint`, `hinge`,
  `piston`, `gear`, `fastener`, `cable`, `socket`.
* CAD: `cad.fillet`, `chamfer`, `hole`, `pattern`, `measure`.
* Кривые и поверхности: `surface.curve`, `curve_to_mesh`, `patch`, `thickness`.
* Кит-баш: `kitbash.list_components`, `spawn`, `list_sockets`, `attach`.
* Процедурное: `proc.nodes_create` / `nodes_set_input` / `nodes_inspect` / `nodes_apply`, `proc.array_pattern`,
  `scatter`, `sdf`, `math_surface`, `terrain`, `rock`, `tree_simple` (детерминированный `seed`).
* Конфликт ревизий: операции с параметром `expected_revision` отклоняются, если объект изменился после того,
  как Claude его осмотрел.

* Органика (модуль добавлен недавно, приёмка не проведена): `organic.humanoid_base`, `creature_base`,
  `volume_sculpt`, `deform`, `retopo`, `shape_key`, `proportion_check`.
* Окружение (также не принято): `env.kit_module`, `layout`, `snap`, `validate_grid`, `place_props`,
  `collision_proxies`, `navigation_check`, `lighting_setup`.

## 5. Топология

* `meshforge_inspect_mesh` (`topology.inspect`): manifold, дубликаты, вырожденные грани, нормали, полюса,
  треугольники, UV.
* `meshforge_repair_asset` (`topology.repair`): выборочная починка (слияние дубликатов, удаление
  вырожденного/висящего, пересчёт нормалей, заполнение дыр) с метриками до/после.
* `topology.remesh`: voxel, QuadriFlow, decimate. Voxel и QuadriFlow **сбрасывают UV, группы вершин и швы** —
  делайте до UV и рига. `topology.surface_deviation` измеряет отклонение поверхности от исходника.

## 6. UV

`uv.mark_seams` → `uv.unwrap` (или `uv.smart_project`, `uv.cube_project`) → `uv.pack` (отступ в пикселях для
заданного размера текстуры) → `uv.analyze` (острова, перекрытия, растяжение, texel density, padding);
`uv.checker_material` — шахматка для рендера; `uv.lightmap` — второй канал для лайтмапы.

`uv.pack` использует штатный упаковщик Blender 4.5 (`uv.pack_islands`); достигнутый зазор измеряется
растеризацией. Модуль `uv_pro` — **в работе** (операции зарегистрированы, приёмка не завершена): `uv.pack_pro` —
собственный растровый упаковщик по реальной форме островов с отступами в пикселях и общим атласом для
нескольких объектов (жадное размещение, не глобальный оптимум); `uv.auto` — цепочка «швы → развёртка →
выпрямление → ориентация → выравнивание texel density → упаковка» с метриками и картинками; а также
`uv.auto_seams`, `uv.straighten`, `uv.orient`, `uv.texel_normalize`, `uv.layout_image`. UVPackmaster не
используется и не поставляется. Намеренные зеркальные перекрытия нужно объявлять (`mirrored_uv_declared`).

## 7. Материалы и запекание

* `material.create` (Principled BSDF из пресета с переопределениями), `material.add_layer` (процедурные слои),
  `material.assign`, `material.describe`, `material.list`, `material.texture_generate`.
* `baking.bake_maps`: base color, roughness, metallic, normal, AO, emission — через Cycles в PNG;
  `baking.make_baked_material` собирает материал из запечённых карт для экспорта.

## 8. Риг и анимация (если ассет двигается)

* `rig.armature_create`, `rig.bind_rigid` (механика) или `rig.bind_auto`, `rig.ik`, `rig.limits`,
  `rig.normalize_weights`, `rig.weights_check`, `rig.pose`.
* `rig.deformation_test`: тестовые позы с измерением растяжения рёбер, изменения объёма и самопересечений в позе;
  для каждой проваленной метрики — `locations` (худшие рёбра/пары граней с мировыми координатами, костью или
  суставом `a|b`) и сводка `regions` по костям. Результат записывается и подхватывается `quality.validate`.
* Правка весов: `rig.weights_set` (покраска по селектору: константа или градиент), `rig.weights_smooth`,
  `rig.weights_mirror` (по X, `.L/.R`), `rig.weights_transfer` (с другого меша по ближайшей грани).
* Анимация: `anim.keyframe`, `anim.action`, `anim.cycle`, `anim.list`.

## 9. LOD и коллизии

* `optimization.triangle_budget` — отчёт по бюджету и при необходимости децимация.
* `optimization.lod` — цепочка `<name>_LOD0..N` с измеренным отклонением силуэта (децимация сама по себе не
  «силуэтно-осознанная»: отклонение только измеряется и ограничивается).
* `optimization.collision` — convex hull, box или hull на каждую отдельную часть, с именованием под Godot /
  Unreal / Unity. Это не приближённая выпуклая декомпозиция.

## 10. QA и `qa.json`

Инструмент `meshforge_validate_asset` (операция `quality.validate`) прогоняет технические проверки и пишет
`qa.json`: в `outputs/<asset>/`, если у ассета есть рабочая папка с `brief.json`, иначе в `outputs/qa/<asset>/`
(или в явно заданный `asset_dir`).
Формат соответствует `quality/qa_report.schema.json`.

| Поле | Смысл |
|---|---|
| `asset`, `profile`, `objects`, `triangle_budget`, `texture_size` | что и по какому профилю проверялось |
| `checks[]` | технические проверки: `name`, `status`, `observed`, `threshold`, `evidence`, `critical` |
| `checks[].status` | `PASS` — выполнено; `FAIL` — нарушено; `NOT_RUN` — проверка не выполнялась (это **не** PASS); `NOT_APPLICABLE` — неприменимо по объявлению |
| `visual_review[]` | критика Claude по реальным рендерам: `criterion`, `status` (`PASS`/`REVISE`/`UNCERTAIN`), `finding` |
| `blocked_export` | `true`, если есть критический `FAIL` |
| `summary` | `critical_fails`, `non_critical_fails`, `not_run`, `technical_pass`, `visual_review_pending`, `visual_review_revise` |
| `declarations` | объявленные исключения: открытые границы, намеренные пересечения, зеркальные UV, `require_uv` |

Критические проверки: `nan_inf`, `zero_area_faces`, `zero_length_edges`, `duplicate_vertices`, `duplicate_faces`,
`closed_manifold`, `normals`, `self_intersection`, `triangle_count`, `uv_overlap`, `texture_references`, `deformation`.

Важно:

* QA измеряет только технику. Силуэт, шейдинг и материалы **не измеряются**: критерии, которые Claude не
  заполнил по рендерам, остаются `UNCERTAIN` с пометкой «requires render review».
  `technical_pass: true` — необходимое условие, но не художественное одобрение.
* Проверка `deformation` — критическая: для скиннутых мешей `quality.validate` берёт записанный результат
  `rig.deformation_test` (пока меш, веса и риг не менялись), иначе запускает тест сама (записанные позы или
  стандартные позы по одной кости на 45°; параметр `deformation`). FAIL блокирует экспорт. Жёсткая привязка и
  меши без арматуры — `NOT_APPLICABLE`; `NOT_RUN` — только с указанной причиной.
* Проверку `export` сама `quality.validate` не выполняет: `export.asset` для активного ассета записывает
  результат в `export_last.json` и обновляет проверку `export` в существующем `qa.json`.
* `blocked_export` — флаг в отчёте. `export.asset` читает `qa.json` активного ассета и при критическом `FAIL`
  отказывает с кодом `export_blocked`; обойти можно только параметром `override_blocked_export=true`
  (исключение — только с вашего согласия).

## 11. Экспорт

Инструмент `meshforge_export_asset` (операция `export.asset`): GLB / glTF / FBX / OBJ / STL / PLY, профили
`generic` / `godot` / `unreal` / `unity`. По умолчанию экспортируются объекты активного ассета, а если его нет — вся коллекция `MESHFORGE`;
сцена, выделение и активный объект не меняются.

* `verify: true` (по умолчанию) — файл реимпортируется во временную сцену и сравнивается с исходником
  (число треугольников, габариты, материалы, анимации); `strict: true` превращает провал сравнения в ошибку.
* `save_blend: true` — рядом сохраняется редактируемая копия `.blend` (весь файл, не только экспортируемые объекты).
* `export.formats` — доступные экспортёры; `export.godot_smoke` — загрузка GLB в headless Godot 4
  (без установленного Godot результат `NOT_RUN`, это не PASS).
* Профили движков задают только опции экспортёра Blender; поведение в Unreal/Unity не тестировалось.

В N-панели есть кнопки **Validate active** и **Export active (GLB)** для активного объекта.

## 12. Откат

Три уровня:

1. **Автоматический откат транзакции.** Перед любой мутирующей операцией или рецептом делается снимок коллекции
   `MESHFORGE`; при ошибке или отмене коллекция восстанавливается, в ответе `rolled_back: true`. Ошибка валидации
   (`status: invalid`) означает, что ничего не выполнялось.
2. **Чекпойнты.** `meshforge_create_checkpoint` (`label`) сохраняет постоянный снимок в `checkpoints/`;
   `meshforge_restore_checkpoint` с `checkpoint` (id или label) восстанавливает снимок, без параметров
   (или с `action: "list"`) показывает список. Восстановление **заменяет всё содержимое** коллекции `MESHFORGE`;
   объекты вне коллекции не затрагиваются. Просите Claude делать чекпойнт перед рискованными правками.
3. **Undo в Blender.** После каждой успешной мутации в интерактивном режиме создаётся шаг отмены
   «MESH FORGE: <операция>» — `Ctrl+Z` работает как обычно. В фоновом режиме (`-b`) шагов Undo нет.

Ограничения: снимки покрывают только коллекцию `MESHFORGE`; выполняющуюся в главном потоке работу нельзя
прервать принудительно — отмена кооперативная; при удалении расширения Blender удаляет и папку с чекпойнтами.

## 13. Что остаётся после работы

В папке ассета (`outputs/<asset>/` в данных расширения): `brief.json`, `recipe.json`, исходный `.blend`,
экспорт, контактные листы, `qa.json`, журнал итераций. `brief.json` создаёт `asset.create`; `qa.json` и
`export_last.json` пишутся туда для ассета с рабочей папкой; рецепт и журнал сохраняет `asset.save_file`
(только `.json`/`.md`/`.txt` до 1 МБ); рендеры и экспорт попадают туда, когда операции получают `asset_dir`
или путь внутри папки ассета.

## 14. Выполнение Python (небезопасно, по умолчанию выключено)

Инструмент `meshforge_execute_python` (операция `system.execute_python`) позволяет Claude выполнить произвольный
Python-скрипт внутри Blender. Он нужен только для редких случаев, когда типизированной операции нет.
**По умолчанию он выключен** и отвечает ошибкой `python_disabled`.

Как включить (осознанно):

* в интерфейсе: *Edit → Preferences → Add-ons → MESH FORGE → Allow Python execution (unsafe)*;
* для headless-запуска и тестов: переменная окружения `MESHFORGE_ALLOW_PYTHON=1` до старта Blender
  (включает только точное значение `1`).

Параметры: `code` (до 100 000 символов), `timeout_s` (по умолчанию 30, максимум 300), `capture_output`
(по умолчанию `true`). В скрипте заранее доступны `bpy`, `mathutils`, `bmesh` и словарь `result` — его содержимое
возвращается в ответе (не-JSON значения превращаются в `repr`, векторы и матрицы `mathutils` — в списки чисел,
предел ~1 МБ). `stdout`/`stderr` уровня Python перехватываются и возвращаются (до 64 КБ на поток, дальше
флаг `stdout_truncated`/`stderr_truncated`).

Риски и ограничения — прочитайте до включения:

* **Это не песочница.** Скрипт работает с правами процесса Blender: может читать, менять и удалять файлы,
  ходить в сеть, запускать программы, менять настройки и любые данные сцены. Включайте только если доверяете
  подключённому клиенту и понимаете, что он может выполнить.
* **Откат покрывает только коллекцию `MESHFORGE`.** При ошибке или таймауте она восстанавливается из снимка
  (`rolled_back: true`), но объекты вне `MESHFORGE`, файлы на диске, настройки и прочие побочные эффекты
  **не откатываются**. Перед рискованным скриптом сохраните `.blend`.
* **Таймаут кооперативный.** Срок проверяется между строками Python (`sys.settrace`). Длинный вызов в C
  (рендер, тяжёлый оператор, `time.sleep`) прервать нельзя — ошибка `script_timeout` придёт после его возврата;
  Blender на время скрипта заблокирован. Скрипт, перехватывающий `BaseException`, может проглотить таймаут.
* **Защита от случайностей, а не от злого умысла.** На время скрипта заблокированы `sys.exit()`/`quit()`/`exit()`
  и операторы `wm.quit_blender`, `wm.read_factory_settings`, `wm.read_homefile`, `wm.read_factory_userpref`,
  `wm.read_userpref`, `wm.save_userpref` (они убили бы сессию или сбросили настройки). Обойти это из скрипта
  несложно — это не граница безопасности.
* При ошибке возвращается traceback только по кадрам самого скрипта (`<meshforge_script>`). MCP-токен не
  кладётся в пространство имён и вырезается из ответа (`<redacted>`), но скрипт с доступом к диску технически
  может прочитать любой файл пользователя.
* В журнал пишутся только длина кода и его SHA-256, текст скрипта не логируется.

Для обычных правок сцены используйте типизированные операции: `scene.rename`, `scene.duplicate`
(полная или связанная копия, в коллекцию активного ассета), `scene.set_visibility` (скрытие во вьюпорте и/или
в рендере), `scene.set_parent` (с сохранением мировой трансформации или без) — они работают только с объектами
коллекции `MESHFORGE`, проверяются по схеме и полностью откатываются.
