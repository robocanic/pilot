import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/api";
import {
  clearToastHistory,
  configureToastSink,
  notifyError,
  notifyToast,
  type ToastOptions,
} from "@/errors";

describe("toast notification service", () => {
  const received: ToastOptions[] = [];

  beforeEach(() => {
    received.length = 0;
    clearToastHistory();
    configureToastSink((options) => {
      received.push(options);
    });
  });

  afterEach(() => {
    configureToastSink(null);
    vi.useRealTimers();
  });

  it("emits Chinese error toast and suppresses request_aborted", () => {
    const aborted = new ApiError(0, "request_aborted", "cancelled", null);
    expect(notifyError(aborted, "turn_send")).toBeNull();
    expect(received).toHaveLength(0);

    const apiError = new ApiError(
      404,
      "conversation_not_found",
      "Conversation not found.",
      "req-1",
    );
    const result = notifyError(apiError, "conversation_open");
    expect(result?.message).toBe("该对话不存在或已被删除。");
    expect(received).toEqual([
      {
        message: "该对话不存在或已被删除。",
        type: "error",
        duration: 4000,
        showClose: true,
      },
    ]);
  });

  it("deduplicates identical rapid toasts within the window and allows later repeats", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-05T12:00:00Z"));

    notifyToast("网络异常，请重试。", "error");
    notifyToast("网络异常，请重试。", "error");
    expect(received).toHaveLength(1);

    vi.advanceTimersByTime(1600);
    notifyToast("网络异常，请重试。", "error");
    expect(received).toHaveLength(2);
  });
});
