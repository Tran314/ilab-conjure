// Notification state slice: owns the notification fields of WebUIState.
// All mutations go through the functions exported here; readers may still
// read the fields off WebUIState directly until later slices finish.
import type { TaskNotification, TaskNotificationSettings } from "./types";

export const MAX_TASK_NOTIFICATIONS = 30;
export const MAX_SEEN_TASK_NOTIFICATION_KEYS = 400;

export interface NotificationStateSlice {
  taskNotifications: TaskNotification[];
  taskNotificationUnreadCount: number;
  taskNotificationCenterOpen: boolean;
  taskNotificationToastTimerIds: number[];
  taskNotificationSettings: TaskNotificationSettings;
  taskNotificationSeenKeys: Set<string>;
}

export function defaultTaskNotificationSettings(): TaskNotificationSettings {
  return { inApp: true, system: false };
}

// ---- center open/close -------------------------------------------------

export function openNotificationCenterState(state: NotificationStateSlice): void {
  state.taskNotificationCenterOpen = true;
  state.taskNotifications = state.taskNotifications.map((notification) => ({
    ...notification,
    unread: false,
  }));
}

export function closeNotificationCenterState(state: NotificationStateSlice): boolean {
  if (!state.taskNotificationCenterOpen) return false;
  state.taskNotificationCenterOpen = false;
  return true;
}

// ---- notification list -------------------------------------------------

export function addTaskNotificationToState(
  state: NotificationStateSlice,
  notification: TaskNotification,
): void {
  state.taskNotifications = [notification, ...state.taskNotifications].slice(0, MAX_TASK_NOTIFICATIONS);
}

export function clearTaskNotificationsInState(state: NotificationStateSlice): void {
  state.taskNotifications = [];
}

export function markTaskNotificationReadInState(state: NotificationStateSlice, notificationId: string): void {
  state.taskNotifications = state.taskNotifications.map((notification) => (
    notification.id === notificationId ? { ...notification, unread: false } : notification
  ));
}

export function unreadTaskNotificationCount(state: NotificationStateSlice): number {
  return state.taskNotifications.filter((notification) => notification.unread).length;
}

export function syncUnreadTaskNotificationCount(state: NotificationStateSlice): number {
  const count = unreadTaskNotificationCount(state);
  state.taskNotificationUnreadCount = count;
  return count;
}

// ---- settings ----------------------------------------------------------

export function setTaskNotificationSettings(
  state: NotificationStateSlice,
  patch: Partial<TaskNotificationSettings>,
): void {
  state.taskNotificationSettings = { ...state.taskNotificationSettings, ...patch };
}

export function restoreTaskNotificationSettingsInState(
  state: NotificationStateSlice,
  stored: Partial<TaskNotificationSettings>,
  systemPermissionGranted: boolean,
): void {
  state.taskNotificationSettings = {
    inApp: stored.inApp !== false,
    system: stored.system === true && systemPermissionGranted,
  };
}

// ---- toast timers ------------------------------------------------------

export function registerTaskNotificationToastTimer(state: NotificationStateSlice, timerId: number): void {
  state.taskNotificationToastTimerIds.push(timerId);
}

export function unregisterTaskNotificationToastTimer(state: NotificationStateSlice, timerId: number): void {
  state.taskNotificationToastTimerIds = state.taskNotificationToastTimerIds.filter((id) => id !== timerId);
}

// ---- seen keys ---------------------------------------------------------

export function rememberTaskNotificationKey(state: NotificationStateSlice, key: string): void {
  state.taskNotificationSeenKeys.add(key);
  while (state.taskNotificationSeenKeys.size > MAX_SEEN_TASK_NOTIFICATION_KEYS) {
    const firstKey = state.taskNotificationSeenKeys.values().next().value;
    if (typeof firstKey !== "string") break;
    state.taskNotificationSeenKeys.delete(firstKey);
  }
}

export function restoreTaskNotificationSeenKeysInState(state: NotificationStateSlice, stored: unknown): void {
  state.taskNotificationSeenKeys = new Set(
    Array.isArray(stored) ? stored.filter((key): key is string => typeof key === "string") : [],
  );
}
