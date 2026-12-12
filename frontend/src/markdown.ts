import { marked } from "marked";
import TurndownService from "turndown";

marked.setOptions({ breaks: true });

const turndown = new TurndownService({ headingStyle: "atx", codeBlockStyle: "fenced" });
// Task lists: TipTap renders <ul data-type="taskList">; turndown has no
// native rule, so emit GitHub-style checkboxes.
turndown.addRule("taskListItem", {
  filter: (node) =>
    node.nodeName === "LI" && !!node.querySelector?.('input[type="checkbox"]'),
  replacement: (content, node) => {
    const el = node as HTMLElement;
    const checkbox = el.querySelector('input[type="checkbox"]') as HTMLInputElement | null;
    const box = checkbox?.checked ? "[x]" : "[ ]";
    const text = content.replace(/^\s+/, "").trim();
    return `- ${box} ${text}\n`;
  },
});
turndown.addRule("taskList", {
  filter: (node) => node.nodeName === "UL" && node.getAttribute?.("data-type") === "taskList",
  replacement: (content) => content,
});

export function markdownToHtml(markdown: string): string {
  if (!markdown.trim()) return "";
  return marked.parse(markdown, { async: false }) as string;
}

export function htmlToMarkdown(html: string): string {
  return turndown.turndown(html);
}
