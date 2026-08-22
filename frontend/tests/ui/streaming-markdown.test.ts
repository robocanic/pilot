import { describe, expect, it } from "vitest";

import { createStreamingMarkdownRendererProps } from "@/components/streaming-markdown";

describe("streaming Markdown renderer", () => {
  it("enables the Element-Plus-X v2 animation adapter with sanitization", () => {
    const props = createStreamingMarkdownRendererProps("**Streaming safely**");

    expect(props).toMatchObject({
      markdown: "**Streaming safely**",
      enableAnimate: true,
      sanitize: true,
      allowHtml: false,
      enableLatex: false,
      enableShiki: false,
      enableMermaid: false,
      sanitizeOptions: {
        sanitizeOptions: {
          attributes: {
            span: [["className", "x-md-animated-word"]],
          },
        },
      },
    });
    expect(props.customAttrs.a()).toEqual({
      target: "_blank",
      rel: "noopener noreferrer",
    });
  });
});
