import { ApiError } from "@/api/client";

export type ErrorSeverity = "error" | "warning" | "info";

export type ErrorContext =
  | "generic"
  | "bootstrap"
  | "login"
  | "register"
  | "logout"
  | "conversation_open"
  | "conversation_list"
  | "conversation_rename"
  | "conversation_delete"
  | "turn_send"
  | "turn_load"
  | "turn_messages"
  | "turn_execution"
  | "tool_execution"
  | "stream"
  | "copy";

export type UserFacingError = Readonly<{
  code: string;
  message: string;
  severity: ErrorSeverity;
  retryable: boolean;
  requestId: string | null;
}>;

type CatalogEntry = Readonly<{
  message: string;
  severity?: ErrorSeverity;
  retryable?: boolean;
}>;

const ERROR_CATALOG: Readonly<Record<string, CatalogEntry>> = {
  // Authentication & Security
  invalid_credentials: {
    message: "邮箱或密码不正确。",
    retryable: false,
  },
  email_unavailable: {
    message: "这个邮箱暂时无法用于注册。",
    retryable: false,
  },
  auth_required: {
    message: "登录状态已失效，请重新登录。",
    retryable: false,
  },
  auth_service_unavailable: {
    message: "认证服务暂时不可用，请稍后重试。",
    retryable: true,
  },
  csrf_failed: {
    message: "安全校验已过期，请重试刚才的操作。",
    retryable: true,
  },
  request_validation_failed: {
    message: "提交的内容格式不符合要求，请检查后重试。",
    retryable: false,
  },

  // Conversations & Turn Submission
  conversation_not_found: {
    message: "该对话不存在或已被删除。",
    retryable: false,
  },
  turn_not_found: {
    message: "未找到对应的回复记录。",
    retryable: false,
  },
  conversation_agent_busy: {
    message: "当前对话仍在回复中，请等待完成后再操作。",
    severity: "warning",
    retryable: true,
  },
  invalid_message_content: {
    message: "消息内容不能为空或格式无效。",
    retryable: false,
  },
  message_too_long: {
    message: "消息内容超过长度限制，请精简后再发送。",
    retryable: false,
  },
  invalid_conversation_title: {
    message: "对话标题不能为空且不能超过长度限制。",
    retryable: false,
  },
  client_message_id_conflict: {
    message: "消息提交状态冲突，请重新发送。",
    retryable: true,
  },
  agent_loop_quota_exceeded: {
    message: "同时进行的回复过多，请等待已有回复完成后再试。",
    severity: "warning",
    retryable: true,
  },
  agent_launcher_unavailable: {
    message: "回复服务暂时繁忙，请稍后重试。",
    retryable: true,
  },
  agent_launcher_closed: {
    message: "服务正在维护或重启，请稍后重试。",
    retryable: true,
  },
  message_persistence_failed: {
    message: "消息保存失败，请稍后重试。",
    retryable: true,
  },
  invalid_cursor: {
    message: "列表分页状态已失效，请刷新页面后重试。",
    retryable: true,
  },
  invalid_page_size: {
    message: "分页参数无效，请刷新页面后重试。",
    retryable: false,
  },
  invalid_turn_ids: {
    message: "无法获取本页回复详情，请刷新页面后重试。",
    retryable: true,
  },
  turn_data_inconsistent: {
    message: "对话数据状态异常，请刷新页面后重试。",
    retryable: true,
  },
  current_user_unavailable: {
    message: "当前账号信息暂不可用，请重新登录。",
    retryable: false,
  },

  // Agent Loop & Tools
  agent_execution_failed: {
    message: "本轮回复未能顺利完成，请稍后重试。",
    retryable: true,
  },
  agent_invalid_tool_call: {
    message: "本轮工具调用参数异常，已中断当前回复，请重试。",
    retryable: true,
  },
  server_restarted: {
    message: "服务在回复过程中重启，本轮未能完成，请重试。",
    retryable: true,
  },
  tool_not_found: {
    message: "所需工具当前不可用。",
    retryable: false,
  },
  tool_invalid_arguments: {
    message: "工具调用参数无效。",
    retryable: false,
  },
  tool_timeout: {
    message: "工具执行超时，未能按时返回结果。",
    retryable: true,
  },
  tool_output_too_large: {
    message: "工具返回结果过大，超出处理限制。",
    retryable: false,
  },
  tool_execution_failed: {
    message: "工具执行失败，未能获取结果。",
    retryable: true,
  },
  tool_batch_invalid: {
    message: "本轮工具协同执行异常，已中断当前回复。",
    retryable: true,
  },
  tool_call_duplicate: {
    message: "检测到重复的工具调用，已中断当前回复。",
    retryable: true,
  },
  tool_batch_aborted: {
    message: "工具批量执行已中止。",
    retryable: true,
  },
  invalid_url: {
    message: "目标网页地址格式无效。",
    retryable: false,
  },
  target_not_allowed: {
    message: "该网页地址不在允许访问的范围内。",
    retryable: false,
  },
  target_not_public: {
    message: "该网页地址无法通过公网访问。",
    retryable: false,
  },
  redirect_not_followed: {
    message: "目标网页发生了跳转，未继续抓取。",
    retryable: false,
  },
  unsupported_content_type: {
    message: "目标资源不是受支持的文本内容。",
    retryable: false,
  },
  response_too_large: {
    message: "目标网页内容过大，超出抓取限制。",
    retryable: false,
  },

  // Stream Reset Reasons
  cursor_expired: {
    message: "实时流进度已过期，已自动同步最新状态。",
    severity: "warning",
    retryable: true,
  },
  stream_missing: {
    message: "实时流连接已重置，正在同步最新状态。",
    severity: "warning",
    retryable: true,
  },
  terminal_stream_missing: {
    message: "实时流已结束，已为你同步本轮最终状态。",
    severity: "info",
    retryable: false,
  },
  corrupt_event: {
    message: "实时消息格式异常，已重新同步当前轮次状态。",
    severity: "warning",
    retryable: true,
  },

  // Frontend Transport & Generic HTTP
  network_error: {
    message: "无法连接到麦芽，请检查网络后重试。",
    retryable: true,
  },
  request_timeout: {
    message: "请求超时，请检查网络后重试。",
    retryable: true,
  },
  request_aborted: {
    message: "请求已取消。",
    severity: "info",
    retryable: false,
  },
  invalid_server_response: {
    message: "服务返回了异常数据，请稍后重试。",
    retryable: true,
  },
  unexpected_http_error: {
    message: "请求未能完成，请稍后重试。",
    retryable: true,
  },
  stream_interrupted: {
    message: "实时连接已中断，正在尝试重新连接…",
    severity: "warning",
    retryable: true,
  },
  internal_server_error: {
    message: "麦芽服务出现临时异常，请稍后重试。",
    retryable: true,
  },
  service_not_ready: {
    message: "麦芽服务正在启动中，请稍后重试。",
    retryable: true,
  },
  route_not_found: {
    message: "请求的接口或资源不存在。",
    retryable: false,
  },
  method_not_allowed: {
    message: "当前操作不被支持。",
    retryable: false,
  },
};

