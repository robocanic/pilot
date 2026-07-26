import {
  createRenderer,
  isRef,
  ssrContextKey,
  type App,
  type Component,
  type Ref,
} from "vue";

export type TestNode = {
  type: string;
  text: string | null;
  props: Record<string, unknown>;
  children: TestNode[];
  parent: TestNode | null;
  scrollHeight: number;
  scrollTop: number;
  clientHeight: number;
  focusCount: number;
  selectCount: number;
  focus: () => void;
  select: () => void;
};

function createNode(type: string, text: string | null = null): TestNode {
  const node: TestNode = {
    type,
    text,
    props: {},
    children: [],
    parent: null,
    scrollHeight: type === "message-scroller" ? 500 : 0,
    scrollTop: type === "message-scroller" ? 400 : 0,
    clientHeight: type === "message-scroller" ? 100 : 0,
    focusCount: 0,
    selectCount: 0,
    focus: () => {
      node.focusCount += 1;
    },
    select: () => {
      node.selectCount += 1;
    },
  };
  return node;
}

function insertNode(child: TestNode, parent: TestNode, anchor: TestNode | null): void {
  child.parent = parent;
  if (anchor === null) {
    parent.children.push(child);
    return;
  }
  const index = parent.children.indexOf(anchor);
  if (index === -1) {
    parent.children.push(child);
    return;
  }
  parent.children.splice(index, 0, child);
}

const renderer = createRenderer<TestNode, TestNode>({
  patchProp(element, key, _previous, next): void {
    if (next === null || next === undefined) {
      delete element.props[key];
      return;
    }
    element.props[key] = next;
  },
  insert(child, parent, anchor): void {
    insertNode(child, parent, anchor ?? null);
  },
  remove(child): void {
    const parent = child.parent;
    if (parent === null) {
      return;
    }
    parent.children = parent.children.filter((item) => item !== child);
    child.parent = null;
  },
  createElement(type): TestNode {
    return createNode(type);
  },
  createText(text): TestNode {
    return createNode("#text", text);
  },
  createComment(text): TestNode {
    return createNode("#comment", text);
  },
  setText(node, text): void {
    node.text = text;
  },
  setElementText(node, text): void {
    const child = createNode("#text", text);
    child.parent = node;
    node.children = [child];
  },
  parentNode(node): TestNode | null {
    return node.parent;
  },
  nextSibling(node): TestNode | null {
    const parent = node.parent;
    if (parent === null) {
      return null;
    }
    const index = parent.children.indexOf(node);
    return parent.children[index + 1] ?? null;
  },
  querySelector(): TestNode | null {
    return null;
  },
  setScopeId(element, id): void {
    element.props[id] = true;
  },
  cloneNode(node): TestNode {
    return cloneTestNode(node);
  },
  insertStaticContent(content, parent, anchor): [TestNode, TestNode] {
    const node = createNode("#static", content);
    insertNode(node, parent, anchor);
    return [node, node];
  },
});

export function mountForTest(
  component: Component,
  props: Record<string, unknown>,
): Readonly<{
  app: App<TestNode>;
  root: TestNode;
}> {
  const root = createNode("root");
  const app = renderer.createApp(component, props);
  app.provide(ssrContextKey, { modules: new Set<string>() });
  app.mount(root);
  return { app, root };
}

export function runScriptSetup(
  component: unknown,
  props: object,
  context: unknown,
): Record<string, unknown> {
  if (!isReflectTarget(component)) {
    throw new Error("Compiled component is not an object.");
  }
  const setup: unknown = Reflect.get(component, "setup");
  if (typeof setup !== "function") {
    throw new Error("Compiled component does not expose setup.");
  }
  const result: unknown = Reflect.apply(setup, component, [props, context]);
  if (!isRecord(result)) {
    throw new Error("Compiled script setup did not return bindings.");
  }
  return { ...result };
}

export function readBindingRef(
  bindings: Readonly<Record<string, unknown>>,
  key: string,
): Ref<unknown> {
  const value = bindings[key];
  if (!isRef(value)) {
    throw new Error(`Binding ${key} is not a ref.`);
  }
  return value;
}

export function invokeBinding(
  bindings: Readonly<Record<string, unknown>>,
  key: string,
  ...args: readonly unknown[]
): unknown {
  const value = bindings[key];
  if (typeof value !== "function") {
    throw new Error(`Binding ${key} is not callable.`);
  }
  return Reflect.apply(value, undefined, args);
}

export async function trigger(
  node: TestNode,
  eventName: string,
  ...args: readonly unknown[]
): Promise<unknown> {
  const handler = node.props[eventName];
  if (typeof handler !== "function") {
    throw new Error(`Node ${node.type} has no ${eventName} handler.`);
  }
  const result: unknown = Reflect.apply(handler, undefined, args);
  return await result;
}

export function findTestNode(root: TestNode, type: string): TestNode {
  if (root.type === type) {
    return root;
  }
  for (const child of root.children) {
    const found = findTestNodeOrNull(child, type);
    if (found !== null) {
      return found;
    }
  }
  throw new Error(`Unable to find test node ${type}.`);
}

function findTestNodeOrNull(root: TestNode, type: string): TestNode | null {
  if (root.type === type) {
    return root;
  }
  for (const child of root.children) {
    const found = findTestNodeOrNull(child, type);
    if (found !== null) {
      return found;
    }
  }
  return null;
}

function cloneTestNode(node: TestNode): TestNode {
  const cloned = createNode(node.type, node.text);
  cloned.props = { ...node.props };
  cloned.scrollHeight = node.scrollHeight;
  cloned.scrollTop = node.scrollTop;
  cloned.clientHeight = node.clientHeight;
  cloned.children = node.children.map((child) => {
    const clonedChild = cloneTestNode(child);
    clonedChild.parent = cloned;
    return clonedChild;
  });
  return cloned;
}

function isReflectTarget(value: unknown): value is object {
  return (
    (typeof value === "object" && value !== null) ||
    typeof value === "function"
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
