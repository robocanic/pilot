import { createSSRApp, defineComponent, h } from "vue";
import { renderToString } from "vue/server-renderer";
import { describe, expect, it } from "vitest";

import { AppShell } from "@/components";

const DrawerStub = defineComponent({
  name: "ElDrawer",
  setup(_props, { slots }) {
    return () => h("div", slots.default?.());
  },
});

const DropdownStub = defineComponent({
  name: "ElDropdown",
  setup(_props, { slots }) {
    return () => h("div", [slots.default?.(), slots.dropdown?.()]);
  },
});

const DropdownMenuStub = defineComponent({
  name: "ElDropdownMenu",
  setup(_props, { slots }) {
    return () => h("ul", slots.default?.());
  },
});

const DropdownItemStub = defineComponent({
  name: "ElDropdownItem",
  setup(_props, { slots }) {
    return () => h("li", slots.default?.());
  },
});

async function renderShell(): Promise<string> {
  const app = createSSRApp({
    render: () =>
      h(
        AppShell,
        {
          mobileOpen: false,
          sidebarCollapsed: false,
          displayName: "Mera User",
          logoutLoading: false,
          "onUpdate:mobileOpen": () => undefined,
          "onUpdate:sidebarCollapsed": () => undefined,
        },
        {
          sidebar: () => h("nav"),
          header: () => h("h2", "Conversation"),
          default: () => h("div"),
          composer: () => h("div"),
        },
      ),
  });
  app.component("ElDrawer", DrawerStub);
  app.component("ElDropdown", DropdownStub);
  app.component("ElDropdownMenu", DropdownMenuStub);
  app.component("ElDropdownItem", DropdownItemStub);
  return renderToString(app);
}

describe("workspace account actions", () => {
  it("shows logout for every authenticated account", async () => {
    const rendered = await renderShell();

    expect(rendered).toContain("Mera User");
    expect(rendered).toContain("退出登录");
  });
});
