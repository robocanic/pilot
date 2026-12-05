import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
  type ComputedRef,
  type Ref,
} from "vue";

import type { MessageListEntry } from "@/components/message-list-model";
import { shouldFollowLatest } from "@/components/message-list-scroll";
import type { TurnViewModel } from "@/stores";
import type { EntityId } from "@/types";

export interface MessageListScrollOptions {
  readonly turns: () => readonly TurnViewModel[];
  readonly entries: ComputedRef<readonly MessageListEntry[]>;
  readonly loading: () => boolean;
  readonly hasMore: () => boolean;
  readonly loadingOlder: () => boolean;
  readonly onLoadOlder: () => void;
}

export interface MessageListScrollController {
  readonly scroller: Ref<HTMLElement | null>;
  readonly topSentinel: Ref<HTMLElement | null>;
  readonly followsLatest: Ref<boolean>;
  readonly showScrollToBottom: ComputedRef<boolean>;
  requestLoadOlder: () => void;
  updateFollowPreference: () => void;
  scrollToLatestIfFollowing: () => Promise<void>;
  jumpToLatest: () => void;
}

const BOTTOM_TOLERANCE_PX = 72;
const TOP_LOAD_THRESHOLD_PX = 64;

/**
 * Computes an O(1) tail signature so streaming token updates trigger auto-scroll
 * without concatenating historical message text across the entire conversation.
 */
function computeTailScrollSignature(
  entries: readonly MessageListEntry[],
): string {
  const count = entries.length;
  const last = entries[count - 1];
  if (last === undefined) {
    return "0";
  }
  if (last.kind === "user") {
    return `${count}:${last.key}:${last.content?.length ?? 0}`;
  }
  const itemCount = last.items.length;
  const lastItem = last.items[itemCount - 1];
  const lastItemSig =
    lastItem === undefined
      ? ""
      : lastItem.kind === "assistant"
        ? `${lastItem.key}:${lastItem.content.length}`
        : `${lastItem.key}:${lastItem.status}:${lastItem.argumentsText.length}:${lastItem.result?.length ?? 0}`;
  return `${count}:${last.key}:${last.streaming}:${last.turnStatus}:${last.error?.code ?? ""}:${last.usage?.total_tokens ?? ""}:${itemCount}:${lastItemSig}`;
}

export function useMessageListScroll(
  options: MessageListScrollOptions,
): MessageListScrollController {
  const scroller = ref<HTMLElement | null>(null);
  const topSentinel = ref<HTMLElement | null>(null);
  const followsLatest = ref(true);
  let suppressNextFollow = false;
  let topObserver: IntersectionObserver | null = null;
  let lastConversationId: EntityId | null =
    options.turns()[0]?.conversation_id ?? null;

  const showScrollToBottom = computed(
    () =>
      !followsLatest.value &&
      options.entries.value.length > 0 &&
      !options.loading(),
  );

  function requestLoadOlder(): void {
    if (!options.hasMore() || options.loadingOlder()) {
      return;
    }
    options.onLoadOlder();
  }

  function updateFollowPreference(): void {
    const element = scroller.value;
    if (element === null) {
      return;
    }
    followsLatest.value = shouldFollowLatest(
      element.scrollHeight,
      element.scrollTop,
      element.clientHeight,
      BOTTOM_TOLERANCE_PX,
    );
    if (
      options.hasMore() &&
      !options.loadingOlder() &&
      options.turns().length > 0 &&
      element.scrollTop <= TOP_LOAD_THRESHOLD_PX
    ) {
      requestLoadOlder();
    }
  }

  async function scrollToLatestIfFollowing(): Promise<void> {
    if (!followsLatest.value) {
      return;
    }
    await nextTick();
    const element = scroller.value;
    if (element !== null) {
      element.scrollTop = element.scrollHeight;
    }
  }

  function jumpToLatest(): void {
    followsLatest.value = true;
    const element = scroller.value;
    if (element !== null) {
      element.scrollTo({ top: element.scrollHeight, behavior: "smooth" });
    }
  }

  function detachTopObserver(): void {
    topObserver?.disconnect();
    topObserver = null;
  }

  function attachTopObserver(): void {
    detachTopObserver();
    if (
      typeof IntersectionObserver === "undefined" ||
      scroller.value === null ||
      topSentinel.value === null
    ) {
      return;
    }
    topObserver = new IntersectionObserver(
      (observed) => {
        if (observed.some((entry) => entry.isIntersecting)) {
          requestLoadOlder();
        }
      },
      {
        root: scroller.value,
        rootMargin: `${TOP_LOAD_THRESHOLD_PX}px 0px 0px 0px`,
      },
    );
    topObserver.observe(topSentinel.value);
  }

  watch(
    options.turns,
    (nextTurns, previousTurns) => {
      const prevFirst = previousTurns[0];
      const nextFirst = nextTurns[0];
      const nextConversationId = nextFirst?.conversation_id ?? null;
      if (nextConversationId === null) {
        followsLatest.value = true;
        lastConversationId = null;
        return;
      }
      if (nextConversationId !== lastConversationId) {
        followsLatest.value = true;
        lastConversationId = nextConversationId;
        return;
      }
      const element = scroller.value;
      if (element === null) {
        return;
      }
      const isPrepend =
        prevFirst !== undefined &&
        nextFirst !== undefined &&
        nextFirst.id !== prevFirst.id &&
        nextTurns.some((turn) => turn.id === prevFirst.id);
      if (!isPrepend) {
        return;
      }
      const prevScrollHeight = element.scrollHeight;
      const prevScrollTop = element.scrollTop;
      suppressNextFollow = true;
      void nextTick().then(() => {
        const current = scroller.value;
        if (current !== null) {
          const delta = current.scrollHeight - prevScrollHeight;
          if (delta > 0) {
            current.scrollTop = prevScrollTop + delta;
          }
        }
        suppressNextFollow = false;
      });
    },
    { flush: "pre" },
  );

  watch(
    () => computeTailScrollSignature(options.entries.value),
    () => {
      if (suppressNextFollow) {
        return;
      }
      void scrollToLatestIfFollowing();
    },
  );

  watch([scroller, topSentinel], () => {
    attachTopObserver();
  });

  onMounted(() => {
    void scrollToLatestIfFollowing().then(() => {
      attachTopObserver();
    });
  });

  onBeforeUnmount(() => {
    detachTopObserver();
  });

  return {
    scroller,
    topSentinel,
    followsLatest,
    showScrollToBottom,
    requestLoadOlder,
    updateFollowPreference,
    scrollToLatestIfFollowing,
    jumpToLatest,
  };
}
