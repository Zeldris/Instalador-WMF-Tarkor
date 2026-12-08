<!-- galivelop-workflow v0.10.2 -->
# gw-opt-tokens — notas del proyecto

Las lee la skill `gw-opt-tokens` antes de proponer nada, y se actualizan cuando la usuaria aprueba un cambio. El flujo
las crea una vez; desde entonces son del proyecto. Vienen de `.claude/skills/opt-tokens/proyecto.md` (`FLU-1`); lo
que vino del repo del juego lleva sus `QA-xx`. La lanza Claude antes de cada PR a `main`, tras el `/code-review` y
antes de la `/retro`; todo en español, y solo lo que confirme la usuaria entra como tarea del plan.

## Herramientas que ya ahorran

- **Compactar a 200k** (`QA-123`): `CLAUDE_CODE_AUTO_COMPACT_WINDOW` en `.claude/settings.json`, con los puntos de
  `/clear` del paso 1 de [`skills-y-modelos.md`](../../docs/runbooks/skills-y-modelos.md) (`QA-122`).
- **Estado tras compactar o `/clear`** (`QA-116`): `python3 .claude/gw/scripts/recover.py --state` (lo corre el
  gancho de inicio) y `--search "<texto>"` para un detalle de antes, nunca leyendo el registro entero.
- **Sesión directora** (`QA-121`): skill `gw-orchestrate-dealer`.
- **`bash .claude/gw/scripts/merge-branch.sh <rama> "<mensaje>"`** (`QA-135`): fusiona la rama de un subagente y corre
  el check.
- **Revisión por arreglo** (`QA-126`): `/code-review` corto del diff de cada subagente antes de fusionarlo.
- **El diff de un subagente, por archivo** (opt-tokens de `INS-63`): `git diff --stat` primero y luego el diff de cada
  archivo que importe, no el diff entero de golpe (uno de 3,4k arrastró 185k). El `/code-review` corto de arriba es el
  contrapeso para no dejarse un archivo sin mirar.
- **Pre-push con tests de lo que cambia** (`QA-88`): `relatedTests` de `.claude/gw.json` llama a
  `tools/qa/tests-app.sh` (`vitest related` para `app/src`, `cargo test -p tarkor-nucleo` para el núcleo y el
  catálogo); no hace falta pasar todo tras cada cambio.
- **Texto de cada pantalla en la e2e** (opt-tokens del 2026-10-25): `app/e2e/asistente.e2e.mjs` guarda junto a
  cada `NN-pantalla.png` un `NN-pantalla.txt` con su `innerText`. Se revisa el `.txt`; la imagen, solo si importa
  lo visual (una pantalla que cambia de aspecto).
- **Bitácora en el pre-commit** (opt-tokens del 2026-10-25): `.githooks/pre-commit` corre `handoff.py own-row --staged` sobre
  la bitácora preparada, y la fila se escribe con `handoff.py set-row`, que rechaza pasar de 600 caracteres: el fallo
  salta antes del commit y no al subir, cuando arreglarlo obliga a rehacer commits.
- **Entrada de «Hecho» con `handoff.py done`** (opt-tokens de `INS-59`): al cerrar una tarea, la entrada se escribe
  con `python3 .claude/gw/scripts/handoff.py done`, no a mano; a mano, el gancho rechazó dos commits y cada reintento
  arrastró el contexto entero (~220k).

- **Compactaciones de la tarea** (opt-tokens de `INS-43`): `recover.py --state` da también las compactaciones
  desde la última fusión de `origin/main` (el inicio de la tarea), que son las que se comparan con el presupuesto de
  la bitácora; las de toda la sesión sumaban tareas anteriores.
- **`clippy` antes del E2E** (opt-tokens de `INS-15`): en [`gw-orchestrate-dealer.md`](gw-orchestrate-dealer.md),
  «Encargo del implementador».
- **Arreglos al mismo subagente y revisores acotados** (opt-tokens de `INS-43`): en
  [`gw-orchestrate-dealer.md`](gw-orchestrate-dealer.md).
- **Check en una llamada y encargos por tramos** (opt-tokens de `INS-42`): en
  [`gw-orchestrate-dealer.md`](gw-orchestrate-dealer.md), «Encargo del implementador».
- **La fila de la bitácora, sola** (opt-tokens de `INS-42`): `python3 .claude/gw/scripts/recover.py --state` la da (o
  `grep -n '<rama>' docs/records/traspaso.md`), y se escribe con `handoff.py set-row` (retro de `FLU-8`). La bitácora entera se leyó 16 veces en `INS-42`.
