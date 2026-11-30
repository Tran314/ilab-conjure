import { translate, LOCALE_CHANGE_EVENT } from "./i18n";
import { escapeHtml } from "./webui-utils";

export interface ResultsGridTask {
  task_id: string;
  status: string;
  outputs?: Array<Record<string, unknown>>;
  output_urls?: string[];
  output_url?: string;
  deleted_output_indexes?: number[];
}

export interface CreateResultsGridOptions {
  root: HTMLElement;
  // Optional overlay action: stage an output image as a reference input.
  // The batch page wires this into its uploader instances.
  onStageOutput?: (url: string, name: string) => void;
}

export interface ResultsGridHandle {
  update(tasks: ResultsGridTask[]): number;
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
  const match = /(?:\/outputs\/(\d+)\/image\b|-image-(\d+)(?=\.[a-z0-9]+(?:[?#].*)?$|$))/i.exec(String(url || ""));
  return positiveInt(match?.[1] || match?.[2]);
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

function taskOutputUrls(task: ResultsGridTask): Array<{ index: number; url: string }> {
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
    .map(([index, url]) => ({ index, url }));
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

  function createCard(key: string): HTMLElement {
    const card = document.createElement("div");
    card.className = "preview-card";
    card.setAttribute("data-preview-card-key", key);
    const downloadLabel = translate("preview.download");
    const downloadImageLabel = translate("preview.downloadImage");
    const stageLabel = translate("preview.stage");
    const stageReferenceLabel = translate("preview.stageReference");
    card.innerHTML = `
      <span class="preview-index hidden"></span>
      <button class="batch-result-preview" type="button" data-lightbox-url=""><img alt="" loading="lazy" /></button>
      <div class="preview-overlay">
        <div class="prompt-action-row">
          ${options.onStageOutput ? `<button type="button" class="collect-input-btn" data-collect-input-url="" aria-label="${escapeHtml(stageReferenceLabel)}" title="${escapeHtml(stageReferenceLabel)}">${escapeHtml(stageLabel)}</button>` : ""}
          <a class="preview-download-link" href="#" download="" data-download-output-url="" title="${escapeHtml(downloadImageLabel)}" aria-label="${escapeHtml(downloadImageLabel)}">${escapeHtml(downloadLabel)}</a>
        </div>
      </div>
    `;
    return card;
  }

  function render(): number {
    const existing = new Map([...root.querySelectorAll<HTMLElement>("[data-preview-card-key]")]
      .map((card) => [card.dataset.previewCardKey!, card]));
    const entries = tasks.flatMap((task) => taskOutputUrls(task).map(({ index, url }) => ({ task, index, url })));
    root.classList.toggle("multi-output", entries.length > 1);
    if (!entries.length) {
      root.innerHTML = `<div class="empty-preview">${escapeHtml(translate("preview.empty"))}</div>`;
      return 0;
    }
    root.querySelector(".empty-preview")?.remove();
    for (const [position, { task, index, url }] of entries.entries()) {
      const key = `${task.task_id}-slot-${index}`;
      const card = existing.get(key) || createCard(key);
      existing.delete(key);
      if (root.children[position] !== card) root.insertBefore(card, root.children[position] || null);
      const output = task.outputs?.find((record) => record?.url === url);
      const preview = card.querySelector<HTMLButtonElement>("[data-lightbox-url]")!;
      const image = preview.querySelector("img")!;
      const thumbnail = String(output?.thumbnail_url || url);
      if (image.getAttribute("src") !== thumbnail) image.src = thumbnail;
      preview.dataset.lightboxUrl = url;
      const count = entries.length > 1 ? `${position + 1} / ${entries.length}` : "";
      preview.setAttribute("aria-label", [translate("history.openPreview"), count].filter(Boolean).join(" · "));
      const label = card.querySelector<HTMLElement>(".preview-index")!;
      if (label.textContent !== count) label.textContent = count;
      label.classList.toggle("hidden", !count);

      const downloadName = outputFilenameFromUrl(output?.file || (url.endsWith("/image") ? "" : url))
        || `${safeDownloadStem(task.task_id)}-image-${index}.png`;
      const downloadLink = card.querySelector<HTMLAnchorElement>("[data-download-output-url]")!;
      downloadLink.href = url;
      downloadLink.download = downloadName;
      const collectButton = card.querySelector<HTMLElement>("[data-collect-input-url]");
      if (collectButton) {
        collectButton.dataset.collectInputUrl = url;
        collectButton.dataset.collectOutputName = downloadName;
      }
    }
    for (const card of existing.values()) card.remove();
    return entries.length;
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
    const preview = target.closest<HTMLButtonElement>("[data-lightbox-url]");
    const currentUrl = preview?.dataset.lightboxUrl;
    if (!currentUrl) return;
    const urls = [...root.querySelectorAll<HTMLButtonElement>("[data-lightbox-url]")]
      .map((button) => button.dataset.lightboxUrl || "");
    window.openLightbox?.(currentUrl, urls);
  }

  root.addEventListener("click", handleClick);
  const relocalize = () => render();
  document.addEventListener(LOCALE_CHANGE_EVENT, relocalize);

  return {
    update(nextTasks: ResultsGridTask[]): number {
      tasks = nextTasks;
      return render();
    },
  };
}
