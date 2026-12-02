# StudyNotes AI

**StudyNotes AI** — навчальний вебзастосунок для опрацювання документів. Він приймає PDF, DOCX або TXT, витягує текст, знаходить у ньому фрагменти, формує структурований конспект українською мовою та зберігає результат разом із посиланнями на джерела.

Застосунок створений як індивідуальний навчальний проєкт у межах практичних робіт ПР13–ПР20 з розробки застосунків зі штучним інтелектом.

## Поточний стан

- Локальний запуск у режимі `MOCK` перевірений: сервер, інтерфейс, API та повний сценарій аналізу тестового документа працюють.
- Основний AI-провайдер Gemini інтегрований через OpenAI-сумісний endpoint. Для реальної генерації потрібен власний API key та перевірена конфігурація моделі.
- Автоматичні тести в середовищі перевірки: **112 passed, 1 skipped**. Пропущено браузерний модуль Playwright через відсутність `pytest-playwright` у цьому середовищі.

## Можливості

- Завантаження одного документа у форматі PDF, DOCX або TXT.
- Витягування тексту з PDF із текстовим шаром, DOCX (абзаци й таблиці) та TXT у UTF-8.
- Вибір деталізації конспекту: короткий, стандартний або детальний.
- Формування короткого огляду, розділів, ключових тез, термінів, запитань для самоперевірки, попереджень і переліку відсутніх даних.
- Посилання на вихідні фрагменти; для PDF також зберігається номер сторінки.
- Пошук BM25; код додатково підтримує необов'язковий семантичний компонент E5, вимкнений за замовчуванням.
- Історія останніх робіт, відновлення завдання після оновлення сторінки та перегляд збережених версій конспекту.
- Редагування результату зі створенням нової версії, повторний аналіз як окреме завдання та експорт конспекту в Markdown.
- Скасування активного завдання та двоетапне серверне підтвердження видалення документа.
- Контрольований формат помилок, обмеження запитів і витрат, таймаути, повтори тимчасових помилок, запобіжник і журналювання.
- Провайдери `mock`, `recorded` і `gemini` для офлайн-перевірки, відтворення записів і реальної генерації.

## Технології

| Частина | Реалізація |
|---|---|
| Мова та runtime | Python 3.13.5 |
| Backend | FastAPI, Uvicorn |
| Frontend | HTML, CSS, JavaScript без окремого frontend build step |
| Контракти та валідація | Pydantic |
| Зберігання | SQLite і локальна файлова система |
| Обробка документів | `pypdf`, `python-docx`, стандартні засоби Python для TXT |
| Пошук | BM25; optional `intfloat/multilingual-e5-small` |
| Основний AI-сервіс | Gemini API через OpenAI-сумісний endpoint |
| Тестування | pytest, Playwright |
| Deployment-конфігурація | Render native Python runtime, persistent disk `/data` |

Dockerfile у проєкті немає: для поточного застосунку підготовлено запуск на native Python runtime, а базовий сценарій не потребує окремих системних пакетів, OCR або GPU. Рішення та обмеження розгортання описані в [`docs/deployment.md`](docs/deployment.md).

## Структура репозиторію

```text
.
├── app/
│   ├── core/           # налаштування та каталог помилок
│   ├── ingestion/      # витягування тексту з документів
│   ├── providers/      # контракти, Gemini, MOCK і RECORDED
│   ├── reliability/    # gateway, повтори, rate limit, cache, circuit breaker
│   ├── repositories/   # SQLite
│   ├── retrieval/      # фрагментація та пошук
│   ├── services/       # основний сценарій і prompt
│   ├── main.py         # FastAPI routes та створення застосунку
│   └── run.py          # ініціалізація та запуск одного worker
├── web/                # HTML, CSS та JavaScript інтерфейсу
├── prompts/            # версійований шаблон конспекту
├── eval/               # набори прикладів, fixtures, runner та звіти
├── tests/              # unit та API integration tests
├── tests_browser/      # браузерні тести Playwright
├── scripts/            # smoke-перевірка розгорнутого сервісу
├── docs/               # архітектура, оцінювання, надійність і deployment
├── storage/            # локальна SQLite та uploads (ігноруються Git)
├── passport.md         # паспорт індивідуального проєкту
├── README.md
├── .env.example        # повний зразок конфігурації без секретів
├── .python-version     # Python 3.13.5
├── requirements.txt
├── requirements-dev.txt
└── render.yaml
```

