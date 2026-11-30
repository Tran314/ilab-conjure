import assert from "node:assert/strict";
import test from "node:test";

import {
  batchCombinationCount,
  batchGroupTerminal,
  clearBatchSelection,
  setBatchSideSources,
  toggleBatchSelection,
  type BatchCartesianStateSlice,
} from "../../codex_image/webui/frontend/src/batch-cartesian-state";

function freshSlice(): BatchCartesianStateSlice {
  return {
    batchStyleIds: [],
    batchTemplateIds: [],
    batchStyleSources: [],
    batchTemplateSources: [],
    batchSubmitting: false,
    batchLastBatchId: null,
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

test("batch side sources sync the id list and clear together", () => {
  const slice = freshSlice();
  setBatchSideSources(slice, "style", [
    { kind: "gallery", key: "gallery:g1" },
    { kind: "upload", key: "upload:a.png:10:5" },
  ]);
  assert.deepEqual(slice.batchStyleIds, ["gallery:g1", "upload:a.png:10:5"]);
  assert.equal(slice.batchStyleSources.length, 2);
  setBatchSideSources(slice, "template", [{ kind: "gallery", key: "gallery:t1" }]);
  assert.equal(batchCombinationCount(slice), 2);
  clearBatchSelection(slice, "style");
  assert.deepEqual(slice.batchStyleIds, []);
  assert.deepEqual(slice.batchStyleSources, []);
  assert.deepEqual(slice.batchTemplateIds, ["gallery:t1"]);
});

test("batch group terminal detection drives retry availability", () => {
  assert.equal(batchGroupTerminal(null), false);
  assert.equal(batchGroupTerminal({
    batch_id: "batch-1",
    total: 4,
    completed: 1,
    failed: 1,
    cancelled: 0,
    running: 1,
    queued: 1,
    status: "running",
    status_counts: { completed: 1, failed: 1, running: 1, queued: 1 },
    tasks: [],
    retryable_failed_tasks: [{ task_id: "task-x", batch_index: 2 }],
    superseded_by: "",
  }), false);
  assert.equal(batchGroupTerminal({
    batch_id: "batch-1",
    total: 4,
    completed: 3,
    failed: 1,
    cancelled: 0,
    running: 0,
    queued: 0,
    status: "partial_failed",
    status_counts: { completed: 3, failed: 1 },
    tasks: [],
    retryable_failed_tasks: [{ task_id: "task-x", batch_index: 2 }],
    superseded_by: "",
  }), true);
});

test("batch combination preview formats the cartesian ratio", async () => {
  // The preview text is the user-facing "2 × 3 = 6 线程" promise.
  const previousWindow = (globalThis as any).window;
  const bridge: any = { state: {}, els: {}, methods: {} };
  (globalThis as any).window = { __codexImageWebUI: bridge };
  try {
    const { batchCombinationPreviewText } = await import("../../codex_image/webui/frontend/src/batch-orchestrator");
    const text = batchCombinationPreviewText(2, 3);
    assert.match(text, /2/);
    assert.match(text, /3/);
    assert.match(text, /6/);
    assert.match(text, /×/);
  } finally {
    (globalThis as any).window = previousWindow;
  }
});
