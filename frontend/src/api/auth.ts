import {
  type BootstrapResponse,
  type LoginRequest,
  type RegisterRequest,
  parseBootstrapResponse,
} from "@/types";

import type { HttpClientCore } from "./client";

export type AuthApi = Readonly<{
  getBootstrap: (signal?: AbortSignal) => Promise<BootstrapResponse>;
  register: (
    input: RegisterRequest,
    signal?: AbortSignal,
  ) => Promise<BootstrapResponse>;
  login: (
    input: LoginRequest,
    signal?: AbortSignal,
  ) => Promise<BootstrapResponse>;
  logout: (signal?: AbortSignal) => Promise<void>;
}>;

export function createAuthApi(core: HttpClientCore): AuthApi {
  return {
    getBootstrap(signal?: AbortSignal): Promise<BootstrapResponse> {
      return core.requestJson(
        "GET",
        "/bootstrap",
        parseBootstrapResponse,
        undefined,
        signal,
        undefined,
        "bootstrap",
      );
    },
    register(
      input: RegisterRequest,
      signal?: AbortSignal,
    ): Promise<BootstrapResponse> {
      return core.requestJson(
        "POST",
        "/auth/register",
        parseBootstrapResponse,
        input,
        signal,
        201,
        "anonymous",
      );
    },
    login(
      input: LoginRequest,
      signal?: AbortSignal,
    ): Promise<BootstrapResponse> {
      return core.requestJson(
        "POST",
        "/auth/login",
        parseBootstrapResponse,
        input,
        signal,
        200,
        "anonymous",
      );
    },
    logout(signal?: AbortSignal): Promise<void> {
      return core.requestVoid("POST", "/auth/logout", signal, 204, "protected");
    },
  };
}