const CONTEXT_OVERRIDES: Readonly<
  Partial<Record<ErrorContext, Readonly<Record<string, CatalogEntry>>>>
> = {
  login: {
    auth_service_unavailable: {
      message: "登录服务暂时不可用，请稍后重试。",
      retryable: true,
    },
    network_error: {
      message: "登录服务暂时不可用，请稍后重试。",
      retryable: true,
    },
    request_validation_failed: {
      message: "请检查邮箱和密码后重试。",
      retryable: false,
    },
  },
  register: {
    auth_service_unavailable: {
      message: "注册服务暂时不可用，请稍后重试。",
      retryable: true,
    },
    network_error: {
      message: "注册服务暂时不可用，请稍后重试。",
      retryable: true,
    },
    request_validation_failed: {
      message: "请检查显示名称、邮箱和密码要求。",
      retryable: false,
    },
  },
  logout: {
    auth_service_unavailable: {
      message: "暂时无法退出，请稍后重试。",
      retryable: true,
    },
    network_error: {
      message: "暂时无法退出，请稍后重试。",
      retryable: true,
    },
  },
  conversation_delete: {
    conversation_agent_busy: {
      message: "该对话正在回复中，请等待回复完成后再删除。",
      severity: "warning",
      retryable: true,
    },
  },
  turn_send: {
    network_error: {
      message: "消息发送失败，草稿已保留，请检查网络后重试。",
      retryable: true,
    },
    request_timeout: {
      message: "消息发送超时，草稿已保留，请稍后重试。",
      retryable: true,
    },
  },
};

const CONTEXT_FALLBACKS: Readonly<Record<ErrorContext, string>> = {
  generic: "操作未能完成，请稍后重试。",
  bootstrap: "无法连接到麦芽，请检查网络后重试。",
  login: "登录未能完成，请重试。",
  register: "账号未能创建，请重试。",
  logout: "退出登录未能完成，请重试。",
  conversation_open: "无法打开这个对话，请稍后重试。",
  conversation_list: "无法加载对话列表，请稍后重试。",
  conversation_rename: "无法重命名这个对话，请稍后重试。",
  conversation_delete: "无法删除这个对话，请稍后重试。",
  turn_send: "消息发送失败，草稿已保留。",
  turn_load: "无法加载更早对话，请稍后重试。",
  turn_messages: "步骤详情加载失败，请点击重试。",
  turn_execution: "本轮回复未能完成，请稍后重试。",
  tool_execution: "工具执行失败，未能获取结果。",
  stream: "实时连接出现异常，正在尝试恢复。",
  copy: "复制失败，请检查浏览器剪贴板权限。",
};

export function isSilentError(error: unknown): boolean {
  return error instanceof ApiError && error.code === "request_aborted";
}

export function resolveCodeError(
  code: string,
  context: ErrorContext = "generic",
  requestId: string | null = null,
): UserFacingError {
  const override = CONTEXT_OVERRIDES[context]?.[code];
  const entry = override ?? ERROR_CATALOG[code];
  if (entry !== undefined) {
    return {
      code,
      message: entry.message,
      severity: entry.severity ?? "error",
      retryable: entry.retryable ?? true,
      requestId,
    };
  }
  return {
    code,
    message: CONTEXT_FALLBACKS[context],
    severity: "error",
    retryable: true,
    requestId,
  };
}

export function resolveUserError(
  error: unknown,
  context: ErrorContext = "generic",
): UserFacingError {
  if (error instanceof ApiError) {
    return resolveCodeError(error.code, context, error.requestId);
  }
  if (isCodedErrorObject(error)) {
    return resolveCodeError(error.code, context, null);
  }
  return {
    code: "unknown_error",
    message: CONTEXT_FALLBACKS[context],
    severity: "error",
    retryable: true,
    requestId: null,
  };
}

function isCodedErrorObject(value: unknown): value is Readonly<{ code: string }> {
  return (
    typeof value === "object" &&
    value !== null &&
    "code" in value &&
    typeof value.code === "string" &&
    value.code.length > 0
  );
}
