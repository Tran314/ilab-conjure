// Scoped generation-results grid — the output-card rendering of the main
// composer's preview panel (task-preview.ts) factored into an instance-based
// component so the batch page can mount a results surface without the
// composer singleton. Cards, overlay actions and grid layout classes are
// byte-identical to the composer preview markup, so the shared
// 71-preview-results.css styles apply unchanged. Per-batch chrome lives here:
// running/queued progress and failure summaries are aggregate (one card for
// the whole batch) because batch tasks are homogeneous combinations — the
// composer per-task status cards stay in task-preview.ts.
import { formatTranslation, translate, LOCALE_CHANGE_EVENT } from "./i18n";
import { escapeHtml } from "./webui-utils";

export interface ResultsGridTask {
  task_id: string;
  status: string;
  prompt?: string;
  outputs?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface ResultsGridAggregate {
  total: number;
  completed: number;
  failed: number;
  running: number;
  queued: number;
}

export interface CreateResultsGridOptions {
  root: HTMLElement;
  // Aggregate counters across every task feeding the grid.
  aggregate(tasks: ResultsGridTask[]): ResultsGridAggregate;
  // Optional overlay action: stage an output image as a reference input.
  // The batch page wires this into its uploader instances.
  onStageOutput?: (url: string, name: string) => void;
  onStatus?: (message: string, type?: string) => void;
}

export interface ResultsGridHandle {
  update(tasks: ResultsGridTask[]): void;
  destroy(): void;
}

function positiveInt(value: unknown): number | null {
  const parsed = Number.parseInt(String(value ?? ""), 10);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function taskOutputRecordIsDeleted(record: unknown): boolean {
  if (!record || typeof record !== "object") return false;
  const item = record as Record<string, unknown>;
  return Boolean(item.deleted) || item.status === "deleted";
}

function taskOutputIndexFromUrl(url: unknown): number | null {
  const match = /-image-(\d+)(?=\.[a-z0-9]+(?:[?#].*)?$|$)/i.exec(String(url || ""));
  return positiveInt(match?.[1] ?? null);
}

function taskDeletedOutputIndexes(task: ResultsGridTask): Set<number> {
  const indexes = new Set<number>();
  if (Array.isArray(task.deleted_output_indexes)) {
    for (const value of task.deleted_output_indexes as unknown[]) {
      const index = positiveInt(value);
      if (index !== null) indexes.add(index);
    }
  }
  if (Array.isArray(task.outputs)) {
    (task.outputs as Array<Record<string, unknown>>).forEach((record, fallbackIndex) => {
      if (!taskOutputRecordIsDeleted(record)) return;
      indexes.add(positiveInt(record?.index) || fallbackIndex + 1);
    });
  }
  return indexes;
}

export function taskOutputUrls(task: ResultsGridTask): string[] {
  if (!task) return [];
  const deletedIndexes = taskDeletedOutputIndexes(task);
  const urlsByIndex = new Map<number, string>();
  const seenUrls = new Set<string>();
  const addUrl = (url: unknown, index: number | null) => {
    const urlKey = String(url || "");
    if (!urlKey || index === null || deletedIndexes.has(index) || urlsByIndex.has(index) || seenUrls.has(urlKey)) return;
    urlsByIndex.set(index, urlKey);
    seenUrls.add(urlKey);
  };
  const structuredOutputs = Array.isArray(task.outputs) ? task.outputs : [];
  structuredOutputs.forEach((record, fallbackIndex) => {
    if (!record || record.status !== "completed" || taskOutputRecordIsDeleted(record)) return;
    const index = positiveInt(record.index) || fallbackIndex + 1;
    addUrl(record.url, index);
  });
  if (Array.isArray(task.output_urls)) {
    (task.output_urls as unknown[]).forEach((url, fallbackIndex) => {
      const record = structuredOutputs.find((item) => String(item?.url || "") === String(url || ""));
      const index = positiveInt(record?.index) || taskOutputIndexFromUrl(url) || fallbackIndex + 1;
      if (!taskOutputRecordIsDeleted(record)) addUrl(url, index);
    });
  }
  const singleIndex = taskOutputIndexFromUrl(task.output_url) || 1;
  addUrl(task.output_url, singleIndex);
  return [...urlsByIndex.entries()]
    .sort(([left], [right]) => left - right)
    .map(([, url]) => url);
}

function outputFilenameFromUrl(url: unknown): string {
  try {
    const parsed = new URL(String(url || ""), window.location.origin);
    const parts = parsed.pathname.split("/").filter(Boolean);
    return decodeURIComponent(parts[parts.length - 1] || "");
  } catch {
    const clean = (String(url || "").split("?")[0] || "").split("#")[0] || "";
    const parts = clean.split("/").filter(Boolean);
    try {
      return decodeURIComponent(parts[parts.length - 1] || "");
    } catch {
      return parts[parts.length - 1] || "";
    }
  }
}

function safeDownloadStem(value: unknown): string {
  return String(value || "image").replace(/[^\w.-]+/g, "-") || "image";
}

export function createResultsGrid(options: CreateResultsGridOptions): ResultsGridHandle {
  const root = options.root;
  root.classList.add("preview-grid");
  let tasks: ResultsGridTask[] = [];
  let destroyed = false;

  function syncOrientation(): void {
    const images = [...root.querySelectorAll<HTMLImageElement>("[data-lightbox-url]")];
    const loaded = images.filter((image) => image.naturalWidth > 0 && image.naturalHeight > 0);
    if (!loaded.length) return;
    const portrait = loaded.filter((image) => image.naturalHeight > image.naturalWidth).length;
    const landscape = loaded.filter((image) => image.naturalWidth > image.naturalHeight).length;
    const orientation = portrait > landscape ? "portrait" : landscape > portrait ? "landscape" : "square";
    root.classList.remove("preview-orientation-unknown", "preview-orientation-portrait", "preview-orientation-landscape", "preview-orientation-square");
    root.classList.add(`preview-orientation-${orientation}`);
  }

  function clearLayoutClasses(): void {
    root.classList.remove("multi-output");
    [...root.classList].forEach((className) => {
      if (className.startsWith("preview-count-") || className.startsWith("preview-orientation-")) {
        root.classList.remove(className);
      }
    });
  }

  interface FlatOutput {
    task: ResultsGridTask;
    url: string;
    outputIndex: number;
  }

  function flatOutputs(): FlatOutput[] {
    const flat: FlatOutput[] = [];
    for (const task of tasks) {
      taskOutputUrls(task).forEach((url, index) => {
        flat.push({ task, url, outputIndex: positiveInt(taskOutputIndexFromUrl(url)) || index + 1 });
      });
    }
    return flat;
  }

  function cardKey(entry: FlatOutput): string {
    return `${entry.task.task_id}-slot-${entry.outputIndex}`;
  }

  function ensureCard(key: string): HTMLElement {
    const existing = [...root.querySelectorAll<HTMLElement>(".preview-card[data-preview-card-key]")]
      .find((card) => card.dataset.previewCardKey === key);
    if (existing) return existing;
    const card = document.createElement("div");
    card.className = "preview-card";
    card.setAttribute("data-preview-card-key", key);
    const downloadLabel = translate("preview.download");
    const downloadImageLabel = translate("preview.downloadImage");
    const stageLabel = translate("preview.stage");
    const stageReferenceLabel = translate("preview.stageReference");
    card.innerHTML = `
      <span class="preview-index hidden"></span>
      <img alt="" data-lightbox-url="">
      <div class="preview-overlay">
        <div class="prompt-action-row">
          ${options.onStageOutput ? `<button type="button" class="collect-input-btn" data-collect-input-url="" aria-label="${escapeHtml(stageReferenceLabel)}" title="${escapeHtml(stageReferenceLabel)}">${escapeHtml(stageLabel)}</button>` : ""}
          <a class="preview-download-link" href="#" download="" data-download-output-url="" title="${escapeHtml(downloadImageLabel)}" aria-label="${escapeHtml(downloadImageLabel)}">${escapeHtml(downloadLabel)}</a>
        </div>
      </div>
    `;
    card.querySelector("img")?.addEventListener("load", syncOrientation);
    return card;
  }

  function updateCard(card: HTMLElement, entry: FlatOutput, totalOutputs: number, ordinal: number): void {
    const image = card.querySelector<HTMLImageElement>("img[data-lightbox-url]");
    if (image && image.getAttribute("src") !== entry.url) {
      image.src = entry.url;
      image.dataset.lightboxUrl = entry.url;
    }
    card.dataset.previewOutputUrl = entry.url;
    card.dataset.previewTaskId = String(entry.task.task_id || "");
    const label = card.querySelector<HTMLElement>(".preview-index");
    if (label) {
      if (totalOutputs > 1) {
        label.textContent = `${ordinal} / ${totalOutputs}`;
        label.classList.remove("hidden");
      } else {
        label.textContent = "";
        label.classList.add("hidden");
      }
    }
    const downloadName = outputFilenameFromUrl(entry.url)
      || `${safeDownloadStem(entry.task.task_id)}-image-${entry.outputIndex}.png`;
    const downloadLink = card.querySelector<HTMLAnchorElement>("[data-download-output-url]");
    if (downloadLink) {
      downloadLink.href = entry.url;
      downloadLink.download = downloadName;
    }
    const collectButton = card.querySelector<HTMLElement>("[data-collect-input-url]");
    if (collectButton) {
      collectButton.dataset.collectInputUrl = entry.url;
      collectButton.dataset.collectOutputName = downloadName;
    }
  }

  function aggregateCardHtml(aggregate: ResultsGridAggregate, outputCount: number): string {
    if (!tasks.length) return "";
    if (aggregate.running || aggregate.queued) {
      return `
        <div class="preview-progress-card" data-preview-status-card="true">
          <strong>${escapeHtml(formatTranslation("batch.progress", {
            completed: aggregate.completed,
            failed: aggregate.failed,
            total: aggregate.total,
          }))}</strong>
        </div>
      `;
    }
    if (aggregate.failed && !outputCount) {
      return `
        <div class="empty-preview error-preview" data-preview-status-card="true">
          <strong>${escapeHtml(formatTranslation("batch.finishedWithFailures", {
            failed: aggregate.failed,
            total: aggregate.total,
          }))}</strong>
        </div>
      `;
    }
    if (aggregate.failed) {
      return `
        <div class="preview-progress-card" data-preview-status-card="true">
          <strong>${escapeHtml(formatTranslation("batch.finishedWithFailures", {
            failed: aggregate.failed,
            total: aggregate.total,
          }))}</strong>
        </div>
      `;
    }
    return "";
  }

  function render(): void {
    if (destroyed) return;
    const aggregate = options.aggregate(tasks);
    const flat = flatOutputs();
    if (!tasks.length || (!flat.length && !aggregate.total)) {
      clearLayoutClasses();
      root.innerHTML = `<div class="empty-preview">${escapeHtml(translate("preview.empty"))}</div>`;
      return;
    }
    const itemCount = flat.length + ((aggregate.running || aggregate.queued || aggregate.failed) ? 1 : 0);
    clearLayoutClasses();
    root.classList.toggle("multi-output", itemCount > 1);
    root.classList.add(`preview-count-${Math.max(1, Math.min(flat.length || aggregate.total, 4))}`);
    root.classList.add("preview-orientation-unknown");

    const desiredKeys = new Set(flat.map(cardKey));
    [...root.children].forEach((child) => {
      if (!(child instanceof HTMLElement)) return;
      const key = child.dataset.previewCardKey;
      if (key) {
        if (!desiredKeys.has(key)) child.remove();
        return;
      }
      if (child.dataset.previewStatusCard === "true") return;
      child.remove();
    });

    flat.forEach((entry, index) => {
      const card = ensureCard(cardKey(entry));
      if (root.children[index] !== card) {
        root.insertBefore(card, root.children[index] || null);
      }
      updateCard(card, entry, flat.length, index + 1);
    });

    const statusHtml = aggregateCardHtml(aggregate, flat.length);
    const existingStatus = root.querySelector<HTMLElement>("[data-preview-status-card]");
    if (!statusHtml) {
      existingStatus?.remove();
    } else {
      const template = document.createElement("template");
      template.innerHTML = statusHtml.trim();
      const next = template.content.firstElementChild;
      if (next instanceof HTMLElement) {
        next.dataset.previewStatusCard = "true";
        if (existingStatus) existingStatus.replaceWith(next);
        else root.append(next);
      }
    }
    window.requestAnimationFrame(syncOrientation);
  }

  function handleClick(event: Event): void {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    if (target.closest("[data-download-output-url]")) return;
    const collectButton = target.closest("[data-collect-input-url]") as HTMLElement | null;
    if (collectButton && options.onStageOutput) {
      options.onStageOutput(collectButton.dataset.collectInputUrl || "", collectButton.dataset.collectOutputName || "");
      return;
    }
    const image = target.closest("[data-lightbox-url]") as HTMLImageElement | null;
    if (!image) return;
    const images = [...root.querySelectorAll<HTMLImageElement>("[data-lightbox-url]")];
    const urls = images
      .map((item) => item.dataset.lightboxUrl || item.currentSrc || item.src)
      .filter((url): url is string => Boolean(url));
    const currentUrl = image.dataset.lightboxUrl || image.currentSrc || image.src;
    if (!currentUrl) return;
    window.openLightbox?.(currentUrl, urls, Math.max(0, images.indexOf(image)), {});
  }

  root.addEventListener("click", handleClick);
  const relocalize = () => render();
  document.addEventListener(LOCALE_CHANGE_EVENT, relocalize);

  return {
    update(nextTasks: ResultsGridTask[]): void {
      tasks = Array.isArray(nextTasks) ? nextTasks : [];
      render();
    },
    destroy(): void {
      destroyed = true;
      root.removeEventListener("click", handleClick);
      document.removeEventListener(LOCALE_CHANGE_EVENT, relocalize);
      root.innerHTML = "";
    },
  };
}
