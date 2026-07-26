import { defineStore } from "pinia";

import { type ApiClient, ApiError, apiClient } from "@/api";
import type { BootstrapResponse, CurrentUser, FrontendConfig } from "@/types";

type SessionState = {
  user: CurrentUser | null;
  config: FrontendConfig | null;
  loading: boolean;
  error: string | null;
};

export const useSessionStore = defineStore("session", {
  state: (): SessionState => ({
    user: null,
    config: null,
    loading: false,
    error: null,
  }),
  getters: {
    isReady: (state): boolean => state.user !== null && state.config !== null,
  },
  actions: {
    async load(client: ApiClient = apiClient): Promise<BootstrapResponse> {
      this.loading = true;
      this.error = null;
      try {
        const result = await client.getBootstrap();
        this.user = result.user;
        this.config = result.config;
        return result;
      } catch (error: unknown) {
        this.error = error instanceof ApiError ? error.message : "Unable to load the session.";
        throw error;
      } finally {
        this.loading = false;
      }
    },
    clear(): void {
      this.user = null;
      this.config = null;
      this.error = null;
    },
  },
});