- **Revisión de un `/gw-update`** (retro de `FLU-8`): la fase 1 revisa solo lo propio y las adaptaciones del flujo
  (`REVIEW.md`); los 68 archivos copiados de v0.5.1 costaron 1,5 M sin nada arreglable aquí.

- **Logs del CI cortos** (opt-tokens de `FLU-9`): `get_job_logs` con `tail_lines: 60`; más líneas solo si el error
  no sale. Un log de fallo entero (4,2k) arrastró ~100k.
- **Un archivo ya leído, por tramos** (opt-tokens de `FLU-9`): la segunda vez, `grep -n` o `sed -n` del tramo, no el
  archivo entero; `instalar-entorno.sh` leído 5 veces arrastró ~63k.
- **El plan con `roadmap.py`** (opt-tokens de `FLU-10`): una fila o una versión del plan, con
  `python3 .claude/gw/scripts/roadmap.py show <id>` o `list <versión>`; un tramo, con `grep -n`. `docs/05-plan-de-trabajo.md`
  leído entero 24 veces arrastró ~238k.
- **Los tags los sube la usuaria** (opt-tokens de `FLU-10`): el proxy da 403 al subir un tag desde la sesión, también
  tras `add_repo`. Se le da la orden (`git tag -a vX.Y.Z <sha> && git push origin vX.Y.Z`); probarlo arrastró ~44k.
- **Leer otro repo con `gw-worker` o `gw-reviewer`, no con `Explore`** (opt-tokens de `FLU-15`): arrancan con ~23k
  frente a ~45k, y el `Explore` de `FLU-15` leyó 483k en 8 llamadas.

## Costes conocidos

- **Conectores MCP** (opt-tokens de `FLU-9`): de los ~86k de arranque, ~74k son sistema y herramientas MCP; en `FLU-10`, ~96k de ~108k (2026-11-15). La
  usuaria desactiva los que el proyecto no usa (p. ej. Claude_Docs); `/context` dice cuánto pesa cada uno.
- **Compilar Rust en frío**: el primer `cargo build`/`clippy` de una sesión tarda minutos y su salida es larga. Se
  filtra (`-q`, `grep -E "^(warning|error)"`) y se lanza en segundo plano si no bloquea.
- **Las e2e** (`app/e2e`, tauri-driver con xvfb): compilan la app entera; solo al tocar pantallas o el arranque de
  procesos, y en un subagente.
- **El ejemplo `motor`** descarga el motor y varios GB de modelos: nunca en la sesión principal ni sin necesidad.
- **Leer el repo del juego**: cuando la tarea cruza con él, se lee con búsquedas estrechas o en un subagente.
- **Medidas de referencia** (opt-tokens de `FLU-6`): tras un `/clear`, cada llamada parte de ~90k de contexto fijo
  (instrucciones, herramientas, skills), así que una tarea pequeña cuesta sobre todo por número de llamadas;
  `/code-review` de un diff de 26 líneas, ~1 M (subagente de 13 llamadas). No se abarata: su contexto limpio
  encontró tres medios que la sesión no vio.
- **Leer la bitácora al empezar** (opt-tokens de `FLU-6`): 80 líneas leídas con la fila ya dada por el gancho
  arrastraron ~70k; el paso 1 de «Al empezar» de `AGENTS.md` pide solo la fila.
- **Páginas de documentación largas** (`QA-176`): un WebFetch con pregunta estrecha o un subagente que devuelva
  solo lo que se busca.
- **Documentos largos del repo** (retro del 2026-10-21): el plan y el `README` fueron lo que más arrastró en
  `FLU-1` (leídos enteros 19 y 10 veces). Se leen por tramos (`grep -n` y `sed -n` de la sección); enteros solo
  al cambiar la estructura del documento.
- **Arreglos de una revisión** (retro de `INS-49`, 2026-10-25): los 11 arreglos de la fase 1 en la sesión principal
  costaron ~60 llamadas a 116k de media. Si son más de tres, a un subagente (`gw-orchestrate-dealer`) con la lista de
  hallazgos como encargo (ya trae rutas y escenario), el modelo grande si hay graves y `/code-review` corto de su
  diff. Los hallazgos se guardan en el scratchpad al salir de la revisión: la lista de leves se copia de ahí.
  Con más de tres, van todos al mismo subagente, también los de un solo archivo: detalle en
  [`gw-orchestrate-dealer.md`](gw-orchestrate-dealer.md) (opt-tokens del 2026-11-11).
