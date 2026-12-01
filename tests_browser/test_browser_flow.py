from pathlib import Path

import pytest
from playwright.sync_api import expect

pytest.importorskip("pytest_playwright", reason="Install requirements.txt and run `python -m playwright install chromium` to run browser tests")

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


def test_history_versions_and_restore_after_reload(page, base_url):
    page.set_default_timeout(15_000)
    page.goto(base_url or "http://127.0.0.1:8000")
    sample = PROJECT_ROOT / "eval" / "fixtures" / "n03-english.txt"
    page.locator("#fileInput").set_input_files(str(sample))
    page.get_by_role("button", name="Створити конспект").click()
    page.get_by_role("heading", name="Короткий огляд").wait_for(state="visible", timeout=45_000)

    original_title = page.locator("#summaryTitle").inner_text()
    page.locator("#editButton").click()
    page.locator("#editTitle").fill("Заголовок після редагування")
    page.locator("#saveEditButton").click()
    page.get_by_role("heading", name="Заголовок після редагування").wait_for(state="visible")

    page.reload()
    page.get_by_role("heading", name="Заголовок після редагування").wait_for(state="visible", timeout=20_000)
    page.locator("#versionsBlock").locator("summary").click()
    assert page.locator("#versionsList button").count() == 2
    page.locator("#versionsList button").first.click()
    # Loading a version is an asynchronous API request; wait for the UI to render it.
    expect(page.locator("#summaryTitle")).to_have_text(original_title, timeout=10_000)
    page.locator("#historyList .history-item").first.get_by_role("button").click()
    expect(page.get_by_role("heading", name="Заголовок після редагування")).to_be_visible(timeout=10_000)


def test_model_text_is_rendered_as_text_not_html(page, base_url):
    page.set_default_timeout(15_000)

    def inject_untrusted_title(route):
        response = route.fetch()
        payload = response.json()
        payload["content"]["title"] = '<img src=x onerror="window.__pr17_xss=1">'
        route.fulfill(response=response, json=payload)

    page.route("**/api/v1/jobs/*/result", inject_untrusted_title)
    page.goto(base_url or "http://127.0.0.1:8000")
    sample = PROJECT_ROOT / "eval" / "fixtures" / "n03-english.txt"
    page.locator("#fileInput").set_input_files(str(sample))
    page.get_by_role("button", name="Створити конспект").click()
    page.get_by_role("heading", name="Короткий огляд").wait_for(state="visible", timeout=45_000)
    assert page.locator("#summaryTitle").inner_text() == '<img src=x onerror="window.__pr17_xss=1">'
    assert page.locator("#summaryTitle img").count() == 0
    assert page.evaluate("window.__pr17_xss || 0") == 0
