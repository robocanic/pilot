import { createPinia } from "pinia";
import { createApp } from "vue";
import ElementPlus from "element-plus";
import ElementPlusX from "vue-element-plus-x";

import "element-plus/dist/index.css";
import "vue-element-plus-x/styles/index.css";
import "@/styles/global.css";

import App from "./App.vue";
import { createAppRouter } from "./router";

const app = createApp(App);
app.use(createPinia());
app.use(createAppRouter());
app.use(ElementPlus);
app.use(ElementPlusX);
app.mount("#app");