- **Archivos de código de más de ~300 líneas** (retro de `INS-49`): `lib.rs` y `motor.rs`, leídos enteros 8 y 11
  veces, arrastraron ~300k. Por tramos (`grep -n` del nombre y `sed -n`), como el plan.
- **Qué archivos no pasan `cargo fmt`** (opt-tokens de `FLU-5`): `cargo fmt --all -- --check -l` da solo la lista;
  el diff de `--check` filtrado con `grep` volcó 230 líneas y arrastró ~217k.
- **Añadir un pendiente o una decisión a la bitácora** (opt-tokens del 2026-11-11): `grep -n` del encabezado o del
  número del paso y edición de ese tramo, sin leerla entera; la fila, con `handoff.py set-row`. Leída 40 veces en
  `INS-44`/`INS-45`, arrastró ~397k.
- **Mirar el CI** (opt-tokens del 2026-11-11): `list_workflow_runs` con `perPage: 2` y el filtro de la rama; cada
  resultado trae el mensaje de commit entero (~1,6k). Siete consultas más anchas arrastraron ~284k.
  Los trabajos de una ejecución (`list_workflow_jobs`) solo si falló, y su log con `tail_lines: 60` (opt-tokens de
  `INS-63`: una consulta de trabajos arrastró 166k y las 8 de `actions_list`, 371k).
- **El registro de la sesión** pesa cientos de MB: medirlo con `measure.py` de la skill, nunca leerlo.
  Con varias sesiones a la vez, `measure.py --session <ruta del .jsonl>`: sin ella coge la última modificada,
  que puede ser otra (opt-tokens de `FLU-14`).
- **Un push que parece colgado suele esperar al check del `pre-push`** (opt-tokens de `FLU-15`): antes de matarlo,
  mirar `.git/gw/check.lock` y el registro `/tmp/gw-pre-push-check.*`; matarlo obligó a repetir el check entero.
- **El arranque fijo (sistema, herramientas, MCP) es ~80k por llamada, el 71 % de la entrada** (`FLU-15`): solo baja
  desactivando los conectores y MCP que no se usan (`/context`); lo hace la usuaria.

## Ajustes en vigor

- Ventana de compactación automática: `CLAUDE_CODE_AUTO_COMPACT_WINDOW` en `.claude/settings.json` (200k).
- **Una rama, una tarea del plan** (opt-tokens del 2026-11-11, aprobado por la usuaria): o dos pequeñas emparejadas,
  como `INS-44`/`INS-45`. Al cerrarla, las tres fases y su PR, y `/clear` antes de empezar la siguiente. Encadenar
  `INS-57`, `INS-44` e `INS-45` en una rama dejó 231 llamadas a 117k en la sesión principal y 9 compactaciones.

## Referencias medidas

<!-- Cifras medidas con las que comparar: fecha, sesión, contexto medio, llamadas, total. -->

## Medidas

- **2026-10-25, `INS-14`, `INS-48`, `FLU-4` en una sola sesión**: 749 llamadas, 13 compactaciones, contexto medio
  267k (los tramos con la ventana de 200k: ~117k de media). El 96 % de la entrada fue de la sesión principal.
  Acordado: **`/clear` tras cada subida a `main`** (o cada tarea grande), sin enlazar tareas en una sesión; el código
  de un plan cerrado, a subagentes con Sonnet (`gw-orchestrate-dealer`) con `/code-review` corto de su diff; el repo del
  juego, solo con un subagente (`docs/06` y su `index.css` arrastraron 1,9M).
- **2026-10-25, `INS-43`** (desde las 16:30): sesión principal 80 llamadas, contexto medio 106k, 2 compactaciones;
  15 subagentes, 197 llamadas y 17,2M de entrada de 25,7M (el reparto funciona: la principal bajó del 96 % al 33 %).
  Lo más caro: 7 revisores con Opus (4,7M, 17-21 llamadas cada uno), 4 rondas de arreglos con un subagente nuevo
  (~1,5M cada una) y el primer E2E (40 llamadas, 4,2M, buscando cómo correrlo; el segundo, con el README al día, 8).
  Acordado: arreglos al mismo subagente, revisores acotados y compactaciones de la tarea en `recover.py`.
