import { describe, expect, it, vi } from "vitest";

import { submitComposerDraft } from "@/components/composer";

describe("AppChatComposer submission state", () => {
  it("clears the draft only after a successful send", async () => {
    const onSend = vi.fn<(content: string) => Promise<void>>().mockResolvedValue();

    const result = await submitComposerDraft("  Hello  ", 100, false, onSend);

    expect(onSend).toHaveBeenCalledWith("Hello");
    expect(result).toEqual({ clearDraft: true, error: null });
  });

  it("keeps the draft without duplicating error text when sending fails", async () => {
    const onSend = vi
      .fn<(content: string) => Promise<void>>()
      .mockRejectedValue(new Error("busy"));

    const result = await submitComposerDraft("Keep me", 100, false, onSend);

    expect(onSend).toHaveBeenCalledWith("Keep me");
    expect(result.clearDraft).toBe(false);
    expect(result.error).toBeNull();
  });

  it("validates empty and oversized content before calling the store", async () => {
    const onSend = vi.fn<(content: string) => Promise<void>>().mockResolvedValue();

    const empty = await submitComposerDraft("  ", 5, false, onSend);
    const oversized = await submitComposerDraft("123456", 5, false, onSend);

    expect(empty.error).toContain("请输入消息");
    expect(oversized.error).toContain("5 个字符");
    expect(onSend).not.toHaveBeenCalled();
  });
});
