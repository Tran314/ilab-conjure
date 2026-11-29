import type { GenerationCatalog, GenerationOperation, GenerationSnapshotView, ModelFamilyId, QueueState, TaskNotification, TaskNotificationSettings, WebUITask } from "./types";
import type { WebUIBridge } from "./legacy-bridge";
import type { ApiProviderDraft, ApiProviderSettings } from "./api-provider-model";
import type { BatchSelectionDragState, HistoryTaskRevealState } from "./task-list-state";
import type { BatchGroupStatus } from "./batch-cartesian-state";
import type { Locale } from "./i18n/types";

export interface ColorPaletteItem {
  name: string;
  hex: string;
  order: number;
}

export interface ColorPaletteState {
  version: number;
  favorites: ColorPaletteItem[];
  recent_colors: string[];
  recent_limit: number;
}

export interface GalleryCategoryState {
  id: string;
  name: string;
  prompt_role: string;
  order: number;
  locked?: boolean;
}

export interface CollectedReference {
  url: string;
  name: string;
  sourceTaskId: string;
  outputIndex: number | null;
}

export interface SidebarResizeState {
  pointerId: number;
  startX: number;
  startWidth: number;
  lastWidth: number;
}

export type { BatchSelectionDragState, HistoryTaskRevealState } from "./task-list-state";

export interface WebUIState {
  // composer / input state
  mode: GenerationOperation;
  images: any[];
  referenceFiles: any[];
  taskInputRestoreSeq: number;
  collectedReferences: CollectedReference[];
  // task-list slice (ownership carved in task-list-state.ts)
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
  taskViewedRequestIds: Set<string>;
  // batch selection (task-list interactions)
  batchMode: boolean;
  batchSelectedTaskIds: string[];
  batchSelectionAnchorTaskId: string | null;
  batchSelectionIncludesUnloaded: boolean;
  batchSelectionDrag: BatchSelectionDragState | null;
  suppressTaskClickAfterDrag: boolean;
  // preview panel
  previewRenderKey: string | null;
  previewTask: WebUITask | null;
  previewOutputUrls: string[];
  // notification slice (ownership carved in notification-state.ts)
  taskNotifications: TaskNotification[];
  taskNotificationUnreadCount: number;
  taskNotificationCenterOpen: boolean;
  taskNotificationToastTimerIds: number[];
  taskNotificationSettings: TaskNotificationSettings;
  taskNotificationSeenKeys: Set<string>;
  // batch cartesian slice (ownership carved in batch-cartesian-state.ts)
  batchPanelOpen: boolean;
  batchStyleIds: string[];
  batchTemplateIds: string[];
  batchSubmitting: boolean;
  batchActiveBatchId: string | null;
  batchActiveStatus: BatchGroupStatus | null;
  batchPollTimerId: number | null;
  // generation catalog / model selection
  generationCatalog: GenerationCatalog | null;
  generationCatalogError: string | null;
  selectedFamilyId: ModelFamilyId | null;
  selectedModelId: string | null;
  selectedProviderId: string | null;
  selectedProviderBindingId: string | null;
  lastModelByFamily: Record<string, string>;
  lastProviderByModel: Record<string, string>;
  lastProviderSelectionByModel: Record<string, string>;
  parameterDraftsByModel: Record<string, Record<string, unknown>>;
  parameterDraftVersionsByModel: Record<string, number>;
  parameterValidationErrorsByModel: Record<string, Record<string, string>>;
  inspectedGenerationSnapshot: GenerationSnapshotView | null;
  mainModelComboboxOpen: boolean;
  mainModelOptionIndex: number;
  mainModelShowAllOptions: boolean;
  // runtime feedback
  runTimerId: number | null;
  runStartedAt: number | null;
  runFeedbackAction: string | null;
  uiClockTimerId: number | null;
  // auth
  authAvailable: boolean;
  authStatus: Record<string, any> | null;
  pendingAuthSource: string | null;
  // gallery / assets / prompts
  galleryItems: any[];
  galleryCategories: GalleryCategoryState[];
  activeGalleryCategory: string;
  hoveredGalleryItemId: string | null;
  quickGalleryFocusItemId: string | null;
  galleryGridTransitionSeq: number;
  galleryGridTransitionTimerId: number | null;
  addToGalleryIndex: number | null;
  recentAssets: any[];
  promptSnippets: any[];
  promptTemplates: any[];
  promptTemplateCategories: any[];
  promptTemplateFilter: string;
  promptTemplateCategory: string;
  promptTemplateQuery: string;
  selectedPromptTemplateId: string | null;
  colorPalette: ColorPaletteState;
  colorPaletteManageMode: boolean;
  selectedColorCode: string;
  activeColorRange: Range | null;
  activeColorChip: HTMLElement | null;
  activePromptSnippetRange: Range | null;
  promptSnippetSelectionRange: Range | null;
  promptSnippetSelectionText: string;
  draggedPromptChip: HTMLElement | null;
  // custom size / aspect controls
  customSizeMode: boolean | null;
  customSizeTransitionSeq: number;
  customAspectRatioLocked: boolean;
  customAspectRatioValue: number | null;
  customAspectRatioSource: string;
  // shell
  sidebarResize: SidebarResizeState | null;
  themePreference: "system" | "light" | "dark";
  legacyArchivedTaskIds: string[];
  // api provider settings
  apiSettings: ApiProviderSettings;
  apiSettingsSaveTimerId: number | null;
  apiProviderEditingId: string | null;
  apiProviderDraft: ApiProviderDraft | null;
  apiProviderDraftIsNew: boolean;
  apiProviderSortMode: boolean;
}

export type LegacyBridge = WebUIBridge;

declare global {
  interface Window {
    __codexImageWebUI?: LegacyBridge;
    __codexImageI18n?: {
      applyLocaleToDocument: () => void;
      locale: () => Locale;
      setLocale: (locale: Locale, options?: { persist?: boolean }) => void;
      t: (key: string, locale?: Locale) => string;
    };
    startRealtimeUpdates?: (options?: { migrateLegacyArchives?: boolean }) => boolean;
    closeRealtimeUpdates?: () => void;
    refreshQueue?: () => Promise<void>;
    applyQueueState?: (
      queue: QueueState | null | undefined,
      options?: { deferTaskListRender?: boolean },
    ) => void;
    applyQueueTasks?: (queue: QueueState | null | undefined) => void;
    updateQueueElapsedDisplays?: () => void;
    openLightbox?: (
      url: string,
      urls?: string[],
      index?: number,
      options?: {
        taskId?: string;
        onTaskNavigate?: (
          direction: "previous" | "next",
          context: { taskId: string; imageIndex: number },
        ) => void | Promise<void>;
      },
    ) => void;
    closeLightbox?: () => void;
    addToInput?: (url: string, anchor?: HTMLButtonElement) => Promise<void>;
  }
}

export function getLegacyBridge(): LegacyBridge {
  const bridge = window.__codexImageWebUI;
  if (!bridge) {
    throw new Error("WebUI legacy bridge is not initialized");
  }
  return bridge;
}

export function getState(): WebUIState {
  return getLegacyBridge().state;
}
