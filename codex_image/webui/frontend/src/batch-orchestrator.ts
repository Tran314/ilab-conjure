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
import { createImageUploader, uploaderAssetSource, type ImageUploaderHandle, type ImageUploaderSource, type UploaderDrawerElements, type UploaderDrawerContext } from "./image-uploader";
import { createResultsGrid, type ResultsGridHandle, type ResultsGridTask } from "./results-grid";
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
const LAST_BATCH_STORAGE_KEY = "codex-image-batch-last-batch-id";

function persistLastBatchId(batchId: string): void {
  try {
    window.sessionStorage.setItem(LAST_BATCH_STORAGE_KEY, batchId);
  } catch {
    // storage unavailable (private mode) — the in-memory id still works
  }
}

function restoreLastBatchId(): string | null {
  try {
    return window.sessionStorage.getItem(LAST_BATCH_STORAGE_KEY);
  } catch {
    return null;
  }
}

let resultsGrid: ResultsGridHandle | null = null;
let resultsTasks: ResultsGridTask[] = [];
let resultsPollTimerId: number | null = null;
let initialized = false;

function imageSourceKey(source: ImageUploaderSource): string {
  if (source.kind === "upload") return `upload:${source.file?.name || ""}:${source.file?.size || 0}:${source.file?.lastModified || 0}`;
  if (source.kind === "asset") return `asset:${source.id || ""}`;
  return `${source.kind}:${source.id || ""}`;
}

// Recent-asset dock → style-side uploader: mirrors the main page's
// addReferenceAssetInput dedupe (asset id present → skip), minus the
// composer-only setMode/render calls. Returns true when the asset was added.
export function addBatchRecentAsset(item: Record<string, unknown>): boolean {
  if (!item?.id) return false;
  const current = uploaderSources.get("style") || [];
  if (current.some((source) => source.kind === "asset" && String(source.id) === String(item.id))) {
    return false;
  }
  const before = current.length;
  styleUploader?.addSources([uploaderAssetSource(item)]);
  return (uploaderSources.get("style") || []).length > before;
}

// Template-side drawer enhancement: a whole-category group-select button.
// Clicking it appends every gallery item of the active category to the
// template side (deduped, capped at the side limit); each then pairs with
// every style-side image in the cartesian expansion. Single-card toggling
// remains available alongside it.
function enhanceTemplateDrawer(elements: UploaderDrawerElements, context: UploaderDrawerContext): void {
  const button = elements.drawerGroupButton;
  if (!button) return;
  const category = context.categories.find((candidate) => candidate.id === context.activeCategory);
  const items = galleryItems().filter((item) => item.category === context.activeCategory);
  button.textContent = context.activeCategory
    ? formatTranslation("batch.selectCategoryGroup", { category: category?.name || context.activeCategory, count: items.length })
    : translate("batch.selectCategoryGroupEmpty");
  button.disabled = !context.activeCategory || !items.length;
  button.addEventListener("click", () => {
    const added = templateUploader?.addGalleryCategoryGroup(context.activeCategory) || 0;
    if (added > 0) {
      setStatus(formatTranslation("batch.categoryGroupAdded", { count: added }), "ok");
    }
  });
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
    ...(side === "template" ? { drawerEnhancer: enhanceTemplateDrawer } : {}),
  });
}

// Per-side live source objects (files + gallery refs). The slice stores only
// serializable refs; the full objects (with File handles) live here because
// they are inherently session-local.
const uploaderSources = new Map<BatchSide, ImageUploaderSource[]>();

function batchResultsAggregate(tasks: ResultsGridTask[]) {
  const aggregate = { total: tasks.length, completed: 0, failed: 0, running: 0, queued: 0 };
  for (const task of tasks) {
    const status = String(task?.status || "");
    if (status === "completed") aggregate.completed += 1;
    else if (status === "failed" || status === "partial_failed") aggregate.failed += 1;
    else if (status === "running" || status === "cancelling") aggregate.running += 1;
    else aggregate.queued += 1;
  }
  return aggregate;
}

function resultsRoot(): HTMLElement | null {
  return document.querySelector<HTMLElement>("#batchResultsGrid");
}

function ensureResultsGrid(): ResultsGridHandle | null {
  if (resultsGrid) return resultsGrid;
  const root = resultsRoot();
  if (!root) return null;
  root.innerHTML = "";
  resultsGrid = createResultsGrid({
    root,
    aggregate: batchResultsAggregate,
    onStatus: (message, type) => setStatus(message, type),
    onStageOutput: (url, name) => {
      // Stage an output as a new style-side reference input: the batch page has
      // no composer collector, so the natural target is the style uploader.
      void stageOutputIntoUploader(url, name);
    },
  });
  return resultsGrid;
}

