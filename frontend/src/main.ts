import { createPinia } from "pinia";
import { createApp } from "vue";
import ElementPlus from "element-plus";
import ElementPlusX from "vue-element-plus-x";

import "element-plus/dist/index.css";
import "vue-element-plus-x/styles/index.css";
import "x-markdown-vue/style";
import "@/styles/global.css";

import App from "./App.vue";
import { initTheme, installAuthLifecycle } from "./composables";
import { createAppRouter } from "./router";

initTheme();

const app = createApp(App);
const pinia = createPinia();
app.use(pinia);
const router = createAppRouter();
installAuthLifecycle(router);
app.use(router);
app.use(ElementPlus);
app.use(ElementPlusX);
app.mount("#app");
