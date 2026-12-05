import {
  type ConversationListResponse,
  type ConversationResponse,
  type ConversationSubmitRequest,
  type ConversationUpdate,
  type CursorPageQuery,
  type EntityId,
  type TurnSubmissionResponse,
  parseConversationListResponse,
  parseConversationResponse,
  parseTurnSubmissionResponse,
} from "@/types";

import { type HttpClientCore, encodeEntityId } from "./client";

export type ListQuery = CursorPageQuery;

export type ConversationsApi = Readonly<{
  listConversations: (
    query?: ListQuery,
    signal?: AbortSignal,
  ) => Promise<ConversationListResponse>;
  submitConversationTurn: (
    input: ConversationSubmitRequest,
    signal?: AbortSignal,
  ) => Promise<TurnSubmissionResponse>;
  getConversation: (
    conversationId: EntityId,
    signal?: AbortSignal,
  ) => Promise<ConversationResponse>;
  updateConversation: (
    conversationId: EntityId,
    input: ConversationUpdate,
    signal?: AbortSignal,
  ) => Promise<ConversationResponse>;
  deleteConversation: (
    conversationId: EntityId,
    signal?: AbortSignal,
  ) => Promise<void>;
}>;

export function createConversationsApi(core: HttpClientCore): ConversationsApi {
  return {
    listConversations(
      query: ListQuery = {},
      signal?: AbortSignal,
    ): Promise<ConversationListResponse> {
      return core.requestJson(
        "GET",
        `/conversations${buildListQuery(query)}`,
        parseConversationListResponse,
        undefined,
        signal,
      );
    },
    submitConversationTurn(
      input: ConversationSubmitRequest,
      signal?: AbortSignal,
    ): Promise<TurnSubmissionResponse> {
      return core.requestJson(
        "POST",
        "/conversations",
        parseTurnSubmissionResponse,
        input,
        signal,
        202,
      );
    },
    getConversation(
      conversationId: EntityId,
      signal?: AbortSignal,
    ): Promise<ConversationResponse> {
      return core.requestJson(
        "GET",
        `/conversations/${encodeEntityId(conversationId)}`,
        parseConversationResponse,
        undefined,
        signal,
      );
    },
    updateConversation(
      conversationId: EntityId,
      input: ConversationUpdate,
      signal?: AbortSignal,
    ): Promise<ConversationResponse> {
      return core.requestJson(
        "PATCH",
        `/conversations/${encodeEntityId(conversationId)}`,
        parseConversationResponse,
        input,
        signal,
      );
    },
    deleteConversation(
      conversationId: EntityId,
      signal?: AbortSignal,
    ): Promise<void> {
      return core.requestVoid(
        "DELETE",
        `/conversations/${encodeEntityId(conversationId)}`,
        signal,
        204,
        "protected",
      );
    },
  };
}

export function buildListQuery(query: ListQuery): string {
  const params = new URLSearchParams();
  if (query.cursor !== undefined) {
    params.set("cursor", query.cursor);
  }
  if (query.limit !== undefined) {
    params.set("limit", String(query.limit));
  }
  const result = params.toString();
  return result.length === 0 ? "" : `?${result}`;
}
