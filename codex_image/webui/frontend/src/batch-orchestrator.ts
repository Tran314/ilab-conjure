// Batch composition and preview share the uploader and result card controls.
import {
  batchCombinationCount,
  batchGroupTerminal,
  batchProgressText,
  batchTerminalText,
  setBatchSideSources,
  setBatchSubmitting,
  type BatchCartesianStateSlice,
  type BatchSide,
  type BatchGroupStatus,
  type BatchSourceRef,
} from "./batch-cartesian-state";
import { createImageUploader, uploaderAssetSource, type ImageUploaderHandle, type ImageUploaderSource, type UploaderDrawerElements, type UploaderDrawerContext } from "./image-uploader";
import { createBatchResultViewer, type BatchResultViewer } from "./batch-result-viewer";
import { currentGenerationSelection } from "./generation-request";
import { confirmTaskBatchCancellation } from "./task-batch-controls";
import { renderCurrentModelParameters } from "./model-parameters";
import { isGptImageModel } from "./gpt-image-family";
import { currentMainModel } from "./main-model-combobox";
import { currentLocaleCode, formatTranslation, translate, LOCALE_CHANGE_EVENT } from "./i18n";
import { getLegacyBridge } from "./state";

const BATCH_CONFIRM_THRESHOLD = 20;
const RESULTS_POLL_MS = 1200;
const PROGRESS_ANNOUNCE_MS = 450;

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

let resultsViewer: BatchResultViewer | null = null;
let resultsStatus: BatchGroupStatus | null = null;
let resultsError = false;
let resultsLoaded = false;
let resultsRequest: AbortController | null = null;
let resultsPollTimerId: number | undefined;
let progressTimerId: number | undefined;
let pendingProgress = "";
const pendingUploadSides = new Set<BatchSide>();
let initialized = false;

