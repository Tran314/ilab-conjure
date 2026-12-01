import type { BatchTaskEntry } from "./batch-cartesian-state";
import { closeHistoryLightbox, openHistoryLightbox, syncHistoryLightboxUrls } from "./history-lightbox";
import { translate, LOCALE_CHANGE_EVENT } from "./i18n";
import { lightboxActionForKey } from "./lightbox-controls";
import { createPreviewOutputCard, outputFilenameFromUrl, safeDownloadStem, updatePreviewOutputActions } from "./preview-output-card";
import { taskOutputIndex, taskOutputUrls } from "./task-derived";

const SELECTION_STORAGE_KEY = "codex-image-batch-viewed-output";

interface BatchOutput {
  key: string;
  url: string;
  index: number;
  name: string;
}

export interface BatchResultViewer {
  update(batchId: string | null, tasks: BatchTaskEntry[]): number;
}

function restoreSelection(batchId: string | null): string {
  try {
    const saved = JSON.parse(localStorage.getItem(SELECTION_STORAGE_KEY) || "null");
    return saved?.batchId === batchId && typeof saved.key === "string" ? saved.key : "";
  } catch { return ""; }
}

function rememberSelection(batchId: string, key: string): void {
  try { localStorage.setItem(SELECTION_STORAGE_KEY, JSON.stringify({ batchId, key })); }
  catch { /* Selection remains available while this page is open. */ }
}

function batchOutputs(tasks: BatchTaskEntry[]): BatchOutput[] {
  return tasks.flatMap(task => taskOutputUrls(task).map((url: string, position: number) => {
    const index = taskOutputIndex(task, url, position);
    const output = task.outputs?.find(record => record.url === url);
    const name = outputFilenameFromUrl(output?.file || (url.endsWith("/image") ? "" : url))
      || `${safeDownloadStem(task.task_id)}-image-${index}.png`;
    return { key: JSON.stringify([task.task_id, output?.file || url]), url, index, name };
  }));
}

export function createBatchResultViewer(root: HTMLElement, onStageOutput: (url: string, name: string) => void): BatchResultViewer {
  const card = createPreviewOutputCard("batch-current");
  const image = card.querySelector("img")!;
  image.removeAttribute("data-lightbox-url");
  const open = document.createElement("button");
  open.className = "batch-result-preview";
  open.type = "button";
  image.before(open);
  open.append(image);
  card.querySelector("[data-add-input-url]")?.remove();
  card.querySelector("[data-prompt-popover-index]")?.remove();
  const stage = card.querySelector<HTMLButtonElement>("[data-collect-input-url]")!;

  const navigation = document.createElement("div");
  navigation.className = "batch-result-navigation";
  const previous = document.createElement("button");
  const next = document.createElement("button");
  for (const button of [previous, next]) {
    button.type = "button";
    button.className = "ghost-button icon-button";
  }
  previous.textContent = "‹";
  next.textContent = "›";
  previous.setAttribute("data-batch-result-previous", "");
  next.setAttribute("data-batch-result-next", "");
  const counter = document.createElement("span");
  counter.setAttribute("aria-live", "polite");
  navigation.append(previous, counter, next);
  const empty = document.createElement("div");
  empty.className = "empty-preview";
  root.replaceChildren(card, navigation, empty);

  let batchId: string | null = null;
  let entries: BatchOutput[] = [];
  let currentKey = "";
  let currentIndex = 0;
  let modalOpen = false;

  function render(): void {
    const entry = entries[currentIndex];
    card.hidden = !entry;
    navigation.hidden = entries.length < 2;
    empty.hidden = Boolean(entry);
    if (!entry) {
      image.removeAttribute("src");
      return;
    }
    if (!modalOpen && image.getAttribute("src") !== entry.url) image.src = entry.url;
    open.dataset.lightboxUrl = entry.url;
    const count = `${currentIndex + 1} / ${entries.length}`;
    open.setAttribute("aria-label", `${translate("history.openPreview")} · ${count}`);
    if (counter.textContent !== count) counter.textContent = count;
    previous.setAttribute("aria-disabled", String(currentIndex === 0));
    next.setAttribute("aria-disabled", String(currentIndex === entries.length - 1));
    updatePreviewOutputActions(card, entry.url, entry.name, entry.index);
  }

  function relocalize(): void {
    previous.setAttribute("aria-label", translate("lightbox.previous"));
    next.setAttribute("aria-label", translate("lightbox.next"));
    empty.textContent = translate("preview.empty");
    render();
  }

  function select(index: number): void {
    currentIndex = Math.max(0, Math.min(index, entries.length - 1));
    const key = entries[currentIndex]?.key;
    if (key && key !== currentKey) {
      currentKey = key;
      if (batchId) rememberSelection(batchId, key);
    }
    render();
  }

  previous.addEventListener("click", () => select(currentIndex - 1));
  next.addEventListener("click", () => select(currentIndex + 1));
  root.addEventListener("keydown", event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || entries.length < 2) return;
    const action = lightboxActionForKey(event.key);
    if (action !== "previous-image" && action !== "next-image") return;
    event.preventDefault();
    select(currentIndex + (action === "previous-image" ? -1 : 1));
  });
  open.addEventListener("click", () => {
    modalOpen = true;
    openHistoryLightbox(entries.map(entry => entry.url), currentIndex, {
      onImageChange: url => {
        const index = entries.findIndex(entry => entry.url === url);
        if (index >= 0) select(index);
      },
      onClose: () => {
        modalOpen = false;
        render();
        if (!card.hidden) open.focus({ preventScroll: true });
      },
    });
  });
  stage.addEventListener("click", () => {
    const entry = entries[currentIndex];
    if (entry) onStageOutput(entry.url, entry.name);
  });
  document.addEventListener(LOCALE_CHANGE_EVENT, relocalize);
  relocalize();

  return {
    update(nextBatchId: string | null, tasks: BatchTaskEntry[]): number {
      const oldKey = currentKey;
      const oldUrls = entries.map(entry => entry.url);
      if (nextBatchId !== batchId) {
        batchId = nextBatchId;
        currentKey = restoreSelection(batchId);
        currentIndex = 0;
      }
      entries = batchOutputs(tasks);
      const retainedIndex = entries.findIndex(entry => entry.key === currentKey);
      if (modalOpen && (retainedIndex < 0 || currentKey !== oldKey)) closeHistoryLightbox();
      select(retainedIndex < 0 ? currentIndex : retainedIndex);
      if (modalOpen && (oldUrls.length !== entries.length || entries.some((entry, index) => entry.url !== oldUrls[index]))) {
        syncHistoryLightboxUrls(entries.map(entry => entry.url));
      }
      return entries.length;
    },
  };
}
