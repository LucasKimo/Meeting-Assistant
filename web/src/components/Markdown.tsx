import { Fragment, type ReactNode } from "react";

// A small Markdown renderer for chatbot answers. It builds React elements directly
// (no innerHTML), so anything HTML-like in an answer is shown as text, never run.
//
// Supported: # headings, paragraphs, **bold**, *italic* / _italic_, `code`, ~~strike~~,
// [links](https://…) (http/https/mailto only), - / * / 1. lists (nested by indent),
// > quotes, ``` code blocks, | tables |, and --- rules. Anything else is plain text.

/* ---------------- inline ---------------- */

const INLINE =
  /(`+)([\s\S]*?[^`])\1(?!`)|\*\*([\s\S]+?)\*\*|__([\s\S]+?)__|~~([\s\S]+?)~~|\*([^\s*][\s\S]*?)\*|(?<![\w])_([^\s_][\s\S]*?)_(?![\w])|\[([^\]]+)\]\(([^)\s]+)\)/g;

const SAFE_URL = /^(https?:\/\/|mailto:)/i;

function inline(text: string, key = "i"): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    const k = `${key}-${n++}`;
    if (m[2] !== undefined) out.push(<code key={k}>{m[2].trim()}</code>);
    else if (m[3] !== undefined || m[4] !== undefined) out.push(<strong key={k}>{inline(m[3] ?? m[4], k)}</strong>);
    else if (m[5] !== undefined) out.push(<del key={k}>{inline(m[5], k)}</del>);
    else if (m[6] !== undefined || m[7] !== undefined) out.push(<em key={k}>{inline(m[6] ?? m[7], k)}</em>);
    else if (m[8] !== undefined) {
      const href = m[9];
      out.push(
        SAFE_URL.test(href) ? (
          <a key={k} href={href} target="_blank" rel="noopener noreferrer">
            {inline(m[8], k)}
          </a>
        ) : (
          <Fragment key={k}>{m[0]}</Fragment>
        ),
      );
    }
    last = at + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

/** Lines inside one paragraph keep their line breaks. */
function lines(text: string, key: string): ReactNode[] {
  return text.split("\n").flatMap((line, i) => (i === 0 ? inline(line, `${key}-${i}`) : [<br key={`${key}-br${i}`} />, ...inline(line, `${key}-${i}`)]));
}

/* ---------------- blocks ---------------- */

const LIST_ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const TABLE_SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;

const cells = (row: string) =>
  row
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());

interface ListNode {
  ordered: boolean;
  start: number;
  items: { text: string; children: ListNode[] }[];
}

/** Turn consecutive list lines into nested lists using their indentation.
 *  A top-level item of the other kind (1. after -, or - after 1.) starts a new list. */
function parseLists(rows: string[]): ListNode[] {
  const roots: ListNode[] = [];
  let root: ListNode = { ordered: false, start: 1, items: [] };
  const stack: { indent: number; list: ListNode }[] = [];
  for (const row of rows) {
    const m = LIST_ITEM.exec(row);
    if (!m) {
      // continuation line: append to the last item
      const top = stack[stack.length - 1]?.list ?? root;
      const item = top.items[top.items.length - 1];
      if (item) item.text += `\n${row.trim()}`;
      continue;
    }
    const indent = m[1].replace(/\t/g, "  ").length;
    const ordered = /\d/.test(m[2]);
    while (stack.length && stack[stack.length - 1].indent > indent) stack.pop();
    if (stack.length === 1 && stack[0].indent === indent && root.items.length && root.ordered !== ordered) {
      roots.push(root);
      root = { ordered: false, start: 1, items: [] };
      stack.length = 0;
    }
    let target: ListNode;
    if (!stack.length) {
      root.ordered = ordered;
      root.start = ordered ? parseInt(m[2], 10) : 1;
      stack.push({ indent, list: root });
      target = root;
    } else if (stack[stack.length - 1].indent < indent) {
      const parent = stack[stack.length - 1].list;
      const owner = parent.items[parent.items.length - 1];
      const child: ListNode = { ordered, start: ordered ? parseInt(m[2], 10) : 1, items: [] };
      if (owner) owner.children.push(child);
      else parent.items.push({ text: "", children: [child] });
      stack.push({ indent, list: child });
      target = child;
    } else {
      target = stack[stack.length - 1].list;
    }
    target.items.push({ text: m[3], children: [] });
  }
  if (root.items.length) roots.push(root);
  return roots;
}

function renderList(list: ListNode, key: string): ReactNode {
  const items = list.items.map((it, i) => (
    <li key={`${key}-${i}`}>
      {lines(it.text, `${key}-${i}`)}
      {it.children.map((c, j) => renderList(c, `${key}-${i}-${j}`))}
    </li>
  ));
  return list.ordered ? (
    <ol key={key} start={list.start !== 1 ? list.start : undefined}>
      {items}
    </ol>
  ) : (
    <ul key={key}>{items}</ul>
  );
}

function blocks(src: string): ReactNode[] {
  const rows = src.replace(/\r\n?/g, "\n").split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  let n = 0;
  const key = () => `b${n++}`;

  while (i < rows.length) {
    const row = rows[i];

    if (!row.trim()) {
      i++;
      continue;
    }

    // ``` fenced code
    const fence = /^\s*(```|~~~)\s*([\w+-]*)\s*$/.exec(row);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < rows.length && !rows[i].trim().startsWith(fence[1])) body.push(rows[i++]);
      i++; // closing fence (or end)
      out.push(
        <pre key={key()}>
          <code>{body.join("\n")}</code>
        </pre>,
      );
      continue;
    }

    // # heading (rendered one level down so the page keeps a single h1)
    const h = /^\s*(#{1,6})\s+(.*?)\s*#*\s*$/.exec(row);
    if (h) {
      const level = Math.min(6, h[1].length + 2);
      const Tag = `h${level}` as "h3";
      out.push(<Tag key={key()}>{inline(h[2])}</Tag>);
      i++;
      continue;
    }

    // --- rule
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(row)) {
      out.push(<hr key={key()} />);
      i++;
      continue;
    }

    // table: header row, separator row, body rows
    if (row.includes("|") && i + 1 < rows.length && TABLE_SEP.test(rows[i + 1])) {
      const head = cells(row);
      const body: string[][] = [];
      i += 2;
      while (i < rows.length && rows[i].includes("|") && rows[i].trim()) body.push(cells(rows[i++]));
      const k = key();
      out.push(
        <div className="md-table" key={k}>
          <table>
            <thead>
              <tr>
                {head.map((c, j) => (
                  <th key={j}>{inline(c, `${k}-h${j}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {body.map((r, ri) => (
                <tr key={ri}>
                  {head.map((_, j) => (
                    <td key={j}>{inline(r[j] ?? "", `${k}-${ri}-${j}`)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // > quote
    if (/^\s*>/.test(row)) {
      const body: string[] = [];
      while (i < rows.length && /^\s*>/.test(rows[i])) body.push(rows[i++].replace(/^\s*>\s?/, ""));
      out.push(<blockquote key={key()}>{blocks(body.join("\n"))}</blockquote>);
      continue;
    }

    // lists (indented continuation lines stay with their item)
    if (LIST_ITEM.test(row)) {
      const body: string[] = [];
      while (i < rows.length && rows[i].trim() && (LIST_ITEM.test(rows[i]) || /^\s+\S/.test(rows[i]))) body.push(rows[i++]);
      for (const list of parseLists(body)) out.push(renderList(list, key()));
      continue;
    }

    // paragraph: until a blank line or the start of another block
    const body: string[] = [];
    while (
      i < rows.length &&
      rows[i].trim() &&
      !/^\s*(```|~~~|#{1,6}\s|>)/.test(rows[i]) &&
      !/^\s*([-*_])(\s*\1){2,}\s*$/.test(rows[i]) &&
      !LIST_ITEM.test(rows[i]) &&
      !(rows[i].includes("|") && i + 1 < rows.length && TABLE_SEP.test(rows[i + 1]))
    ) {
      body.push(rows[i++]);
    }
    // A line that looked like the start of a block but was not one (e.g. "```js note"):
    // keep it as text so the loop always moves forward.
    if (!body.length) body.push(rows[i++]);
    const k = key();
    out.push(<p key={k}>{lines(body.join("\n"), k)}</p>);
  }
  return out;
}

export function Markdown({ text }: { text: string }) {
  return <div className="md">{blocks(text)}</div>;
}
