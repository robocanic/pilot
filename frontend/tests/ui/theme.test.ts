import { describe, expect, it } from "vitest";

import {
  applyThemeToDocument,
  resolveInitialTheme,
  THEME_STORAGE_KEY,
  useTheme,
  type ThemeEnvironment,
  type ThemeMode,
  type ThemeStorage,
} from "@/composables";

function createMemoryStorage(initial?: Readonly<Record<string, string>>): ThemeStorage & {
  values: Map<string, string>;
} {
  const values = new Map<string, string>(Object.entries(initial ?? {}));
  return {
    values,
    getItem(key: string): string | null {
      return values.get(key) ?? null;
    },
    setItem(key: string, value: string): void {
      values.set(key, value);
    },
  };
}

function createFakeEnvironment(options?: {
  stored?: string;
  prefersDark?: boolean;
}): {
  env: ThemeEnvironment;
  storage: ReturnType<typeof createMemoryStorage>;
  dataset: Record<string, string | undefined>;
  classes: Set<string>;
} {
  const storage = createMemoryStorage(
    options?.stored !== undefined ? { [THEME_STORAGE_KEY]: options.stored } : undefined,
  );
  const dataset: Record<string, string | undefined> = {};
  const classes = new Set<string>();
  const env: ThemeEnvironment = {
    storage,
    prefersDark: () => options?.prefersDark ?? false,
    applyToRoot: (theme: ThemeMode) => {
      dataset.theme = theme;
      if (theme === "dark") {
        classes.add("dark");
      } else {
        classes.delete("dark");
      }
    },
  };
  return { env, storage, dataset, classes };
}

describe("theme management", () => {
  it("falls back to system preference when no saved theme exists", () => {
    const light = createFakeEnvironment({ prefersDark: false });
    const dark = createFakeEnvironment({ prefersDark: true });

    expect(resolveInitialTheme(light.env)).toBe("light");
    expect(resolveInitialTheme(dark.env)).toBe("dark");
  });

  it("ignores corrupted storage values and falls back safely", () => {
    const fake = createFakeEnvironment({ stored: "neon-purple", prefersDark: true });

    expect(resolveInitialTheme(fake.env)).toBe("dark");
  });

  it("persists explicit theme changes and synchronizes root theme state", () => {
    const fake = createFakeEnvironment({ prefersDark: false });
    const controller = useTheme(fake.env);

    expect(controller.theme.value).toBe("light");
    expect(fake.dataset.theme).toBe("light");
    expect(fake.classes.has("dark")).toBe(false);

    controller.toggleTheme();
    expect(controller.theme.value).toBe("dark");
    expect(fake.storage.values.get(THEME_STORAGE_KEY)).toBe("dark");
    expect(fake.dataset.theme).toBe("dark");
    expect(fake.classes.has("dark")).toBe(true);

    controller.setTheme("light");
    expect(controller.theme.value).toBe("light");
    expect(fake.storage.values.get(THEME_STORAGE_KEY)).toBe("light");
    expect(fake.dataset.theme).toBe("light");
    expect(fake.classes.has("dark")).toBe(false);
  });

  it("is safe to call in SSR environments without document or window", () => {
    expect(() => applyThemeToDocument("dark")).not.toThrow();
    const controller = useTheme();
    expect(controller.theme.value === "light" || controller.theme.value === "dark").toBe(
      true,
    );
  });
});
