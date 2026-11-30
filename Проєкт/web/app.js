(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const ui = {
    form: $("uploadForm"), file: $("fileInput"), drop: $("dropZone"), fileDetails: $("fileDetails"),
    fileError: $("fileError"), submit: $("submitButton"), detail: $("detailLevel"), limits: $("limitsText"),
    provider: $("providerBadge"), empty: $("emptyState"), job: $("jobState"), jobTitle: $("jobTitle"),
    jobStatus: $("jobStatusPill"), jobDesc: $("jobDescription"), progress: $("progressBar"),
    progressText: $("progressText"), stage: $("stageText"), cancel: $("cancelButton"), copyRequest: $("copyRequestId"),
    errorPanel: $("errorPanel"), errorTitle: $("errorTitle"), errorMessage: $("errorMessage"),
    errorNext: $("errorNextStep"), errorId: $("errorRequestId"), retry: $("retryButton"),
    result: $("resultCard"), summaryTitle: $("summaryTitle"), summaryMeta: $("summaryMeta"),
    origin: $("originBadge"), insufficient: $("insufficientBox"), shortSummary: $("shortSummary"),
    sections: $("sectionsList"), sectionsBlock: $("sectionsBlock"), points: $("pointsList"),
    terms: $("termsList"), termsBlock: $("termsBlock"), questions: $("questionsList"),
    questionsBlock: $("questionsBlock"), sources: $("sourcesList"), checks: $("checksBlock"),
    warnings: $("warningsBlock"), version: $("versionInfo"), saved: $("savedStatus"),
    edit: $("editButton"), newVariant: $("newVariantButton"), download: $("downloadButton"),
    delete: $("deleteButton"), editor: $("editorPanel"), editTitle: $("editTitle"),
    editOverview: $("editOverview"), editPoints: $("editPoints"), saveEdit: $("saveEditButton"),
    cancelEdit: $("cancelEditButton"), editError: $("editError"), toast: $("toast"),
  };

  const state = {
    config: null,
    currentJob: null,
    currentResult: null,
    polling: false,
    pollTimer: null,
    submitting: false,
    idempotencyKey: null,
    lastError: null,
    retryTimer: null,
  };

  const errorGuidance = {
    validation_error: ["Перевірте поля форми та повторіть надсилання."],
    unsupported_format: ["Оберіть PDF із текстовим шаром, DOCX або TXT."],
    file_too_large: ["Зменште розмір файла й завантажте його ще раз."],
    page_limit: ["Скоротіть документ до дозволеної кількості сторінок."],
    text_limit: ["Скоротіть документ або розділіть його вручну."],
    document_unreadable: ["Переконайтеся, що файл не пошкоджений. Скановані PDF без текстового шару не підтримуються."],
    text_too_short: ["Оберіть документ із достатньою кількістю тексту."],
    timeout: ["Сервіс не відповів вчасно. Можна повторити запит."],
    rate_limit: ["Зачекайте завершення обмеження запитів і повторіть пізніше."],
    auth: ["Перевірте ключ Gemini у локальному файлі .env. Не надсилайте ключ у чат або репозиторій."],
    unavailable: ["Перевірте підключення до мережі або скористайтеся режимом MOCK."],
    provider_unavailable: ["Сервіс генерації тимчасово недоступний. Спробуйте пізніше."],
    budget: ["Денний ліміт використання вичерпано. Нові виклики будуть доступні після його скидання."],
    invalid_output: ["Спробуйте новий варіант або перевірте, чи достатньо тексту в документі."],
    recorded_not_found: ["Для цього вмісту ще немає записаної відповіді. Виконайте безпечний тест у режимі MOCK або запишіть live-відповідь."],
    worker_interrupted: ["Сервер було перезапущено під час обробки. Повторіть завдання."],
    internal_error: ["Застосунок не зміг завершити операцію. Скопіюйте ID запиту для пошуку запису в журналі."],
  };

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined && text !== null) element.textContent = String(text);
    return element;
  }

  function toast(message) {
    ui.toast.textContent = message;
    ui.toast.classList.add("visible");
    window.clearTimeout(toast._timer);
    toast._timer = window.setTimeout(() => ui.toast.classList.remove("visible"), 2800);
  }

  async function api(url, options = {}) {
    let response;
    try {
      response = await fetch(url, options);
    } catch (error) {
      if (error instanceof TypeError) {
        const connectionError = new Error("Не вдалося з’єднатися із сервером застосунку. Перевірте, чи запущено сервер.");
        connectionError.kind = "connection_error";
        throw connectionError;
      }
      throw error;
    }
    const contentType = response.headers.get("content-type") || "";
    const payload = contentType.includes("application/json") ? await response.json() : null;
    if (!response.ok) {
      const err = new Error(payload?.error?.message || `Помилка сервера (${response.status}).`);
      err.kind = payload?.error?.kind || "unknown";
      err.payload = payload?.error || {};
      err.status = response.status;
      err.retryAfter = Number(response.headers.get("Retry-After") || payload?.error?.retry_after || 0);
      throw err;
    }
    return payload;
  }

  function setFieldError(message) {
    ui.fileError.textContent = message || "";
    if (message) ui.file.setAttribute("aria-invalid", "true");
    else ui.file.removeAttribute("aria-invalid");
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} Б`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
    return `${(bytes / 1024 / 1024).toFixed(2)} МБ`;
  }

  function validateFile(file) {
    if (!file) return "Оберіть файл для аналізу.";
    const extension = `.${file.name.split(".").pop().toLowerCase()}`;
    if (!state.config?.accepted_extensions?.includes(extension)) return "Підтримуються лише PDF, DOCX і TXT.";
    if (file.size === 0) return "Файл порожній.";
    if (file.size > state.config.max_upload_bytes) return `Файл перевищує ліміт ${state.config.max_upload_mb} МБ.`;
    return "";
  }

  function updateFilePreview() {
    const file = ui.file.files?.[0];
    if (!file) {
      ui.fileDetails.hidden = true;
      ui.submit.disabled = true;
      setFieldError("");
      return;
    }
    const error = validateFile(file);
    setFieldError(error);
    ui.fileDetails.hidden = false;
    ui.fileDetails.replaceChildren();
    ui.fileDetails.append(node("strong", "", file.name));
    ui.fileDetails.append(node("span", "", formatBytes(file.size)));
    ui.submit.disabled = Boolean(error) || state.submitting;
    state.idempotencyKey = crypto.randomUUID();
  }

  function showPanel(name) {
    ui.empty.hidden = name !== "empty";
    ui.job.hidden = name !== "job";
    ui.result.hidden = name !== "result";
  }

  function showJob() {
    showPanel("job");
    $("statusCard").setAttribute("aria-busy", "true");
  }

  function showEmpty() {
    showPanel("empty");
    $("statusCard").setAttribute("aria-busy", "false");
    ui.errorPanel.hidden = true;
  }

  function setBusy(busy) {
    state.submitting = busy;
    const file = ui.file.files?.[0];
    ui.submit.disabled = busy || !file || Boolean(validateFile(file));
    ui.submit.textContent = busy ? "Надсилання…" : "Створити конспект →";
  }

  function applyValidationFields(fields) {
    if (fields?.file) setFieldError(fields.file);
    if (fields?.detail_level) toast(fields.detail_level);
    if (fields?.output_language) toast(fields.output_language);
  }

  function showFailure(error, requestId = "") {
    showJob();
    ui.jobStatus.textContent = "Помилка";
    ui.jobStatus.style.background = "#fff0ef";
    ui.jobStatus.style.color = "#a64040";
    ui.jobDesc.textContent = "Завдання завершилося контрольованою помилкою.";
    ui.progress.style.width = "100%";
    ui.progressText.textContent = "100%";
    ui.stage.textContent = "Помилка";
    ui.cancel.hidden = true;
    ui.errorPanel.hidden = false;
    ui.errorTitle.textContent = error.kind === "connection_error" ? "Немає з’єднання із сервером" : "Не вдалося завершити аналіз";
    ui.errorMessage.textContent = error.message || "Сталася невідома помилка.";
    const guidance = errorGuidance[error.kind]?.[0] || "Перевірте дані та повторіть дію пізніше.";
    ui.errorNext.textContent = guidance;
    ui.errorId.textContent = requestId || error.payload?.request_id || "ID запиту не отримано";
    ui.retry.hidden = !Boolean(error.payload?.retryable || error.retryable) || !state.currentJob?.job_id;
    window.clearInterval(state.retryTimer);
    ui.retry.disabled = false;
    if (error.retryAfter > 0 && !ui.retry.hidden) {
      let remaining = Math.ceil(error.retryAfter);
      const updateCooldown = () => {
        if (remaining <= 0) {
          window.clearInterval(state.retryTimer);
          state.retryTimer = null;
          ui.retry.disabled = false;
          ui.errorNext.textContent = guidance;
          return;
        }
        ui.retry.disabled = true;
        ui.errorNext.textContent = `${guidance} Повтор буде доступний через ${remaining} с.`;
        remaining -= 1;
      };
      updateCooldown();
      state.retryTimer = window.setInterval(updateCooldown, 1000);
    }
    state.lastError = error;
    $("statusCard").setAttribute("aria-busy", "false");
  }

  function statusLabel(status) {
    return ({ queued: "У черзі", processing: "Виконується", completed: "Готово", failed: "Помилка", cancelled: "Скасовано" })[status] || status;
  }

  function updateJobView(job) {
    state.currentJob = job;
    showJob();
    ui.jobTitle.textContent = job.original_name || "Опрацювання документа";
    ui.jobStatus.textContent = statusLabel(job.status);
    ui.jobStatus.style.background = job.status === "completed" ? "#edf7f1" : job.status === "failed" ? "#fff0ef" : "#f0f3f6";
    ui.jobStatus.style.color = job.status === "completed" ? "#28704e" : job.status === "failed" ? "#a64040" : "#5b6978";
    ui.jobDesc.textContent = job.status === "processing" ? "Стан оновлюється із сервера. Можна повернутися до цієї сторінки пізніше." : "Завдання створено; застосунок виконує перевірку документа, пошук і генерацію.";
    const progress = Number(job.progress || 0);
    ui.progress.style.width = `${Math.max(0, Math.min(100, progress))}%`;
    ui.progressText.textContent = `${progress}%`;
    ui.stage.textContent = job.stage || statusLabel(job.status);
    ui.cancel.hidden = !["queued", "processing"].includes(job.status);
    ui.copyRequest.hidden = !job.request_id;
    if (job.status !== "failed") ui.errorPanel.hidden = true;
    if (job.status === "failed") {
      const error = new Error(job.error?.message || "Завдання не виконано.");
      error.kind = job.error?.kind || "unknown";
      error.payload = job.error || {};
      error.retryable = Boolean(job.error?.retryable);
      error.retryAfter = Number(job.error?.retry_after || 0);
      showFailure(error, job.request_id);
    }
    if (job.status === "cancelled") {
      ui.jobDesc.textContent = "Завдання скасовано. Файл залишився у списку поточного сеансу; можна запустити аналіз повторно.";
      ui.cancel.hidden = true;
      $("statusCard").setAttribute("aria-busy", "false");
    }
    if (job.status === "completed") {
      ui.jobDesc.textContent = `Аналіз завершено. Постачальник: ${job.provider_kind || "невідомо"}.`;
      $("statusCard").setAttribute("aria-busy", "false");
    }
  }

  async function pollJob(jobId) {
    window.clearTimeout(state.pollTimer);
    try {
      const job = await api(`/api/v1/jobs/${encodeURIComponent(jobId)}`);
      updateJobView(job);
      if (job.status === "queued" || job.status === "processing") {
        state.polling = true;
        state.pollTimer = window.setTimeout(() => pollJob(jobId), 1100);
      } else if (job.status === "completed") {
        state.polling = false;
        const result = await api(`/api/v1/jobs/${encodeURIComponent(jobId)}/result`);
        renderResult(result);
      } else {
        state.polling = false;
      }
    } catch (error) {
      state.polling = false;
      showFailure(error, state.currentJob?.request_id || "");
    }
  }

  async function submitDocument(event) {
    event.preventDefault();
    const file = ui.file.files?.[0];
    const validationMessage = validateFile(file);
    if (validationMessage) {
      setFieldError(validationMessage);
      return;
    }
    if (state.submitting) return;
    setBusy(true);
    ui.errorPanel.hidden = true;
    const body = new FormData();
    body.append("file", file);
    body.append("output_language", "uk");
    body.append("detail_level", ui.detail.value);
    try {
      const accepted = await api("/api/v1/documents/analyze", {
        method: "POST",
        headers: { "Idempotency-Key": state.idempotencyKey || crypto.randomUUID() },
        body,
      });
      state.currentJob = accepted;
      history.replaceState(null, "", `/?job=${encodeURIComponent(accepted.job_id)}`);
      setBusy(false);
      updateJobView({ ...accepted, stage: "У черзі", progress: 0 });
      pollJob(accepted.job_id);
    } catch (error) {
      setBusy(false);
      if (error.kind === "validation_error") applyValidationFields(error.payload?.fields);
      showFailure(error, error.payload?.request_id || "");
    }
  }

  function addSourceChips(parent, refs) {
    if (!refs?.length) return;
    const chips = node("div", "source-chips");
    refs.forEach((ref) => {
      const button = node("button", "source-chip", ref);
      button.type = "button";
      button.addEventListener("click", () => {
        const target = document.getElementById(`source-${CSS.escape(ref)}`);
        if (target) {
          target.open = true;
          target.scrollIntoView({ behavior: "smooth", block: "center" });
        }
      });
      chips.append(button);
    });
    parent.append(chips);
  }

  function renderResult(result) {
    state.currentResult = result;
    state.currentJob = { job_id: result.job_id, document_id: result.document_id, status: "completed" };
    showPanel("result");
    $("statusCard").setAttribute("aria-busy", "false");
    const content = result.content;
    ui.summaryTitle.textContent = content.title;
    ui.summaryMeta.textContent = `${result.model_name} · ${new Date(result.created_at).toLocaleString("uk-UA")}`;
    const providerNames = { main: "Gemini · основна модель", fallback: "Запасна модель", cache: "Кеш", mock: "MOCK · демонстрація", recorded: "RECORDED · записана відповідь" };
    ui.origin.textContent = providerNames[result.provider_kind] || result.provider_kind || "Постачальник не визначений";
    ui.shortSummary.textContent = content.short_summary;
    ui.insufficient.hidden = !content.insufficient_data;
    ui.insufficient.textContent = content.insufficient_data ? `Даних не вистачає для повного конспекту. Бракує: ${(content.missing || []).join("; ") || "додаткових відомостей із документа"}` : "";

    ui.sections.replaceChildren();
    ui.sectionsBlock.hidden = !content.sections?.length;
    (content.sections || []).forEach((section) => {
      const item = node("article", "section-item");
      item.append(node("h4", "", section.heading));
      item.append(node("p", "", section.summary));
      addSourceChips(item, section.source_refs);
      ui.sections.append(item);
    });

    ui.points.replaceChildren();
    (content.key_points || []).forEach((point) => {
      const item = node("li", "", point.text);
      addSourceChips(item, point.source_refs);
      ui.points.append(item);
    });

    ui.terms.replaceChildren();
    ui.termsBlock.hidden = !content.terms?.length;
    (content.terms || []).forEach((term) => {
      const item = node("article", "term-card");
      item.append(node("strong", "", term.term));
      item.append(node("p", "", term.definition));
      addSourceChips(item, term.source_refs);
      ui.terms.append(item);
    });

    ui.questions.replaceChildren();
    ui.questionsBlock.hidden = !content.review_questions?.length;
    (content.review_questions || []).forEach((question) => ui.questions.append(node("li", "", question)));

    ui.sources.replaceChildren();
    (result.sources || []).forEach((source) => {
      const details = node("details", "source-item");
      details.id = `source-${source.source_ref}`;
      const summary = node("summary", "", `${source.source_ref}${source.page ? ` · сторінка ${source.page}` : " · позиція в документі"}`);
      details.append(summary);
      details.append(node("p", "", source.excerpt));
      ui.sources.append(details);
    });

    ui.checks.replaceChildren();
    const checkNames = { schema: "Структура перевірена", source_refs: "Джерела перевірені", content_numbers: "Числові значення перевірені", unsafe_markup: "Безпечний текст" };
    Object.entries(result.checks || {}).forEach(([key, passed]) => ui.checks.append(node("span", "check-tag", `${passed ? "✓" : "!"} ${checkNames[key] || key}`)));
    ui.warnings.hidden = !(content.warnings || []).length;
    ui.warnings.replaceChildren();
    if ((content.warnings || []).length) {
      ui.warnings.append(node("strong", "", "Застереження"));
      const list = node("ul");
      content.warnings.forEach((warning) => list.append(node("li", "", warning)));
      ui.warnings.append(list);
    }
    ui.version.textContent = `Версія ${result.version || 1}${result.edited ? " · відредаговано" : " · оригінал моделі"} · шаблон ${result.prompt_version}`;
    ui.saved.textContent = "Збережено в локальній базі даних";
    ui.editor.hidden = true;
  }

  function startEdit() {
    if (!state.currentResult) return;
    const content = state.currentResult.content;
    ui.editTitle.value = content.title;
    ui.editOverview.value = content.short_summary;
    ui.editPoints.replaceChildren();
    (content.key_points || []).forEach((point, index) => {
      const wrapper = node("div", "editor-point");
      const label = node("label", "", `Теза ${index + 1}`);
      label.htmlFor = `edit-point-${index}`;
      const area = node("textarea");
      area.id = `edit-point-${index}`;
      area.rows = 2;
      area.maxLength = 700;
      area.value = point.text;
      wrapper.append(label, area);
      ui.editPoints.append(wrapper);
    });
    ui.editError.textContent = "";
    ui.editor.hidden = false;
    ui.editor.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function saveEdit() {
    if (!state.currentResult) return;
    const content = structuredClone(state.currentResult.content);
    content.title = ui.editTitle.value.trim();
    content.short_summary = ui.editOverview.value.trim();
    const pointAreas = [...ui.editPoints.querySelectorAll("textarea")];
    content.key_points = content.key_points.map((point, index) => ({ ...point, text: pointAreas[index]?.value.trim() ?? point.text }));
    const payload = {
      title: content.title,
      short_summary: content.short_summary,
      sections: content.sections,
      key_points: content.key_points,
      terms: content.terms,
      review_questions: content.review_questions,
      insufficient_data: content.insufficient_data,
      missing: content.missing,
      warnings: content.warnings,
    };
    ui.saveEdit.disabled = true;
    try {
      const updated = await api(`/api/v1/jobs/${encodeURIComponent(state.currentResult.job_id)}/result`, {
        method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      renderResult(updated);
      toast("Зміни збережено. Початкову версію не видалено.");
    } catch (error) {
      ui.editError.textContent = error.message;
    } finally {
      ui.saveEdit.disabled = false;
    }
  }

  async function runNewVariant() {
    if (!state.currentResult?.job_id) return;
    const oldJobId = state.currentResult.job_id;
    try {
      const accepted = await api(`/api/v1/jobs/${encodeURIComponent(oldJobId)}/retry`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ detail_level: ui.detail.value }) });
      state.currentJob = accepted;
      history.replaceState(null, "", `/?job=${encodeURIComponent(accepted.job_id)}`);
      updateJobView({ ...accepted, stage: "У черзі", progress: 0 });
      pollJob(accepted.job_id);
      toast("Створено новий варіант. Попередній конспект збережено.");
    } catch (error) {
      showFailure(error, error.payload?.request_id || "");
    }
  }

  function downloadMarkdown() {
    if (!state.currentResult) return;
    const r = state.currentResult;
    const c = r.content;
    const lines = [`# ${c.title}`, "", c.short_summary, "", "## Тематичні розділи", ""];
    (c.sections || []).forEach((s) => lines.push(`### ${s.heading}`, s.summary, `Джерела: ${s.source_refs.join(", ")}`, ""));
    lines.push("## Ключові тези", "");
    (c.key_points || []).forEach((p) => lines.push(`- ${p.text} [${p.source_refs.join(", ")}]`));
    lines.push("", "## Терміни", "");
    (c.terms || []).forEach((t) => lines.push(`- **${t.term}** — ${t.definition} [${t.source_refs.join(", ")}]`));
    lines.push("", "## Запитання для самоперевірки", "");
    (c.review_questions || []).forEach((q) => lines.push(`- ${q}`));
    lines.push("", "## Джерела", "");
    (r.sources || []).forEach((s) => lines.push(`- ${s.source_ref}${s.page ? `, сторінка ${s.page}` : ""}: ${s.excerpt}`));
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = node("a");
    link.href = url;
    link.download = `${(c.title || "konspekt").replace(/[^\p{L}\p{N}-]+/gu, "_").slice(0, 60)}.md`;
    link.click();
    URL.revokeObjectURL(url);
  }

  async function deleteDocument() {
    if (!state.currentResult) return;
    const accepted = window.confirm("Видалити документ, конспекти й збережені версії? Цю дію не можна скасувати.");
    if (!accepted) return;
    try {
      await api(`/api/v1/documents/${encodeURIComponent(state.currentResult.document_id)}`, { method: "DELETE" });
      state.currentResult = null;
      state.currentJob = null;
      ui.file.value = "";
      updateFilePreview();
      history.replaceState(null, "", "/");
      showEmpty();
      toast("Документ і пов’язані дані видалено.");
    } catch (error) {
      toast(error.message);
    }
  }

  async function cancelJob() {
    if (!state.currentJob?.job_id) return;
    ui.cancel.disabled = true;
    try {
      await api(`/api/v1/jobs/${encodeURIComponent(state.currentJob.job_id)}`, { method: "DELETE" });
      toast("Запит на скасування надіслано серверу.");
      pollJob(state.currentJob.job_id);
    } catch (error) {
      toast(error.message);
    } finally {
      ui.cancel.disabled = false;
    }
  }

  async function retryJob() {
    if (!state.currentJob?.job_id) return;
    try {
      const accepted = await api(`/api/v1/jobs/${encodeURIComponent(state.currentJob.job_id)}/retry`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ detail_level: ui.detail.value }) });
      state.currentJob = accepted;
      history.replaceState(null, "", `/?job=${encodeURIComponent(accepted.job_id)}`);
      updateJobView({ ...accepted, stage: "У черзі", progress: 0 });
      pollJob(accepted.job_id);
    } catch (error) {
      showFailure(error, error.payload?.request_id || "");
    }
  }

  async function loadFromUrl() {
    const jobId = new URLSearchParams(location.search).get("job");
    if (!jobId) return;
    state.currentJob = { job_id: jobId };
    await pollJob(jobId);
  }

  async function init() {
    try {
      state.config = await api("/api/ui-config");
      ui.limits.textContent = `До ${state.config.max_upload_mb} МБ · до ${state.config.max_pages} сторінок · до ${state.config.max_text_chars.toLocaleString("uk-UA")} символів · без OCR`;
    } catch {
      ui.limits.textContent = "Не вдалося отримати обмеження від сервера. Перевірте з’єднання.";
    }
    try {
      const health = await api("/health");
      const labels = { mock: "Підставний режим", gemini: "Gemini API", recorded: "Записаний провайдер" };
      ui.provider.textContent = labels[health.provider] || health.provider;
      ui.provider.title = `Модель: ${health.model || "не визначено"}`;
      if (health.provider === "mock") ui.provider.style.background = "#fff7e8";
      if (health.budget) ui.limits.textContent += ` · Використано сьогодні: ${health.budget.calls_today}/${health.budget.daily_request_limit} запитів`;
    } catch {
      ui.provider.textContent = "Сервер недоступний";
      ui.provider.style.background = "#fff0ef";
    }
    await loadFromUrl();
  }

  ui.form.addEventListener("submit", submitDocument);
  ui.file.addEventListener("change", updateFilePreview);
  ui.drop.addEventListener("dragover", (event) => { event.preventDefault(); ui.drop.classList.add("dragover"); });
  ui.drop.addEventListener("dragleave", () => ui.drop.classList.remove("dragover"));
  ui.drop.addEventListener("drop", (event) => {
    event.preventDefault();
    ui.drop.classList.remove("dragover");
    if (event.dataTransfer.files.length) {
      const transfer = new DataTransfer();
      transfer.items.add(event.dataTransfer.files[0]);
      ui.file.files = transfer.files;
      updateFilePreview();
    }
  });
  ui.cancel.addEventListener("click", cancelJob);
  ui.retry.addEventListener("click", retryJob);
  ui.edit.addEventListener("click", startEdit);
  ui.cancelEdit.addEventListener("click", () => { ui.editor.hidden = true; });
  ui.saveEdit.addEventListener("click", saveEdit);
  ui.newVariant.addEventListener("click", runNewVariant);
  ui.download.addEventListener("click", downloadMarkdown);
  ui.delete.addEventListener("click", deleteDocument);
  ui.copyRequest.addEventListener("click", () => navigator.clipboard?.writeText(state.currentJob?.request_id || "").then(() => toast("ID запиту скопійовано.")));
  $("copyErrorId").addEventListener("click", () => navigator.clipboard?.writeText(ui.errorId.textContent).then(() => toast("ID запиту скопійовано.")));
  updateFilePreview();
  init();
})();
