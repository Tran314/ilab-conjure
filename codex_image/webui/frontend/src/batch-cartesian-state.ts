// Batch cartesian state slice: owns the mutation surface for the batch
// orchestration fields of WebUIState (style/template gallery selections and
// submission bookkeeping). Mutation functions live beside the data contract;
// readers may read the fields off WebUIState directly, matching the
// task-list-state / notification-state pattern. Batch group progress is a
// concern of the unified history page; this slice only keeps the lightweight
// selection/submission state of the batch orchestration page.
import { formatTranslation } from "./i18n";
import type { TaskOutputRecord } from "./types";

export interface BatchTaskEntry {
  task_id: string;
  batch_index: number | null;
  status: string;
  reference_asset_id: string | null;
  template_asset_id: string | null;
  outputs?: TaskOutputRecord[];
  output_urls?: string[];
  output_url?: string;
  deleted_output_indexes?: number[];
}

export interface BatchGroupStatus {
  batch_id: string;
  total: number;
  completed: number;
  failed: number;
  running: number;
  cancelled: number;
  queued: number;
  status: string;
  status_counts: Record<string, number>;
  tasks: BatchTaskEntry[];
  retryable_failed_tasks: Array<{ task_id: string; batch_index: number | null }>;
  superseded_by: string;
}

export type BatchSide = "style" | "template";

// Serializable reference to one selected image on a cartesian side. Uploads
// key by file identity because they have no durable id until submission;
// gallery picks key by their gallery item id.
export interface BatchSourceRef {
  kind: "upload" | "gallery" | "asset";
  key: string;
}

export interface BatchCartesianStateSlice {
  batchStyleIds: string[];
  batchTemplateIds: string[];
  batchStyleSources: BatchSourceRef[];
  batchTemplateSources: BatchSourceRef[];
  batchSubmitting: boolean;
  batchLastBatchId: string | null;
}

export function toggleBatchSelection(
  state: BatchCartesianStateSlice,
  side: "style" | "template",
  itemId: string,
): void {
  const key = side === "style" ? "batchStyleIds" : "batchTemplateIds";
  const current = state[key];
  state[key] = current.includes(itemId)
    ? current.filter((id) => id !== itemId)
    : [...current, itemId];
}

export function clearBatchSelection(state: BatchCartesianStateSlice, side?: BatchSide): void {
  if (!side || side === "style") {
    state.batchStyleIds = [];
    state.batchStyleSources = [];
  }
  if (!side || side === "template") {
    state.batchTemplateIds = [];
    state.batchTemplateSources = [];
  }
}

export function setBatchSideSources(
  state: BatchCartesianStateSlice,
  side: BatchSide,
  sources: BatchSourceRef[],
): void {
  if (side === "style") {
    state.batchStyleSources = sources.slice();
    state.batchStyleIds = sources.map((source) => source.key);
    return;
  }
  state.batchTemplateSources = sources.slice();
  state.batchTemplateIds = sources.map((source) => source.key);
}

export function batchCombinationCount(state: BatchCartesianStateSlice): number {
  return state.batchStyleIds.length * state.batchTemplateIds.length;
}

export function setBatchSubmitting(state: BatchCartesianStateSlice, submitting: boolean): void {
  state.batchSubmitting = submitting;
}

export function batchGroupTerminal(status: BatchGroupStatus | null): boolean {
  if (!status) return false;
  return status.running === 0 && status.queued === 0 && status.total > 0;
}

export function batchProgressText(status: BatchGroupStatus): string {
  const { completed, failed, total } = status;
  const progress = formatTranslation("batch.progress", { completed, failed, total });
  return status.cancelled
    ? `${progress} · ${formatTranslation("batch.cancelledCount", { count: status.cancelled })}`
    : progress;
}

export function batchTerminalText(status: BatchGroupStatus): string {
  const { failed, total } = status;
  return failed
    ? formatTranslation("batch.finishedWithFailures", { failed, total })
    : formatTranslation("batch.finished", { total });
}
