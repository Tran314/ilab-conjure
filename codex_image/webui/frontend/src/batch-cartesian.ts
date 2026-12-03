// Batch cartesian page bootstrap. It shares generation settings and the task
// sidebar with the main page, and mounts its own uploaders and batch preview.
import "../legacy-app.js";
import { initOverlayFocus } from "./overlay-focus";
import { initOverlayPopoversFeature } from "./overlay-popovers";
import { initShellUiFeature } from "./shell-ui";
import { initMobileShell } from "./mobile-shell";
import { initThemedSelectFeature } from "./themed-select";
import { initI18nFeature } from "./i18n";
import { initApiSettingsFeature } from "./api-settings";
import { initApiAdvancedSettingsFeature } from "./api-advanced-settings";
import { initStorageSettingsFeature } from "./storage-settings";
import { initNetworkEgressSettingsFeature } from "./network-egress-settings";
import { initLanAccessSettingsFeature } from "./lan-access-settings";
import { initSystemSettingsFeature } from "./system-settings";
import { initTaskNotificationsFeature } from "./task-notifications";
import { initProviderSelectionFeature } from "./provider-selection";
import { initModelCatalogFeature } from "./model-catalog";
import { initModelSelectionFeature } from "./model-selection";
import { initModelParameterDraftFeature } from "./model-parameter-drafts";
import { initModelParametersFeature } from "./model-parameters";
import { initFormControlsFeature } from "./form-controls";
import { initGalleryCategoriesFeature } from "./gallery-categories";
import { initAspectRatioControlsFeature } from "./aspect-ratio-controls";
import { initPromptModelFeature } from "./prompt-model";
import { initPromptFidelityHelpFeature } from "./prompt-fidelity-help";
import { initGalleryFeature } from "./gallery";
import { initializeQueueFeature } from "./queue";
import { addBatchImageFiles, addBatchRecentAsset, initBatchOrchestratorPage, refreshBatchUploaderGalleries, refreshSettledBatchResults, renderBatchOrchestrator } from "./batch-orchestrator";
import { initTaskFeature } from "./tasks";
import { initTaskDerivedFeature } from "./task-derived";
import { startUiClock } from "./runtime-feedback";
// Main-page history sidebar (left column): the full task-list surface — render,
// search/filters, batch-manage toolbar, card actions/context menu, swipe,
import { initRecentAssetsFeature } from "./recent-assets";
import { initPromptTemplatesFeature } from "./prompt-templates";
import { initPromptSnippetsFeature } from "./prompt-snippets";
// queue-reorder, anchors and selection — is initialized exactly as on the
// generator page so /batch shows the same component backed by the same
// /api/tasks/sidebar stream. Selecting a card navigates to /history instead of
// restoring into a composer this page does not have.
import { initTaskListRenderFeature } from "./task-list-render";
import { initTaskHistoryAnchorsFeature } from "./task-history-anchors";
import { initTaskArchiveControlsFeature } from "./task-archive-controls";
import { initTaskBatchControlsFeature } from "./task-batch-controls";
import { initTaskActionsFeature } from "./task-actions";
import { initTaskListControlsFeature } from "./task-list-controls";
import { initTaskCardSwipeFeature } from "./task-card-swipe";
import { initTaskListQueueControlsFeature } from "./task-list-queue-controls";
import { initTaskContextMenuFeature } from "./task-context-menu";
import { initTaskSelectionFeature } from "./task-selection";
import { initTaskParameterInspectorFeature } from "./task-parameter-inspector";
import { initLightboxFeature } from "./lightbox";
import { initSegmentedIndicatorFeature } from "./segmented-indicator";
import { bindSharedTopNavSettingsEvents } from "./event-bindings";
import { initializeLegacyBridge } from "./bootstrap";
import { getLegacyBridge } from "./state";
import { syncReferenceFileAvailability } from "./reference-file-inputs";
import { registerRunButtonLabelMethod, syncRunButtonLabel, setMode } from "./form-controls";
import {
  cleanupSessionSelections,
  isTaskArchived,
  migrateLegacyArchivedTasks,
} from "./task-archive-controls";
import { imageFileFromUrl, revokeTaskUploadPreviewUrls, revokeUploadPreviewUrls } from "./upload-preview-urls";
import { escapeHtml } from "./webui-utils";

// Wiring contract for the batch page (audit-driven, see PR description):
// the realtime task stream + provider/model pipeline run on this page exactly
// as on the main page, so every bridge method those shared modules call must
// resolve to either the real implementation or a deliberately annotated noop.
// The audit collected every legacyMethod()/methods.X reference in modules
// reachable from this entry and compared them against the bridge surface;
// the groupings below are the result. Nothing may stay a bootstrap proxy —
// an unresolved proxy throws "not initialized" mid-boot and aborts the init
// pass, which is how the prompt editor/uploaders vanished under slow timing.

initializeLegacyBridge();

const bridge = getLegacyBridge();
const methods = bridge.methods;

