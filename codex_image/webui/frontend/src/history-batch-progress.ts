// Inline batch group progress inside the unified history page: when the
// batch_id filter is active, a compact banner above the results shows the
// aggregated x/y progress polled from GET /api/batch/<id> and exposes the
// failed-combination retry entry. No standalone tracker — this banner only
// exists within the batch-filtered history view.
import { batchGroupTerminal, type BatchGroupStatus } from "./batch-cartesian-state";
import { escapeHtml } from "./webui-utils";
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
  let disposed = false;
  let status: BatchGroupStatus | null = null;

  function stopPolling(): void {
    if (timerId !== null) {
      window.clearTimeout(timerId);
      timerId = null;
    }
  }

  function removeBanner(): void {
    banner?.remove();
    banner = null;
  }

  function ensureBanner(): HTMLElement | null {
    if (banner) return banner;
    const reference = options.insertBefore ?? null;
    if (!reference?.parentElement) return null;
    banner = document.createElement("div");
    banner.className = "history-batch-progress hidden";
    banner.setAttribute("role", "status");
    banner.setAttribute("aria-live", "polite");
    reference.parentElement.insertBefore(banner, reference);
    return banner;
  }

  function render(): void {
    const host = ensureBanner();
    if (!host) return;
    const batchId = options.batchId();
    if (!batchId) {
      removeBanner();
      return;
    }
    host.classList.remove("hidden");
    const progressText = status
      ? formatTranslation("batch.progress", {
        completed: status.completed,
        failed: status.failed,
        total: status.total,
      })
      : translate("batch.loading");
    const supersededBy = String(status?.superseded_by || "");
    const retryable = Boolean(
      status
      && !supersededBy
      && batchGroupTerminal(status)
      && status.retryable_failed_tasks.length,
    );
    const batchRetryable = Boolean(
      status
      && !supersededBy
      && batchGroupTerminal(status)
      && status.failed,
    );
    const terminal = status && batchGroupTerminal(status);
    const terminalText = supersededBy
      ? formatTranslation("batch.superseded", { batch_id: supersededBy })
      : !terminal ? ""
        : status?.failed
          ? formatTranslation("batch.finishedWithFailures", { failed: status.failed, total: status.total })
          : formatTranslation("batch.finished", { total: status?.total ?? 0 });
    host.innerHTML = `
      <span class="history-batch-progress-label">${escapeHtml(translate("history.batchBadge"))}</span>
      <code class="history-batch-progress-id">${escapeHtml(batchId)}</code>
      <span class="history-batch-progress-value">${escapeHtml(progressText)}</span>
      ${terminalText ? `<span class="history-batch-progress-done">${escapeHtml(terminalText)}</span>` : ""}
      ${supersededBy ? `<a class="ghost-button text-sm" href="/history?batch_id=${encodeURIComponent(supersededBy)}">${escapeHtml(translate("batch.viewReplacement"))}</a>` : ""}
      ${retryable ? `<button class="ghost-button text-sm" type="button" data-history-batch-retry>${escapeHtml(translate("batch.retryFailed"))}</button>` : ""}
      ${batchRetryable ? `<button class="ghost-button text-sm" type="button" data-history-batch-retry-group>${escapeHtml(translate("batch.retryGroup"))}</button>` : ""}
    `;
    host.querySelector<HTMLElement>("[data-history-batch-retry]")?.addEventListener("click", () => {
      void retryFailed(batchId);
    });
    host.querySelector<HTMLElement>("[data-history-batch-retry-group]")?.addEventListener("click", () => {
      void retryBatchGroup(batchId);
    });
  }

  async function retryBatchGroup(batchId: string): Promise<void> {
    try {
      const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}/retry-batch`, { method: "POST" });
      if (!response.ok) throw new Error(`retry-batch ${response.status}`);
      const data = await response.json();
      const nextId = String(data?.batch_id || "");
      if (nextId) {
        window.location.href = `/history?batch_id=${encodeURIComponent(nextId)}`;
        return;
      }
      stopPolling();
      status = null;
      render();
      void poll();
    } catch {
      // The next poll re-renders the retry affordance; nothing else to do here.
    }
  }

  async function poll(): Promise<void> {
    const batchId = options.batchId();
    if (!batchId || disposed) return;
    try {
      const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}`);
      if (response.status === 404) {
        stopPolling();
        return;
      }
      if (!response.ok) throw new Error(`batch status ${response.status}`);
      status = await response.json() as BatchGroupStatus;
      render();
      if (batchGroupTerminal(status)) {
        stopPolling();
        options.onSettled?.();
        return;
      }
    } catch {
      // Transient poll failure: keep polling; the banner just shows the last
      // known state.
    }
    if (!disposed) {
      timerId = window.setTimeout(() => void poll(), POLL_INTERVAL_MS);
    }
  }

  async function retryFailed(batchId: string): Promise<void> {
    try {
      const response = await fetch(`/api/batch/${encodeURIComponent(batchId)}/retry-failed`, { method: "POST" });
      if (!response.ok) throw new Error(`retry ${response.status}`);
      stopPolling();
      status = null;
      render();
      void poll();
    } catch {
      // The next poll re-renders the retry affordance; nothing else to do here.
    }
  }

  return {
    sync() {
      const batchId = options.batchId();
      if (!batchId) {
        stopPolling();
        status = null;
        removeBanner();
        return;
      }
      render();
      if (timerId === null && !(status && batchGroupTerminal(status))) {
        void poll();
      }
    },
    dispose() {
      disposed = true;
      stopPolling();
      removeBanner();
    },
  };
}