- **2026-10-26, `INS-42`** (desde `f399a63`): sesión principal 87 llamadas, contexto medio 114k, 2 compactaciones;
  8 subagentes, 245 llamadas y 23,8M de entrada de 33,6M (71 %), de 52k al arrancar a ~100k de media. Acordado: el
  check con `ci-local.py`, encargos por tramos y la fila de la bitácora con `recover.py --state`.
- **2026-11-11, `INS-15`, fase 1 de revisión** (desde el `/clear`): sesión principal 31 llamadas, contexto medio
  115k, 1 compactación; 2 subagentes, 78 llamadas y 8,5M de entrada de 12,1M (70 %): el revisor de `/code-review`
  (Opus, 29 llamadas, 3,3M) y el implementador de los arreglos (Sonnet, 49 llamadas, 5,2M, con tres E2E por dos
  fallos de compilación). Acordado: `clippy` antes del E2E en el encargo del implementador.
- **2026-11-11, `INS-57`, `INS-44` e `INS-45` con sus fases 1 y 2** (desde `5631e77`): sesión principal 231
  llamadas, contexto medio 117k, 9 compactaciones, 27,0M de entrada de 33,4M (81 %); 4 subagentes, 63 llamadas y
  6,4M (el de las pantallas, 32 llamadas a 110k: pasó el tope de 30). El reparto se quedó en la sesión principal:
  cinco arreglos de la revisión hechos en ella, la bitácora leída 40 veces. Acordado: una tarea por rama, todos los
  arreglos al mismo subagente, bitácora por tramos y CI de dos en dos.
- **2026-11-15, `INS-63`…`INS-67` con su revisión de bloque** (desde `8ae9862`): sesión principal 137 llamadas,
  contexto medio 113k (suelo 93k, techo 143k), 2 compactaciones, 15,4M de entrada; 2 subagentes Sonnet, 57 llamadas
  y 3,2M. Contexto fijo de arranque ~78k de ~90k (sistema y MCP). Acordado: CI por trabajos solo si falló, diff de
  subagente por archivo y `roadmap.py show --detail` propuesto al flujo.
- **2026-11-24, `FLU-15` (flujo a v0.9.0)**: sesión principal 47 llamadas, contexto medio 113k, arranque fijo ~80,5k
  (71 % de la entrada), 34 compactaciones en la sesión (bucle por el arranque fijo); un `Explore` haiku con 483k de
  entrada y un `gw-reviewer` (arranque 23k). Acordado: desactivar conectores sin uso, otros repos con `gw-worker` y
  mirar el lock del check antes de dar un push por colgado.

- **`pending.md` por tramos** (opt-tokens de `INS-68`): `grep -n "<id>" docs/records/pending.md` o `sed -n` del
  tramo, no el archivo entero; leído 9 veces en `INS-68`, arrastró ~374k.
- **Conectores que no se usan, apagados** (opt-tokens de `INS-68`): el arranque fijo (prompt, herramientas, MCP) fue
  el 87 % de la entrada (~95k por llamada); Claude Docs y lo que no use el proyecto se apagan en `/context` o en los
  ajustes del entorno (lo hace la usuaria). Es la única palanca sobre esa parte.
- **CI de cada subida** (opt-tokens de `INS-68`): el e2e estuvo en rojo ~10 commits sin verse y encontrarlo costó
  ~2,7 M; mientras el flujo no lo enseñe solo (propuesta a Galivelop-workflow en la retro de `INS-68`),
  `python3 .claude/gw/scripts/ci-status.py` tras cada push, no solo al cerrar bloque.
- **La salida de `apply.py --dry-run`, una vez y filtrada** (opt-tokens de `FLU-18`): en un `/gw-update`, guardar el
  volcado en el scratchpad y leer solo lo que cambia (`grep -v` de lo que queda igual); leído entero dos veces
  arrastró ~135k.
- **2026-12-03, `FLU-18` (flujo a v0.10.1)**: sesión principal 39 llamadas, contexto medio 119k, arranque fijo ~85k
  (73 %); dos subagentes `sonnet`, 8 llamadas y 242k. Los conectores de `INS-68` seguían cargados.
- **2026-12-08, `FLU-19` (flujo a v0.10.2)**: sesión principal 25 llamadas, contexto medio 123k, arranque fijo ~87k
  (71 %); sin subagentes. Los conectores de `INS-68` seguían cargados.
