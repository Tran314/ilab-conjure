import { historyCardTagsHtml, historyFavoriteButtonHtml } from "./history-organization";
import { escapeHtml, facetDisplayValue, formatDate, formatHistorySizeLabel, historyTaskAccessibleLabel, historyTaskGeneratedCount, historyTaskSourceLabel, historyTaskStackDepth, historyTaskStackLayers, historyThumbnailRatioStyle, historyThumbnailUrl } from "./history-presentation";
import type { HistoryTask } from "./history-types";
import { formatTranslation, translate } from "./i18n";
import { historyEmptyImageLabel } from "./history-thumbnail-state";

export function historyTaskCardHtml(task: HistoryTask, selection: { selectedTaskIds: ReadonlySet<string>; selectedTaskId: string }): string {
  const taskId = escapeHtml(task.task_id);
  const thumbnailUrl = historyThumbnailUrl(task);
  const ratioStyle = historyThumbnailRatioStyle(task);
  const imageCount = historyTaskGeneratedCount(task);
  const stackDepth = historyTaskStackDepth(imageCount);
  const stackLayers = historyTaskStackLayers(stackDepth);
  const thumb = thumbnailUrl
    ? `<img data-history-thumbnail class="transparency-grid" src="${escapeHtml(thumbnailUrl)}" alt="" loading="lazy" decoding="async" draggable="false">`
    : "";
  const counts = `${task.generated_count || 0}/${task.total_count || 0}`;
  const batchBadge = task.batch_id
    ? `<span class="history-batch-badge" data-history-batch-id="${escapeHtml(task.batch_id)}" title="${escapeHtml(formatTranslation("history.batchBadgeTitle", { batch: task.batch_id }))}">${escapeHtml(translate("history.batchBadge"))}${task.batch_size && Number.isInteger(task.batch_index) ? ` ${task.batch_index + 1}/${task.batch_size}` : ""}</span>`
    : "";
  const selected = selection.selectedTaskIds.has(task.task_id)
    || selection.selectedTaskId === task.task_id;
  const active = selection.selectedTaskId === task.task_id;
  const accessibleLabel = historyTaskAccessibleLabel(task);
  const source = historyTaskSourceLabel(task);
  const promptMode = facetDisplayValue("prompt_mode", task.prompt_mode || "");
  const quality = facetDisplayValue("quality", task.quality || "");
  const favoriteButton = historyFavoriteButtonHtml(
    task.task_id,
    Boolean(task.favorite),
    escapeHtml,
    translate(
      task.favorite
        ? "history.unfavoriteTask"
        : "history.favoriteTask",
    ),
  );
  const tagChips = historyCardTagsHtml(
    Array.isArray(task.tags) ? task.tags : [],
    escapeHtml,
  );
  const metaItems = [
    { kind: "date", value: formatDate(task.created_at) },
    { kind: "status", value: task.cancelled_at ? translate("queue.runningCancelled") : task.status },
    { kind: "size", value: formatHistorySizeLabel(task.size && task.size !== "auto" ? task.size : task.ratio || "") },
    { kind: "prompt-mode", value: promptMode },
    { kind: "quality", value: quality },
    { kind: "source", value: source },
    { kind: "count", value: counts },
  ].filter((item) => item.value);
  return `
    <article
      class="history-task-card${active ? " active" : ""}${selected ? " selected" : ""}"
      data-history-task-card-id="${taskId}"
      data-history-created-at="${escapeHtml(task.created_at)}"
      data-history-image-count="${String(imageCount)}"
      data-history-stack-depth="${String(stackDepth)}"
      role="listitem"
      aria-current="${active ? "true" : "false"}"
      ${ratioStyle}
    >
      ${favoriteButton}
      ${batchBadge}
      <button class="history-task-open" type="button" data-history-task-id="${taskId}" aria-label="${escapeHtml(accessibleLabel)}" aria-pressed="${selected ? "true" : "false"}">
        <span class="history-task-thumb">
          ${stackLayers}
          <span class="history-task-thumb-frame" data-media-state="${thumbnailUrl ? "loading" : "empty"}">
            <span class="history-task-media-state">
              <span data-history-media-label>${escapeHtml(thumbnailUrl ? translate("history.media.loading") : historyEmptyImageLabel(task))}</span>
              <small>${escapeHtml(translate("history.media.details"))}</small>
            </span>
            ${thumb}
          </span>
        </span>
        <span class="history-task-copy">
          <span class="history-task-title">${escapeHtml(task.prompt_preview || task.mode || task.task_id)}</span>
          ${tagChips}
          <span class="history-task-meta">
            ${metaItems.map((item) => `<span data-history-meta-kind="${escapeHtml(item.kind)}">${escapeHtml(item.value)}</span>`).join("")}
          </span>
        </span>
      </button>
    </article>
  `;
}
