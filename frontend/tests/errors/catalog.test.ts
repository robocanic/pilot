import { describe, expect, it } from "vitest";

import { ApiError } from "@/api";
import { isSilentError, resolveCodeError, resolveUserError } from "@/errors";

describe("error catalog", () => {
  it.each([
    "invalid_credentials",
    "email_unavailable",
    "auth_required",
    "auth_service_unavailable",
    "csrf_failed",
    "request_validation_failed",
    "conversation_not_found",
    "turn_not_found",
    "conversation_agent_busy",
    "invalid_message_content",
    "message_too_long",
    "invalid_conversation_title",
    "client_message_id_conflict",
    "agent_loop_quota_exceeded",
    "agent_launcher_unavailable",
    "agent_launcher_closed",
    "message_persistence_failed",
    "invalid_cursor",
    "invalid_page_size",
    "invalid_turn_ids",
    "turn_data_inconsistent",
    "current_user_unavailable",
    "agent_execution_failed",
    "agent_invalid_tool_call",
    "server_restarted",
    "tool_not_found",
    "tool_invalid_arguments",
    "tool_timeout",
    "tool_output_too_large",
    "tool_execution_failed",
    "tool_batch_invalid",
    "tool_call_duplicate",
    "tool_batch_aborted",
    "invalid_url",
    "target_not_allowed",
    "target_not_public",
    "redirect_not_followed",
    "unsupported_content_type",
    "response_too_large",
    "cursor_expired",
    "stream_missing",
    "terminal_stream_missing",
    "corrupt_event",
    "network_error",
    "request_timeout",
    "request_aborted",
    "invalid_server_response",
    "unexpected_http_error",
    "stream_interrupted",
    "internal_server_error",
    "service_not_ready",
    "route_not_found",
    "method_not_allowed",
  ])("maps known code %s to Chinese user-facing copy", (code) => {
    const resolved = resolveCodeError(code, "generic", "req-1");
    expect(resolved.code).toBe(code);
    expect(resolved.requestId).toBe("req-1");
    expect(/[\u4e00-\u9fff]/u.test(resolved.message)).toBe(true);
  });

  it("never leaks raw English backend messages on unknown codes or plain Errors", () => {
    const apiError = new ApiError(
      404,
      "conversation_not_found",
      "Conversation not found.",
      "req-404",
    );
    const resolvedKnown = resolveUserError(apiError, "conversation_open");
    expect(resolvedKnown.message).toBe("该对话不存在或已被删除。");
    expect(resolvedKnown.requestId).toBe("req-404");

    const unknownApi = new ApiError(
      500,
      "unmapped_backend_code",
      "Raw internal SQL error details",
      "req-500",
    );
    const resolvedUnknown = resolveUserError(unknownApi, "conversation_rename");
    expect(resolvedUnknown.message).toBe("无法重命名这个对话，请稍后重试。");
    expect(resolvedUnknown.message).not.toContain("Raw internal");

    const plainError = new Error("TypeError: failed to fetch");
    const resolvedPlain = resolveUserError(plainError, "turn_send");
    expect(resolvedPlain.message).toBe("消息发送失败，草稿已保留。");
    expect(resolvedPlain.message).not.toContain("TypeError");
  });

  it("applies context-specific overrides for login, register, logout, and delete", () => {
    const netErr = new ApiError(0, "network_error", "offline", null);
    expect(resolveUserError(netErr, "login").message).toBe(
      "登录服务暂时不可用，请稍后重试。",
    );
    expect(resolveUserError(netErr, "register").message).toBe(
      "注册服务暂时不可用，请稍后重试。",
    );
    expect(resolveUserError(netErr, "logout").message).toBe(
      "暂时无法退出，请稍后重试。",
    );
    const busyErr = new ApiError(409, "conversation_agent_busy", "busy", "req-9");
    expect(resolveUserError(busyErr, "conversation_delete").message).toBe(
      "该对话正在回复中，请等待回复完成后再删除。",
    );
  });

  it("marks request_aborted as silent", () => {
    const aborted = new ApiError(0, "request_aborted", "cancelled", null);
    const timeout = new ApiError(0, "request_timeout", "timed out", null);
    expect(isSilentError(aborted)).toBe(true);
    expect(isSilentError(timeout)).toBe(false);
    expect(isSilentError(new Error("boom"))).toBe(false);
  });
});
