// Batch cartesian orchestration surface: dual-pane gallery multi-select
// (style x template) rendered through the shared gallery-picker component,
// combination preview, and submission to POST /api/batch-generate. Batch
// progress, grouping and failed retries live in the unified history page;
// this module only tracks the most recently submitted batch as a lightweight
// indicator. State mutations go through the batch-cartesian-state slice.
import {
  batchCombinationCount,
  clearBatchSelection,
  setBatchSubmitting,
  toggleBatchSelection,
  type BatchCartesianStateSlice,
} from "./batch-cartesian-state";
import { createGalleryPicker, type GalleryPickerHandle } from "./gallery-picker";
import { currentGenerationSelection } from "./generation-request";
import { renderInteractiveParameterDefinitionsInto } from "./model-parameters";
import { isGptImageModel } from "./gpt-image-family";
import { currentLocaleCode, formatTranslation, translate, LOCALE_CHANGE_EVENT } from "./i18n";
import { getLegacyBridge } from "./state";

const BATCH_CONFIRM_THRESHOLD = 20;

function bridge() { return getLegacyBridge(); }
function slice(): BatchCartesianStateSlice { return bridge().state; }

function legacyMethod(name: string, ...args: any[]): any {
  return bridge().methods[name]?.(...args);
}

function setStatus(message: string, type?: string) { legacyMethod("setStatus", message, type); }

export function batchCombinationPreviewText(styleCount: number, templateCount: number): string {
  return formatTranslation("batch.ratioPreview", {
    style: styleCount,
    template: templateCount,
    total: styleCount * templateCount,
  });
}

function galleryItems(): any[] {
  const items = bridge().state.galleryItems;
  return Array.isArray(items) ? items : [];
}

function pickerCategories(): Array<{ id: string; name: string }> {
  const categories = bridge().state.galleryCategories;
  return Array.isArray(categories) ? categories : [];
}

function pickerItems(category: string): any[] {
  if (!category) return galleryItems();
  return galleryItems().filter((item) => item.category === category);
}

function categoryLabel(categoryId: string): string {
  return legacyMethod("categoryLabel", categoryId) || categoryId;
}

function promptInput(): HTMLTextAreaElement | null {
  return document.querySelector<HTMLTextAreaElement>("#batchPromptInput");
}

function parameterGridRoot(): HTMLElement | null {
  return document.querySelector<HTMLElement>("#batchParameterGrid");
}

let stylePicker: GalleryPickerHandle | null = null;
let templatePicker: GalleryPickerHandle | null = null;
let initialized = false;

function makePicker(side: "style" | "template", root: HTMLElement): GalleryPickerHandle {
  return createGalleryPicker({
    root,
    categories: pickerCategories,
    items: pickerItems,
    selectedIds: () => (side === "style" ? slice().batchStyleIds : slice().batchTemplateIds),
    onToggle: (itemId) => {
      toggleBatchSelection(slice(), side, itemId);
      renderBatchOrchestrator();
    },
    categoryLabel,
    emptyLabel: () => translate("batch.galleryEmpty"),
  });
}

function renderModelSelector(): void {
  legacyMethod("renderModelSelectors");
}

function renderParameterGrid(): void {
  const state = bridge().state;
  const root = parameterGridRoot();
  if (!root) return;
  const model = state.generationCatalog?.models.find((item: any) => item.id === state.selectedModelId);
  if (!model) {
    root.replaceChildren();
    return;
  }
  renderInteractiveParameterDefinitionsInto(
    root,
    model,
    state.parameterDraftsByModel[model.id] || {},
    state.mode,
  );
}

export function renderBatchOrchestrator(): void {
  const state = bridge().state;
  const styleRoot = document.querySelector<HTMLElement>("#batchStylePicker");
  const templateRoot = document.querySelector<HTMLElement>("#batchTemplatePicker");
  if (!styleRoot || !templateRoot) return;
  if (!stylePicker) stylePicker = makePicker("style", styleRoot);
  if (!templatePicker) templatePicker = makePicker("template", templateRoot);
  stylePicker.render();
  templatePicker.render();

  const styleCount = state.batchStyleIds.length;
  const templateCount = state.batchTemplateIds.length;
  const total = batchCombinationCount(slice());

  const countTargets: Array<[string, number]> = [
    ["#batchStyleCount", styleCount],
    ["#batchTemplateCount", templateCount],
  ];
  for (const [selector, count] of countTargets) {
    const el = document.querySelector<HTMLElement>(selector);
    if (el) el.textContent = String(count);
  }

  const preview = document.querySelector<HTMLElement>("#batchRatioPreview");
  if (preview) {
    preview.textContent = total
      ? batchCombinationPreviewText(styleCount, templateCount)
      : translate("batch.ratioEmpty");
  }
  const submitButton = document.querySelector<HTMLButtonElement>("#batchSubmitButton");
  if (submitButton) {
    submitButton.disabled = !total || state.batchSubmitting || !state.authAvailable;
  }
  renderLastBatchIndicator();
}

