import { describe, expect, it } from "vitest";

import { ApiClient } from "@/api";
import { parseBootstrapResponse, ValidationError } from "@/types";

import { RecordingHttpTransport } from "../streaming/fakes";
import { loadHttpGolden } from "../streaming/fixtures";
import { AUTHENTICATED } from "./fixtures";

describe("authentication transport contract", () => {
  it("validates the complete bootstrap response and rejects private fields", () => {
    expect(parseBootstrapResponse(AUTHENTICATED)).toEqual(AUTHENTICATED);
    expect(() =>
      parseBootstrapResponse({ ...AUTHENTICATED, session_token: "secret" }),
    ).toThrow(ValidationError);
    expect(() =>
      parseBootstrapResponse({
        ...AUTHENTICATED,
        user: { ...AUTHENTICATED.user, email: null },
      }),
    ).toThrow(ValidationError);
    expect(() =>
      parseBootstrapResponse({ ...AUTHENTICATED, csrf_token: "short" }),
    ).toThrow(ValidationError);
  });

  it("adds the in-memory CSRF token only to protected unsafe requests", async () => {
    const golden = loadHttpGolden();
    const transport = new RecordingHttpTransport([
      { status: 200, body: JSON.stringify(AUTHENTICATED) },
      { status: 201, body: JSON.stringify(AUTHENTICATED) },
      { status: 202, body: JSON.stringify(golden.turn_accepted) },
      { status: 200, body: JSON.stringify({ items: [], next_cursor: null }) },
      { status: 204, body: "" },
    ]);
    const client = new ApiClient(transport, {
      getCsrfToken: () => AUTHENTICATED.csrf_token,
      onUnauthorized: async () => undefined,
    });

    await client.login({ email: "user@example.com", password: "unchanged password" });
    await client.register({
      email: "user@example.com",
      display_name: "Pilot User",
      password: "unchanged password",
    });
    await client.submitConversationTurn({
      content: "你好",
      client_message_id: "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8",
    });
    await client.listConversations();
    await client.logout();

    expect(transport.requests.map((request) => request.headers)).toEqual([
      { "Content-Type": "application/json" },
      { "Content-Type": "application/json" },
      {
        "Content-Type": "application/json",
        "X-CSRF-Token": AUTHENTICATED.csrf_token,
      },
      undefined,
      { "X-CSRF-Token": AUTHENTICATED.csrf_token },
    ]);
  });
});
