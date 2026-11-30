import { batchGroupTerminal, batchProgressText, batchTerminalText, type BatchGroupStatus } from "./batch-cartesian-state";
import { formatTranslation, translate } from "./i18n";

const POLL_INTERVAL_MS = 2500;

export type HistoryBatchProgressController = {
  sync(): void;
  dispose(): void;
};

export function createHistoryBatchProgressController(options: {
  batchId(): string;
  onSettled?: () => void;
  insertBefore?: HTMLElement | null;
}): HistoryBatchProgressController {
  let banner: HTMLElement | null = null;
  let timerId: number | null = null;
  let currentId = "";
  let status: BatchGroupStatus | null = null;
  let pollRequest: AbortController | null = null;
  let pending = false;
  let feedback = "";

  function stopPolling(): void {
    if (timerId !== null) window.clearTimeout(timerId);
    timerId = null;
    pollRequest?.abort();
    pollRequest = null;
  }

  function reset(): void {
    stopPolling();
    status = null;
    pending = false;
    feedback = "";
    banner?.remove();
    banner = null;
  }

  function ensureBanner(): HTMLElement | null {
    if (banner) return banner;
    const reference = options.insertBefore;
    if (!reference?.parentElement) return null;
    banner = document.createElement("div");
    banner.className = "history-batch-progress";
    banner.innerHTML = `
      <span class="history-batch-progress-label"></span>
      <code class="history-batch-progress-id"></code>
      <span class="history-batch-progress-value" role="status" aria-atomic="true"></span>
      <a class="ghost-button text-sm" data-history-batch-preview></a>
      <a class="ghost-button text-sm" data-history-batch-replacement hidden></a>
      <button class="ghost-button text-sm" type="button" data-history-batch-retry hidden></button>
      <button class="ghost-button text-sm" type="button" data-history-batch-retry-group hidden></button>
      <span class="history-batch-progress-feedback" role="status" aria-atomic="true"></span>
    `;
    banner.querySelector<HTMLButtonElement>("[data-history-batch-retry]")!.onclick = (event) => {
      void retry("retry-failed", event.currentTarget as HTMLButtonElement);
    };
    banner.querySelector<HTMLButtonElement>("[data-history-batch-retry-group]")!.onclick = (event) => {
      void retry("retry-batch", event.currentTarget as HTMLButtonElement);
    };
    reference.parentElement.insertBefore(banner, reference);
    return banner;
  }

  function render(): void {
    const host = ensureBanner();
    if (!host) return;
    const writeText = (selector: string, text: string) => {
      const element = host.querySelector(selector)!;
      if (element.textContent !== text) element.textContent = text;
    };
    const supersededBy = status?.superseded_by || "";
    const terminal = status && batchGroupTerminal(status) ? status : null;
    const terminalText = supersededBy
      ? formatTranslation("batch.superseded", { batch_id: supersededBy })
      : terminal ? batchTerminalText(terminal) : "";
    const progressText = status ? batchProgressText(status) : translate("batch.loading");
    writeText(".history-batch-progress-label", translate("history.batchBadge"));
    writeText(".history-batch-progress-id", currentId);
    writeText(".history-batch-progress-value", [progressText, terminalText].filter(Boolean).join(" · "));
    writeText(".history-batch-progress-feedback", pending ? translate("batch.retrying") : feedback);

    const preview = host.querySelector<HTMLAnchorElement>("[data-history-batch-preview]")!;
    preview.href = `/batch?batch_id=${encodeURIComponent(currentId)}`;
    preview.textContent = translate("preview.title");
    const replacement = host.querySelector<HTMLAnchorElement>("[data-history-batch-replacement]")!;
    replacement.hidden = !supersededBy;
    replacement.href = `/history?batch_id=${encodeURIComponent(supersededBy)}`;
    replacement.textContent = translate("batch.viewReplacement");
    const failed = host.querySelector<HTMLButtonElement>("[data-history-batch-retry]")!;
    const whole = host.querySelector<HTMLButtonElement>("[data-history-batch-retry-group]")!;
    failed.hidden = !terminal?.retryable_failed_tasks.length || Boolean(supersededBy);
    whole.hidden = !terminal?.failed || Boolean(supersededBy);
    failed.disabled = whole.disabled = pending;
    writeText("[data-history-batch-retry]", translate("batch.retryFailed"));
    writeText("[data-history-batch-retry-group]", translate("batch.retryGroup"));
  }

  async function poll(): Promise<void> {
    const batchId = currentId;
    if (!batchId || pollRequest) return;
    const request = new AbortController();
    pollRequest = request;
    try {
      const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}`, { signal: request.signal });
      if (request.signal.aborted || response.status === 404) return;
      if (response.ok) {
        const next = await response.json() as BatchGroupStatus;
        if (request.signal.aborted) return;
        status = next;
        render();
        if (batchGroupTerminal(next)) {
          options.onSettled?.();
          return;
        }
      }
    } catch {
      // Leave the last known progress visible during a transient connection error.
    } finally {
      if (pollRequest === request) pollRequest = null;
    }
    if (!request.signal.aborted) {
      timerId = window.setTimeout(() => {
        timerId = null;
        void poll();
      }, POLL_INTERVAL_MS);
    }
  }

  async function retry(action: "retry-batch" | "retry-failed", trigger: HTMLButtonElement): Promise<void> {
    if (pending) return;
    const batchId = currentId;
    const requestBanner = banner;
    const isCurrent = () => requestBanner === banner;
    pending = true;
    feedback = "";
    render();
    let navigating = false;
    try {
      const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}/${action}`, { method: "POST" });
      const data = await response.json().catch(() => null);
      if (!isCurrent()) return;
      if (!response.ok) {
        const detail = typeof data?.detail === "string" ? data.detail : data?.detail?.message;
        throw new Error(detail || `HTTP ${response.status}`);
      }
      if (action === "retry-batch") {
        if (!data?.batch_id) throw new Error(translate("batch.retryRequestFailed"));
        window.location.assign(`/history?batch_id=${encodeURIComponent(data.batch_id)}`);
        navigating = true;
      } else {
        stopPolling();
        await poll();
      }
    } catch (error) {
      if (isCurrent()) {
        const reason = error instanceof Error ? error.message : "";
        feedback = [translate("batch.retryRequestFailed"), reason].filter(Boolean).join(" · ");
      }
    } finally {
      if (isCurrent() && !navigating) {
        pending = false;
        render();
        if (!trigger.hidden && document.activeElement === document.body) trigger.focus({ preventScroll: true });
      }
    }
  }

  return {
    sync() {
      const batchId = options.batchId();
      if (batchId === currentId) return;
      reset();
      currentId = batchId;
      if (batchId) {
        render();
        void poll();
      }
    },
    dispose() {
      reset();
      currentId = "";
    },
  };
}