function renderLastBatchIndicator(): void {
  const batchId = slice().batchLastBatchId;
  const link = document.querySelector<HTMLAnchorElement>("#batchHistoryLink");
  if (!link) return;
  link.hidden = !batchId;
  if (batchId) {
    link.href = `/history?batch_id=${encodeURIComponent(batchId)}`;
    link.title = batchId;
    link.textContent = translate("batch.viewInHistory");
  }
}

async function submitBatch(): Promise<void> {
  const state = bridge().state;
  if (state.batchSubmitting) return;
  const prompt = (promptInput()?.value || "").trim();
  if (!prompt) {
    setStatus(translate("status.emptyPrompt"), "error");
    promptInput()?.focus();
    return;
  }
  const styleIds = state.batchStyleIds.slice();
  const templateIds = state.batchTemplateIds.slice();
  if (!styleIds.length || !templateIds.length) {
    setStatus(translate("batch.selectionRequired"), "error");
    return;
  }
  if (!state.selectedModelId || !state.selectedProviderId || !state.authAvailable) {
    setStatus(translate("modelSelection.providerUnavailable"), "error");
    return;
  }
  const selection = currentGenerationSelection();
  const payload: Record<string, any> = {
    reference_asset_ids: styleIds,
    template_asset_ids: templateIds,
    prompt,
    prompt_for_model: prompt,
    ui_language: currentLocaleCode(),
    canonical_model_id: selection.canonicalModelId,
    provider_id: selection.providerId,
    binding_id: selection.bindingId,
    parameters_json: JSON.stringify(selection.parameters),
  };
  if (isGptImageModel(state.generationCatalog, state.selectedModelId)) {
    payload.main_model = "";
    payload.prompt_fidelity = "strict";
  }
  setBatchSubmitting(slice(), true);
  renderBatchOrchestrator();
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
    slice().batchLastBatchId = String(data.batch_id);
    setStatus(formatTranslation("batch.submitted", { total: data.total }), "ok");
    clearBatchSelection(slice());
    await window.refreshQueue?.();
  } catch (error) {
    setStatus(error instanceof Error ? error.message : translate("batch.submitFailed"), "error");
  } finally {
    setBatchSubmitting(slice(), false);
    renderBatchOrchestrator();
  }
}

function requestBatchSubmit(): void {
  const total = batchCombinationCount(slice());
  const submitButton = document.querySelector<HTMLButtonElement>("#batchSubmitButton");
  if (total > BATCH_CONFIRM_THRESHOLD && submitButton) {
    legacyMethod("openConfirmPopover", submitButton, {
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

export function initBatchOrchestratorPage(): void {
  if (initialized) return;
  initialized = true;
  document.querySelector<HTMLButtonElement>("#batchSubmitButton")?.addEventListener("click", requestBatchSubmit);
  document.querySelector<HTMLButtonElement>("#batchClearSelectionButton")?.addEventListener("click", () => {
    clearBatchSelection(slice());
    renderBatchOrchestrator();
  });
  document.addEventListener(LOCALE_CHANGE_EVENT, () => {
    renderModelSelector();
    renderParameterGrid();
    renderBatchOrchestrator();
  });
  // Model family/concrete-model interactions re-render the parameter grid through
  // the shared selection pipeline; re-render here after any catalog refresh.
  const observer = new MutationObserver(() => renderParameterGrid());
  const familyOptions = document.querySelector<HTMLElement>("#modelFamilyOptions");
  if (familyOptions) observer.observe(familyOptions, { childList: true, subtree: true });
  renderModelSelector();
  renderParameterGrid();
  renderBatchOrchestrator();
}
