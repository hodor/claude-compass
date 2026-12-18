// A browser page stand-in for the tests of the page script. `installPage(doc, html)`
// parses the body of an HTML text into a stand-in document and gives it the
// measuring surface a page script reads: element rectangles, a tree walker over
// text nodes and a range that reports the rectangle of a stretch of text.
//
// The layout is fixed so a measurement is the same on every run:
//   card i          x 40, y 100 + 700 i, 900 wide, 600 high
//   picture of a card (svg or img with an id)   20 right and 80 below the card's corner, 360 by 180
//   an id inside a picture, k-th in order       100 by 60, 20 + 130 k right of the picture's corner, 20 below it
//   a stretch of text                           8 per character, 60 characters to a line from 20 right and
//                                               300 below the card's corner, 20 per line, 16 high
//
// `doc` is a document with createElement, createElementNS, createTextNode,
// querySelectorAll, closest and getBoundingClientRect on its elements, that
// keeps an element's rectangle in `_rect` as { x, y, width, height }.

"use strict";

const SVG_NS = "http://www.w3.org/2000/svg";
const VOID_HTML = new Set(["meta", "link", "br", "hr", "img", "input", "source", "base", "col", "area", "embed", "param", "track", "wbr"]);
const RAW_TEXT = new Set(["script", "style"]);

function decode(text) {
  return text.replace(/&quot;/g, '"').replace(/&#39;|&apos;/g, "'").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
}

function readAttributes(text) {
  const attrs = [];
  const pattern = /([^\s=\/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let hit;
  while ((hit = pattern.exec(text))) attrs.push([hit[1], decode(hit[2] !== undefined ? hit[2] : hit[3] !== undefined ? hit[3] : hit[4] !== undefined ? hit[4] : "")]);
  return attrs;
}

function textNodesOf(el) {
  const out = [];
  const walk = (node) => {
    for (const child of node.childNodes) {
      if (child.nodeType === 3) out.push(child);
      else if (child.nodeType === 1) walk(child);
    }
  };
  walk(el);
  return out;
}

function parseInto(doc, parent, html) {
  const token = /<!--[\s\S]*?-->|<(\/?)([a-zA-Z][\w:-]*)((?:"[^"]*"|'[^']*'|[^>"'])*)>|[^<]+|</g;
  const stack = [{ el: parent, tag: null, svg: false }];
  let at = 0;
  let hit;
  token.lastIndex = 0;
  while ((hit = token.exec(html))) {
    const top = stack[stack.length - 1];
    if (hit[0].startsWith("<!--")) continue;
    if (hit[2] === undefined) {
      top.el.appendChild(doc.createTextNode(decode(hit[0])));
      continue;
    }
    const name = hit[2].toLowerCase();
    if (hit[1] === "/") {
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tag === name) { stack.length = i; break; }
      }
      continue;
    }
    const svg = top.svg || name === "svg";
    const el = svg ? doc.createElementNS(SVG_NS, name) : doc.createElement(name);
    for (const [k, v] of readAttributes(hit[3].replace(/\/\s*$/, ""))) el.setAttribute(k, v);
    top.el.appendChild(el);
    const selfClosed = /\/\s*$/.test(hit[3]) || (!svg && VOID_HTML.has(name));
    if (RAW_TEXT.has(name) && !svg) {
      const close = new RegExp(`</${name}\\s*>`, "i");
      const rest = html.slice(token.lastIndex);
      const end = close.exec(rest);
      const raw = end ? rest.slice(0, end.index) : rest;
      if (raw) el.appendChild(doc.createTextNode(raw));
      token.lastIndex += end ? end.index + end[0].length : rest.length;
      continue;
    }
    if (!selfClosed) stack.push({ el, tag: name, svg });
    at = token.lastIndex;
  }
  return at;
}

function rect(x, y, width, height) { return { x, y, width, height }; }

function layout(doc) {
  const cards = doc.querySelectorAll("[data-card-id]");
  cards.forEach((card, i) => {
    const box = rect(40, 100 + 700 * i, 900, 600);
    card._rect = box;
    let nextTop = null;
    let inside = 0;
    for (const el of card.querySelectorAll("[id]")) {
      if (el.localName === "svg" || el.localName === "img") {
        el._rect = rect(box.x + 20, box.y + 80, 360, 180);
        nextTop = el;
        inside = 0;
      } else if (nextTop && el.closest("svg") === nextTop) {
        el._rect = rect(nextTop._rect.x + 20 + 130 * inside, nextTop._rect.y + 20, 100, 60);
        inside++;
      }
    }
  });
  doc.createTreeWalker = (root) => {
    const list = textNodesOf(root);
    let i = 0;
    return { nextNode: () => list[i++] || null };
  };
  doc.createRange = () => {
    const r = {
      setStart(node, i) { r.node = node; r.start = i; },
      setEnd(node, i) { r.end = i; },
      getBoundingClientRect() {
        const card = r.node.parentNode.closest("[data-card-id]");
        let before = 0;
        for (const node of textNodesOf(card)) {
          if (node === r.node) break;
          before += node.data.length;
        }
        const first = before + r.start;
        const line = Math.floor(first / 60);
        const x = card._rect.x + 20 + (first % 60) * 8;
        const y = card._rect.y + 300 + line * 20;
        const width = (r.end - r.start) * 8;
        return { x, y, width, height: 16, left: x, top: y, right: x + width, bottom: y + 16 };
      },
    };
    return r;
  };
}

// The body of `html` in `doc`'s body, with its attributes, and a state block
// holding `options.state` (a text) when it is given.
function installPage(doc, html, options = {}) {
  const open = /<body\b((?:"[^"]*"|'[^']*'|[^>"'])*)>/i.exec(html);
  const close = html.toLowerCase().lastIndexOf("</body>");
  const inner = open ? html.slice(open.index + open[0].length, close < 0 ? html.length : close) : html;
  if (open) for (const [k, v] of readAttributes(open[1])) doc.body.setAttribute(k, v);
  parseInto(doc, doc.body, inner);
  if (options.state !== undefined && options.state !== null) {
    const holder = doc.createElement("script");
    holder.setAttribute("type", "application/json");
    holder.setAttribute("id", "compass-notes-state");
    holder.appendChild(doc.createTextNode(options.state));
    doc.body.appendChild(holder);
  }
  layout(doc);
  return doc;
}

module.exports = { installPage, SVG_NS };
