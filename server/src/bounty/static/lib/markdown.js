// A small Markdown reader for the guide (guide.md): headings, paragraphs, lists, tables, code blocks, quotes, and
// inline `code`, **bold** and [links](#today). It builds elements with h(), so text is only ever text: nothing is
// parsed as HTML. Links go to the app's own screens (#...) or open http(s) pages in a new tab; anything else is text.

import { h } from "./ui.js";

const INLINE = /(`[^`]+`)|(\*\*[^*]+\*\*)|(\[[^\]]+\]\([^)\s]+\))/g;

function link(text, href) {
  if (href.startsWith("#")) return h("a", { href, class: "md-link" }, ...inline(text));
  if (/^https?:\/\//.test(href)) return h("a", { href, target: "_blank", rel: "noopener noreferrer" }, ...inline(text));
  return text;
}

/** The inline pieces of one line, as nodes and strings. */
export function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const t = m[0];
    if (m[1]) out.push(h("code", {}, t.slice(1, -1)));
    else if (m[2]) out.push(h("strong", {}, ...inline(t.slice(2, -2))));
    else {
      const [, label, href] = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(t);
      out.push(link(label, href));
    }
    last = m.index + t.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const cells = (row) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

/** Elements for a block of Markdown. */
export function markdown(src) {
  const lines = src.replace(/<!--[\s\S]*?-->/g, "").split("\n");
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i++; continue; }
    if (line.startsWith("```")) {
      const code = [];
      for (i++; i < lines.length && !lines[i].startsWith("```"); i++) code.push(lines[i]);
      i++;
      out.push(h("pre", { class: "md-code" }, h("code", {}, code.join("\n"))));
    } else if (/^#{2,4} /.test(line)) {
      const level = Math.min(line.indexOf(" ") + 1, 4); // ## in a part reads as h3, under the part's own h2
      out.push(h(`h${level}`, {}, ...inline(line.replace(/^#+ /, ""))));
      i++;
    } else if (line.startsWith(">")) {
      const q = [];
      for (; i < lines.length && lines[i].startsWith(">"); i++) q.push(lines[i].replace(/^>\s?/, ""));
      const tryIt = /^\*\*Try it:?\*\*/.test(q[0]);
      out.push(h("aside", { class: `md-quote${tryIt ? " md-try" : ""}` }, ...markdown(q.join("\n"))));
    } else if (line.startsWith("|") && lines[i + 1]?.match(/^\|[\s|:-]+\|$/)) {
      const head = cells(line);
      const rows = [];
      for (i += 2; i < lines.length && lines[i].startsWith("|"); i++) rows.push(cells(lines[i]));
      out.push(h("div", { class: "md-table" }, h("table", {},
        h("thead", {}, h("tr", {}, head.map((c) => h("th", { scope: "col" }, ...inline(c))))),
        h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, ...inline(c)))))))));
    } else if (/^(- |\d+\. )/.test(line)) {
      const ordered = /^\d/.test(line);
      const items = [];
      for (; i < lines.length && /^(- |\d+\. |\s{2,}\S)/.test(lines[i]); i++) {
        if (/^\s/.test(lines[i]) && items.length) items[items.length - 1] += " " + lines[i].trim();
        else items.push(lines[i].replace(/^(- |\d+\. )/, ""));
      }
      out.push(h(ordered ? "ol" : "ul", { class: "md-list" }, items.map((t) => h("li", {}, ...inline(t)))));
    } else {
      const para = [lines[i++].trim()]; // the first line always, so a stray "|" can't stall the loop
      for (; i < lines.length && lines[i].trim() && !/^(```|#{2,4} |>|\||- |\d+\. )/.test(lines[i]); i++) para.push(lines[i].trim());
      out.push(h("p", {}, ...inline(para.join(" "))));
    }
  }
  return out;
}
