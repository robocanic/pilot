import { createPinia } from "pinia";
import { createApp, h } from "vue";

const app = createApp({
  name: "CloudHarnessRoot",
  render: () => h("main"),
});

app.use(createPinia());
app.mount("#app");
