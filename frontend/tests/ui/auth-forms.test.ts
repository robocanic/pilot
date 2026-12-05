import { createSSRApp, defineComponent, h } from "vue";
import { renderToString } from "vue/server-renderer";
import { describe, expect, it, vi } from "vitest";

import LoginFormScript from "@/components/AppLoginForm.vue";
import RegisterFormScript from "@/components/AppRegisterForm.vue";
import { AppLoginForm, AppRegisterForm } from "@/components";

import {
  findTestNode,
  invokeBinding,
  mountForTest,
  readBindingRef,
  runScriptSetup,
  trigger,
} from "./renderer";

const InteractiveLoginForm = defineComponent({
  props: {
    loading: { type: Boolean, required: true },
    error: { type: String, default: null },
  },
  emits: {
    submit: (_value: Readonly<{ email: string; password: string }>): boolean => true,
  },
  setup(props, context) {
    const bindings = runScriptSetup(LoginFormScript, props, context);
    const email = readBindingRef(bindings, "email");
    const password = readBindingRef(bindings, "password");
    return () =>
      h("login-harness", [
        h("email-input", { onInput: (value: string) => (email.value = value) }),
        h("password-input", {
          onInput: (value: string) => (password.value = value),
        }),
        h("submit-button", { onClick: () => invokeBinding(bindings, "submit") }),
      ]);
  },
});

const InteractiveRegisterForm = defineComponent({
  props: {
    loading: { type: Boolean, required: true },
    error: { type: String, default: null },
  },
  emits: {
    submit: (_value: Readonly<{
      email: string;
      display_name: string;
      password: string;
    }>): boolean => true,
  },
  setup(props, context) {
    const bindings = runScriptSetup(RegisterFormScript, props, context);
    const email = readBindingRef(bindings, "email");
    const displayName = readBindingRef(bindings, "displayName");
    const password = readBindingRef(bindings, "password");
    return () =>
      h("register-harness", [
        h("email-input", { onInput: (value: string) => (email.value = value) }),
        h("name-input", {
          onInput: (value: string) => (displayName.value = value),
        }),
        h("password-input", {
          onInput: (value: string) => (password.value = value),
        }),
        h("submit-button", { onClick: () => invokeBinding(bindings, "submit") }),
      ]);
  },
});

describe("authentication forms", () => {
  it("renders accessible autocomplete fields and leaves password paste available", async () => {
    const login = await renderToString(
      createSSRApp({
        render: () => h(AppLoginForm, { loading: false, error: null }),
      }),
    );
    const register = await renderToString(
      createSSRApp({
        render: () => h(AppRegisterForm, { loading: false, error: null }),
      }),
    );

    expect(login).toContain('autocomplete="email"');
    expect(login).toContain('autocomplete="current-password"');
    expect(register).toContain('autocomplete="name"');
    expect(register).toContain('autocomplete="new-password"');
    expect(login).toContain('minlength="8"');
    expect(login).toContain('maxlength="32"');
    expect(register).toContain('minlength="8"');
    expect(register).toContain('maxlength="32"');
    expect(`${login}${register}`).not.toContain("onpaste");
  });

  it("trims identifiers but submits password bytes unchanged", async () => {
    const loginSubmit = vi.fn();
    const login = mountForTest(InteractiveLoginForm, {
      loading: false,
      error: null,
      onSubmit: loginSubmit,
    });
    await trigger(findTestNode(login.root, "email-input"), "onInput", " user@example.com ");
    await trigger(findTestNode(login.root, "password-input"), "onInput", " password with spaces ");
    await trigger(findTestNode(login.root, "submit-button"), "onClick");
    expect(loginSubmit).toHaveBeenCalledWith({
      email: "user@example.com",
      password: " password with spaces ",
    });

    const registerSubmit = vi.fn();
    const register = mountForTest(InteractiveRegisterForm, {
      loading: false,
      error: null,
      onSubmit: registerSubmit,
    });
    await trigger(findTestNode(register.root, "email-input"), "onInput", " new@example.com ");
    await trigger(findTestNode(register.root, "name-input"), "onInput", " Mera User ");
    await trigger(findTestNode(register.root, "password-input"), "onInput", " exact password value ");
    await trigger(findTestNode(register.root, "submit-button"), "onClick");
    expect(registerSubmit).toHaveBeenCalledWith({
      email: "new@example.com",
      display_name: "Mera User",
      password: " exact password value ",
    });
  });

  it("suppresses duplicate submit while pending", async () => {
    const submit = vi.fn();
    const mounted = mountForTest(InteractiveLoginForm, {
      loading: true,
      error: null,
      onSubmit: submit,
    });
    const button = findTestNode(mounted.root, "submit-button");
    await trigger(button, "onClick");
    await trigger(button, "onClick");
    expect(submit).not.toHaveBeenCalled();
  });

  it("blocks login and register submit when client validation fails", async () => {
    const loginSubmit = vi.fn();
    const login = mountForTest(InteractiveLoginForm, {
      loading: false,
      error: null,
      onSubmit: loginSubmit,
    });
    await trigger(findTestNode(login.root, "email-input"), "onInput", "invalid-email");
    await trigger(findTestNode(login.root, "password-input"), "onInput", "short");
    await trigger(findTestNode(login.root, "submit-button"), "onClick");
    expect(loginSubmit).not.toHaveBeenCalled();

    const registerSubmit = vi.fn();
    const register = mountForTest(InteractiveRegisterForm, {
      loading: false,
      error: null,
      onSubmit: registerSubmit,
    });
    await trigger(findTestNode(register.root, "name-input"), "onInput", "   ");
    await trigger(findTestNode(register.root, "email-input"), "onInput", "ok@example.com");
    await trigger(findTestNode(register.root, "password-input"), "onInput", "12345678");
    await trigger(findTestNode(register.root, "submit-button"), "onClick");
    expect(registerSubmit).not.toHaveBeenCalled();
  });
});
