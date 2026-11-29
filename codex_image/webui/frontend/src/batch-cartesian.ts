// Batch cartesian orchestration UI: dual-pane gallery multi-select (style x
// template), combination preview, batch submission, and group tracking.
// State mutations go through the batch-cartesian-state slice.
import {
  applyBatchStatus,
  batchCombinationCount,
  batchGroupTerminal,
  clearBatchSelection,
  setBatchPanelOpen,
  setBatchSubmitting,
  startBatchPolling,
  stopBatchPolling,
  toggleBatchSelection,
  trackBatchGroup,
  type BatchGroupStatus,
} from "./batch-cartesian-state";
import { appendCanonicalGenerationFields, currentGenerationSelection } from "./generation-request";
import { isGptImageModel } from "./gpt-image-family";
import { currentLocaleCode, formatTranslation, translate } from "./i18n";
import { getLegacyBridge } from "./state";
import { setTaskSearchQuery } from "./task-list-state";

const BATCH_CONFIRM_THRESHOLD = 20;
const BATCH_POLL_INTERVAL_MS = 2000;

function bridge() { return getLegacyBridge(); }
function state() { return bridge().state; }
function els() { return bridge().els; }

function legacyMethod(name: string, ...args: any[]): any {
  return bridge().methods[name]?.(...args);
}

function escapeHtml(value: any): string { return legacyMethod("escapeHtml", value) ?? String(value ?? ""); }
function setStatus(message: string, type?: string) { legacyMethod("setStatus", message, type); }

export function batchCombinationPreviewText(styleCount: number, templateCount: number): string {
  const total = styleCount * templateCount;
  return formatTranslation("batch.ratioPreview", {
    style: styleCount,
    template: templateCount,
    total,
  });
}

function galleryItems(): any[] {
  return Array.isArray(state().galleryItems) ? state().galleryItems : [];
}

function findGalleryItem(itemId: string): any {
  return galleryItems().find((item) => item.id === itemId);
}

function renderBatchPane(side: "style" | "template"): void {
  const ids = side === "style" ? state().batchStyleIds : state().batchTemplateIds;
  const chipsEl = side === "style" ? els().batchStyleChips : els().batchTemplateChips;
  const pickerEl = side === "style" ? els().batchStylePicker : els().batchTemplatePicker;
  const countEl = side === "style" ? els().batchStyleCount : els().batchTemplateCount;
  if (countEl) countEl.textContent = String(ids.length);
  if (chipsEl) {
    chipsEl.innerHTML = ids.map((id: string) => {
      const item = findGalleryItem(id);
      const name = item?.name || id;
      const imageUrl = item?.image_url || "";
      return `
        <span class="batch-chip" data-batch-chip="${escapeHtml(id)}" data-batch-side="${side}">
          ${imageUrl ? `<img src="${escapeHtml(imageUrl)}" alt="">` : ""}
          <span class="batch-chip-name">${escapeHtml(name)}</span>
          <button class="batch-chip-remove" type="button" data-batch-remove="${escapeHtml(id)}" data-batch-side="${side}" aria-label="${escapeHtml(translate("action.clear"))}">×</button>
        </span>
      `;
    }).join("");
    chipsEl.querySelectorAll("[data-batch-remove]").forEach((button: any) => {
      button.addEventListener("click", () => {
        toggleBatchSelection(state(), button.dataset.batchSide, button.dataset.batchRemove);
        renderBatchPanel();
      });
    });
  }
  if (pickerEl) {
    const items = galleryItems();
    if (!items.length) {
      pickerEl.innerHTML = `<div class="batch-picker-empty">${escapeHtml(translate("batch.galleryEmpty"))}</div>`;
    } else {
      pickerEl.innerHTML = items.map((item: any) => `
        <button class="batch-picker-item${ids.includes(item.id) ? " selected" : ""}" type="button"
          data-batch-pick="${escapeHtml(item.id)}" data-batch-side="${side}"
          title="${escapeHtml(item.name || "")}">
          <img src="${escapeHtml(item.image_url || "")}" alt="${escapeHtml(item.name || "")}" loading="lazy">
        </button>
      `).join("");
      pickerEl.querySelectorAll("[data-batch-pick]").forEach((button: any) => {
        button.addEventListener("click", () => {
          toggleBatchSelection(state(), button.dataset.batchSide, button.dataset.batchPick);
          renderBatchPanel();
        });
      });
    }
  }
}

function renderBatchRatioPreview(): void {
  const previewEl = els().batchRatioPreview;
  const submitButton = els().batchSubmitButton;
  const styleCount = state().batchStyleIds.length;
  const templateCount = state().batchTemplateIds.length;
  const total = batchCombinationCount(state());
  if (previewEl) {
    previewEl.textContent = total
      ? batchCombinationPreviewText(styleCount, templateCount)
      : translate("batch.ratioEmpty");
  }
  if (submitButton) {
    submitButton.disabled = !total || state().batchSubmitting || !state().authAvailable;
  }
}

