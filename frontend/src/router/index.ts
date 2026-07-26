import {
  createRouter,
  createWebHistory,
  type Router,
  type RouterHistory,
  type RouteRecordRaw,
} from "vue-router";

import { ConversationWorkspaceView } from "@/views";

export const appRoutes: readonly RouteRecordRaw[] = [
  {
    path: "/",
    name: "home",
    component: ConversationWorkspaceView,
  },
  {
    path: "/c/:conversationId",
    name: "conversation",
    component: ConversationWorkspaceView,
  },
];

export function createAppRouter(
  history: RouterHistory = createWebHistory(),
): Router {
  return createRouter({
    history,
    routes: [...appRoutes],
  });
}
