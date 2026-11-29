// Batch cartesian state slice: owns the mutation surface for the batch
// orchestration fields of WebUIState (style/template gallery selections and
// submission bookkeeping). Mutation functions live beside the data contract;
// readers may read the fields off WebUIState directly, matching the
// task-list-state / notification-state pattern. Batch group progress is a
// concern of the unified history page; this slice only keeps the lightweight
// selection/submission state of the batch orchestration page.

export interface BatchTaskEntry {
  task_id: string;
  batch_index: number | null;
  status: string;
  reference_asset_id: string | null;
  template_asset_id: string | null;
}

export interface BatchGroupStatus {
  batch_id: string;
  total: number;
  completed: number;
  failed: number;
  running: number;
  queued: number;
  status: string;
  status_counts: Record<string, number>;
  tasks: BatchTaskEntry[];
  retryable_failed_tasks: Array<{ task_id: string; batch_index: number | null }>;
}

export interface BatchCartesianStateSlice {
  batchStyleIds: string[];
  batchTemplateIds: string[];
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

export function clearBatchSelection(state: BatchCartesianStateSlice, side?: "style" | "template"): void {
  if (!side || side === "style") state.batchStyleIds = [];
  if (!side || side === "template") state.batchTemplateIds = [];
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
