import { ElMessage } from "element-plus";

import {
  type ErrorContext,
  type ErrorSeverity,
  type UserFacingError,
  isSilentError,
  resolveUserError,
} from "./catalog";

export type ToastOptions = Readonly<{
  message: string;
  type: ErrorSeverity;
  duration: number;
  showClose: boolean;
}>;

export type ToastSink = (options: ToastOptions) => void;

const DEFAULT_DURATION_MS = 4_000;
const DEDUPE_WINDOW_MS = 1_500;

let activeSink: ToastSink | null = null;
const recentToasts = new Map<string, number>();

function defaultToastSink(options: ToastOptions): void {
  if (typeof window === "undefined") {
    return;
  }
  ElMessage({
    message: options.message,
    type: options.type,
    duration: options.duration,
    showClose: options.showClose,
    grouping: true,
  });
}

export function configureToastSink(sink: ToastSink | null): void {
  activeSink = sink;
  recentToasts.clear();
}

export function clearToastHistory(): void {
  recentToasts.clear();
}

export function notifyToast(
  message: string,
  severity: ErrorSeverity = "info",
  duration: number = DEFAULT_DURATION_MS,
): void {
  const trimmed = message.trim();
  if (trimmed.length === 0) {
    return;
  }
  const now = Date.now();
  pruneExpired(now);
  const key = `${severity}:${trimmed}`;
  const lastShownAt = recentToasts.get(key);
  if (lastShownAt !== undefined && now - lastShownAt < DEDUPE_WINDOW_MS) {
    return;
  }
  recentToasts.set(key, now);
  const sink = activeSink ?? defaultToastSink;
  sink({
    message: trimmed,
    type: severity,
    duration,
    showClose: true,
  });
}

export function notifyError(
  error: unknown,
  context: ErrorContext = "generic",
): UserFacingError | null {
  if (isSilentError(error)) {
    return null;
  }
  const resolved = resolveUserError(error, context);
  notifyToast(resolved.message, resolved.severity);
  return resolved;
}

function pruneExpired(now: number): void {
  for (const [key, timestamp] of recentToasts) {
    if (now - timestamp >= DEDUPE_WINDOW_MS) {
      recentToasts.delete(key);
    }
  }
}
