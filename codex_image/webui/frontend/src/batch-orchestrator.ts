// Batch cartesian orchestration surface: each pane (style x template) mounts
// one instance of the reusable reference-image uploader component — the same
// upload tile + thumbnail strip + gallery drawer interaction as the main
// composer's reference input — and batch submission expands the two source
// lists through POST /api/batch-generate. Batch progress, grouping and failed
// retries live in the unified history page; this module only tracks the most
// recently submitted batch as a lightweight indicator. State mutations go
// through the batch-cartesian-state slice.
import {
  batchCombinationCount,
  clearBatchSelection,
  setBatchSideSources,
  setBatchSubmitting,
  type BatchCartesianStateSlice,
  type BatchSide,
  type BatchSourceRef,
} from "./batch-cartesian-state";
import { createImageUploader, type ImageUploaderHandle, type ImageUploaderSource } from "./image-uploader";
import { currentGenerationSelection } from "./generation-request";
import { renderInteractiveParameterDefinitionsInto } from "./model-parameters";
import { isGptImageModel } from "./gpt-image-family";
import { currentLocaleCode, formatTranslation, translate, LOCALE_CHANGE_EVENT } from "./i18n";
import { getLegacyBridge } from "./state";

const BATCH_CONFIRM_THRESHOLD = 20;

function bridge() { return getLegacyBridge(); }
function slice(): BatchCartesianStateSlice { return bridge().state; }

function legacyMethod(name: string, ...args: unknown[]): unknown {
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

function galleryItems(): Array<Record<string, unknown>> {
  const items = bridge().state.galleryItems;
  return Array.isArray(items) ? items : [];
}

function categoryLabel(categoryId: string): string {
  return String(legacyMethod("categoryLabel", categoryId) || categoryId);
}

function promptInput(): HTMLTextAreaElement | null {
  return document.querySelector<HTMLTextAreaElement>("#batchPromptInput");
}

function parameterGridRoot(): HTMLElement | null {
  return document.querySelector<HTMLElement>("#batchParameterGrid");
}

let styleUploader: ImageUploaderHandle | null = null;
let templateUploader: ImageUploaderHandle | null = null;
let initialized = false;

function imageSourceKey(source: ImageUploaderSource): string {
  if (source.kind === "upload") return `upload:${source.file?.name || ""}:${source.file?.size || 0}:${source.file?.lastModified || 0}`;
  return `${source.kind}:${source.id || ""}`;
}

function makeUploader(side: BatchSide, root: HTMLElement): ImageUploaderHandle {
  return createImageUploader({
    root,
    galleryItems,
    categoryLabel,
    maxImages: 10,
    onStatus: (message, type) => setStatus(message, type),
    onChange: (sources) => {
      setBatchSideSources(
        slice(),
        side,
        sources.map((source): BatchSourceRef => ({ kind: source.kind, key: imageSourceKey(source) })),
      );
      uploaderSources.set(side, sources.slice());
      renderBatchOrchestrator();
    },
  });
}

// Per-side live source objects (files + gallery refs). The slice stores only
// serializable refs; the full objects (with File handles) live here because
// they are inherently session-local.
const uploaderSources = new Map<BatchSide, ImageUploaderSource[]>();

function renderModelSelector(): void {
  legacyMethod("renderModelSelectors");
}

function renderParameterGrid(): void {
  const state = bridge().state;
  const root = parameterGridRoot();
  if (!root) return;
  const model = state.generationCatalog?.models.find((item) => item.id === state.selectedModelId);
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
  const styleRoot = document.querySelector<HTMLElement>("#batchStyleUploader");
  const templateRoot = document.querySelector<HTMLElement>("#batchTemplateUploader");
  if (!styleRoot || !templateRoot) return;
  if (!styleUploader) styleUploader = makeUploader("style", styleRoot);
  if (!templateUploader) templateUploader = makeUploader("template", templateRoot);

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

export function refreshBatchUploaderGalleries(): void {
  styleUploader?.refreshGallery();
  templateUploader?.refreshGallery();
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

function fileToDataUrl(file: File): Promise<string> {
  // Executor form required: the bundle target (es2020) predates Promise.withResolvers.
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.addEventListener("load", () => resolve(String(reader.result || "")));
    reader.addEventListener("error", () => reject(reader.error || new Error("File read failed")));
    reader.readAsDataURL(file);
  });
}

async function serializeSideSources(sources: ImageUploaderSource[]): Promise<Array<Record<string, string>>> {
  const entries: Array<Record<string, string>> = [];
  for (const source of sources) {
    if (source.kind === "upload" && source.file instanceof File) {
      entries.push({
        kind: "upload",
        data_url: await fileToDataUrl(source.file),
        name: source.file.name,
      });
    } else if (source.kind === "gallery" && source.id) {
      entries.push({ kind: "gallery", id: String(source.id) });
    }
  }
  return entries;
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
  const styleSources = uploaderSources.get("style") || [];
  const templateSources = uploaderSources.get("template") || [];
  if (!styleSources.length || !templateSources.length) {
    setStatus(translate("batch.selectionRequired"), "error");
    return;
  }
  if (!state.selectedModelId || !state.selectedProviderId || !state.authAvailable) {
    setStatus(translate("modelSelection.providerUnavailable"), "error");
    return;
  }
  setBatchSubmitting(slice(), true);
  renderBatchOrchestrator();
  try {
    const selection = currentGenerationSelection();
    const payload: Record<string, unknown> = {
      reference_images: await serializeSideSources(styleSources),
      template_images: await serializeSideSources(templateSources),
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
    uploaderSources.clear();
    styleUploader?.destroy();
    templateUploader?.destroy();
    styleUploader = null;
    templateUploader = null;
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
    uploaderSources.clear();
    styleUploader?.destroy();
    templateUploader?.destroy();
    styleUploader = null;
    templateUploader = null;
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