export function renderBatchPanel(): void {
  const body = els().batchPanelBody;
  const toggle = els().batchPanelToggle;
  if (body) body.hidden = !state().batchPanelOpen;
  if (toggle) {
    toggle.setAttribute("aria-expanded", state().batchPanelOpen ? "true" : "false");
    toggle.textContent = translate(state().batchPanelOpen ? "batch.collapse" : "batch.toggle");
  }
  if (!state().batchPanelOpen) return;
  renderBatchPane("style");
  renderBatchPane("template");
  renderBatchRatioPreview();
  renderBatchTracker();
}

function statusLabel(status: string): string {
  const keyByStatus: Record<string, string> = {
    queued: "taskStatus.queued",
    running: "taskStatus.running",
    completed: "taskStatus.completed",
    failed: "taskStatus.failed",
    partial_failed: "taskStatus.partialFailed",
    cancelled: "taskStatus.unknown",
    submitting: "taskStatus.submitting",
  };
  const key = keyByStatus[status];
  return key ? translate(key) : status;
}

function renderBatchTracker(): void {
  const tracker = els().batchTracker;
  if (!tracker) return;
  const status: BatchGroupStatus | null = state().batchActiveStatus;
  const batchId = state().batchActiveBatchId;
  tracker.hidden = !batchId;
  if (!batchId) return;
  const progressEl = els().batchTrackerProgress;
  if (progressEl) {
    progressEl.textContent = status
      ? formatTranslation("batch.progress", {
        completed: status.completed,
        failed: status.failed,
        total: status.total,
      })
      : translate("batch.loading");
  }
  const retryButton = els().batchRetryFailedButton;
  if (retryButton) {
    retryButton.hidden = !(status && status.retryable_failed_tasks.length && batchGroupTerminal(status));
  }
  const historyLink = els().batchHistoryFilterLink;
  if (historyLink) historyLink.hidden = !batchId;
  const grid = els().batchTrackerGrid;
  if (grid) {
    const entries = status?.tasks || [];
    grid.innerHTML = entries.map((entry) => {
      const styleItem = entry.reference_asset_id ? findGalleryItem(entry.reference_asset_id) : null;
      const templateItem = entry.template_asset_id ? findGalleryItem(entry.template_asset_id) : null;
      return `
        <button class="batch-cell" type="button" data-batch-task="${escapeHtml(entry.task_id)}" data-status="${escapeHtml(entry.status)}"
          title="${escapeHtml(formatTranslation("batch.cellTitle", { index: (entry.batch_index ?? 0) + 1 }))}">
          <span class="batch-cell-pair">
            ${styleItem?.image_url ? `<img src="${escapeHtml(styleItem.image_url)}" alt="">` : ""}
            ${templateItem?.image_url ? `<img src="${escapeHtml(templateItem.image_url)}" alt="">` : ""}
          </span>
          <span class="batch-cell-status">${escapeHtml(statusLabel(entry.status))}</span>
        </button>
      `;
    }).join("");
    grid.querySelectorAll("[data-batch-task]").forEach((button: any) => {
      button.addEventListener("click", () => {
        legacyMethod("revealTaskCardAction", button.dataset.batchTask);
      });
    });
  }
}

async function pollBatchStatus(): Promise<void> {
  const batchId = state().batchActiveBatchId;
  if (!batchId) return;
  try {
    const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}`);
    if (response.status === 404) {
      stopBatchPolling(state());
      return;
    }
    if (!response.ok) throw new Error(`batch status ${response.status}`);
    const status = await response.json();
    applyBatchStatus(state(), status);
    renderBatchTracker();
    if (batchGroupTerminal(status)) {
      stopBatchPolling(state());
      if (status.failed) {
        setStatus(formatTranslation("batch.finishedWithFailures", { failed: status.failed, total: status.total }), "error");
      } else {
        setStatus(formatTranslation("batch.finished", { total: status.total }), "ok");
      }
      return;
    }
  } catch {
    // Transient poll failure: keep polling; the queue snapshot remains the
    // source of truth for individual task cards.
  }
  startBatchPolling(state(), window.setTimeout(() => void pollBatchStatus(), BATCH_POLL_INTERVAL_MS));
}

function startBatchTracking(batchId: string): void {
  trackBatchGroup(state(), batchId);
  renderBatchTracker();
  void pollBatchStatus();
}

async function retryBatchFailed(): Promise<void> {
  const batchId = state().batchActiveBatchId;
  if (!batchId) return;
  try {
    const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}/retry-failed`, { method: "POST" });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : translate("batch.retryFailedError"));
    const count = (data.retried_task_ids || []).length;
    setStatus(formatTranslation("batch.retried", { count }), count ? "ok" : undefined);
    await window.refreshQueue?.();
    startBatchPolling(state(), window.setTimeout(() => void pollBatchStatus(), 0));
    void pollBatchStatus();
  } catch (error) {
    setStatus(error instanceof Error ? error.message : translate("batch.retryFailedError"), "error");
  }
}

