import { describe, expect, it } from "vitest";

import { renderSafeMarkdown } from "@/components";

describe("AppMarkdown security boundary", () => {
  it("renders Markdown while keeping raw model HTML inert", () => {
    const rendered = renderSafeMarkdown(
      "# Hello\n<script>alert('x')</script>\n<img src=x onerror=alert(1)>",
    );

    expect(rendered).toContain("<h1>Hello</h1>");
    expect(rendered).not.toContain("<script");
    expect(rendered).not.toContain("<img");
  });

  it("rejects dangerous URLs and hardens generated external links", () => {
    const rendered = renderSafeMarkdown(
      "[unsafe](javascript:alert(1)) [safe](https://example.com)",
    );

    expect(rendered).not.toContain('href="javascript:');
    expect(rendered).toContain('target="_blank"');
    expect(rendered).toContain('rel="noopener noreferrer"');
    expect(rendered).toContain('href="https://example.com"');
  });
});
