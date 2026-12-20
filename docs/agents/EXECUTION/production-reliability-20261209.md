# Production reliability remediation — KSU / ROXY

Дата: 2026-12-09. Статус: **план; ограниченные P1/P2-срезы в production**, остальные пункты открыты.
Baseline main на момент подготовки: `fea3003305823c8c94b8ecb15985f791623c8edd`. Перед реализацией повторно проверить актуальный main, production revision, открытые PR и CI.

## 1. Цель и границы

Исправить шесть проблем, выявленных при production-аудите: зависшая генерация и финансовая сверка; бесконечные попытки; старые карточные платежи; загрузка чанков Mini App; недоступные медиа и workflow; ёмкость диска. Сохранить существующий каталог, тарифы, авторизацию, маршрутизацию, биллинг и успешные пользовательские сценарии. Не переписывать архитектуру и не вводить новые бизнес-статусы без проверки контрактов.

Это docs-only PR. Никаких миграций, изменений балансов, вызовов платных генераций, очистки диска или выкладки в рамках этого PR. Репозиторий публичный: точные идентификаторы инцидентов, суммы конкретных клиентов, исходные логи, URL с подписями и данные хоста хранить только в закрытом операционном отчёте. Не публиковать реальные записи БД или credentials даже в тестовых fixtures.

### Исходные факты и ограничения

- Аудит постоянных application logs за 12 часов, текущих Docker logs и read-only PostgreSQL подтвердил успешное завершение и доставку всех новых генераций в выборке. Readiness отвечал успешно. Полный E2E и реальные платежи не запускались.
- Старая Grok I2V задача находится в generating после hard_timeout, имеет outbox pending, чрезвычайно большой счётчик claim attempts и дебет без найденного возврата по reference_id. У неё есть внешний идентификатор. Повторные 502 относятся к одной задаче, не к множеству новых генераций. Истинный статус у upstream пока не подтверждён.
- Старые карточные платежи остаются pending; есть ReadTimeout при сверке. Не доказано, что они были оплачены или что средства потеряны.
- Зарегистрирована ошибка загрузки JS-чанка на iPhone; подписанные media URL и workflow возвращали 404, шаги workflow — 409. Причины этих HTTP-ответов не доказаны; часть ответов может быть корректным результатом ACL, TTL или предусловий.
- Дисковое пространство требует аудита. Причина роста и состав удаляемых данных не подтверждены.
- Контейнеры обновлялись внутри окна наблюдения; отсутствие ошибок в stdout новой версии не доказывает отсутствие ошибок в старой. Повторно собрать сопоставимые метрики до/после.
- Открытые PR на момент проверки: #705 (HappyWan transport), #700 (winter assets). Не найдено отдельного открытого плана, покрывающего эти шесть задач; повторить поиск перед изменениями, координировать затрагиваемые компоненты.

## Progress — 2026-12-09

