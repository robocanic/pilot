import { describe, expect, it } from "vitest";

import { ApiClient } from "@/api";
import { parseBootstrapResponse, ValidationError } from "@/types";

import { RecordingHttpTransport } from "../streaming/fakes";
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
    const transport = new RecordingHttpTransport([
      { status: 200, body: JSON.stringify(AUTHENTICATED) },
      { status: 201, body: JSON.stringify(AUTHENTICATED) },
      { status: 201, body: JSON.stringify(conversation()) },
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
    await client.createConversation();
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

function conversation(): object {
  return {
    id: "1",
    title: "New",
    status: "normal",
    agent_status: "idle",
    events_url: "/api/v1/conversations/1/events",
    last_error: null,
    created_at: "2026-08-09T00:00:00Z",
    updated_at: "2026-08-09T00:00:00Z",
  };
}
