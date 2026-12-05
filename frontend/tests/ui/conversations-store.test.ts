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

  it("keeps existing list position on refresh instead of moving older conversation to top", async () => {
    createFakeStoreHarness();
    const store = useConversationStore();
    const target = parseConversationResponse(
      loadHttpGolden().conversation_detail,
    );
    const newer = {
      ...target,
      id: parseEntityId("126", "newer conversation"),
      title: "Newer",
    };
    store.items = [newer, target];
    const updatedTarget = { ...target, agent_status: "idle" as const };
    const client = new ApiClient(
      new RecordingHttpTransport([
        { status: 200, body: JSON.stringify(updatedTarget) },
      ]),
    );

    await store.refresh(target.id, client);

    expect(store.items.map((c) => c.id)).toEqual([newer.id, target.id]);
  });

  it("acceptSubmitted sets current and moves conversation to top", () => {
    createFakeStoreHarness();
    const store = useConversationStore();
    const first = parseConversationResponse(loadHttpGolden().conversation_detail);
    const second = {
      ...first,
      id: parseEntityId("127", "second conversation"),
      title: "Second",
    };
    store.items = [first, second];

    store.acceptSubmitted(second);

    expect(store.current?.id).toBe(second.id);
    expect(store.items.map((c) => c.id)).toEqual([second.id, first.id]);
  });
});