function imageSourceKey(source: ImageUploaderSource): string {
  if (source.kind === "upload") return `upload:${source.id}`;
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

export async function addBatchImageFiles(files: File[]): Promise<void> {
  if (!await styleUploader?.addFiles(files)) throw new Error(translate("referenceCollector.alreadyStaged"));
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
  button.onclick = () => {
    const added = templateUploader?.addGalleryCategoryGroup(context.activeCategory) || 0;
    if (added > 0) {
      setStatus(formatTranslation("batch.categoryGroupAdded", { count: added }), "ok");
    }
  };
}

function makeUploader(side: BatchSide, root: HTMLElement): ImageUploaderHandle {
  return createImageUploader({
    root,
    drawerHost: document.getElementById("batchGalleryHost")!,
    onDrawerOpen: () => {
      (side === "style" ? templateUploader : styleUploader)?.closeDrawer(false);
    },
    onUploadPending: (pending) => {
      if (pending) pendingUploadSides.add(side);
      else pendingUploadSides.delete(side);
      renderBatchOrchestrator();
    },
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


function resultsRoot(): HTMLElement | null {
  return document.querySelector<HTMLElement>("#batchResultsGrid");
}

function ensureResultsViewer(): BatchResultViewer | null {
  const root = resultsRoot();
  if (!resultsViewer && root) {
    resultsViewer = createBatchResultViewer(root, (url, name) => void stageOutputIntoUploader(url, name));
  }
  return resultsViewer;
}

async function stageOutputIntoUploader(url: string, name: string): Promise<void> {
  try {
    const file = await legacyMethod("imageFileFromUrl", url, name) as File;
    await addBatchImageFiles([file]);
    setStatus(formatTranslation("referenceCollector.added", { count: 1 }), "ok");
  } catch (error) {
    setStatus(error instanceof Error ? error.message : translate("referenceCollector.addFailed"), "error");
  }
}

function renderBatchResults(): void {
  const status = resultsStatus;
  const terminal = batchGroupTerminal(status);
  let progress = "";
  if (status) {
    const state = terminal
      ? batchTerminalText(status)
      : formatTranslation("queue.runningWaiting", { running: status.running, waiting: status.queued });
    progress = `${state} · ${batchProgressText(status)}`;
  } else if (resultsError) {
    progress = translate("batch.resultsFailed");
  } else if (!resultsLoaded) {
    progress = translate("batch.loading");
  }

  const statusElement = document.getElementById("batchResultsStatus")!;
  statusElement.hidden = !progress;
  if (statusElement.textContent !== progress) statusElement.textContent = progress;

  const announcement = document.getElementById("batchProgressAnnouncement")!;
  const announcementText = status && (!terminal || status.failed || status.cancelled) ? progress : "";
  if (announcementText !== pendingProgress) {
    pendingProgress = announcementText;
    clearTimeout(progressTimerId);
    progressTimerId = undefined;
    if (announcementText && announcement.textContent !== announcementText) {
      progressTimerId = window.setTimeout(() => {
        announcement.textContent = announcementText;
        progressTimerId = undefined;
      }, PROGRESS_ANNOUNCE_MS);
    } else if (!announcementText) {
      announcement.textContent = "";
    }
  }

  const imageCount = ensureResultsViewer()?.update(status?.batch_id ?? null, status?.tasks ?? []) ?? 0;
  const root = resultsRoot();
  if (root) {
    root.hidden = !imageCount && (!resultsLoaded || resultsError || Boolean(status && (!terminal || status.failed || status.cancelled)));
  }
  const cancel = document.querySelector<HTMLButtonElement>("#batchCancelCurrentButton")!;
  cancel.hidden = !status || !(status.running || status.queued);
  renderLastBatchIndicator();
}

async function pollResultsTasks(): Promise<void> {
  if (resultsRequest) return;
  clearTimeout(resultsPollTimerId);
  resultsPollTimerId = undefined;
  const requestedBatchId = new URLSearchParams(window.location.search).get("batch_id");
  const batchId = requestedBatchId || slice().batchLastBatchId;
  const request = new AbortController();
  resultsRequest = request;
  try {
    const path = batchId ? `/api/batch/${encodeURIComponent(batchId)}` : "/api/batch";
    let response = await fetch(path, { signal: request.signal });
    if (response.status === 404 && batchId && !requestedBatchId) {
      response = await fetch("/api/batch", { signal: request.signal });
    }
    const missingRequestedBatch = Boolean(requestedBatchId && response.status === 404);
    if (!response.ok && !missingRequestedBatch) throw new Error(`HTTP ${response.status}`);
    const summary = missingRequestedBatch ? null : await response.json() as BatchGroupStatus | null;
    if (request.signal.aborted) return;
    resultsStatus = summary;
    slice().batchLastBatchId = summary?.batch_id ?? null;
    resultsError = false;
  } catch {
    if (request.signal.aborted) return;
    resultsError = !resultsStatus;
  } finally {
    if (resultsRequest === request) resultsRequest = null;
  }
  resultsLoaded = true;
  renderBatchResults();
  if (resultsStatus && !batchGroupTerminal(resultsStatus)) {
    resultsPollTimerId = window.setTimeout(() => void pollResultsTasks(), RESULTS_POLL_MS);
  }
}

export function refreshSettledBatchResults(): void {
  if (!resultsStatus || !batchGroupTerminal(resultsStatus) || resultsPollTimerId !== undefined) return;
  resultsPollTimerId = window.setTimeout(() => {
    resultsPollTimerId = undefined;
    void pollResultsTasks();
  }, 150);
}

function showSubmittedBatch(batchId: string): void {
  resultsRequest?.abort();
  resultsRequest = null;
  slice().batchLastBatchId = batchId;
  persistLastBatchId(batchId);
  if (new URLSearchParams(window.location.search).has("batch_id")) {
    window.history.replaceState(window.history.state, "", `/batch?batch_id=${encodeURIComponent(batchId)}`);
  }
  resultsStatus = null;
  resultsError = false;
  resultsLoaded = false;
  renderBatchResults();
  void pollResultsTasks();
}

function clearUploaders(): void {
  styleUploader?.clear();
  templateUploader?.clear();
}

function renderModelSelector(): void {
  legacyMethod("renderModelSelectors");
}

function renderParameterGrid(): void {
  // Same render entry as the main page: renderCurrentModelParameters targets
  // #modelParameterGrid and switches catalog-parameter grids vs the legacy
  // output blocks (size/quality/format) mounted in the batch output panel.
  renderCurrentModelParameters();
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
    const text = total ? batchCombinationPreviewText(styleCount, templateCount) : translate("batch.ratioEmpty");
    if (preview.textContent !== text) preview.textContent = text;
  }
  const submitButton = document.querySelector<HTMLButtonElement>("#batchSubmitButton");
  if (submitButton) {
    const busy = state.batchSubmitting || pendingUploadSides.size > 0;
    submitButton.disabled = !total || busy || !state.authAvailable;
    submitButton.setAttribute("aria-busy", String(busy));
  }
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
    } else if (source.kind === "asset" && source.id) {
      entries.push({ kind: "asset", id: String(source.id) });
    }
  }
  return entries;
}

async function submitBatch(): Promise<void> {
  const state = bridge().state;
  if (state.batchSubmitting || pendingUploadSides.size) return;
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
      // The batch page has no main-model combobox, but it must not blank the
      // user's persisted selection the way a hardcoded "" did before.
      payload.main_model = currentMainModel();
      payload.prompt_fidelity =
        document.querySelector<HTMLSelectElement>("#promptFidelity")?.value || "strict";
    }
    const response = await fetch("/api/batch-generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = typeof data?.detail === "string" ? data.detail : data?.detail?.message;
      throw new Error(detail || translate("batch.submitFailed"));
    }
    if (typeof data?.batch_id !== "string" || typeof data?.total !== "number") {
      throw new Error(translate("batch.submitFailed"));
    }
    setStatus(formatTranslation("batch.submitted", { total: data.total }), "ok");
    styleUploader?.closeDrawer(false);
    templateUploader?.closeDrawer(false);
    clearUploaders();
    showSubmittedBatch(data.batch_id);
    void window.refreshQueue?.();
  } catch (error) {
    setStatus(error instanceof Error ? error.message : translate("batch.submitFailed"), "error");
  } finally {
    setBatchSubmitting(slice(), false);
    renderBatchOrchestrator();
  }
}

