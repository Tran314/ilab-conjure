// Batch cartesian page bootstrap: independent page at /batch that shares the
// main composer's model/provider selection and parameter drafts through the
// generation-catalog slice (localStorage persistence) — it never touches the
// single-task composer inputs. Image input for both cartesian sides runs
// through the reusable uploader component (same interaction as the main
// composer's reference input); batch progress and retry live in the unified
// history page, not here.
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
import { initGalleryCategoriesFeature } from "./gallery-categories";
import { initGalleryFeature } from "./gallery";
import { initializeQueueFeature } from "./queue";
import { initBatchOrchestratorPage, refreshBatchUploaderGalleries, renderBatchOrchestrator, syncBatchResults } from "./batch-orchestrator";
import { initTaskFeature } from "./tasks";
import { initTaskDerivedFeature } from "./task-derived";
import { initLightboxFeature } from "./lightbox";
import { initSegmentedIndicatorFeature } from "./segmented-indicator";
import { bindSharedTopNavSettingsEvents } from "./event-bindings";
import { initializeLegacyBridge } from "./bootstrap";
import { getLegacyBridge } from "./state";

initializeLegacyBridge();

const bridge = getLegacyBridge();
const methods = bridge.methods;

// Composer-coupled legacy methods collapse to no-ops on this page: there is no
// prompt editor, image strip, task list or preview surface here.
Object.assign(methods, {
  updateRequestPreview: () => {},
  updateModeSpecificSettings: () => {},
  renderImageStrip: () => {},
  renderTasks: () => {},
  refreshOutputSettingsLock: () => {},
  isOutputSettingsLocked: () => false,
  reconcileTaskParameterInspection: () => {},
  syncRadioButtons: () => {},
  updateQuantity: () => {},
  updateCompression: () => {},
  updateSizeFromPreset: () => {},
  syncSizeControlsFromSize: () => {},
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
  // The GPT legacy control readers belong to the single-task composer; the
  // batch page submits from persisted parameter drafts only.
  currentTaskParams: () => ({}),
  finishBatchMarqueeSelection: () => {},
  handlePromptDocumentClick: () => {},
  handleGalleryDocumentClick: () => {},
  closeCompressionPopover: () => {},
  handleImageEditorHistoryShortcut: () => false,
  hideMentionSuggest: () => {},
  hideColorSuggest: () => {},
  hidePromptSnippetSuggest: () => {},
  hidePromptSnippetSelectionButton: () => {},
  closePromptTemplateDrawer: () => {},
  closeApiSettingsModal: () => {},
  // Task-stream methods come from the real tasks feature below: the results
  // grid needs state.tasks populated by the realtime stream. Only the
  // composer-coupled render surfaces stay stubbed.
  notifyTaskUpdate: () => {},
});

// Real task snapshot/update pipeline: writes state.tasks from the realtime
// stream, re-rendering the results grid after each application. The sidebar /
// preview / archive renders are composer surfaces and remain no-ops here.
initTaskDerivedFeature();
initTaskFeature();
// Results-grid zoom: the lightbox overlay self-mounts into document.body, so
// it is page-agnostic. addToInput inside it is composer-specific but never
// reachable here (no composer strip).
initLightboxFeature();
{
  const realApplyTasksSnapshot = methods.applyTasksSnapshot;
  const realApplyTaskUpdate = methods.applyTaskUpdate;
  methods.applyTasksSnapshot = async (tasks: any, options?: any) => {
    const result = await realApplyTasksSnapshot(tasks, options);
    syncBatchResults();
    return result;
  };
  methods.applyTaskUpdate = async (task: any) => {
    const result = await realApplyTaskUpdate(task);
    syncBatchResults();
    return result;
  };
}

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
initGalleryCategoriesFeature();
initGalleryFeature();
initializeQueueFeature();
initSegmentedIndicatorFeature();
initMobileShell();

methods.bindShellUiEvents?.();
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

initBatchOrchestratorPage();
