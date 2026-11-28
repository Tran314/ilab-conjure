// Task-list state slice: owns the mutation surface for the task-list fields
// of WebUIState (tasks, queue, selection, sidebar groups, search results,
// history reveal, batch selection, preview binding, run feedback).
// Mutation functions live beside the data contract; readers may still read
// the fields off WebUIState directly until later slices finish.
import type { QueueState, WebUITask } from "./types";

export interface HistoryTaskRevealState {
  taskId: string;
  task: WebUITask;
  kind: "group" | "transient";
  groupKey: "today" | "yesterday" | "last7" | "current";
  ready: boolean;
  groupTasks: WebUITask[];
  loadedCount: number;
}

export interface BatchSelectionDragState {
  pointerId: number;
  startX: number;
  startY: number;
  currentX: number;
  currentY: number;
  active: boolean;
  originSelectedTaskIds: string[];
  marquee: HTMLElement | null;
}

export interface TaskListStateSlice {
  tasks: WebUITask[];
  tasksRenderKey: string | null;
  tasksRequestSeq: number;
  selectedTaskId: string | null;
  pendingTaskId: string | null;
  queue: QueueState;
  queueRenderKey: string | null;
  queueRequestSeq: number;
  queueDispatchSyncTimerId: number | null;
  queueDragTaskId: string | null;
  realtimeSource: EventSource | null;
  realtimeSnapshotNeedsArchiveMigration: boolean;
  activeTaskGroupCollapsed: boolean;
  expandedTaskGroupKey: string | null;
  expandedTaskGroupAnimationPending: boolean;
  historyTaskReveal: HistoryTaskRevealState | null;
  historyTaskRevealSeq: number;
  latestTaskNoticeCount: number;
  latestTaskKeepAtTop: boolean;
  latestTaskKeepAtTopExpiresAt: number;
  taskSearchQuery: string;
  taskSearchHistoryResultIds: string[];
  taskSearchHistoryResultQuery: string;
  taskSearchHistoryRequestSeq: number;
  taskSidebarGroupCounts: Record<string, number>;
  taskSidebarGroupLoadedCounts: Record<string, number>;
  taskSidebarGroupLoading: string | null;
  taskSidebarGroupLoadError: string | null;
  batchMode: boolean;
  batchSelectedTaskIds: string[];
  batchSelectionAnchorTaskId: string | null;
  batchSelectionIncludesUnloaded: boolean;
  batchSelectionDrag: BatchSelectionDragState | null;
  suppressTaskClickAfterDrag: boolean;
  previewRenderKey: string | null;
  previewTask: WebUITask | null;
  previewOutputUrls: string[];
  runTimerId: number | null;
  runStartedAt: number | null;
  runFeedbackAction: string | null;
  uiClockTimerId: number | null;
}

// ---- task list collection ------------------------------------------------

/** Replace the full task list (snapshot application). */
export function setTasks(state: TaskListStateSlice, tasks: WebUITask[]): void {
  state.tasks = tasks;
}

/** Prepend a task that is not yet in the list. */
export function unshiftTask(state: TaskListStateSlice, task: WebUITask): void {
  state.tasks.unshift(task);
}

/** Append a task to the end of the list. */
export function pushTask(state: TaskListStateSlice, task: WebUITask): void {
  state.tasks.push(task);
}

/** Replace the task at `index` in place. */
export function replaceTaskAt(state: TaskListStateSlice, index: number, task: WebUITask): void {
  state.tasks.splice(index, 1, task);
}

/** Filter tasks out of the list. */
export function filterTasks(state: TaskListStateSlice, keep: (task: WebUITask) => boolean): void {
  state.tasks = state.tasks.filter(keep);
}

/** Map over the task list, replacing entries. */
export function mapTasks(state: TaskListStateSlice, map: (task: WebUITask, index: number) => WebUITask): void {
  state.tasks = state.tasks.map(map);
}

/** Remove every task whose id is in `taskIds`; returns the removed count. */
export function removeTasksByIds(state: TaskListStateSlice, taskIds: readonly string[]): number {
  const before = state.tasks.length;
  const ids = new Set(taskIds.map(String));
  state.tasks = state.tasks.filter((task) => !ids.has(String(task?.task_id || "")));
  return before - state.tasks.length;
}

/**
 * Upsert a task: prepend when unknown, replace in place when present.
 * Returns false when the existing entry is newer than the update.
 */
export function upsertTask(
  state: TaskListStateSlice,
  task: WebUITask,
  isOlder: (existing: WebUITask, incoming: WebUITask) => boolean,
): "inserted" | "replaced" | "stale" | "invalid" {
  if (!task?.task_id) return "invalid";
  const taskId = String(task.task_id);
  const previousIndex = state.tasks.findIndex((item) => String(item?.task_id) === taskId);
  if (previousIndex === -1) {
    state.tasks.unshift(task);
    return "inserted";
  }
  if (isOlder(state.tasks[previousIndex]!, task)) return "stale";
  state.tasks = state.tasks.map((item, index) => (index === previousIndex ? task : item));
  return "replaced";
}

