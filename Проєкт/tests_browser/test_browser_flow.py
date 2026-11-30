from pathlib import Path

import pytest

pytest.importorskip("pytest_playwright", reason="Install requirements-browser.txt to run browser tests")

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_upload_and_render_mock_summary(page, base_url):
    page.set_default_timeout(15_000)
    page.goto(base_url or "http://127.0.0.1:8000")

    assert page.get_by_role("heading", name="Ваш конспект з’явиться тут").is_visible()
    sample = PROJECT_ROOT / "eval" / "fixtures" / "n03-english.txt"
    page.locator("#fileInput").set_input_files(str(sample))
    page.get_by_role("button", name="Створити конспект").click()

    page.get_by_role("heading", name="Короткий огляд").wait_for(state="visible", timeout=45_000)
    assert page.locator("#originBadge").inner_text().startswith("MOCK")
    assert page.locator("#pointsList li").count() >= 1
    assert page.locator("#sourcesList").inner_text().strip()


def test_empty_state_and_upload_validation(page, base_url):
    page.goto(base_url or "http://127.0.0.1:8000")
    assert page.get_by_role("heading", name="Ваш конспект з’явиться тут").is_visible()
    page.locator("#fileInput").set_input_files({"name": "bad.exe", "mimeType": "application/octet-stream", "buffer": b"invalid"})
    assert page.locator("#submitButton").is_disabled()
    assert page.locator("#fileError").inner_text()
