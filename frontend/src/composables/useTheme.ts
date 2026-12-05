import { readonly, ref, type Ref } from "vue";

export type ThemeMode = "light" | "dark";

export interface ThemeStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export interface ThemeEnvironment {
  readonly storage: ThemeStorage | null;
  readonly prefersDark: () => boolean;
  readonly applyToRoot: (theme: ThemeMode) => void;
}

export interface ThemeController {
  readonly theme: Readonly<Ref<ThemeMode>>;
  setTheme(next: ThemeMode): void;
  toggleTheme(): void;
}

export const THEME_STORAGE_KEY = "pilot-theme";

const sharedTheme = ref<ThemeMode>("light");
let sharedInitialized = false;

function isThemeMode(value: unknown): value is ThemeMode {
  return value === "light" || value === "dark";
}

function getBrowserStorage(): ThemeStorage | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function browserPrefersDark(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

export function applyThemeToDocument(theme: ThemeMode): void {
  if (typeof document === "undefined") {
    return;
  }
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.classList.toggle("dark", theme === "dark");
}

function createBrowserEnvironment(): ThemeEnvironment {
  return {
    storage: getBrowserStorage(),
    prefersDark: browserPrefersDark,
    applyToRoot: applyThemeToDocument,
  };
}

export function resolveInitialTheme(
  env: ThemeEnvironment = createBrowserEnvironment(),
): ThemeMode {
  try {
    const stored = env.storage?.getItem(THEME_STORAGE_KEY);
    if (isThemeMode(stored)) {
      return stored;
    }
  } catch {
    // Ignore storage access failures and fall back to system preference.
  }
  return env.prefersDark() ? "dark" : "light";
}

export function initTheme(
  env: ThemeEnvironment = createBrowserEnvironment(),
): ThemeMode {
  const initial = resolveInitialTheme(env);
  sharedTheme.value = initial;
  sharedInitialized = true;
  env.applyToRoot(initial);
  return initial;
}

export function useTheme(customEnv?: ThemeEnvironment): ThemeController {
  if (customEnv !== undefined) {
    const localTheme = ref<ThemeMode>(resolveInitialTheme(customEnv));
    customEnv.applyToRoot(localTheme.value);

    function setLocalTheme(next: ThemeMode): void {
      localTheme.value = next;
      customEnv?.applyToRoot(next);
      try {
        customEnv?.storage?.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // Ignore storage write errors in restricted browsing contexts.
      }
    }

    return {
      theme: readonly(localTheme),
      setTheme: setLocalTheme,
      toggleTheme(): void {
        setLocalTheme(localTheme.value === "dark" ? "light" : "dark");
      },
    };
  }

  const browserEnv = createBrowserEnvironment();
  if (!sharedInitialized) {
    initTheme(browserEnv);
  }

  function setSharedTheme(next: ThemeMode): void {
    sharedTheme.value = next;
    browserEnv.applyToRoot(next);
    try {
      browserEnv.storage?.setItem(THEME_STORAGE_KEY, next);
    } catch {
      // Ignore storage write errors in restricted browsing contexts.
    }
  }

  return {
    theme: readonly(sharedTheme),
    setTheme: setSharedTheme,
    toggleTheme(): void {
      setSharedTheme(sharedTheme.value === "dark" ? "light" : "dark");
    },
  };
}
