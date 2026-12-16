import assert from "node:assert/strict";
import test from "node:test";
import { translate } from "../../codex_image/webui/frontend/src/i18n";

class FakeClassList {
  private readonly values = new Set<string>();
  add(...names: string[]): void { names.forEach((name) => this.values.add(name)); }
  remove(...names: string[]): void { names.forEach((name) => this.values.delete(name)); }
  toggle(name: string, force?: boolean): boolean {
    if (force === undefined) force = !this.values.has(name);
    if (force) this.values.add(name);
    else this.values.delete(name);
    return force;
  }
  contains(name: string): boolean { return this.values.has(name); }
  [Symbol.iterator](): Iterator<string> { return this.values[Symbol.iterator](); }
}

class FakeElement {
  classList = new FakeClassList();
  dataset: Record<string, string> = {};
  attributes = new Map<string, string>();
  listeners = new Map<string, Array<(event: any) => void>>();
  innerHTML = "";
  textContent = "";
  value = "";
  readOnly = false;
  hidden = false;
  disabled = false;
  focused = false;
  constructor(extra: Record<string, unknown> = {}) { Object.assign(this, extra); }
  addEventListener(type: string, listener: (event: any) => void): void {
    const list = this.listeners.get(type) || [];
    list.push(listener);
    this.listeners.set(type, list);
  }
  dispatch(type: string, event: Record<string, unknown> = {}): void {
    for (const listener of this.listeners.get(type) || []) listener(event);
  }
  setAttribute(name: string, value: string): void { this.attributes.set(name, value); }
  removeAttribute(name: string): void { this.attributes.delete(name); }
  focus(): void { this.focused = true; }
}

test("prompt template search stays editable and filters on input after reopening", async () => {
  const previous = { window: globalThis.window, document: globalThis.document, HTMLElement: globalThis.HTMLElement };
  const search = new FakeElement();
  const clearButton = new FakeElement({ hidden: true });
  const drawer = new FakeElement();
  const drawerClose = new FakeElement();
  const list = new FakeElement();
  const summary = new FakeElement();
  const trigger = new FakeElement();
  const els: any = {
    promptTemplateSearch: search,
    promptTemplateSearchClearButton: clearButton,
    promptTemplateDrawer: drawer,
    promptTemplateDrawerBackdrop: new FakeElement(),
    promptTemplateDrawerClose: drawerClose,
    promptTemplateButton: trigger,
    promptTemplateList: list,
    promptTemplateSummary: summary,
  };
  const state: any = {
    promptTemplates: [
      { id: "cat", title: "猫猫", content: "一只猫", category: "常用", tags: [] },
      { id: "dog", title: "狗狗", content: "一只狗", category: "常用", tags: [] },
    ],
    promptTemplateQuery: "",
    promptTemplateCategories: [],
    promptTemplateFilter: "",
    promptTemplateCategory: "",
    selectedPromptTemplateId: "",
  };
  const methods: any = {
    closeGallery() {},
    escapeHtml(value: unknown) { return String(value ?? ""); },
  };
  (globalThis as any).HTMLElement = FakeElement;
  (globalThis as any).window = {
    __codexImageWebUI: { state, els, methods },
    setTimeout: (callback: () => void) => { callback(); return 0; },
  };
  (globalThis as any).document = {
    activeElement: null,
    addEventListener() {},
  };
  try {
    // The feature module captures the bridge at module load, so each suite loads it after installing its fixture.
    const { initPromptTemplatesFeature } = await import("../../codex_image/webui/frontend/src/prompt-templates");
    initPromptTemplatesFeature();
    trigger.dispatch("click");
    assert.equal(search.readOnly, false);
    assert.equal(search.attributes.has("readonly"), false);

    search.value = "猫";
    search.dispatch("input");
    assert.equal(state.promptTemplateQuery, "猫");
    assert.match(list.innerHTML, /猫猫/);
    assert.doesNotMatch(list.innerHTML, /狗狗/);
    assert.equal(clearButton.hidden, false);

    clearButton.dispatch("click");
    assert.equal(state.promptTemplateQuery, "");
    assert.equal(search.value, "");
    assert.match(list.innerHTML, /狗狗/);
  } finally {
    Object.assign(globalThis, previous);
  }
});