Object.assign(methods, {
  // ── Real implementations, shared semantics with the main page ──────────
  //
  // Reference-file availability: the real sync from reference-file-inputs.ts.
  // api-mode-settings calls it on every provider/model/auth-source change. It
  // only annotates the composer upload tile (absent here, fully guarded), but
  // bridging it for real keeps the provider-selection pipeline crashing no
  // longer and keeps semantics identical if batch ever mounts the tile.
  syncReferenceFileAvailability,
  // Shared task-stream cleanup and image staging.
  revokeTaskUploadPreviewUrls,
  revokeUploadPreviewUrls,
  imageFileFromUrl,
  cleanupSessionSelections,
  isTaskArchived,
  migrateLegacyArchivedTasks,
  // Pure escaping helper: queue/task-derived render queue rows into DOM
  // surfaces that exist on this page, so the real implementation is required —
  // a noop would inject raw HTML.
  escapeHtml,
  // Run-button label: the real implementation is element-guarded (#runButton
  // is absent here, so it no-ops by construction). Registered again below via
  // registerRunButtonLabelMethod for clarity; assigning it here keeps the
  // method table complete in one place.
  syncRunButtonLabel,
  // Mode reader/writer: batch submits in generate mode from persisted drafts;
  // the real setter only touches [data-mode] buttons (none here) and state.
  setMode,
  // Task-viewed semantics identical everywhere; view tracking drives the
  // unread badges of the unified history page as well.
  taskHasViewableUpdate: (task: any) => {
    const status = String(task?.status || "");
    return ["completed", "failed", "partial_failed"].includes(status)
      || Boolean(task?.output_url)
      || Boolean(task?.output_urls?.length)
      || Boolean(task?.outputs?.length);
  },
  // Recent-asset dock on /batch: same cards/data as the main page dock, but a
  // click adds the asset to the STYLE-side uploader (dedupe by asset id)
  // instead of the composer image strip this page does not mount.
  addReferenceAssetInput: (item: Record<string, unknown>) => {
    addBatchRecentAsset(item);
  },
  addImageFiles: addBatchImageFiles,
  markTaskViewed: () => {},
  //
  // ── Deliberate no-ops: composer-only surfaces ──────────────────────────
  //
  renderImageStrip: () => {},
  renderPreview: refreshSettledBatchResults,
  renderArchiveButton: () => {},
  renderArchiveModal: () => {},
  refreshOutputSettingsLock: () => {},
  isOutputSettingsLocked: () => false,
  reconcileTaskParameterInspection: () => {},
  closeGallery: () => {},
  renderQuickGalleryDock: () => {},
  closeGalleryEditPopover: () => {},
  addGalleryInput: () => {},
  resizeGenerationSettings: () => {},
  resetForm: () => {},
  copyJson: () => {},
  renderAuthSource: () => {},
  preserveComposerDraft: () => {},
  closePromptPopover: () => {},
  closePromptSnippetPopover: () => {},
  closeArchiveModal: () => {},
  closeImageEditor: () => {},
  clearTaskParameterInspection: () => {},
  clearReferenceFiles: () => {},
  // Composer prompt text belongs to the single-task composer; batch bridges
  // the real prompt-template/snippet modules onto #batchPromptInput so the
  // template drawer inserts into the batch prompt textarea.
  getPromptText: () => (document.querySelector<HTMLTextAreaElement>("#batchPromptInput")?.value || ""),
  setPromptText: (text: string) => {
    const input = document.querySelector<HTMLTextAreaElement>("#batchPromptInput");
    if (input) input.value = String(text ?? "");
  },
  appendPromptText: (text: string) => {
    const input = document.querySelector<HTMLTextAreaElement>("#batchPromptInput");
    if (input) input.value = `${input.value || ""}${String(text ?? "")}`;
  },
  updatePromptCount: () => {},
  // currentTaskParams + the output-control writers are registered by
  // initFormControlsFeature below — the real implementations read the output
  // settings block this page mounts (#settingsGrid in batch.html).
  finishBatchMarqueeSelection: () => {},
  handlePromptDocumentClick: () => {},
  handleGalleryDocumentClick: () => {},
  handleImageEditorHistoryShortcut: () => false,
  hideMentionSuggest: () => {},
  hideColorSuggest: () => {},
  hidePromptSnippetSuggest: () => {},
  hidePromptSnippetSelectionButton: () => {},
  closePromptTemplateDrawer: () => {},
  closeApiSettingsModal: () => {},
  // Gallery drawer + output-settings lock popovers are composer surfaces.
  renderGalleryGrid: () => {},
  resetGalleryGridTransition: () => {},
  showLockedOutputSettings: () => {},
  // Composer draft preview payload builder: only used by the composer's
  // request JSON preview pane.
  buildPreviewRequest: () => ({}),
  setExpandedTaskGroupKey: () => {},
  // Task updates and snapshots use the shared sidebar pipeline.
  notifyTaskUpdate: () => {},
  // Prompt template/snippet insertion targets #batchPromptInput on this page;
  // getPromptText/setPromptText below bridge the real prompt-templates module.
  syncPromptFromEditor: () => {},
  promptTextFromRange: () => "",
  rangeIntersectsNode: () => false,
  mentionRangeRect: () => null,
  removePromptGalleryChip: () => {},
  syncPromptAfterChipMutation: () => {},
  setCaretAfterNode: () => {},
});
// syncRunButtonLabel is the element-guarded real implementation imported
// above; it was already assigned in the method table. This call documents the
// registration contract shared with pages that skip initFormControlsFeature.
registerRunButtonLabelMethod();

