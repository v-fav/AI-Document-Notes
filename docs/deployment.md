# Підготовка та розгортання (ПР20)

Дата перевірки умов платформи: **01.12.2026**. Цей документ описує підготовлену конфігурацію. Зовнішнє розгортання вимагає входу власника в GitHub і Render та не вважається виконаним, доки не з'явиться реальна URL-адреса й не пройдуть smoke-тести.

## 1. Складові застосунку та ресурси

| Складова | Де працює / орієнтовний ресурс | Стан після перезапуску |
|---|---|---|
| FastAPI + Uvicorn | Один процес, один worker; Python 3.13.5; без GPU | Процес запускається заново |
| Фонові задачі аналізу | `BackgroundTasks` у тому самому процесі; окремого worker немає | Незавершені `queued/processing` задачі під час старту переводяться в контрольований стан відновлення через `Database.recover_interrupted_jobs()` |
| SQLite | `DATA_DIR/app.db`; кілька MB для навчального обсягу, зростає з історією | Зберігається на постійному диску `/data` |
| Завантажені документи | `DATA_DIR/uploads`; максимум 20 MB на один файл | Зберігаються на `/data`; користувач може видалити документ через підтверджену дію |
| Журнал | stdout у production; локально `LOG_DIR` | Локальні файли не є критичним станом; Render збирає stdout |
| Кеш витягування | Пам'ять процесу; TTL 900 секунд, до 32 записів | Втрачається свідомо, будується заново |
| Rate limiter і circuit breaker | Пам'ять одного процесу | Скидаються при рестарті; тому використовується один worker |
| Денний лічильник бюджету | SQLite usage-таблиця | Зберігається на persistent disk; зовнішній billing/quota провайдера є останнім незалежним обмеженням |
| BM25 пошук | Побудова на фрагментах документа в межах задачі; окремий сервер індексу не потрібен | Індекс відновлюється з документа/збережених фрагментів |
| E5 embeddings | Не використовуються за замовчуванням (`ENABLE_EMBEDDINGS=false`); локальних ваг немає | Немає важкого локального артефакту; при недоступності optional embeddings є BM25 fallback |
| Gemini API | Зовнішній HTTPS сервіс; ключ лише у змінній `LLM_API_KEY` | Не зберігається локально; доступність залежить від зовнішнього провайдера |
| Системні залежності | Для базового PDF/DOCX/TXT сценарію окремі OS-пакети не потрібні; OCR/Tesseract не використовується | Нічого окремо не відновлюється |

Орієнтир для навчального екземпляра: **512 MB RAM, 0.5 CPU і 1 GB постійного диска**. Це цільовий мінімальний тариф, а не гарантія виміряного пікового споживання. E5 вимкнено, одночасний аналіз обмежений, один worker. Після першого розгортання потрібно перевірити memory graph у Render; якщо пам'ять наближається до ліміту, зменшити паралельність/контекст або перейти на більший екземпляр. 1 GB диска призначений лише для демонстраційних документів і бази; не завантажуйте персональні чи конфіденційні матеріали.

## 2. Рішення щодо середовища

Обрано **Render Web Service на native Python runtime**, без Docker. FastAPI/Uvicorn — звичайний Python-застосунок, усі потрібні runtime-пакети встановлюються через `requirements.txt`, системних пакетів на кшталт OCR або ffmpeg немає. Render підтримує Python build command і окрему start command; тому Dockerfile не додає потрібної функціональності, а лише дублював би налаштування середовища.

Вибраний для навчального постійного демо план — **Starter** із persistent disk 1 GB. За офіційною сторінкою Render на дату перевірки: Starter з 512 MB RAM коштує **$7/місяць**, persistent SSD — **$0.25 за GB на місяць**; отже мінімальний орієнтир для 1 GB — **$7.25/місяць** без урахування можливих податків/додаткового трафіку. Starter не засинає як free instance. Ціна перевіряється повторно перед створенням сервісу.

Чому не Free: free web service має 512 MB RAM, зупиняється після 15 хвилин без вхідного трафіку, пробудження займає близько хвилини, а файлова система тимчасова. SQLite, uploads і денний лічильник бюджету зникали б після restart/redeploy/spin-down; free service не підтримує persistent disk. Це неприйнятно для демонстрації з історією й перевіркою збереження стану. Free можна використати лише для короткого preview з усвідомленою втратою всіх локальних даних.

