# Технологічний стек і відтворюваність (ПР20)

## Runtime

| Компонент | Версія / фіксація | Призначення |
|---|---|---|
| Python | 3.13.5 (`.python-version`) | Runtime |
| FastAPI | `requirements.txt` | HTTP API та dependency injection |
| Uvicorn | `requirements.txt` | ASGI server; один worker |
| Pydantic | `requirements.txt` | Контракт і валідація структурованих даних |
| SQLite | Стандартна бібліотека Python | Локальне персистентне сховище |
| HTTPX | `requirements.txt` | HTTP-клієнт Gemini та API tests |
| pypdf | `requirements.txt` | Витягування тексту з PDF із текстовим шаром |
| python-docx | `requirements.txt` | Читання DOCX |
| python-multipart | `requirements.txt` | Multipart file upload |
| python-dotenv | `requirements.txt` | Локальна конфігурація через `.env` |
| pytest / Playwright | `requirements-dev.txt` | Автоматичні й браузерні тести |

## Зафіксовані залежності

- `requirements.txt` містить runtime залежності з точними `==` версіями, включно з транзитивними.
- `requirements-dev.txt` підключає runtime lock через `-r requirements.txt` і додає точні версії pytest/Playwright.
- `.python-version` фіксує Python 3.13.5.
- Базовий застосунок не потребує окремих системних пакетів, OCR/Tesseract, ffmpeg або GPU.
- Optional E5 embeddings вимкнені за замовчуванням і не встановлюються в базовому runtime. Для їх увімкнення потрібен окремий dependency/resource review.

Перевірки:

```bash
python -m pip check
python -m pytest -q
```

Аудит відомих Python package vulnerabilities перед релізом:

```bash
python -m pip install pip-audit
python -m pip_audit -r requirements.txt
```

Результат аудиту слід зберегти у звіті/коміті; перевірка не запускалася в цьому середовищі підготовки, тому відсутність вразливостей не заявляється.

## Deployment runtime

Обрано Render native Python runtime, не Docker. `render.yaml` задає build command `pip install -r requirements.txt`, start command `python -m app.run`, health check `/health`, Starter service і persistent disk `/data`. Контейнеризація не потрібна: застосунок не має системних залежностей, що вимагали б власного образу, і платформа встановлює Python dependencies напряму.

Деталі платформи, вартість, ресурсні обмеження, збереження стану й rollback наведені у [`deployment.md`](deployment.md).

## Джерела та ліцензії

Пакети встановлюються з PyPI відповідно до зафіксованих версій. Перед повторним розповсюдженням збірки перевірте ліцензії конкретних версій залежностей у package metadata та сформуйте SBOM (наприклад, CycloneDX). Це не замінює юридичну перевірку ліцензій. Не додавайте до репозиторію API keys, `.env`, приватні документи або локальну базу користувача.
