// Batch cartesian state slice: owns the mutation surface for the batch
// orchestration fields of WebUIState (style/template gallery selections,
// the tracked batch group, and submission bookkeeping). Mutation functions
// live beside the data contract; readers may read the fields off WebUIState
// directly, matching the task-list-state / notification-state pattern.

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
  batchPanelOpen: boolean;
  batchStyleIds: string[];
  batchTemplateIds: string[];
  batchSubmitting: boolean;
  batchActiveBatchId: string | null;
  batchActiveStatus: BatchGroupStatus | null;
  batchPollTimerId: number | null;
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

export function setBatchPanelOpen(state: BatchCartesianStateSlice, open: boolean): void {
  state.batchPanelOpen = open;
  if (!open) {
    stopBatchPolling(state);
  }
}

export function setBatchSubmitting(state: BatchCartesianStateSlice, submitting: boolean): void {
  state.batchSubmitting = submitting;
}

export function trackBatchGroup(state: BatchCartesianStateSlice, batchId: string): void {
  state.batchActiveBatchId = batchId;
  state.batchActiveStatus = null;
}

export function applyBatchStatus(state: BatchCartesianStateSlice, status: BatchGroupStatus): void {
  state.batchActiveStatus = status;
}

export function batchGroupTerminal(status: BatchGroupStatus | null): boolean {
  if (!status) return false;
  return status.running === 0 && status.queued === 0 && status.total > 0;
}

export function startBatchPolling(state: BatchCartesianStateSlice, timerId: number): void {
  stopBatchPolling(state);
  state.batchPollTimerId = timerId;
}

export function stopBatchPolling(state: BatchCartesianStateSlice): void {
  if (state.batchPollTimerId !== null) {
    window.clearTimeout(state.batchPollTimerId);
    state.batchPollTimerId = null;
  }
}
