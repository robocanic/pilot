import DOMPurify from "dompurify";
import MarkdownIt from "markdown-it";

const markdown = new MarkdownIt({
  html: false,
  linkify: true,
  breaks: true,
  typographer: false,
});

export function renderSafeMarkdown(source: string): string {
  const rendered = wrapTablesForOverflow(
    addSafeExternalLinkAttributes(markdown.render(source)),
  );
  if (typeof window === "undefined") {
    return rendered;
  }
  const purifier = DOMPurify(window);
  return purifier.sanitize(rendered, {
    FORBID_TAGS: ["script", "style", "iframe", "object", "embed", "form"],
    FORBID_ATTR: ["style"],
  });
}

function addSafeExternalLinkAttributes(rendered: string): string {
  return rendered.replace(
    /<a href=/gu,
    '<a target="_blank" rel="noopener noreferrer" href=',
  );
}

function wrapTablesForOverflow(rendered: string): string {
  return rendered
    .replace(/<table>/gu, '<div class="app-markdown__table-wrap"><table>')
    .replace(/<\/table>/gu, "</table></div>");
}