async function submitBatch(): Promise<void> {
  if (state().batchSubmitting) return;
  const prompt = String(legacyMethod("getPromptText") || "").trim();
  if (!prompt) {
    setStatus(translate("status.emptyPrompt"), "error");
    return;
  }
  const styleIds = state().batchStyleIds.slice();
  const templateIds = state().batchTemplateIds.slice();
  if (!styleIds.length || !templateIds.length) {
    setStatus(translate("batch.selectionRequired"), "error");
    return;
  }
  if (!state().selectedModelId || !state().selectedProviderId || !state().authAvailable) {
    setStatus(translate("modelSelection.providerUnavailable"), "error");
    return;
  }
  const selection = currentGenerationSelection();
  const payload: Record<string, any> = {
    reference_asset_ids: styleIds,
    template_asset_ids: templateIds,
    prompt,
    prompt_for_model: legacyMethod("currentPromptForModel") || prompt,
    ui_language: currentLocaleCode(),
    canonical_model_id: selection.canonicalModelId,
    provider_id: selection.providerId,
    binding_id: selection.bindingId,
    parameters_json: JSON.stringify(selection.parameters),
  };
  if (isGptImageModel(state().generationCatalog, state().selectedModelId)) {
    payload.main_model = legacyMethod("currentMainModel") || "";
    payload.prompt_fidelity = legacyMethod("currentPromptFidelity") || "strict";
  }
  setBatchSubmitting(state(), true);
  renderBatchRatioPreview();
  try {
    const response = await fetch("/api/batch-generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) {
      const detail = data.detail;
      throw new Error(
        typeof detail === "string" ? detail
          : detail && typeof detail === "object" && "message" in detail ? String(detail.message)
          : translate("batch.submitFailed"),
      );
    }
    setStatus(formatTranslation("batch.submitted", { total: data.total }), "ok");
    await window.refreshQueue?.();
    startBatchTracking(String(data.batch_id));
  } catch (error) {
    setStatus(error instanceof Error ? error.message : translate("batch.submitFailed"), "error");
  } finally {
    setBatchSubmitting(state(), false);
    renderBatchRatioPreview();
  }
}

function requestBatchSubmit(): void {
  const total = batchCombinationCount(state());
  if (total > BATCH_CONFIRM_THRESHOLD) {
    legacyMethod("openConfirmPopover", els().batchSubmitButton, {
      title: translate("batch.confirmTitle"),
      message: formatTranslation("batch.confirmMessage", { total }),
      confirmText: translate("batch.submit"),
      danger: false,
      onConfirm: () => void submitBatch(),
    });
    return;
  }
  void submitBatch();
}

function filterHistoryToBatch(): void {
  const batchId = state().batchActiveBatchId;
  if (!batchId) return;
  const input = els().taskSearch;
  if (input) input.value = batchId;
  setTaskSearchQuery(state(), batchId);
  legacyMethod("renderTasks");
  void legacyMethod("syncTaskSearchHistoryResults");
  els().taskSearch?.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
}

export function clearBatchSelections(): void {
  clearBatchSelection(state());
  renderBatchPanel();
}

export function initBatchCartesianFeature(): void {
  if (!els().batchPanel) return;
  els().batchPanelToggle?.addEventListener("click", () => {
    setBatchPanelOpen(state(), !state().batchPanelOpen);
    if (state().batchPanelOpen && !galleryItems().length) {
      void legacyMethod("refreshGallery")?.then?.(() => renderBatchPanel());
    }
    renderBatchPanel();
  });
  els().batchSubmitButton?.addEventListener("click", requestBatchSubmit);
  els().batchRetryFailedButton?.addEventListener("click", () => void retryBatchFailed());
  els().batchTrackerClose?.addEventListener("click", () => {
    stopBatchPolling(state());
    state().batchActiveBatchId = null;
    state().batchActiveStatus = null;
    renderBatchTracker();
  });
  els().batchHistoryFilterLink?.addEventListener("click", filterHistoryToBatch);
  Object.assign(bridge().methods, {
    renderBatchPanel,
    clearBatchSelections,
  });
  renderBatchPanel();
}