## Вимоги

- Python **3.13.5**.
- Git.
- Доступ до інтернету потрібен лише для реальної генерації через Gemini та встановлення залежностей.
- API key Gemini не потрібен для локального режиму `MOCK`.
- Docker, GPU, OCR/Tesseract і ffmpeg для базового сценарію не потрібні.

`requirements.txt` містить runtime-, test- і browser-залежності з точними версіями. `requirements-dev.txt` наразі лише підключає цей файл через `-r requirements.txt`; тобто фактичного поділу runtime та dev-пакетів у двох файлах поки немає.

## Швидкий запуск без API key

У стандартному профілі `LLM_PROVIDER=mock`. Цей режим не звертається до Gemini та не створює платних AI-запитів. MOCK повертає демонстраційний результат і потрібен для перевірки інтерфейсу, API та повного сценарію.

### Windows PowerShell

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
python -m app.init_data
python -m app.run
```

### Linux / macOS

```bash
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
cp .env.example .env
python -m app.init_data
python -m app.run
```

Після запуску відкрийте:

- Інтерфейс: [http://127.0.0.1:8000/](http://127.0.0.1:8000/)
- Стан сервісу: [http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)
- Конфігурація UI: [http://127.0.0.1:8000/api/ui-config](http://127.0.0.1:8000/api/ui-config)
- Версія застосунку: [http://127.0.0.1:8000/version](http://127.0.0.1:8000/version)
- Swagger UI у development: [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)

Зупинити сервер можна через `Ctrl+C`. Команду `python -m app.init_data` безпечно запускати повторно; `python -m app.run` також виконує ініціалізацію перед стартом.

## Запуск зі справжнім Gemini

Для локального тестування:

1. Відкрийте `.env`.
2. Встановіть `LLM_PROVIDER=gemini`.
3. Вкажіть перевірений і доступний у вашому акаунті ідентифікатор у `LLM_MODEL`.
4. Додайте API key у `LLM_API_KEY`.
5. Перевірте актуальну ціну саме цієї моделі та заповніть `INPUT_PRICE_PER_MILLION` і `OUTPUT_PRICE_PER_MILLION`.
6. Задайте невеликі `BUDGET_DAILY_REQUESTS` і `BUDGET_DAILY_USD` перед першими live-запитами.

Поточний `.env.example` містить `LLM_MODEL=gemini-3.8-flash`. деталі й невдалі кейси наведені в [`docs/measurements.md`](docs/measurements.md). Перед демонстрацією перевірте фактичний model ID і повторіть live-оцінювання.

Для production з `APP_ENV=production` обов'язковий `DEMO_TOKEN` довжиною щонайменше 16 символів. Якщо вибрано `LLM_PROVIDER=gemini` та `AI_ENABLED=true`, під час старту також перевіряються `LLM_API_KEY`, додатні денні ліміти та додатні ціни input/output. Не залишайте нульові тарифи: за них оцінена вартість не відображатиме фактичних витрат, хоча ліміт кількості запитів продовжить діяти.

## Налаштування

Повний зразок змінних наведено в `.env.example`. Параметри згруповані за призначенням.

| Група | Змінні | Призначення |
|---|---|---|
| Середовище та сховище | `APP_ENV`, `HOST`, `PORT`, `APP_COMMIT`, `DATA_DIR`, `DATABASE_PATH`, `STORAGE_DIR` | Режим роботи, адреса/порт, ідентифікатор збірки та шляхи до SQLite і файлів. `DATABASE_PATH` і `STORAGE_DIR` можуть перевизначати стандартні шляхи всередині `DATA_DIR`. |
| Доступ і CORS | `DEMO_TOKEN`, `CORS_ALLOWED_ORIGINS` | Спільний токен для захисту API у production та список точних дозволених origin. Wildcard `*` заборонений. |
| AI-провайдер | `LLM_PROVIDER`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_RESPONSE_MODE`, `LLM_TEMPERATURE`, `LLM_MAX_OUTPUT_TOKENS` | Вибір `mock`, `recorded` або `gemini`, endpoint, модель, ключ і параметри генерації. |
| Таймаути та повтори | `LLM_TIMEOUT_SECONDS`, `LLM_ATTEMPT_TIMEOUT_SECONDS`, `LLM_STREAM_IDLE_TIMEOUT_SECONDS`, `LLM_TOTAL_TIMEOUT_SECONDS`, `LLM_CONNECT_TIMEOUT_SECONDS`, `LLM_PROVIDER_MAX_ATTEMPTS`, `LLM_RETRY_BASE_SECONDS`, `LLM_RETRY_MAX_SECONDS` | Мережеві обмеження, загальний дедлайн і політика повторів тимчасових помилок. Поточний gateway обмежує кількість спроб значенням `LLM_PROVIDER_MAX_ATTEMPTS`. |
| Паралельність і захист від збоїв | `LLM_MAX_CONCURRENT`, `LLM_SEMAPHORE_WAIT_SECONDS`, `BREAKER_FAILURE_THRESHOLD`, `BREAKER_WINDOW_SECONDS`, `BREAKER_RESET_SECONDS`, `CLIENT_RATE_LIMIT_REQUESTS`, `CLIENT_RATE_LIMIT_WINDOW_SECONDS`, `AI_ENABLED` | Семафор провайдера, circuit breaker, ліміт клієнтських запитів і вимикач AI-функцій. |
| Вхідні документи | `MAX_UPLOAD_MB`, `MAX_PAGES`, `MAX_TEXT_CHARS` | Максимальний розмір файла, кількість сторінок PDF і довжина витягнутого тексту. Значення з прикладу: 20 MB, 30 сторінок і 60 000 символів. |
| Фрагментація та контекст | `CHUNK_SIZE`, `CHUNK_OVERLAP`, `RETRIEVAL_TOP_K`, `CONTEXT_MAX_TOKENS`, `CONTEXT_OUTPUT_RESERVE_TOKENS`, `CONTEXT_METADATA_MAX_TOKENS`, `CONTEXT_PER_CHUNK_TOKENS` | Розбиття документа та межі контексту моделі. `RETRIEVAL_TOP_K` зберігається як параметр діагностики; основний аналіз передає на відбір контексту набір фрагментів документа, а не обмежує retrieval лише п'ятьма фрагментами. |
| Семантичний пошук | `ENABLE_EMBEDDINGS`, `EMBEDDING_MODEL` | Необов'язковий E5-компонент; за замовчуванням вимкнений. Без його залежностей/моделі застосунок переходить на BM25. |
| Бюджет | `BUDGET_DAILY_REQUESTS`, `BUDGET_DAILY_USD`, `INPUT_PRICE_PER_MILLION`, `OUTPUT_PRICE_PER_MILLION` | Денна кількість AI-спроб і розрахункова вартість. Ціни задаються в USD за мільйон токенів відповідно до тарифу вибраної моделі. |
| Кеш і журнал | `EXTRACTION_CACHE_TTL_SECONDS`, `EXTRACTION_CACHE_MAX_ENTRIES`, `LOG_DIR`, `LOG_LEVEL` | TTL/місткість кешу вилучення та локальний каталог/рівень журналювання. У production журнал надходить у stdout. |
| Записи та оцінювання | `RECORD_MODE`, `RECORDINGS_DIR`, `JUDGE_MODEL` | Режим відтворення/запису відповідей RECORDED, каталог касет і необов'язкова окрема модель для judge-оцінювання. |

