export type StreamingMarkdownRendererProps = Readonly<{
  markdown: string;
  allowHtml: false;
  enableAnimate: true;
  enableLatex: false;
  enableShiki: false;
  enableMermaid: false;
  sanitize: true;
  sanitizeOptions: Readonly<{
    sanitizeOptions: Readonly<{
      attributes: Readonly<{
        span: readonly [readonly ["className", "x-md-animated-word"]];
      }>;
    }>;
  }>;
  customAttrs: Readonly<{
    a: () => Readonly<{
      target: "_blank";
      rel: "noopener noreferrer";
    }>;
  }>;
}>;

const safeExternalLinkAttributes = {
  a: () => ({
    target: "_blank",
    rel: "noopener noreferrer",
  }) as const,
} as const;

export function createStreamingMarkdownRendererProps(
  markdown: string,
): StreamingMarkdownRendererProps {
  return {
    markdown,
    allowHtml: false,
    enableAnimate: true,
    enableLatex: false,
    enableShiki: false,
    enableMermaid: false,
    sanitize: true,
    sanitizeOptions: {
      sanitizeOptions: {
        attributes: {
          span: [["className", "x-md-animated-word"]],
        },
      },
    },
    customAttrs: safeExternalLinkAttributes,
  };
}