async function stageOutputIntoUploader(url: string, name: string): Promise<void> {
  if (!styleUploader) return;
  try {
    const response = await fetch(url);
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    const file = new File([blob], name || "batch-output.png", { type: blob.type || "image/png" });
    const input = document.querySelector<HTMLInputElement>("#batchStyleUploader [data-uploader-input]");
    if (!input) return;
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
    setStatus(formatTranslation("referenceCollector.added", { count: 1 }), "ok");
  } catch {
    setStatus(translate("referenceCollector.addFailed"), "error");
  }
}

function effectiveBatchId(): string | null {
  const current = slice().batchLastBatchId;
  if (current) return current;
  // Reloaded or freshly opened page: fall back to the most recent batch task
  // the history stream has delivered, so results stay visible across restarts.
  const tasks = bridge().state.tasks;
  if (!Array.isArray(tasks)) return null;
  const batched = tasks.find((task) => String(task?.batch_id || ""));
  const fallback = batched ? String(batched.batch_id) : null;
  if (fallback) slice().batchLastBatchId = fallback;
  return fallback;
}

function batchTasksForResults(): ResultsGridTask[] {
  const batchId = effectiveBatchId();
  if (!batchId) return [];
  const tasks = bridge().state.tasks;
  if (!Array.isArray(tasks)) return [];
  return tasks.filter((task) => String(task?.batch_id || "") === batchId) as unknown as ResultsGridTask[];
}

export function syncBatchResults(): void {
  syncResultsGrid();
  renderLastBatchIndicator();
}

function syncResultsGrid(tasks?: ResultsGridTask[]): void {
  const grid = ensureResultsGrid();
  if (!grid) return;
  resultsTasks = tasks ?? batchTasksForResults();
  grid.update(resultsTasks);
  syncResultsPolling();
}

function syncResultsPolling(): void {
  const aggregate = batchResultsAggregate(resultsTasks);
  const active = Boolean(slice().batchLastBatchId) && (aggregate.running > 0 || aggregate.queued > 0);
  if (active && resultsPollTimerId === null) {
    resultsPollTimerId = window.setInterval(() => {
      void pollResultsTasks();
    }, 2500);
  } else if (!active && resultsPollTimerId !== null) {
    window.clearInterval(resultsPollTimerId);
    resultsPollTimerId = null;
  }
}

async function pollResultsTasks(): Promise<void> {
  const batchId = slice().batchLastBatchId;
  if (!batchId) return;
  try {
    const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}`);
    if (!response.ok) return;
    // The aggregate endpoint carries task ids + statuses; detailed output urls
    // arrive through the realtime task stream into state.tasks. Merge statuses
    // for tasks the stream has not detailed yet.
    const summary = await response.json();
    const entries = Array.isArray(summary.tasks) ? summary.tasks : [];
    const byId = new Map(batchTasksForResults().map((task) => [String(task.task_id), task]));
    const merged: ResultsGridTask[] = entries.map((entry: Record<string, unknown>) => {
      const existing = byId.get(String(entry.task_id || ""));
      if (existing) return existing;
      return {
        task_id: String(entry.task_id || ""),
        status: String(entry.status || "queued"),
        batch_id: batchId,
      } as ResultsGridTask;
    });
    syncResultsGrid(merged);
  } catch {
    // polling failure is transient; next tick retries
  }
}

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
  syncResultsGrid();
}

export function refreshBatchUploaderGalleries(): void {
  styleUploader?.refreshGallery();
  templateUploader?.refreshGallery();
}

function renderLastBatchIndicator(): void {
  const batchId = effectiveBatchId();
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
    } else if (source.kind === "asset" && source.id) {
      entries.push({ kind: "asset", id: String(source.id) });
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
    persistLastBatchId(String(data.batch_id));
    setStatus(formatTranslation("batch.submitted", { total: data.total }), "ok");
    clearBatchSelection(slice());
    uploaderSources.clear();
    styleUploader?.destroy();
    templateUploader?.destroy();
    styleUploader = null;
    templateUploader = null;
    await window.refreshQueue?.();
    // Seed the results grid straight from the submission response so the user
    // sees every combination as queued before realtime detail arrives.
    if (Array.isArray(data.tasks)) {
      syncResultsGrid(data.tasks as ResultsGridTask[]);
    }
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
  document.querySelector<HTMLButtonElement>("#batchResultsRefreshButton")?.addEventListener("click", () => {
    void pollResultsTasks();
    void window.refreshQueue?.();
  });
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