У production секрети задаються через Environment/Secret Store платформи, а не в `.env` у репозиторії. `DEMO_TOKEN` — спільний навчальний код доступу, не повноцінна автентифікація з окремими обліковими записами.

## Команди розробки та оцінювання

| Завдання | Команда |
|---|---|
| Ініціалізація БД | `python -m app.init_data` |
| Запуск | `python -m app.run` |
| Усі автоматичні тести | `python -m pytest -q` |
| Докладний звіт тестів | `python -m pytest -v` |
| Перевірка встановлених залежностей | `python -m pip check` |
| MOCK-оцінювання, 3 повтори | `python eval/run.py --provider mock --k 3 --label pr19-mock` |
| Live-оцінювання Gemini | `python eval/run.py --provider gemini --live --k 3 --label pr19-gemini-live` |
| Фінальне оцінювання з held-out набором | `python eval/run.py --provider gemini --live --k 1 --include-heldout --label pr19-final-heldout` |
| Порівняння двох прогонів | `python eval/compare.py eval/runs/BASELINE.json eval/runs/CANDIDATE.json` |
| Оцінювання retrieval | `python eval/evaluate_retrieval.py` |
| Аналіз журналу надійності | `python eval/analyze_reliability.py --log logs/app.jsonl` |
| Benchmark кешу вилучення | `python eval/benchmark_extraction_cache.py --file eval/fixtures/n01-sections.pdf --repeat 3` |

