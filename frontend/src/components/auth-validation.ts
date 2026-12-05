export function validateDisplayName(value: string): string | null {
  return value.trim().length === 0 ? "请输入你的称呼或店铺名。" : null;
}

export function validateEmail(value: string): string | null {
  const trimmed = value.trim();
  if (trimmed.length === 0) {
    return "请输入邮箱地址。";
  }
  if (!trimmed.includes("@")) {
    return "邮箱格式似乎有误，请检查是否包含 @。";
  }
  return null;
}

export function validatePassword(value: string, requiredHint = true): string | null {
  if (requiredHint && value.length === 0) {
    return "请输入密码。";
  }
  if (value.length < 8) {
    return "密码长度至少需要 8 位。";
  }
  if (value.length > 32) {
    return "密码长度不能超过 32 位。";
  }
  return null;
}
