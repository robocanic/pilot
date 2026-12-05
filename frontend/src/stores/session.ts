import { defineStore } from "pinia";

import { type ApiClient, ApiError, apiClient } from "@/api";
import { resolveUserError } from "@/errors";
import type {
  BootstrapResponse,
  CurrentUser,
  FrontendConfig,
  LoginRequest,
  RegisterRequest,
} from "@/types";

export type SessionStatus = "unknown" | "anonymous" | "authenticated";

type SessionState = {
  status: SessionStatus;
  user: CurrentUser | null;
  config: FrontendConfig | null;
  csrfToken: string | null;
  loading: boolean;
  error: string | null;
};

type SessionStore = ReturnType<typeof useSessionStore>;
const bootstrapFlights = new WeakMap<object, Promise<BootstrapResponse>>();
let sessionEndedHandler: (() => Promise<void>) | null = null;

export function configureSessionEndedHandler(
  handler: (() => Promise<void>) | null,
): void {
  sessionEndedHandler = handler;
}

export const useSessionStore = defineStore("session", {
  state: (): SessionState => ({
    status: "unknown",
    user: null,
    config: null,
    csrfToken: null,
    loading: false,
    error: null,
  }),
  getters: {
    isAuthenticated: (state): boolean => state.status === "authenticated",
  },
  actions: {
    async bootstrap(client: ApiClient = apiClient): Promise<BootstrapResponse> {
      const existing = bootstrapFlights.get(this);
      if (existing !== undefined) {
        return existing;
      }
      if (
        this.status === "authenticated" &&
        this.user !== null &&
        this.config !== null &&
        this.csrfToken !== null
      ) {
        return {
          user: this.user,
          config: this.config,
          csrf_token: this.csrfToken,
        };
      }
      const operation = this.performBootstrap(client);
      bootstrapFlights.set(this, operation);
      try {
        return await operation;
      } finally {
        bootstrapFlights.delete(this);
      }
    },
    async performBootstrap(client: ApiClient): Promise<BootstrapResponse> {
      this.loading = true;
      this.error = null;
      try {
        const result = await client.getBootstrap();
        this.acceptAuthenticated(result);
        return result;
      } catch (error: unknown) {
        if (error instanceof ApiError && error.status === 401) {
          this.markAnonymous();
        } else {
          this.error = resolveUserError(error, "bootstrap").message;
        }
        throw error;
      } finally {
        this.loading = false;
      }
    },
    async login(
      input: LoginRequest,
      client: ApiClient = apiClient,
    ): Promise<BootstrapResponse> {
      return this.authenticate(() => client.login(input), "login");
    },
    async register(
      input: RegisterRequest,
      client: ApiClient = apiClient,
    ): Promise<BootstrapResponse> {
      return this.authenticate(() => client.register(input), "register");
    },
    async authenticate(
      operation: () => Promise<BootstrapResponse>,
      context: "login" | "register" = "login",
    ): Promise<BootstrapResponse> {
      this.loading = true;
      this.error = null;
      try {
        const result = await operation();
        this.acceptAuthenticated(result);
        return result;
      } catch (error: unknown) {
        this.error = resolveUserError(error, context).message;
        throw error;
      } finally {
        this.loading = false;
      }
    },
    async logout(client: ApiClient = apiClient): Promise<void> {
      this.loading = true;
      this.error = null;
      try {
        await client.logout();
        if (sessionEndedHandler === null) {
          this.markAnonymous();
        } else {
          await sessionEndedHandler();
        }
      } catch (error: unknown) {
        this.error = resolveUserError(error, "logout").message;
        throw error;
      } finally {
        this.loading = false;
      }
    },
    acceptAuthenticated(result: BootstrapResponse): void {
      this.user = result.user;
      this.config = result.config;
      this.csrfToken = result.csrf_token;
      this.status = "authenticated";
      this.error = null;
    },
    markAnonymous(): void {
      this.status = "anonymous";
      this.user = null;
      this.config = null;
      this.csrfToken = null;
      this.error = null;
    },
    resetUnknown(): void {
      this.status = "unknown";
      this.user = null;
      this.config = null;
      this.csrfToken = null;
      this.error = null;
    },
  },
});

export type { SessionStore };