Команди з `--live` роблять реальні звернення до Gemini та можуть витрачати кошти. Запускайте їх лише після перевірки моделі, тарифів і бюджету. Held-out набір не використовуйте для налаштування prompt або параметрів перед фінальним вимірюванням.

### Браузерні тести

Після встановлення залежностей один раз встановіть Chromium:

```bash
python -m playwright install chromium
```

Запустіть застосунок із `LLM_PROVIDER=mock` в одному терміналі, а в іншому виконайте:

```bash
python -m pytest -v tests_browser
```

Браузерні тести перевіряють завантаження й показ MOCK-конспекту, порожній стан і валідацію, історію та версії після перезавантаження, а також виведення тексту моделі без виконання HTML. Не запускайте їх із платним Gemini-провайдером.

## API

| Метод і маршрут | Призначення |
|---|---|
| `GET /health` | Стан сервісу, readiness SQLite, провайдер, модель, prompt version, бюджет і стан надійності. Не викликає модель. |
| `GET /version` | Версія застосунку, commit, провайдер, модель, версія промпту та схеми. |
| `GET /api/ui-config` | Межі завантаження, підтримувані формати й параметри UI. |
| `GET /api/v1/history` | Історія останніх завдань. |
| `POST /api/v1/documents/analyze` | Приймає документ і створює фонове завдання; успішна відповідь — `202 Accepted`. |
| `GET /api/v1/jobs/{job_id}` | Стан і прогрес завдання. |
| `GET /api/v1/jobs/{job_id}/result` | Готовий конспект; можна вказати `?version=N`. |
| `GET /api/v1/jobs/{job_id}/versions` | Перелік збережених версій конспекту. |
| `PATCH /api/v1/jobs/{job_id}/result` | Валідує та зберігає відредагований конспект як нову версію. |
| `POST /api/v1/jobs/{job_id}/retry` | Створює нове завдання аналізу, не перезаписуючи попередній результат. |
| `DELETE /api/v1/jobs/{job_id}` | Надсилає запит на скасування активного завдання. |
| `POST /api/v1/documents/{document_id}/delete-confirmation` | Створює серверну дію підтвердження видалення. |
| `POST /api/v1/actions/{action_id}/confirm` | Підтверджує та виконує видалення. Повторне підтвердження не виконує дію вдруге. |
| `POST /api/v1/actions/{action_id}/cancel` | Скасовує непідтверджену дію видалення. |
| `DELETE /api/v1/documents/{document_id}` | Пряме видалення навмисно заборонене; повертає `409 confirmation_required`. |

У production усі `/api/v1/*` маршрути потребують заголовка `X-Demo-Token`. `/`, `/health`, `/version` та `/api/ui-config` залишаються публічними. `/docs`, `/redoc` і `/openapi.json` у production вимкнені. Формат помилок містить `kind`, `message`, `retryable`, `request_id` і, за потреби, `fields`.

## Розгортання

Підготовлено `render.yaml` для Render Web Service на **native Python runtime**:

- build: `pip install -r requirements.txt`;
- start: `python -m app.run`;
- health check: `/health`;
- один Uvicorn worker;
- persistent disk: `/data`, 1 GB;
- початковий провайдер: `mock`, без платних викликів Gemini;
- початкові обмеження Blueprint: 5 AI-запитів на добу та $0.50 розрахункового бюджету.

## Результати перевірок і межі доказів

| Перевірка | Зафіксований результат | Що цей результат підтверджує |
|---|---|---|
| Автоматичні тести під час перевірки, 02.12.2026 | **112 passed, 1 skipped** | Unit/API та інші доступні автоматичні перевірки пройшли. Пропуск — браузерний модуль, бо `pytest-playwright` не був встановлений у середовищі перевірки. |
| Локальний smoke у режимі MOCK, 02.12.2026 | Успішно: health, version, UI config, history та аналіз `n03-english.txt` до готового результату | Перевіряє локальний API-шлях без реального AI-провайдера. У локальному профілі авторизація вимкнена; скрипт показує відповідне попередження. |
| PR19 MOCK, `summarize-v3` | 24 активні кейси × 3 повтори: **72/72**, pass@3 = 1.00 | Підтверджує проходження визначених автоматичних перевірок у MOCK, а не семантичну якість Gemini. Звіт: `eval/runs/20261201-195313-mock-k3.json`. |
| PR19 held-out MOCK | 28 кейсів, 28/28, k=1 | Технічний прогін активного й окремого held-out наборів у MOCK; не є оцінкою реальної моделі. Звіт: `eval/runs/20261201-195729-mock-k1.json`. |
| BM25 retrieval proxy | Recall@5 = 1.00 на 6 невеликих прикладах | Лише невелика phrase-level перевірка; недостатня для висновку про реальну якість пошуку на різних документах. |
| Історичний live-прогін Gemini, 29.11.2026 | 12/16 (75%), медіана повного часу 2 056 мс; модель `gemini-3.5-flash-lite`, prompt `summarize-v1` | Єдиний заархівований live-звіт. Два типи проблем повторилися двічі: пропуск термінів у `n01` та відсутність попередження про недостатність даних у `e01`. Це не підтверджує якість поточної конфігурації `gemini-3.8-flash`/`summarize-v3`. |

