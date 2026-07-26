export type ComposerSubmissionResult = Readonly<{
  clearDraft: boolean;
  error: string | null;
}>;

export async function submitComposerDraft(
  draft: string,
  maxLength: number,
  disabled: boolean,
  onSend: (content: string) => Promise<void>,
): Promise<ComposerSubmissionResult> {
  const content = draft.trim();
  if (content.length === 0) {
    return {
      clearDraft: false,
      error: "Enter a message before sending.",
    };
  }
  if (content.length > maxLength) {
    return {
      clearDraft: false,
      error: `Message must be ${maxLength} characters or fewer.`,
    };
  }
  if (disabled) {
    return {
      clearDraft: false,
      error: null,
    };
  }
  try {
    await onSend(content);
    return {
      clearDraft: true,
      error: null,
    };
  } catch {
    return {
      clearDraft: false,
      error: "Message was not sent. Your draft has been kept.",
    };
  }
}
