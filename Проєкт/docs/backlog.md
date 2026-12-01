# Backlog реалізації

| Етап | Реалізація в цій версії | Що лишається перевірити / завершити |
|---|---|---|
| PR14 — каркас | Структура модулів, FastAPI, конфігурація, SQLite, `/health`, єдиний формат помилок | Додатковий аудит меж безпеки й окрема історія Git-комітів у власному репозиторії |
| PR15 — основний AI-сценарій | Gemini-сумісний провайдер; MOCK і RECORDED; версійований шаблон; Pydantic JSON Schema; шаровий контекст і бюджети; недовірений ввід у роздільниках; три рівні перевірки; один повтор; денний ліміт викликів; журнал метаданих контексту; прямий eval-адаптер без HTTP | Повторити live-вимірювання на прийнятому model ID; вручну оцінити твердження та повноту; розібрати історичні провали live-прогону |
| PR16 — RAG | Фрагментація, BM25, optional `multilingual-e5-small`, hybrid RRF, top-5 | Збільшити незалежну експертно розмічену вибірку та перевірити Recall@5 на кількох документах; поточний proxy не є остаточним benchmark |
| PR17 — UI | Стани, валідація за `/api/ui-config`, 202 + polling, скасування, відновлення за URL і через історію, джерела, provenance, контрольовані помилки, редагування з переглядом версій, новий варіант із підтвердженням правок, експорт Markdown, двоетапне серверне підтвердження видалення, API e2e tests | Виконати фінальну ручну перевірку лише клавіатурою та на цільовому браузері; зберегти актуальні скриншоти всіх станів |
| PR18 — надійність | Карта збоїв; таймаут спроби/idle/загальний дедлайн; обмежені транспортні повтори з jitter і Retry-After; per-client rate limit; семафор; запобіжник; AI-вимикач; деградація E5→BM25; allow-list JSONL журнал із ротацією; extraction TTL-кеш; аналіз журналу й cache benchmark; mock fault injection | Виконати live-демонстрацію 429/таймаут/5xx Gemini та вручну звірити реальні логи/витрати; стан health та пам'ять breaker локальні для одного процесу |
| PR19 — оцінювання | 24 активні кейси (6 typical, 6 edge, 6 negative, 6 adversarial), 4 окремі held-out кейси, pass@k runner, повторювані звіти, план оцінювання, каталог покриття помилок, OpenAPI snapshot, безмережеві тести, indirect prompt injection fixtures, canary та перевірки schema/source refs | Виконати live Gemini оцінювання з контрольованим бюджетом; завершити ручну розмітку тверджень/повноти/якісних помилок; завершити калібрування judge на 10–20 людських мітках |
| PR20 — розгортання | Native Python deployment без Docker: точні runtime pins у `requirements.txt`, окремі dev/test pins у `requirements-dev.txt`, `.python-version`, fail-fast production validation, `/health` readiness, production token gate, вимкнення docs/OpenAPI, Render Blueprint зі Starter + persistent `/data`, smoke script, документація й README | Підключити GitHub/Render власника, підтвердити платний план, створити зовнішній сервіс, додати окремий Gemini secret і модель/ціни, пройти live AI smoke, перевірити restart/backup/rollback та попросити іншу людину пройти чистий клон |

## Статус PR15

Програмна частина підготовлена та перевірена офлайн. У вихідних матеріалах збережено історичний live-прогін Gemini (`eval/runs/pr15-gemini-v1.json`): 12 із 16 перевірок пройшли (75%). Чотири перевірки не пройшли через невідповідність окремим критеріям якості відповіді, зокрема відсутність витягнутих термінів і недостатнє попередження для короткого документа. Ці результати не перезаписуються новими MOCK-прогонами.

## Статус PR17

Реалізовано інтерфейс із відображенням станів, валідацією за серверною конфігурацією, історією збережених завдань, переглядом усіх версій конспекту, редагуванням, створенням нового варіанта, експортом Markdown і серверним підтвердженням видалення. API e2e tests покривають основні сценарії успіху/збоїв. Ручна перевірка цільового браузера залишається окремим кроком.

## Статус PR18

У коді реалізовано `ProviderGateway` із таймаутом і спільним deadline, двома транспортними спробами лише для тимчасових помилок, jitter/backoff, `Retry-After`, семафором та circuit breaker; додано клієнтський rate limit і `AI_ENABLED`, BM25 fallback, extraction TTL-кеш і JSONL allow-list журнал із ротацією. MOCK fault injection перевіряє поведінку контрольованих збоїв. Живі збої Gemini й фактичний аналіз витрат не заявляються як виконані.

## Статус PR19

Активний набір містить 24 кейси, збалансовані за чотирма категоріями, та 4 окремі holdout-кейси. Офлайн прогін `eval/runs/pr19-mock-offline-k3.json` виконав 72 спроби (24 × 3): **72/72 пройшли**, pass@3 для кожної категорії — 6/6. Це перевірка детермінованої інтеграції MOCK, контрактів і критеріїв runner, а не вимірювання семантичної якості Gemini. BM25 phrase-level proxy у `eval/runs/retrieval-bm25.json` показав Recall@5 = 1.00 на 6 міні-прикладах; вибірка мала й потребує незалежної ручної перевірки.

## Статус PR20

Підготовлено native Python deployment без Dockerfile: `render.yaml` для Render, окремі runtime і dev/test dependency locks, Python 3.13.5, `python -m app.run` із одним worker і `reload=False`, repeat-safe `python -m app.init_data`, fail-fast production configuration, `X-Demo-Token` для `/api/v1/*`, readiness status на `/health`, smoke script, persistent disk `/data`, оновлені `README.md` і `docs/deployment.md`.

Перший Render Blueprint навмисно запускається з `LLM_PROVIDER=mock` та `AI_ENABLED=true`. Це дає змогу перевірити інфраструктуру без платних викликів. Після підключення Gemini потрібно додати власний API key, підтверджену live-прогоном модель і точні ціни токенів. Production конфігурація не стартує з Gemini, якщо ключ або бюджетні ціни не задані.

Dockerfile не додається: для FastAPI застосунку достатньо native Python runtime, усі runtime dependencies встановлюються через pip, окремих OS-пакетів немає. Render Starter + 1 GB persistent disk — цільовий варіант для збереження SQLite та uploads; free plan не підходить, оскільки має ephemeral filesystem і не підтримує persistent disk.

Зовнішнє розгортання не заявляється як завершене: воно потребує власного GitHub/Render доступу, підтвердження вартості та production secrets. Потрібно виконати deploy, live AI smoke, перевірку перезапуску, резервної копії й rollback. Shared `DEMO_TOKEN` залишається навчальним бар'єром, а не multi-tenant authentication.

## Локальна перевірка

Після змін ПР19–ПР20: **112 passed, 1 skipped**. Пропущено браузерний модуль, оскільки `pytest-playwright` не встановлений у середовищі підготовки; він входить до `requirements-dev.txt`. Smoke script локально пройшов у development і production MOCK-профілях, включно з перевіркою `401` без токена, доступом із токеном і повним upload → job → result. Активний набір ПР19: 72/72 на k=3; фінальний MOCK прогін з held-out: 28/28 на k=1. Live Gemini і зовнішній Render deploy не виконувалися. `pip check` у спільному середовищі показав сторонній конфлікт `moviepy`/`Pillow`, не пов'язаний із пакетами проєкту; перевірити в чистому `.venv`.

Для повторення:

```bash
python -m pytest -q
python eval/run.py --provider mock --k 3 --label pr19-mock-offline
python eval/evaluate_retrieval.py
```
