import assert from "node:assert/strict";
import test from "node:test";

import {
  applyBatchStatus,
  batchCombinationCount,
  batchGroupTerminal,
  clearBatchSelection,
  setBatchPanelOpen,
  toggleBatchSelection,
  trackBatchGroup,
  type BatchCartesianStateSlice,
} from "../../codex_image/webui/frontend/src/batch-cartesian-state";

function freshSlice(): BatchCartesianStateSlice {
  return {
    batchPanelOpen: false,
    batchStyleIds: [],
    batchTemplateIds: [],
    batchSubmitting: false,
    batchActiveBatchId: null,
    batchActiveStatus: null,
    batchPollTimerId: null,
  };
}

test("batch selection toggles dedupe per side and computes the cartesian count", () => {
  const slice = freshSlice();
  toggleBatchSelection(slice, "style", "s1");
  toggleBatchSelection(slice, "style", "s2");
  toggleBatchSelection(slice, "template", "t1");
  toggleBatchSelection(slice, "template", "t2");
  toggleBatchSelection(slice, "template", "t3");
  assert.deepEqual(slice.batchStyleIds, ["s1", "s2"]);
  assert.deepEqual(slice.batchTemplateIds, ["t1", "t2", "t3"]);
  assert.equal(batchCombinationCount(slice), 6);

  // Toggling a selected id removes it; re-adding never duplicates.
  toggleBatchSelection(slice, "style", "s1");
  toggleBatchSelection(slice, "style", "s1");
  assert.deepEqual(slice.batchStyleIds, ["s2", "s1"]);
  assert.equal(batchCombinationCount(slice), 6);

  clearBatchSelection(slice, "template");
  assert.deepEqual(slice.batchTemplateIds, []);
  assert.equal(batchCombinationCount(slice), 0);
  clearBatchSelection(slice);
  assert.deepEqual(slice.batchStyleIds, []);
});

test("closing the batch panel stops polling and drops the timer", async () => {
  const slice = freshSlice();
  const cleared: number[] = [];
  const previousWindow = (globalThis as any).window;
  (globalThis as any).window = {
    clearTimeout(id: number) { cleared.push(id); },
    setTimeout: () => 0,
  };
  try {
    const { startBatchPolling } = await import("../../codex_image/webui/frontend/src/batch-cartesian-state");
    startBatchPolling(slice, 42);
    assert.equal(slice.batchPollTimerId, 42);
    setBatchPanelOpen(slice, true);
    assert.equal(slice.batchPanelOpen, true);
    setBatchPanelOpen(slice, false);
    assert.deepEqual(cleared, [42]);
    assert.equal(slice.batchPollTimerId, null);
  } finally {
    (globalThis as any).window = previousWindow;
  }
});

test("batch group terminal detection drives retry availability", () => {
  const slice = freshSlice();
  trackBatchGroup(slice, "batch-1");
  assert.equal(slice.batchActiveBatchId, "batch-1");
  assert.equal(batchGroupTerminal(slice.batchActiveStatus), false);

  applyBatchStatus(slice, {
    batch_id: "batch-1",
    total: 4,
    completed: 1,
    failed: 1,
    running: 1,
    queued: 1,
    status: "running",
    status_counts: { completed: 1, failed: 1, running: 1, queued: 1 },
    tasks: [],
    retryable_failed_tasks: [{ task_id: "task-x", batch_index: 2 }],
  });
  assert.equal(batchGroupTerminal(slice.batchActiveStatus), false);

  applyBatchStatus(slice, {
    batch_id: "batch-1",
    total: 4,
    completed: 3,
    failed: 1,
    running: 0,
    queued: 0,
    status: "partial_failed",
    status_counts: { completed: 3, failed: 1 },
    tasks: [],
    retryable_failed_tasks: [{ task_id: "task-x", batch_index: 2 }],
  });
  assert.equal(batchGroupTerminal(slice.batchActiveStatus), true);
  assert.equal(slice.batchActiveStatus?.retryable_failed_tasks.length, 1);
});

test("batch combination preview formats the cartesian ratio", async () => {
  // The preview text is the user-facing "2 × 3 = 6 线程" promise.
  const previousWindow = (globalThis as any).window;
  const bridge: any = { state: {}, els: {}, methods: {} };
  (globalThis as any).window = { __codexImageWebUI: bridge };
  try {
    const { batchCombinationPreviewText } = await import("../../codex_image/webui/frontend/src/batch-cartesian");
    const text = batchCombinationPreviewText(2, 3);
    assert.match(text, /2/);
    assert.match(text, /3/);
    assert.match(text, /6/);
    assert.match(text, /×/);
  } finally {
    (globalThis as any).window = previousWindow;
  }
});
