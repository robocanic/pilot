declare module "markdown-it" {
  export type MarkdownItOptions = Readonly<{
    html?: boolean;
    linkify?: boolean;
    breaks?: boolean;
    typographer?: boolean;
  }>;

  export default class MarkdownIt {
    public constructor(options?: MarkdownItOptions);
    public render(source: string): string;
  }
}