function requestBatchSubmit(): void {
  if (slice().batchSubmitting || pendingUploadSides.size) return;
  const total = batchCombinationCount(slice());
  const submitButton = document.querySelector<HTMLButtonElement>("#batchSubmitButton");
  if (total > BATCH_CONFIRM_THRESHOLD && submitButton) {
    legacyMethod("openConfirmPopover", submitButton, {
      title: translate("batch.confirmTitle"),
      message: formatTranslation("batch.confirmMessage", { total }),
      confirmText: translate("batch.submit"),
      danger: false,
      focusCancel: true,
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
  document.querySelector<HTMLButtonElement>("#batchClearSelectionButton")?.addEventListener("click", clearUploaders);
  document.querySelector<HTMLButtonElement>("#batchCancelCurrentButton")?.addEventListener("click", (event) => {
    if (!resultsStatus) return;
    const taskIds = resultsStatus.tasks
      .filter((task) => ["queued", "running", "submitting"].includes(task.status))
      .map((task) => task.task_id);
    if (!taskIds.length) return;
    confirmTaskBatchCancellation(event.currentTarget as HTMLButtonElement, taskIds,
      resultsStatus.running, resultsStatus.queued, () => void pollResultsTasks());
  });
  document.addEventListener(LOCALE_CHANGE_EVENT, () => {
    renderModelSelector();
    renderParameterGrid();
    renderBatchOrchestrator();
    renderBatchResults();
  });
  // Model family/concrete-model interactions re-render the parameter grid through
  // the shared selection pipeline; re-render here after any catalog refresh.
  const observer = new MutationObserver(() => renderParameterGrid());
  const familyOptions = document.querySelector<HTMLElement>("#modelFamilyOptions");
  if (familyOptions) observer.observe(familyOptions, { childList: true, subtree: true });
  renderModelSelector();
  renderParameterGrid();
  renderBatchOrchestrator();
  slice().batchLastBatchId = new URLSearchParams(window.location.search).get("batch_id") || restoreLastBatchId();
  renderBatchResults();
  void pollResultsTasks();
  window.addEventListener("focus", () => void pollResultsTasks());
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) void pollResultsTasks();
  });
}
