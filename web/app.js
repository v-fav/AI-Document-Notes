(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const ui = {
    form: $("uploadForm"), file: $("fileInput"), drop: $("dropZone"), fileDetails: $("fileDetails"),
    fileError: $("fileError"), submit: $("submitButton"), detail: $("detailLevel"), detailError: $("detailError"), limits: $("limitsText"),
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
    resultStats: $("resultStats"), detailHelp: $("detailHelp"),
    edit: $("editButton"), newVariant: $("newVariantButton"), download: $("downloadButton"),
    delete: $("deleteButton"), editor: $("editorPanel"), editTitle: $("editTitle"),
    editOverview: $("editOverview"), editPoints: $("editPoints"), saveEdit: $("saveEditButton"),
    cancelEdit: $("cancelEditButton"), editError: $("editError"), toast: $("toast"),
    versionsBlock: $("versionsBlock"), versions: $("versionsList"), history: $("historyList"),
    historyEmpty: $("historyEmpty"), refreshHistory: $("refreshHistoryButton"),
  };

  const state = {
    config: null,
    demoToken: null,
    currentJob: null,
    currentResult: null,
    sourceByRef: new Map(),
    polling: false,
    pollTimer: null,
    submitting: false,
    idempotencyKey: null,
    lastError: null,
    retryTimer: null,
    historyItems: [],
    historyLoading: false,
    historyRefreshPending: false,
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
    recording_invalid: ["Записана відповідь не відповідає очікуваному формату. Перевірте тестовий запис."],
    worker_interrupted: ["Сервер було перезапущено під час обробки. Повторіть завдання."],
    internal_error: ["Застосунок не зміг завершити операцію. Скопіюйте ID запиту для пошуку запису в журналі."],
    provider_error: ["Постачальник повернув помилку. Перевірте налаштування моделі та доступність сервісу."],
    context_budget: ["Документ має забагато тексту для поточного контексту. Скоротіть його або розділіть на менші файли."],
    configuration_error: ["Перевірте локальні налаштування застосунку та перезапустіть сервер."],
    bad_request: ["Перевірте формат запиту й повторіть дію."],
    job_in_progress: ["Поточне завдання ще виконується. Дочекайтеся завершення або скасуйте його."],
    not_retryable: ["Цей збій не можна виправити повтором того самого запиту. Змініть вхідні дані або налаштування."],
    result_not_ready: ["Дочекайтеся завершення аналізу. Результат буде доступний після перевірки."],
    result_not_found: ["Збережений конспект не знайдено. Оновіть історію або створіть новий варіант."],
    action_already_confirmed: ["Дію вже підтверджено. Повторне виконання не потрібне."],
    confirmation_required: ["Почніть двоетапне підтвердження дії через інтерфейс застосунку."],
    action_not_pending: ["Запит на підтвердження більше не активний. Створіть новий запит на дію."],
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
    const requestOptions = { ...options, headers: { ...(options.headers || {}) } };
    if (url.startsWith("/api/v1/") && state.config?.requires_auth) {
      if (!state.demoToken) {
        const entered = window.prompt("Ця демонстраційна версія захищена кодом доступу. Введіть DEMO_TOKEN:");
        if (!entered) {
          const authError = new Error("Для роботи з документами потрібен код доступу.");
          authError.kind = "auth_required";
          authError.status = 401;
          throw authError;
        }
        state.demoToken = entered.trim();
      }
      requestOptions.headers["X-Demo-Token"] = state.demoToken;
    }
    let response;
    try {
      response = await fetch(url, requestOptions);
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
      if (response.status === 401 && payload?.error?.kind === "auth_required" && url.startsWith("/api/v1/") && state.config?.requires_auth) {
        state.demoToken = null;
        const entered = window.prompt("Код доступу не прийнято. Введіть DEMO_TOKEN ще раз:");
        if (entered?.trim()) {
          state.demoToken = entered.trim();
          return api(url, { ...options, headers: { ...(options.headers || {}), "X-Demo-Token": state.demoToken } });
        }
      }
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

  function setDetailError(message) {
    ui.detailError.textContent = message || "";
    if (message) ui.detail.setAttribute("aria-invalid", "true");
    else ui.detail.removeAttribute("aria-invalid");
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} Б`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} КБ`;
    return `${(bytes / 1024 / 1024).toFixed(2)} МБ`;
  }

  function applyServerConfig(config) {
    const currentLevel = ui.detail.value || "standard";
    const labels = config.detail_level_labels || {};
    ui.detail.replaceChildren();
    (config.detail_levels || []).forEach((level) => {
      const option = document.createElement("option");
      option.value = level;
      option.textContent = labels[level] || level;
      ui.detail.append(option);
    });
    ui.detail.value = (config.detail_levels || []).includes(currentLevel)
      ? currentLevel
      : ((config.detail_levels || []).includes("standard") ? "standard" : (config.detail_levels || [])[0] || "");
    ui.file.accept = (config.accepted_extensions || []).join(",");
    updateFilePreview();
  }

  function updateDetailHelp() {
    const descriptions = {
      short: "Стислий варіант: головна логіка, найважливіші тези й базові терміни.",
      standard: "Оптимальний для навчання: усі основні розділи, змістовні пояснення, тези, терміни та запитання.",
      detailed: "Максимум деталей: ширше пояснення понять, прикладів, порівнянь і зв’язків між темами.",
    };
    if (ui.detailHelp) ui.detailHelp.textContent = descriptions[ui.detail.value] || descriptions.standard;
  }

  function statusLabel(status) {
    return ({ queued: "У черзі", processing: "Виконується", completed: "Готово", failed: "Помилка", cancelled: "Скасовано" })[status] || status;
  }

  function formatDate(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? "Дата невідома" : date.toLocaleString("uk-UA");
  }

  async function refreshHistory() {
    if (state.historyLoading) {
      state.historyRefreshPending = true;
      return;
    }
    state.historyLoading = true;
    try {
      const items = await api("/api/v1/history?limit=20");
      state.historyItems = Array.isArray(items) ? items : [];
      ui.history.replaceChildren();
      ui.historyEmpty.hidden = state.historyItems.length > 0;
      state.historyItems.forEach((item) => {
        const row = node("article", "history-item");
        const meta = node("div", "history-item-meta");
        const heading = node("strong", "", item.summary_title || item.original_name || "Документ без назви");
        const detail = node("span", "", `${item.original_name} · ${statusLabel(item.status)} · ${formatDate(item.updated_at)}`);
        const version = item.latest_version
          ? `Версія ${item.latest_version}${item.latest_edited ? " · відредаговано" : ""}`
          : (item.status === "completed" ? "Результат збережено" : "Результату ще немає");
        meta.append(heading, detail, node("small", "", version));
        const open = node("button", "button quiet history-open", item.status === "completed" ? "Відкрити" : "Переглянути стан");
        open.type = "button";
        open.addEventListener("click", () => openHistoryItem(item));
        row.append(meta, open);
        ui.history.append(row);
      });
    } catch (error) {
      ui.historyEmpty.hidden = false;
      ui.historyEmpty.textContent = `Не вдалося завантажити історію: ${error.message}`;
    } finally {
      state.historyLoading = false;
      if (state.historyRefreshPending) {
        state.historyRefreshPending = false;
        refreshHistory();
      }
    }
  }

  async function openHistoryItem(item) {
    history.replaceState(null, "", `/?job=${encodeURIComponent(item.job_id)}`);
    state.currentJob = { job_id: item.job_id };
    await pollJob(item.job_id);
  }

  function validateFile(file) {
    if (!file) return "Оберіть файл для аналізу.";
    if (!state.config) return "Не вдалося отримати правила завантаження від сервера. Оновіть сторінку.";
    const extension = file.name.toLowerCase().match(/\.[^.]+$/)?.[0] || "";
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
      state.idempotencyKey = null;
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
    if (fields?.detail_level) setDetailError(fields.detail_level);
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
        refreshHistory();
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
    state.currentJob = null;
    state.lastError = null;
    setDetailError("");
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
      refreshHistory();
      pollJob(accepted.job_id);
    } catch (error) {
      setBusy(false);
      if (error.kind === "validation_error") applyValidationFields(error.payload?.fields);
      showFailure(error, error.payload?.request_id || "");
    }
  }

  function formatSourcePages(refs) {
    const pages = [...new Set((refs || []).map((ref) => state.sourceByRef.get(ref)?.page).filter((page) => Number.isInteger(page)))];
    return pages.length ? pages.map((page) => `стор. ${page}`).join(", ") : "фрагмент першоджерела";
  }

  function addSourceChips(parent, refs) {
    if (!refs?.length) return;
    const chips = node("div", "source-chips");
    const seen = new Set();
    refs.forEach((ref) => {
      const source = state.sourceByRef.get(ref);
      const page = source?.page;
      const label = Number.isInteger(page) ? `Стор. ${page}` : "Джерело";
      // Several chunk IDs may point to the same page; one readable chip is enough.
      if (seen.has(label)) return;
      seen.add(label);
      const button = node("button", "source-chip", label);
      button.type = "button";
      button.title = source?.excerpt ? `Перейти до фрагмента: ${source.excerpt.slice(0, 180)}` : "Перейти до джерела";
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
    state.sourceByRef = new Map((result.sources || []).map((source) => [source.source_ref, source]));
    ui.summaryTitle.textContent = content.title;
    ui.summaryMeta.textContent = `${result.model_name} · ${new Date(result.created_at).toLocaleString("uk-UA")}`;
    const providerNames = { main: "Gemini · основна модель", fallback: "Запасна модель", cache: "Кеш", degraded: "Gemini · спрощений пошук BM25", mock: "MOCK · демонстрація", recorded: "RECORDED · записана відповідь" };
    ui.origin.textContent = providerNames[result.provider_kind] || result.provider_kind || "Постачальник не визначений";
    ui.shortSummary.textContent = content.short_summary;
    if (ui.resultStats) {
      ui.resultStats.replaceChildren();
      const pageCount = new Set((result.sources || []).map((source) => source.page).filter(Number.isInteger)).size;
      const stats = [
        [`${content.sections?.length || 0}`, "тем"],
        [`${content.key_points?.length || 0}`, "тез"],
        [`${content.terms?.length || 0}`, "термінів"],
        [pageCount ? `${pageCount}` : `${result.sources?.length || 0}`, pageCount ? "сторінок джерела" : "фрагментів"],
      ];
      stats.forEach(([value, label]) => {
        const item = node("span", "result-stat");
        item.append(node("strong", "", value), document.createTextNode(` ${label}`));
        ui.resultStats.append(item);
      });
    }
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
    (result.sources || []).forEach((source, index) => {
      const details = node("details", "source-item");
      details.id = `source-${source.source_ref}`;
      details.dataset.sourceRef = source.source_ref;
      const readableName = Number.isInteger(source.page) ? `Сторінка ${source.page}` : `Фрагмент ${index + 1}`;
      const summary = node("summary", "", `${readableName} · уривок ${String(index + 1).padStart(2, "0")}`);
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
    loadVersions(result.job_id);
    refreshHistory();
  }

  async function loadVersions(jobId) {
    try {
      const payload = await api(`/api/v1/jobs/${encodeURIComponent(jobId)}/versions`);
      ui.versions.replaceChildren();
      const versions = payload.versions || [];
      ui.versionsBlock.hidden = versions.length < 2;
      versions.forEach((version) => {
        const button = node(
          "button",
          `version-button${Number(version.version) === Number(state.currentResult?.version) ? " active" : ""}`,
          `Версія ${version.version} · ${version.edited ? "відредаговано" : "початкова"} · ${formatDate(version.created_at)}`,
        );
        button.type = "button";
        button.addEventListener("click", () => openResultVersion(jobId, version.version));
        ui.versions.append(button);
      });
    } catch (error) {
      ui.versionsBlock.hidden = true;
      console.warn("Не вдалося завантажити історію версій:", error);
    }
  }

  async function openResultVersion(jobId, version) {
    try {
      const result = await api(`/api/v1/jobs/${encodeURIComponent(jobId)}/result?version=${encodeURIComponent(version)}`);
      renderResult(result);
      toast(`Відкрито версію ${version}.`);
    } catch (error) {
      toast(error.message);
    }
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
    if (state.currentResult.edited) {
      const acceptedEdits = window.confirm(
        "Поточний конспект відредаговано. Створення нового варіанта не видалить ці зміни: вони залишаться в історії попереднього завдання. Продовжити?",
      );
      if (!acceptedEdits) return;
    }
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
    (c.sections || []).forEach((s) => lines.push(`### ${s.heading}`, s.summary, `Джерела: ${formatSourcePages(s.source_refs)}`, ""));
    lines.push("## Ключові тези", "");
    (c.key_points || []).forEach((p) => lines.push(`- ${p.text} [${formatSourcePages(p.source_refs)}]`));
    lines.push("", "## Терміни", "");
    (c.terms || []).forEach((t) => lines.push(`- **${t.term}** — ${t.definition} [${formatSourcePages(t.source_refs)}]`));
    lines.push("", "## Запитання для самоперевірки", "");
    (c.review_questions || []).forEach((q) => lines.push(`- ${q}`));
    lines.push("", "## Джерела", "");
    (r.sources || []).forEach((s, index) => lines.push(`- ${Number.isInteger(s.page) ? `Сторінка ${s.page}` : `Фрагмент ${index + 1}`}: ${s.excerpt}`));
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
    const documentId = state.currentResult.document_id;
    let pending;
    try {
      pending = await api(`/api/v1/documents/${encodeURIComponent(documentId)}/delete-confirmation`, { method: "POST" });
    } catch (error) {
      toast(error.message);
      return;
    }
    const accepted = window.confirm(
      `${pending.message}\n\nДокумент: ${pending.document_name}\nЗавдань: ${pending.jobs_count}\nЗбережених версій: ${pending.versions_count}\n\nЦю дію не можна скасувати після підтвердження.`,
    );
    if (!accepted) {
      try {
        await api(`/api/v1/actions/${encodeURIComponent(pending.action_id)}/cancel`, { method: "POST" });
      } catch (error) {
        toast(`Не вдалося скасувати запит: ${error.message}`);
      }
      return;
    }
    try {
      await api(`/api/v1/actions/${encodeURIComponent(pending.action_id)}/confirm`, { method: "POST" });
      state.currentResult = null;
      state.currentJob = null;
      ui.file.value = "";
      updateFilePreview();
      history.replaceState(null, "", "/");
      showEmpty();
      toast("Документ і пов’язані дані видалено.");
      refreshHistory();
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
      applyServerConfig(state.config);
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
    await refreshHistory();
    await loadFromUrl();
  }

  ui.form.addEventListener("submit", submitDocument);
  ui.file.addEventListener("change", updateFilePreview);
  ui.detail.addEventListener("change", () => { setDetailError(""); updateDetailHelp(); });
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
  ui.refreshHistory.addEventListener("click", refreshHistory);
  ui.copyRequest.addEventListener("click", () => navigator.clipboard?.writeText(state.currentJob?.request_id || "").then(() => toast("ID запиту скопійовано.")));
  $("copyErrorId").addEventListener("click", () => navigator.clipboard?.writeText(ui.errorId.textContent).then(() => toast("ID запиту скопійовано.")));
  updateFilePreview();
  updateDetailHelp();
  init();
})();