// Real task snapshot/update pipeline and sidebar timing helpers.
initTaskDerivedFeature();
initTaskFeature();
// Full task-history sidebar on /batch: same feature set, same init order as
// the generator page so the left column is the identical component driven by
// the identical state slice. Composer-coupled helpers inside them are
// element-guarded and no-op against the absent composer DOM.
initTaskListRenderFeature();
initTaskHistoryAnchorsFeature();
initTaskArchiveControlsFeature();
initTaskBatchControlsFeature();
initTaskActionsFeature();
initTaskListControlsFeature();
initTaskCardSwipeFeature();
initTaskListQueueControlsFeature();
initTaskContextMenuFeature();
initTaskSelectionFeature();
initTaskParameterInspectorFeature();
// Selecting a card on /batch opens that task in the unified history library
// rather than restoring it into a composer this page does not mount.
methods.selectTask = async (taskId: unknown) => {
  const id = String(taskId || "").trim();
  if (!id) return;
  const query = new URLSearchParams({ anchor_task_id: id });
  const batchId = bridge.state.tasks.find((task) => task.task_id === id)?.batch_id;
  if (batchId) query.set("batch_id", String(batchId));
  window.location.assign(`/history?${query}`);
};
// Results-grid zoom: the lightbox overlay self-mounts into document.body, so
// it is page-agnostic. addToInput inside it is composer-specific but never
// reachable here (no composer strip).
initLightboxFeature();

initI18nFeature();
initThemedSelectFeature();
initShellUiFeature();
initApiSettingsFeature();
initApiAdvancedSettingsFeature();
initStorageSettingsFeature();
initNetworkEgressSettingsFeature();
initLanAccessSettingsFeature();
initSystemSettingsFeature();
initOverlayPopoversFeature();
initOverlayFocus();
initTaskNotificationsFeature();
initProviderSelectionFeature();
initModelCatalogFeature();
initModelSelectionFeature();
initModelParameterDraftFeature();
initModelParametersFeature();
// Output settings block (#settingsGrid in batch.html): the same feature that
// owns the generator page's size/quality/format/quantity controls registers
// the real readers/writers (currentTaskParams, updateSizeFromPreset, …) so
// parameter drafts + parameters_json submissions stay identical to the main
// page. initAspectRatioControlsFeature decorates the ratio buttons;
// initPromptFidelityHelpFeature mounts the shared help popover lazily.
initFormControlsFeature();
initPromptModelFeature();
initAspectRatioControlsFeature();
initPromptFidelityHelpFeature();
initGalleryCategoriesFeature();
initGalleryFeature();
initializeQueueFeature();
initSegmentedIndicatorFeature();
initMobileShell();

// Pickers below the batch prompt: the real recent-asset dock + prompt-template
// drawer/snippet features — element-guarded against composer-only surfaces,
// same data endpoints as the generator page. addReferenceAssetInput and the
// prompt text accessors were bridged above.
initRecentAssetsFeature();
initPromptTemplatesFeature();
initPromptSnippetsFeature();

methods.bindShellUiEvents?.();
methods.bindFormControlEvents?.();
methods.bindTaskListControlEvents?.();
bindSharedTopNavSettingsEvents(bridge.els, methods);
methods.restoreThemePreference?.();
methods.restoreApiSettings?.();
methods.restoreModelSelection?.();
methods.refreshSettings?.();
methods.refreshApiSettings?.();
void methods.refreshGenerationCatalog?.().then?.(() => renderBatchOrchestrator());
void methods.refreshHealth?.().then?.(() => renderBatchOrchestrator());
void methods.refreshGallery?.()?.then?.(() => {
  refreshBatchUploaderGalleries();
  renderBatchOrchestrator();
});
methods.openSystemSettingsFromUrl?.();

const realtimeStarted = window.startRealtimeUpdates?.();
if (!realtimeStarted) {
  void window.refreshQueue?.();
}
// Initial sidebar hydration: the generator's boot() issues this same call; on
// /batch the realtime snapshot alone leaves state.tasks empty until the first
// push, so request the sidebar task list explicitly.
void methods.refreshTasks?.({ migrateLegacyArchives: true })?.catch?.((error: unknown) => {
  console.error(error);
});
void methods.refreshRecentAssets?.()?.catch?.((error: unknown) => {
  console.error(error);
});
void methods.refreshPromptTemplates?.()?.catch?.((error: unknown) => {
  console.error(error);
});

initBatchOrchestratorPage();
startUiClock();