Альтернативи: власний комп'ютер/сервер (повний контроль, але потрібні постійна доступність, TLS, firewall і супровід); Render Free (безкоштовно, але ephemeral storage та sleep); інший платний VPS (потрібні самостійне адміністрування, reverse proxy й TLS). Render Starter обрано за простоту native Python deploy і підтримку persistent disk.

Офіційні джерела:
- [Render: Deploy a FastAPI App](https://render.com/docs/deploy-fastapi)
- [Render: Free instances and their limitations](https://render.com/docs/free)
- [Render: Persistent Disks](https://render.com/docs/disks)
- [Render: Pricing](https://render.com/pricing)

## 3. Конфігурація та секрети

Код не містить production-ключів. Локальний `.env` ігнорується Git; `.env.example` містить повний перелік змінних із безпечним MOCK-профілем. На Render значення задаються в Environment, а не комітяться у файли.

Обов'язкові production значення:
- `APP_ENV=production`
- `HOST=0.0.0.0`; `PORT` надає платформа
- `DATA_DIR=/data`
- `DEMO_TOKEN` — окремий випадковий секрет щонайменше 16 символів; Render Blueprint генерує його
- `LLM_PROVIDER=mock` та `AI_ENABLED=true` для першого безпечного запуску
- після перевірки базового розгортання для Gemini: `LLM_PROVIDER=gemini`, `LLM_API_KEY` як secret, актуальний `LLM_MODEL`, `AI_ENABLED=true`, `BUDGET_DAILY_REQUESTS`, `BUDGET_DAILY_USD`, `INPUT_PRICE_PER_MILLION` і `OUTPUT_PRICE_PER_MILLION`.

Для Gemini production-конфігурація не стартує, якщо відсутній API key, DEMO_TOKEN або додатні бюджетні ліміти/ціни. Ціни вводяться з офіційного тарифу саме тієї моделі, яку перевірено live-прогоном ПР19; не копіюйте ціну іншої моделі. Додатково встановіть quota/billing alert у кабінеті провайдера. Спільний `DEMO_TOKEN` — лише навчальний бар'єр доступу, не повноцінні облікові записи та не multi-tenant ізоляція.

Усі `/api/v1/*` маршрути вимагають `X-Demo-Token` у production. `/health`, `/version`, `/api/ui-config` та статична сторінка не вимагають токена. `/docs`, `/redoc` і `/openapi.json` вимкнені в production. CORS за замовчуванням порожній (same-origin); якщо окремий frontend буде на іншому домені, задайте лише точний HTTPS origin. `*` відхиляється.

Ліміти стартового безпечного Render Blueprint: 5 AI-запитів на добу та $0.50 оціненої вартості; MOCK не викликає платну модель; після live-підготовки Gemini вмикається окремо. Після ввімкнення Gemini ці ліміти слід переглянути під час демонстрації, але не підвищувати без потреби. У коді додатково діють per-client rate limit і circuit breaker.

## 4. Залежності, запуск і ініціалізація

- Python зафіксовано у `.python-version`: **3.13.5**.
- `requirements.txt` — runtime-пакети з точними версіями, включно з транзитивними.
- `requirements-dev.txt` — `-r requirements.txt` плюс pytest і Playwright із точними версіями.
- Системні пакети для базового сценарію не потрібні. OCR для сканованих PDF не реалізований.
- `python -m app.init_data` створює директорії та SQLite-схему через `CREATE IF NOT EXISTS`, його безпечно запускати повторно.
- `python -m app.run` — одна команда запуску; Uvicorn слухає адресу/порт із середовища, `reload=False`, `workers=1`.

Один worker — свідоме рішення: rate limiter, semaphore, circuit breaker і кеш зараз зберігаються в пам'яті процесу. Два workers мали б окремі лічильники й різні стани. Для масштабування знадобиться зовнішній спільний rate limiter/cache і окремий durable task queue.

## 5. Створення сервісу на Render

1. Закомітьте проєкт і відправте його у власний GitHub repository.
2. У Render оберіть **New → Blueprint** або створіть Web Service із підключеного репозиторію.
3. Якщо використовуєте `render.yaml`, Render прочитає native Python runtime, build/start commands, health check, Starter plan і диск `/data`. Перевірте кошторис до підтвердження.
4. Дочекайтеся першого deploy. На першому етапі провайдер — MOCK, `AI_ENABLED=true`: перевіряються запуск, readiness і захист API без витрат на модель.
5. У Render Environment задайте Gemini secrets і production-параметри лише після того, як визначено модель і тарифні ціни, а також виконано live-прогін ПР19. Перемкніть `LLM_PROVIDER=gemini`, `AI_ENABLED=true`, введіть `LLM_API_KEY`, `LLM_MODEL`, ціну input/output і збережіть.
6. Перевірте deploy, потім виконайте smoke script (див. нижче). У Dashboard перевірте логи, RAM, disk і billing.
7. Перед захистом створіть git tag `v1.0.0-pr20` після успішної перевірки й вимкніть auto-deploy (у Blueprint він вимкнений). Це зменшує ризик випадкового релізу незавершеної правки.

Render використовує `/health` як health-check path. Endpoint повертає `ready=true` лише коли SQLite доступна; при недоступній БД повертається HTTP 503. `commit` у `/health` та `/version` береться з `RENDER_GIT_COMMIT`, якщо `APP_COMMIT` не перевизначено.

## 6. Smoke-перевірка

Без ключа AI сценарій вимкнений, але health, version, UI та перевірка доступу мають працювати:

```powershell
$env:DEMO_TOKEN = "значення з Render Environment"
python scripts/smoke.py https://ВАШ-СЕРВІС.onrender.com
```

Для повного AI сценарію використовуйте лише тестовий/публічний документ:

```powershell
$env:DEMO_TOKEN = "значення з Render Environment"
python scripts/smoke.py https://ВАШ-СЕРВІС.onrender.com --file eval/fixtures/n03-english.txt --timeout 180
```

Linux/macOS:

```bash
export DEMO_TOKEN='значення з Render Environment'
python scripts/smoke.py https://ВАШ-СЕРВІС.onrender.com
python scripts/smoke.py https://ВАШ-СЕРВІС.onrender.com --file eval/fixtures/n03-english.txt --timeout 180
```

Скрипт перевіряє health/readiness, commit/model/prompt version, UI config, відмову без токена, доступ із токеном і, за наявності `--file`, повний API шлях до завершеного результату. Успішний smoke run на MOCK не доводить якість Gemini; після ввімкнення справжньої моделі повторіть AI smoke і 3–5 кейсів із ПР19. Після restart повторіть health/version і перевірте, що історія та файли збережені.

## 7. Стан, резервування й відкат

| Дані | Рішення |
|---|---|
| SQLite та історія | Зберігаються на `/data/app.db` |
| Завантажені документи | Зберігаються на `/data/uploads`; тільки демонстраційні/публічні |
| Фрагменти й конспекти | Зберігаються у SQLite |
| Extraction cache, rate limiter, circuit breaker | Втрачаються свідомо; відновлюються в новому процесі |
| Usage/budget counters | SQLite на persistent disk; не скидаються звичайним restart |
| Логи | stdout у Render; локальні файли не є джерелом істини |
| Незавершені задачі | Під час старту відновлення переводить їх із `processing/queued` у контрольований стан; автоматичного окремого worker немає |

Перед оновленням збережіть резервну копію SQLite і `/data/uploads`. У Render перевірте наявність persistent disk; не створюйте free instance для цього сценарію. Відкат: у Render Dashboard відкрийте попередній успішний deploy і виконайте rollback; після цього перевірте `/health`, `/version` і smoke script. Не відкочуйте код без урахування сумісності схеми SQLite.

## 8. Відомі обмеження

- Зовнішній Render deploy ще не виконано автоматично: потрібні GitHub/Render доступ власника, підтвердження платного плану та production secrets.
- Перший deploy Blueprint навмисно безпечний: MOCK + `AI_ENABLED=true`. Для справжнього Gemini необхідно самостійно внести ключ, перевірену модель і її тарифи.
- `DEMO_TOKEN` є спільним кодом доступу; окремих користувачів і ownership isolation немає. Не використовуйте реальні приватні документи.
- Файлова система `/data` обмежена 1 GB у стартовій конфігурації; потрібне очищення старих завантажень або збільшення диска.
- Один процес обмежує масштабування; для кількох процесів потрібні зовнішні черга, лімітер і спільний стан.
- OCR для сканованих PDF не реалізований.
- Після deploy обов'язкові ручна перевірка Gemini, журналів, фактичного usage і поведінки після restart.
