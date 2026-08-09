import { describe, expect, it } from "vitest";

import { ApiClient } from "@/api";
import { useConversationStore } from "@/stores";
import { parseConversationResponse, parseEntityId } from "@/types";

import { createFakeStoreHarness, RecordingHttpTransport } from "../streaming/fakes";
import { loadHttpGolden } from "../streaming/fixtures";

describe("conversation list ordering", () => {
  it("keeps a selected conversation in its existing list position", async () => {
    createFakeStoreHarness();
    const store = useConversationStore();
    const selected = parseConversationResponse(
      loadHttpGolden().conversation_detail,
    );
    const first = {
      ...selected,
      id: parseEntityId("121", "first conversation"),
      title: "First",
    };
    const last = {
      ...selected,
      id: parseEntityId("125", "last conversation"),
      title: "Last",
    };
    store.items = [first, selected, last];
    const client = new ApiClient(
      new RecordingHttpTransport([
        { status: 200, body: JSON.stringify(selected) },
      ]),
    );

    await store.select(selected.id, client);

    expect(store.items.map((conversation) => conversation.id)).toEqual([
      first.id,
      selected.id,
      last.id,
    ]);
    expect(store.current?.id).toBe(selected.id);
  });
});