## Розгортання

Підготовлено `render.yaml` для Render Web Service на **native Python runtime**:

- build: `python -m pip install --upgrade pip && python -m pip install -r requirements.txt`;
- start: `python -m app.run`;
- health check: `/health`;
- один Uvicorn worker;
- тариф: **Free**, без persistent disk;
- тимчасове сховище: `/tmp/studynotes-data` (дані можуть втрачатися після перезапуску або redeploy);
- початковий провайдер: `mock`, без платних викликів Gemini;
- початкові обмеження: 5 AI-запитів на добу та $0.50 розрахункового бюджету.

**Публічне розгортання потребує налаштування GitHub і Render.** Для використання Gemini потрібно додати API key, перевірений model ID та актуальні ціни у змінні середовища Render.

Після створення сервісу перевірка виконується так:

```powershell
$env:DEMO_TOKEN = "значення з Render Environment"
python scripts/smoke.py https://studynotes-ai-3mr9.onrender.com
python scripts/smoke.py https://studynotes-ai-3mr9.onrender.com --file eval/fixtures/n03-english.txt --timeout 180
```

Linux/macOS:

```bash
export DEMO_TOKEN='значення з Render Environment'
python scripts/smoke.py https://studynotes-ai-3mr9.onrender.com
python scripts/smoke.py https://studynotes-ai-3mr9.onrender.com --file eval/fixtures/n03-english.txt --timeout 180
```

Детальніше про конфігурацію, обмеження збереження даних, smoke-перевірку та відкат: docs/deployment.md.

## Відомі обмеження

- OCR для сканованих PDF без текстового шару не реалізований; такі файли відхиляються як нечитабельні.
- Основна генерація залежить від доступності Gemini, ключа, квоти та тарифів провайдера.
- Поточний live-звіт Gemini застарів відносно активного промпту та значення моделі в `.env.example`; перед захистом потрібен новий live-прогін.
- E5 embeddings — необов'язковий шлях, вимкнений за замовчуванням; у базовий `requirements.txt` його runtime-залежності не включені. BM25 залишається робочим резервним пошуком.
- Немає потокової видачі токенів; інтерфейс показує серверні етапи та отримує готовий структурований результат.
- Фонові задачі виконуються в тому самому процесі FastAPI; окремої черги/worker немає.
- Один worker є необхідним для поточного in-memory rate limiter, semaphore, circuit breaker і extraction cache. Горизонтальне масштабування потребуватиме спільного зовнішнього стану та черги.
- `DEMO_TOKEN` — спільний код доступу, не система облікових записів; ізоляції документів між користувачами немає. Не використовуйте реальні приватні документи в публічному демо.
- Кеш у пам'яті, rate limiter і circuit breaker втрачаються після перезапуску. SQLite, історія, документи й бюджетний лічильник зберігаються лише за умови використання постійного диска.
- `requirements.txt` наразі містить test/browser-пакети разом із runtime-пакетами; `requirements-dev.txt` не відокремлює їх фактично.

## Документація

- [Паспорт проєкту](passport.md)
- [Архітектурні рішення](docs/decisions.md)
- [Технологічний стек](docs/tech-stack.md)
- [Стани інтерфейсу](docs/ui-states.md)
- [Надійність і каталог помилок](docs/reliability.md)
- [План оцінювання та результати](docs/evaluation.md)
- [Вимірювання моделі](docs/measurements.md)
- [Підготовка та розгортання](docs/deployment.md)
- [Backlog](docs/backlog.md)
- [AI usage](AI_USAGE.md)
