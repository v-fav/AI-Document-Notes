from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import create_app
from app.providers.mock import MockProvider


@pytest.fixture
def app_client(tmp_path: Path):
    cfg = replace(
        settings,
        database_path=tmp_path / "test.db",
        storage_dir=tmp_path / "uploads",
        recordings_dir=tmp_path / "recordings",
        provider="mock",
        enable_embeddings=False,
        budget_daily_requests=100,
        budget_daily_usd=100.0,
    )
    app = create_app(settings_override=cfg, provider_override=MockProvider())
    with TestClient(app) as client:
        yield client


@pytest.fixture
def sample_text() -> bytes:
    passage = (
        "Основи аналізу документів. Документ складається з розділів, у яких подано визначення, "
        "ключові положення та приклади. Аналіз тексту допомагає знаходити важливу інформацію й "
        "упорядковувати її. Обробка документа містить кілька етапів: перевірку формату, витягування "
        "тексту, поділ на фрагменти, пошук і створення конспекту. Пошук BM25 знаходить лексичні "
        "збіги. Семантичний пошук використовує векторні подання. Комбінований пошук об'єднує "
        "результати двох підходів. Якість перевіряють за точністю тверджень, повнотою основних "
        "положень і коректністю посилань.\n\n"
    )
    return (passage * 16).encode("utf-8")