- [#710](https://github.com/Bambale0/ksu/pull/710) delivered the bounded automatic reconciliation slice for accepted Neironych jobs; protected [production deployment](https://github.com/Bambale0/ksu/actions/runs/48329960755) and public release marker matched `fd572f3be3358f68f6c996532c1f60121018578d`. The current legacy candidate moved to durable manual review without new submissions or a ledger mutation. Provider status was checked with an existing-task GET; no terminal outcome was proven. P1-B is therefore partial (scope is Neironych, not all retry paths), while P1-A financial resolution remains open.
- [#711](https://github.com/Bambale0/ksu/pull/711) delivered verified stale-bootstrap recovery to production on `dde6fe959812fd409e632e436600145f870bcf6f` ([protected deploy](https://github.com/Bambale0/ksu/actions/runs/48349324310)). Both public entrypoints returned HTTP 200; their HTML bootstrap SHA and no-store release marker matched the server. Chromium and WebKit reproduced a missing initial hashed script and verified a single reload, no loop, same-build/offline/no-unrelated reload. Physical Telegram/iPhone and historical asset retention remain unverified/not added, so P2-D is partial.
- Disk pressure was measured read-only; safe cache cleanup has not been authorized or performed. Other P2 work remains open.

## 2. Очерёдность и execution ledger

- [ ] A. P1 — адресная сверка старой задачи: безопасный dry-run, upstream evidence, согласованное исправление.
- [ ] B. P1 — ограничение reconciliation/retry и регрессия.
- [ ] C. P2 — карточные платежи и финансовая сверка.
- [ ] D. P2 — cache-safe Mini App deploy и восстановление чанков.
- [ ] E. P2 — media/workflow: классификация ошибок, исправление подтверждённых дефектов.
- [ ] F. P3 — инвентаризация диска и утверждённая точечная очистка; read-only аудит начать параллельно с A.
- [ ] G. Финальная сверка exact-SHA, review, CI, staged release, smoke и наблюдение.

Каждая реализационная вертикаль: reproduce → failing regression → минимальный fix → focused verification → review. Предпочтительны небольшие самостоятельные implementation PR, связанные с данным планом; не объединять финансовую миграцию и фронтенд в один непрозрачный релиз. Перед первым production-code изменением записать новый audit baseline и pointer в Active Feature Execution раздел CONTEXT.md, сохраняя доменный глоссарий и соседние workstreams. В этом файле вести progress log: дата, head SHA, тесты, доказательства, открытые риски. Не отмечать пункт выполненным до его acceptance gate.

## 3. P1-A — зависшая Grok I2V и дебет

**Подтверждённые seams:** `app/services/neironych_generation_provider.py`, `app/services/generation_reliability.py` (GenerationOutboxService), `app/services/generations.py`, `app/db/reliability_models.py`, существующие credits/wallet/refund services. Уточнить реальные методы финализации и worker entrypoint по текущему коду; не изобретать новый ledger API.

1. В read-only режиме сопоставить generation id, external id, frozen provider route/model/submission snapshot, outbox lease/attempts, timestamps, reconciliation reason, debit/refund ledger (reference_id и payment_id не взаимозаменяемы), медиа, уведомления и возможные callbacks. Сохранить закрытый снимок доказательств.
2. Запросить у провайдера **только статус существующей задачи**, используя сохранённый внешний идентификатор, подтверждённый endpoint и credentials из штатного secret store. Не повторять create и не переключать провайдера при неоднозначном submission. Проверить 2xx payload, 404/410, 429/5xx, timeout и authoritative status; 502 не является доказательством отказа.
3. Подготовить dry-run reconciliation: current state, evidence, proposed terminal transition, delta ledger, idempotency key, outbox/notification consequences. Не применять до явного согласования точечной финансовой операции. Если результат уже существует — восстановить существующее медиа/доставку через штатные сервисы; если подтверждён terminal failure — оформить ровно один возврат исходного дебета через доменный ledger; если статус неясен — durable manual review с прекращением горячего poll, без автоматического refund/recharge.
4. Финализация под row lock / CAS и существующим уникальным idempotency constraint; проверить гонку worker vs webhook vs operator. Состояние generation/outbox/ledger изменяется атомарно либо через существующий transactional outbox с восстановлением после crash. Уведомить пользователя один раз, с корректным статусом.
5. Сверить balance_before/after, debit/refund count, отсутствие нового upstream charge, отсутствие pending outbox после terminal state. Если возврат уже был по иной связи — ничего не дублировать. Сохранить audit trail и результат в закрытом отчёте.

**Acceptance:** authoritative evidence либо явно зарегистрированная manual-review задача; старый hot-loop остановлен; при подтверждённом failure компенсирован ровно фактический дебет, не произвольная сумма; повторный запуск и поздний callback не нарушают ledger; новый оплаченный трафик не затронут.
**Tests:** mock upstream success/failure/unknown, duplicate/refund existing, worker+webhook race, crash before/after commit, delivery retry, no create call during reconciliation.

## 4. P1-B — bounded retries / reconciliation lifecycle

**Факты кода:** GenerationOutboxService уже имеет bounded *delay* (retry_delay_seconds capped), что не означает bounded число попыток или время жизни. NeironychGenerationProvider использует frozen submission и provider routing. Найти фактическую ветку hard_timeout и все requeue/recovery paths; attempts может считать нормальные claims/polls, а не только ошибки. Не вводить лимит на все polls без разделения семантики.

1. Нарисовать текущие state transitions и классификацию transient/terminal/ambiguous. Разделить normal polling, transport error retry, submission ambiguity и reconciliation. Проверить reset/restart, callbacks, ensure_missing, lease expiry и работу нескольких воркеров.
2. Ввести typed policy через существующие settings/runtime admin config там, где она применяется: finite external timeout, cap exponential backoff+jitter, Retry-After с допустимой верхней границей, отдельный error budget и maximum reconciliation age. Значения согласовать на основании контрактов моделей/SLA и измерений; не хардкодить произвольные бизнес-лимиты. Persist deadline/retry state across worker restart. Если требуется схема — additive expand/backfill/contract, определить default и совместимость со старым воркером.
3. При исчерпании бюджета: подтверждённый terminal failure — штатная финализация; unknown external state — durable quarantine/manual review с audit, без нового платного запроса и без автоматического возврата только по 5xx. Разрешить ограниченную авторизованную сверку; поздний verified webhook должен безопасно завершить задачу. Не создавать альтернативный статус без проверки API/UI/DB consumers.
4. Исключить повторное автоматическое возвращение quarantined jobs в hot queue, оставить операторский путь recheck. Разрешённый fallback только по текущим доказанным правилам submission certainty, idempotency и отсутствия двойной оплаты. Bulkhead/circuit breaker оценить по частоте инцидентов и имеющимся механизмам, а не добавлять ради паттерна.
5. Логи: generation id, provider, model, phase, actual attempt, next retry, elapsed age, disposition, correlation id; без prompt, signed URLs, external secrets. Метрики с ограниченной cardinality: retry/error reason, oldest pending age, reconciliation backlog, terminal outcome, refund count, provider latency. Alert thresholds согласовать с SLO и мониторингом.

**Acceptance:** воспроизведён старый loop на fixture; искусственное время за пределами budget не вызывает бесконечных claims; restart не сбрасывает deadline; нет busy-poll при 429/502; новая валидная длительная генерация не прерывается по ошибочному лимиту; duplicate callback и failover не удваивают debit/refund; оператор видит причину и путь восстановления.
**Tests:** fake clock, jitter bounds, Retry-After malformed, repeated 502, timeout after submit, provider recovery, no external id, stale lease, two workers, restart, late success, existing queued tasks and Seedance/Grok regression.

## 5. P2-C — старые карточные платежи

**Подтверждённые seams:** `app/services/payment_reconciliation.py`, `app/services/payment_retry_schedule.py`, `app/services/card_payments.py`, `app/providers/card_checkout.py`, `app/db/payment_reconcile_models.py`. В коде уже есть durable reconcile state и process-local cooldown; проверить какой режим фактически включён и соблюдается ли schedule. Не подменять authority провайдера локальным pending.

1. Read-only список старых pending: age, provider, external invoice presence, currency/amount, latest reconcile state, webhook evidence, ledger credit and reversals. Сопоставить исторический merchant/route; не отправлять запрос на не тот merchant.
2. Получить authoritative invoice status через существующий read-only adapter. Проверить merchant/invoice/amount/currency, signature для callbacks, различать paid/expired/canceled/refunded/unknown. При timeout/5xx сохранять pending/review, не начислять и не отменять предположительно.
3. Dry-run по каждому платежу. Подтверждённый paid без credit → идемпотентное начисление штатным сервисом с referral/promo invariants; подтверждённый canceled/expired → согласованная terminal state без credit; refund/reversal → штатная политика и audit; неизвестный → manual review. Согласовать точечные production mutations до применения.
4. Проверить retry scheduler, durable backoff, age buckets, bounded concurrency, recovery after restart. Отдельно учитывать webhook-authoritative intents без external_id: не закрывать их по одному возрасту.
5. Метрики/логи: pending age, provider timeout, last successful check, unmatched webhook, credit mismatch, deduplication, reconciliation outcome; без customer data. Сверка ledger и provider после каждого repair.

**Acceptance:** по каждой старой записи задокументировано authoritative состояние либо manual review; нет ложного credit/cancel; webhook replay и reconciliation race не меняют баланс дважды; новый checkout работает по разрешённым маршрутам.
**Tests:** provider timeout/404/malformed, currency/amount mismatch, paid+webhook race, duplicate callback, canceled then late verified paid, restart durable schedule, partner/promo/refund idempotency. Реальный платежный smoke только в sandbox либо явно согласованной production операции; без платных тестов в данном PR.

## 6. P2-D — Mini App chunk recovery

**Подтверждённый seam:** `app/api/v1/client_logs.py` с build_id и безопасной redaction. Проверить actual frontend layout/error boundaries, Next build config, static serving, reverse proxy, release scripts and Playwright fixtures по текущему дереву.

1. Воспроизвести переход с build A на B в живой вкладке: отложенная загрузка маршрута/чанка после deploy; проверить iOS WebKit/Telegram WebView и Chromium; проверить CDN/proxy caches, HTML cache-control, immutable hashed assets, manifest/build revision и реальные HTTP-статусы. Отличить старый чанк от transient network/ошибки исполнения.
2. Предпочесть release-safe хранение нескольких поколений hashed static assets с ограниченным сроком/размером, атомарное переключение HTML/manifest; HTML revalidation, immutable только для content-hashed ресурсов, корректные MIME/404. Проверить совместимость rollback с оставшимися bundles и не очищать assets вслепую.
3. Узкая обработка ChunkLoadError: один контролируемый reload на build/session (guard переживает reload), при необходимости сохранить безопасный draft без токенов, не повторять generation/payment mutations. Offline/повторная ошибка → понятное сообщение и ручной retry, не reload loop. Не отключать всю кеширующую инфраструктуру.
4. Логировать build id, asset category, failed route, platform, HTTP outcome, recovered/not recovered; сохранить существующую redaction. Проверить CSP и cache invalidation.
5. E2E build A→B с открытой вкладкой, старая HTML+new assets, missing chunk, offline, rollback, protected route auth, payment handoff, pending generation draft. WebKit + Chromium; реальный iPhone/Telegram smoke при наличии доступа, иначе явный verification gap.

**Acceptance:** старый активный клиент либо получает существующий чанк, либо восстанавливается за один reload без потери критических данных/двойных запросов; повторная ошибка не блокирует приложение бесконечным циклом; новый релиз и rollback не ломают auth/payment/generation routes.

## 7. P2-E — media links и workflows

**Подтверждённые seams:** `app/services/media_assets.py`, `app/services/object_storage.py`, `app/services/local_media_storage.py`, `app/services/trend_workflows.py`, `app/db/media_models.py`, `app/db/trend_workflow_models.py`. Проверить route handlers и frontend consumers по текущему дереву.

1. Разложить signed-media 404 по reason: unknown asset, expired signature, bad signature, ACL, deleted/missing object, ingest pending, storage config, stale URL, clock skew. Сопоставить sanitized access logs, asset/job state, object existence via HEAD и generation/trend reference. Не скачивать/публиковать клиентские медиа. Не считать каждый 404 дефектом.
2. Для workflow 404/409 проверить trend publication/access, наличия definition/run/step, revision/hash, обязательные refs, ordering, concurrent run/repeat, stale client, canonical model. Различать legitimate conflict и bug. Сохранить server-side ACL, не делать непубличный trend доступным ради устранения 404.
3. Исправить только доказанную причину: reissue signed URL после auth при expiry; при missing object использовать безопасное штатное восстановление ingest, не бесконечно проксировать expired provider URL; корректные placeholder/loading/error states; для workflow — deterministic state machine, explicit allowed transitions, idempotent run/step request и сохранение ссылок на результаты. Не делать повторную платную генерацию при открытии существующего результата.
4. Наблюдаемость: sanitized reason codes для media/workflow, aggregate counts per route, ingest backlog, missing object, expired URLs vs ACL denied, duplicate step conflicts; без signature/query/PII. Ограничить high-cardinality metrics.
5. Regression fixtures: valid/expired/tampered signature, owner/nonowner, private/public trend, ready/missing S3/local asset, pending ingest, multiple refs, stale workflow version, duplicate step POST, race two tabs, existing result reuse, media range GET. API tests и WebKit/Chromium e2e через реальную пользовательскую навигацию.

**Acceptance:** подтверждённые дефекты воспроизводятся и исправлены; legitimate 404/409 остаются безопасными; запросы от чужого пользователя не раскрывают данные; повторный шаг/открытие результата не списывает средства повторно; доставка и просмотр фото/видео работают на текущих устройствах.

## 8. P3-F — дисковая ёмкость

1. Read-only inventory: filesystem blocks/inodes, docker system df -v, images/layers/build cache, stopped containers, log retention, backup retention/restore validity, uploads/assets, DB and Redis volumes. Проверить активные сервисы на общем хосте, exact production image и минимум один известный rollback image. Не раскрывать имена customer assets в публичном отчёте.
2. Составить таблицу candidate → expected reclaim → consumer → retention → rollback → exact proposed command. Исключить persistent volumes, current/rollback images, production media, database, validated backups, active release artifacts. Проверить ссылки/leases, а также удалённые, но открытые файлы.
3. Только после явного согласования списка применить адресное удаление доказанно неиспользуемых объектов малыми партиями. Не использовать blanket prune, prune --volumes, rm -rf, очистку активных логов/DB или чужих проектов. Зафиксировать before/after disk usage, работающие сервисы, backup evidence, deployability.
4. Настроить наблюдаемость disk/inodes и рост по классам; согласовать пороги warning/critical и retention с владельцем, используя существующий ops/config mechanism. Обеспечить разумный запас для следующей сборки и rollback.

**Acceptance:** согласованный headroom достигнут или выявлена необходимость расширения диска; состояние данных, backup and rollback подтверждено; сервисы остаются healthy; нет удаления чужих артефактов. В документационном PR ничего не удалять.

## 9. Verification matrix и release gate

| Category | Planned verification |
|---|---|
| Unit/domain | State transitions, retry classification, clock, billing invariants |
| DB/repository | Lock/CAS, unique idempotency, ledger atomicity, outbox lease recovery |
| Authorization | Media ACL, workflow ownership, operator RBAC/audit; no auth weakening |
| Migrations | N/A for plan; if needed additive migration + old/new compatibility/backfill/rollback |
| Provider contracts | Mocked documented responses, no duplicate create, authoritative reconciliation |
| Idempotency/retry | Replays, concurrent callbacks/workers, delayed responses, restarts |
| API integration | Generations, payments, signed media, workflow existing contracts |
| UI/bot E2E | WebKit and Chromium A→B release; auth, generation, media, trend repeat, wallet; real device smoke if available |
| Smoke/deploy | Exact head/main/deployed SHA, readiness, queues, release assets, media, sandbox/safe financial checks |
| Observability/audit | Reason codes, no secrets/PII, bounded cardinality, alert delivery, private reconciliation evidence |
| Config/no-hardcode | Existing validated policy source, no arbitrary constants/business config in code |
| Performance | Queue claim fairness, retry rate, backlog age, DB query plans if changed, capacity baseline |
| Rollback/recovery | Compatible schema, old assets retained, previous known-good image, no reversal of valid financial entries by code rollback |

**Status of this matrix:** all runtime tests planned, not executed; documentation only. Before implementation map test file names and exact CI jobs from current repository, preserve existing gates and verify changed head. No CI bypass. Independent review against AGENTS, financial invariants and spec.

**Rollout:** first controlled P1/P2 changes in test environment, then protected PR merge after all required exact-head checks and review resolution. Confirm exact merged SHA and deploy workflow targeting it; verify production revision and health, queue age, reconciliation/ledger invariant, media/trend E2E and JS asset rollout. Do not mix deploy with unsanctioned data repair. Use existing runtime controls to limit exposure if available, no invented flags. Stop on duplicate charge/refund, ACL regression, elevated failures, growing queue backlog or missing assets; rollback app via known-good release/revert under normal pipeline, preserve compatible schema and correct ledger history. Financial repair only via domain compensation with approval/audit, never blanket SQL rollback. Review metrics at 15 min, 1 h and 24 h after release (planned checkpoints, not claimed executed).

## 10. Repository guidance and open decisions

- KSU AGENTS.md, README, CONTEXT.md and actual service source: evidence-first, small vertical slices, no-hardcode, exact-SHA verification, protected financial state and docs.
- .agents/AGENTS.md, README.md, SKILLS_INDEX.md and docs-level AGENTS paths returned 404 remotely; .clinerules lookup failed; no local-only material assumed. Recheck before implementation.
- Bambale0/skills: working-copy README inspected; attempted diagnose skill paths returned 404; use KSU baseline, locate applicable skill before implementation.
- Bambale0/claw: README and AGENTS inspected; architecture/release discipline and small changes; no local clone (KSU remote-first).
- wondelai/skills: Release It! guidance inspected; finite timeout, bounded retries, failure isolation and correlated telemetry; no unsupported readiness score.
- Bambale0/dev-agents-pack: README and debugger role inspected; root cause and regression before patch.
- agentskills/agentskills: README inspected, format/progressive disclosure only; no specific incident implementation rule identified.
- anthropics/skills: webapp-testing guidance inspected; browser regression at user-visible seam, no scripts executed.
- Decisions pending: provider authoritative result, retry budget/SLO, policy config mechanism, exact frontend/cache cause, media/workflow reason codes, retention/headroom and approval for cleanup. Verify current implementation and constraints rather than taking this plan as proof of a defect fix.
