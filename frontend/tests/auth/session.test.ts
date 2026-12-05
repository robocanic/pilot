import { beforeEach, describe, expect, it } from "vitest";

import { ApiClient, ApiError } from "@/api";
import { configureSessionEndedHandler, useSessionStore } from "@/stores";

import { createFakeStoreHarness, RecordingHttpTransport } from "../streaming/fakes";
import { AUTHENTICATED } from "./fixtures";

const AUTH_ERROR = JSON.stringify({
  error: {
    code: "auth_required",
    message: "Authentication is required.",
    request_id: "req_auth",
  },
});

beforeEach(() => {
  createFakeStoreHarness();
  configureSessionEndedHandler(null);
});

describe("session state machine", () => {
  it("single-flights bootstrap and commits all authenticated state atomically", async () => {
    const transport = new RecordingHttpTransport([
      { status: 200, body: JSON.stringify(AUTHENTICATED) },
    ]);
    const session = useSessionStore();
    const client = new ApiClient(transport);

    const [first, second] = await Promise.all([
      session.bootstrap(client),
      session.bootstrap(client),
    ]);

    expect(first).toEqual(second);
    expect(transport.requests).toHaveLength(1);
    expect(session.status).toBe("authenticated");
    expect(session.user).toEqual(AUTHENTICATED.user);
    expect(session.config).toEqual(AUTHENTICATED.config);
    expect(session.csrfToken).toBe(AUTHENTICATED.csrf_token);
  });

  it("maps bootstrap 401 to anonymous but keeps unknown on 503", async () => {
    const anonymous = useSessionStore();
    await expect(
      anonymous.bootstrap(
        new ApiClient(new RecordingHttpTransport([{ status: 401, body: AUTH_ERROR }])),
      ),
    ).rejects.toBeInstanceOf(ApiError);
    expect(anonymous.status).toBe("anonymous");

    createFakeStoreHarness();
    const unavailable = useSessionStore();
    await expect(
      unavailable.bootstrap(
        new ApiClient(
          new RecordingHttpTransport([
            {
              status: 503,
              body: JSON.stringify({
                error: {
                  code: "auth_service_unavailable",
                  message: "Authentication is temporarily unavailable.",
                  request_id: "req_unavailable",
                },
              }),
            },
          ]),
        ),
      ),
    ).rejects.toBeInstanceOf(ApiError);
    expect(unavailable.status).toBe("unknown");
    expect(unavailable.user).toBeNull();
    expect(unavailable.error).toBe("认证服务暂时不可用，请稍后重试。");
  });

  it("retains the authenticated state when logout is retryable", async () => {
    const session = useSessionStore();
    session.acceptAuthenticated(AUTHENTICATED);
    const client = new ApiClient(
      new RecordingHttpTransport([
        {
          status: 503,
          body: JSON.stringify({
            error: {
              code: "auth_service_unavailable",
              message: "Authentication is temporarily unavailable.",
              request_id: "req_logout",
            },
          }),
        },
      ]),
      {
        getCsrfToken: () => session.csrfToken,
        onUnauthorized: async () => undefined,
      },
    );

    await expect(session.logout(client)).rejects.toMatchObject({ status: 503 });
    expect(session.status).toBe("authenticated");
    expect(session.csrfToken).toBe(AUTHENTICATED.csrf_token);
  });
});