// ---- selection -----------------------------------------------------------

export function selectTask(state: TaskListStateSlice, taskId: string | null): void {
  state.selectedTaskId = taskId;
}

export function setPendingTaskId(state: TaskListStateSlice, taskId: string | null): void {
  state.pendingTaskId = taskId;
}

/** Selecting a different task invalidates any in-flight history reveal. */
export function invalidateHistoryTaskReveal(state: TaskListStateSlice): void {
  state.historyTaskReveal = null;
  state.historyTaskRevealSeq += 1;
}

export function activateHistoryTaskReveal(state: TaskListStateSlice, reveal: HistoryTaskRevealState): void {
  state.historyTaskReveal = reveal;
}

// ---- render bookkeeping --------------------------------------------------

/** Force the next task-list render to be a full render. */
export function invalidateTasksRenderKey(state: TaskListStateSlice): void {
  state.tasksRenderKey = null;
}

export function bumpTasksRequestSeq(state: TaskListStateSlice): number {
  state.tasksRequestSeq += 1;
  return state.tasksRequestSeq;
}

// ---- queue ---------------------------------------------------------------

export function applyQueueStateToSlice(state: TaskListStateSlice, queue: QueueState): void {
  state.queue = queue;
}

/** Replace the waiting list inside the queue (drag-reorder preview). */
export function reorderWaitingQueueTasks(state: TaskListStateSlice, waiting: QueueState["waiting"]): void {
  state.queue = { ...state.queue, waiting };
}

export function setQueueRenderKey(state: TaskListStateSlice, key: string | null): void {
  state.queueRenderKey = key;
}

export function bumpQueueRequestSeq(state: TaskListStateSlice): number {
  state.queueRequestSeq += 1;
  return state.queueRequestSeq;
}

export function setQueueDispatchSyncTimerId(state: TaskListStateSlice, timerId: number | null): void {
  state.queueDispatchSyncTimerId = timerId;
}

export function setQueueDragTaskId(state: TaskListStateSlice, taskId: string | null): void {
  state.queueDragTaskId = taskId;
}

// ---- realtime connection ---------------------------------------------------

export function setRealtimeSource(state: TaskListStateSlice, source: EventSource | null): void {
  state.realtimeSource = source;
}

export function setRealtimeSnapshotNeedsArchiveMigration(state: TaskListStateSlice, needs: boolean): void {
  state.realtimeSnapshotNeedsArchiveMigration = needs;
}

// ---- sidebar groups --------------------------------------------------------

export function applySidebarGroupSnapshot(
  state: TaskListStateSlice,
  taskGroups: Array<{ key: unknown; count: unknown; tasks?: unknown }>,
): void {
  state.taskSidebarGroupLoadError = null;
  state.taskSidebarGroupCounts = Object.fromEntries(
    taskGroups.map((group) => [String(group?.key || ""), Math.max(0, Number(group?.count || 0))]),
  );
  state.taskSidebarGroupLoadedCounts = Object.fromEntries(
    taskGroups.map((group) => [String(group?.key || ""), Array.isArray(group?.tasks) ? (group.tasks as unknown[]).length : 0]),
  );
}

export function setSidebarGroupLoading(state: TaskListStateSlice, key: string | null): void {
  state.taskSidebarGroupLoading = key;
}

export function setSidebarGroupLoadError(state: TaskListStateSlice, key: string | null): void {
  state.taskSidebarGroupLoadError = key;
}

export function setSidebarGroupCount(state: TaskListStateSlice, key: string, count: number): void {
  state.taskSidebarGroupCounts[key] = count;
}

export function setSidebarGroupLoadedCount(state: TaskListStateSlice, key: string, count: number): void {
  state.taskSidebarGroupLoadedCounts[key] = count;
}

export function toggleActiveTaskGroupCollapsed(state: TaskListStateSlice): boolean {
  state.activeTaskGroupCollapsed = !state.activeTaskGroupCollapsed;
  return state.activeTaskGroupCollapsed;
}

export function setExpandedTaskGroupKeyInState(state: TaskListStateSlice, key: string | null, { animate = false }: { animate?: boolean } = {}): void {
  state.expandedTaskGroupKey = key;
  if (animate) state.expandedTaskGroupAnimationPending = true;
}

export function clearExpandedTaskGroupAnimationPending(state: TaskListStateSlice): void {
  state.expandedTaskGroupAnimationPending = false;
}

// ---- latest-task navigation ------------------------------------------------

