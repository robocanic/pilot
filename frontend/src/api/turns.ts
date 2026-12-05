import {
  type EntityId,
  type TurnListResponse,
  type TurnMessagesResponse,
  type TurnResponse,
  parseTurnListResponse,
  parseTurnMessagesResponse,
  parseTurnResponse,
  ValidationError,
} from "@/types";

import { type HttpClientCore, encodeEntityId } from "./client";
import { type ListQuery, buildListQuery } from "./conversations";

export type TurnsApi = Readonly<{
  listTurns: (
    conversationId: EntityId,
    query?: ListQuery,
    signal?: AbortSignal,
  ) => Promise<TurnListResponse>;
  getTurn: (
    conversationId: EntityId,
    turnId: EntityId,
    signal?: AbortSignal,
  ) => Promise<TurnResponse>;
  listTurnMessages: (
    conversationId: EntityId,
    turnIds: readonly EntityId[],
    signal?: AbortSignal,
  ) => Promise<TurnMessagesResponse>;
}>;

export function createTurnsApi(core: HttpClientCore): TurnsApi {
  return {
    listTurns(
      conversationId: EntityId,
      query: ListQuery = {},
      signal?: AbortSignal,
    ): Promise<TurnListResponse> {
      return core.requestJson(
        "GET",
        `/conversations/${encodeEntityId(conversationId)}/turns${buildListQuery(query)}`,
        parseTurnListResponse,
        undefined,
        signal,
      );
    },
    getTurn(
      conversationId: EntityId,
      turnId: EntityId,
      signal?: AbortSignal,
    ): Promise<TurnResponse> {
      return core.requestJson(
        "GET",
        `/conversations/${encodeEntityId(conversationId)}/turns/${encodeEntityId(turnId)}`,
        parseTurnResponse,
        undefined,
        signal,
      );
    },
    listTurnMessages(
      conversationId: EntityId,
      turnIds: readonly EntityId[],
      signal?: AbortSignal,
    ): Promise<TurnMessagesResponse> {
      return core.requestJson(
        "GET",
        `/conversations/${encodeEntityId(conversationId)}/messages${buildTurnIdsQuery(turnIds)}`,
        parseTurnMessagesResponse,
        undefined,
        signal,
      );
    },
  };
}

function buildTurnIdsQuery(turnIds: readonly EntityId[]): string {
  const params = new URLSearchParams();
  for (const turnId of new Set(turnIds)) {
    params.append("turn_id", turnId);
  }
  const result = params.toString();
  if (result.length === 0) {
    throw new ValidationError("turnIds must contain at least one turn ID");
  }
  return `?${result}`;
}