test("retry failed task sends one POST per task while pending and allows retry after errors", async () => {
  const previous = { window: globalThis.window, document: globalThis.document, fetch: globalThis.fetch };
  const state: any = {
    tasks: [{ task_id: "task-a", status: "partial_failed", total_count: 2, outputs: [] }],
    selectedTaskId: "task-a",
  };
  const statuses: Array<[string, string | undefined]> = [];
  const button: any = {
    dataset: { previewRetryFailedTaskId: "task-a" },
    disabled: false,
    attributes: new Map<string, string>(),
    setAttribute(name: string, value: string) { this.attributes.set(name, value); },
    removeAttribute(name: string) { this.attributes.delete(name); },
  };
  const methods: any = {
    closePromptPopover() {},
    canRetryFailedTask() { return true; },
    currentApiProviderId() { return "provider-a"; },
    renderTasks() {},
    renderPreview() {},
    updateTaskInState(task: any) { state.tasks = [task]; },
    renderArchiveButton() {},
    renderArchiveModal() {},
    setStatus(message: string, type?: string) { statuses.push([message, type]); },
  };
  (globalThis as any).window = {
    __codexImageWebUI: { state, els: {}, methods },
    refreshQueue: async () => {},
  };
  (globalThis as any).document = {
    querySelectorAll(selector: string) {
      return selector === "[data-preview-retry-failed-task-id]" ? [button] : [];
    },
  };
  try {
    const requests: Array<{ url: string; method: string }> = [];
    const deferred = Promise.withResolvers<Response>();
    globalThis.fetch = ((url: string, options?: RequestInit) => {
      requests.push({ url: String(url), method: String(options?.method || "GET") });
      return deferred.promise;
    }) as typeof fetch;
    // The feature module captures the bridge at module load, so each suite loads it after installing its fixture.
    const { initTaskActionsFeature } = await import("../../codex_image/webui/frontend/src/task-actions");
    initTaskActionsFeature();

    const first = methods.retryFailedTask("task-a");
    const duplicate = methods.retryFailedTask("task-a");
    assert.equal(requests.length, 1);
    assert.equal(button.disabled, true);
    assert.equal(button.attributes.get("aria-busy"), "true");
    deferred.resolve(new Response(JSON.stringify({ task: { task_id: "task-a", status: "queued" } }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }));
    await first;
    await duplicate;
    assert.equal(requests.length, 1);
    assert.equal(statuses.at(-1)?.[0], translate("taskActions.requeuedFailedImages"));
    assert.equal(statuses.at(-1)?.[1], "ok");
    assert.equal(button.disabled, false);

    state.tasks = [{ task_id: "task-a", status: "partial_failed", total_count: 2, outputs: [] }];
    let attempt = 0;
    globalThis.fetch = (async (url: string, options?: RequestInit) => {
      requests.push({ url: String(url), method: String(options?.method || "GET") });
      attempt += 1;
      if (attempt === 1) throw new Error("network down");
      return new Response(JSON.stringify({ task: { task_id: "task-a", status: "queued" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    const before = requests.length;
    await methods.retryFailedTask("task-a");
    assert.equal(statuses.at(-1)?.[1], "error");
    await methods.retryFailedTask("task-a");
    assert.equal(requests.length - before, 2);
    assert.equal(statuses.at(-1)?.[0], translate("taskActions.requeuedFailedImages"));

    state.tasks = [{ task_id: "task-b", status: "partial_failed", total_count: 1, outputs: [] }];
    button.dataset.previewRetryFailedTaskId = "task-a";
    const conflictRequests: Array<{ url: string; method: string }> = [];
    globalThis.fetch = (async (url: string, options?: RequestInit) => {
      const method = String(options?.method || "GET");
      conflictRequests.push({ url: String(url), method });
      if (method === "POST") {
        return new Response(JSON.stringify({ detail: "conflict" }), {
          status: 409,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ task: { task_id: "task-b", status: "completed" } }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    await Promise.all([methods.retryFailedTask("task-b"), methods.retryFailedTask("task-b")]);
    assert.deepEqual(conflictRequests.map((item) => item.method), ["POST", "GET"]);
    assert.equal(statuses.at(-1)?.[0], translate("taskActions.updated"));
  } finally {
    Object.assign(globalThis, previous);
  }
});

test("cancelled failure preview uses cancellation title while keeping failed and partial-failed semantics", async () => {
  const previous = { window: globalThis.window, document: globalThis.document };
  const previewGrid = new FakeElement();
  const state: any = {
    tasks: [],
    selectedTaskId: null,
    previewRenderKey: null,
    previewTask: null,
  };
  const els: any = { previewGrid };
  const methods: any = {
    escapeHtml(value: unknown) { return String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;" }[char] || char)); },
    isTaskArchived() { return false; },
    taskOutputUrls(task: any) { return Array.isArray(task.output_urls) ? task.output_urls : []; },
    taskSelectedOutputIndexes() { return []; },
    taskOutputSelected() { return false; },
    positiveInt(value: unknown) { const parsed = Number.parseInt(String(value), 10); return Number.isNaN(parsed) ? null : parsed; },
    currentSize() { return "1024x1024"; },
    taskFailureMessage(task: any) { return task.error || task.last_error || ""; },
    canRetryFailedTask(task: any) { return ["failed", "partial_failed"].includes(task.status); },
    canAcceptTaskSuccesses() { return false; },
    taskRetryStateText() { return ""; },
    taskGeneratedCount() { return 0; },
    taskTotalCount(task: any) { return task.total_count || 1; },
    elapsedTimerSpan() { return ""; },
    taskProgressStartValue() { return null; },
    timestampMs() { return 0; },
    closePromptPopover() {},
  };
  (globalThis as any).HTMLElement = FakeElement;
  (globalThis as any).window = { __codexImageWebUI: { state, els, methods } };
  (globalThis as any).document = {
    addEventListener() {},
    createElement() { return new FakeElement(); },
  };
  try {
    // The feature module captures the bridge at module load, so each suite loads it after installing its fixture.
    const { initTaskPreviewFeature } = await import("../../codex_image/webui/frontend/src/task-preview");
    initTaskPreviewFeature();
    const cancelled = {
      task_id: "cancelled-task",
      status: "failed",
      cancelled_at: "2026-12-15T01:00:00Z",
      error: "Task cancelled by user.",
      total_count: 2,
      outputs: [{ index: 1, status: "failed", error: "Task cancelled by user." }],
    };
    methods.renderPreview(cancelled);
    assert.match(previewGrid.innerHTML, /任务已取消/);
    assert.doesNotMatch(previewGrid.innerHTML, /任务失败/);
    assert.match(previewGrid.innerHTML, /data-preview-retry-failed-task-id="cancelled-task"/);

    methods.renderPreview({ task_id: "failed-task", status: "failed", error: "HTTP 500", total_count: 1, outputs: [] });
    assert.match(previewGrid.innerHTML, /任务失败/);
    assert.doesNotMatch(previewGrid.innerHTML, /任务已取消/);

    methods.renderPreview({ task_id: "partial-task", status: "partial_failed", error: "HTTP 500", total_count: 2, outputs: [] });
    assert.match(previewGrid.innerHTML, /部分图片生成失败/);
  } finally {
    Object.assign(globalThis, previous);
  }
});