export function pinLatestTaskAtTop(state: TaskListStateSlice, expiresAt: number): void {
  state.latestTaskKeepAtTop = true;
  state.latestTaskKeepAtTopExpiresAt = expiresAt;
}

export function releaseLatestTaskTopPin(state: TaskListStateSlice): void {
  state.latestTaskKeepAtTop = false;
  state.latestTaskKeepAtTopExpiresAt = 0;
}

export function setLatestTaskNoticeCount(state: TaskListStateSlice, count: number): void {
  state.latestTaskNoticeCount = count;
}

// ---- search ----------------------------------------------------------------

export function setTaskSearchQuery(state: TaskListStateSlice, query: string): void {
  state.taskSearchQuery = query;
}

export function applyTaskSearchHistoryResults(
  state: TaskListStateSlice,
  tasks: WebUITask[],
  resultIds: string[],
  query: string,
): void {
  state.tasks = tasks;
  state.taskSearchHistoryResultIds = resultIds;
  state.taskSearchHistoryResultQuery = query;
  state.tasksRenderKey = null;
}

export function clearTaskSearchHistoryResultsInState(state: TaskListStateSlice, keep: (task: WebUITask) => boolean): void {
  const previousResultIds = new Set((state.taskSearchHistoryResultIds || []).map(String));
  if (!previousResultIds.size) return;
  state.tasks = state.tasks.filter((task) => {
    const taskId = String(task?.task_id || "");
    return !previousResultIds.has(taskId) || keep(task);
  });
  state.taskSearchHistoryResultIds = [];
  state.taskSearchHistoryResultQuery = "";
  state.tasksRenderKey = null;
}

// ---- batch selection ---------------------------------------------------------

export function setBatchMode(state: TaskListStateSlice, enabled: boolean): void {
  state.batchMode = enabled;
}

export function clearBatchSelection(state: TaskListStateSlice): void {
  state.batchSelectedTaskIds = [];
  state.batchSelectionAnchorTaskId = null;
  state.batchSelectionIncludesUnloaded = false;
}

export function resetBatchMode(state: TaskListStateSlice): void {
  clearBatchSelection(state);
  state.batchMode = false;
}

export function setBatchSelectedTaskIds(
  state: TaskListStateSlice,
  ids: string[],
  { anchorTaskId = undefined, includesUnloaded = undefined }: { anchorTaskId?: string | null; includesUnloaded?: boolean } = {},
): void {
  state.batchSelectedTaskIds = ids;
  if (anchorTaskId !== undefined) state.batchSelectionAnchorTaskId = anchorTaskId;
  if (includesUnloaded !== undefined) state.batchSelectionIncludesUnloaded = includesUnloaded;
}

export function addBatchSelectedTaskId(state: TaskListStateSlice, id: string): void {
  if (!state.batchSelectedTaskIds.includes(id)) state.batchSelectedTaskIds.push(id);
  state.batchSelectionAnchorTaskId = id;
}

export function removeBatchSelectedTaskId(state: TaskListStateSlice, id: string): void {
  state.batchSelectedTaskIds = state.batchSelectedTaskIds.filter((item) => item !== id);
}

export function setBatchSelectionAnchorTaskId(state: TaskListStateSlice, id: string | null): void {
  state.batchSelectionAnchorTaskId = id;
}

export function setBatchSelectionIncludesUnloaded(state: TaskListStateSlice, value: boolean): void {
  state.batchSelectionIncludesUnloaded = value;
}

export function setBatchSelectionDrag(state: TaskListStateSlice, drag: BatchSelectionDragState | null): void {
  state.batchSelectionDrag = drag;
}

export function suppressTaskClickAfterDrag(state: TaskListStateSlice, suppress: boolean): void {
  state.suppressTaskClickAfterDrag = suppress;
}

// ---- preview panel -----------------------------------------------------------

export function setPreviewRenderKey(state: TaskListStateSlice, key: string | null): void {
  state.previewRenderKey = key;
}

export function bindPreviewTask(state: TaskListStateSlice, task: WebUITask | null, outputUrls: string[]): void {
  state.previewTask = task || null;
  state.previewOutputUrls = outputUrls.slice();
}

// ---- run feedback / ui clock -------------------------------------------------

export function startRunFeedbackInState(
  state: TaskListStateSlice,
  { actionLabel, startedAt, timerId }: { actionLabel: string | null; startedAt: number; timerId: number },
): void {
  state.runFeedbackAction = actionLabel;
  state.runStartedAt = startedAt;
  state.runTimerId = timerId;
}

export function stopRunFeedbackInState(state: TaskListStateSlice): void {
  state.runTimerId = null;
  state.runStartedAt = null;
  state.runFeedbackAction = null;
}

export function setUiClockTimerId(state: TaskListStateSlice, timerId: number | null): void {
  state.uiClockTimerId = timerId;
}
