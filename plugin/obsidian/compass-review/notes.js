// Note layer of the Compass Review add-on: anchoring functions.
//
// A mark is recorded against a plain-data model of a page:
//
//   page    = { slides: [slide] }
//   slide   = { id, title, number, cards: [card] }
//   card    = { id, title, text, box, runs: [run], elements: [element] }
//   run     = { start, end, box }     a stretch of card.text and where it is drawn
//   element = { id, kind, box }       a picture, diagram node or diagram edge
//   box     = { x, y, w, h }          page coordinates
//
// A record is { slideId, cardId, elementId, share, quote, prefix, suffix,
// slideTitle, cardTitle, byHand }. `share` is the area as fractions of the
// element's box (the card's box when elementId is null). Slide and card titles
// are kept for the agent's check and never place a mark.

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CompassNotes = api;
})(typeof self !== "undefined" ? self : this, function () {
  const CONTEXT_CHARS = 32;
  const EPSILON = 1e-9;
  const SCORE_TIE = 1e-9;
  // A quote window needs this similarity to count as the quoted text.
  const MIN_QUOTE_SIMILARITY = 0.75;
  // The weighted quote and context similarity a card needs to take a mark.
  const MIN_TOTAL_SCORE = 0.6;
  const QUOTE_WEIGHT = 0.6;
  const CONTEXT_WEIGHT = 0.2;

  function allCards(page) {
    const out = [];
    for (const slide of page.slides) {
      for (const card of slide.cards) out.push({ slide, card });
    }
    return out;
  }

  function overlaps(a, b) {
    return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
  }

  function contains(outer, inner) {
    return (
      inner.x >= outer.x - EPSILON &&
      inner.y >= outer.y - EPSILON &&
      inner.x + inner.w <= outer.x + outer.w + EPSILON &&
      inner.y + inner.h <= outer.y + outer.h + EPSILON
    );
  }

  function shareOf(area, box) {
    return { x: (area.x - box.x) / box.w, y: (area.y - box.y) / box.h, w: area.w / box.w, h: area.h / box.h };
  }

  function boxFromShare(share, box) {
    return { x: box.x + share.x * box.w, y: box.y + share.y * box.h, w: share.w * box.w, h: share.h * box.h };
  }

  // The smallest element whose box holds the whole area, or null.
  function smallestElementHolding(card, area) {
    let best = null;
    for (const el of card.elements || []) {
      if (!contains(el.box, area)) continue;
      if (best === null || el.box.w * el.box.h < best.box.w * best.box.h) best = el;
    }
    return best;
  }

  // The recorded mark for an area drawn over a card.
  function recordAnchor(page, { cardId, area }) {
    const hit = allCards(page).find((e) => e.card.id === cardId);
    if (!hit) throw new Error(`no card with id ${cardId}`);
    const { slide, card } = hit;
    const element = smallestElementHolding(card, area);
    const base = element ? element.box : card.box;
    const covered = (card.runs || []).filter((r) => overlaps(r.box, area));
    let quote = "";
    let prefix = "";
    let suffix = "";
    if (covered.length > 0) {
      const start = Math.min(...covered.map((r) => r.start));
      const end = Math.max(...covered.map((r) => r.end));
      quote = card.text.slice(start, end);
      prefix = card.text.slice(Math.max(0, start - CONTEXT_CHARS), start);
      suffix = card.text.slice(end, end + CONTEXT_CHARS);
    }
    return {
      slideId: slide.id,
      cardId: card.id,
      elementId: element ? element.id : null,
      share: shareOf(area, base),
      quote,
      prefix,
      suffix,
      slideTitle: slide.title,
      cardTitle: card.title,
      byHand: false,
    };
  }

  function levenshtein(a, b) {
    if (a === b) return 0;
    if (a.length === 0) return b.length;
    if (b.length === 0) return a.length;
    let prev = new Array(b.length + 1);
    for (let j = 0; j <= b.length; j++) prev[j] = j;
    for (let i = 1; i <= a.length; i++) {
      const cur = [i];
      for (let j = 1; j <= b.length; j++) {
        const cost = a.charCodeAt(i - 1) === b.charCodeAt(j - 1) ? 0 : 1;
        cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost);
      }
      prev = cur;
    }
    return prev[b.length];
  }

  function similarity(a, b) {
    const longest = Math.max(a.length, b.length);
    return longest === 0 ? 1 : 1 - levenshtein(a, b) / longest;
  }

  // Start positions of the quote in the text: exact matches when there are any,
  // otherwise every window of about the quote's length with its similarity.
  function quoteCandidates(text, quote) {
    const exact = [];
    for (let at = text.indexOf(quote); at !== -1; at = text.indexOf(quote, at + 1)) {
      exact.push({ start: at, end: at + quote.length, quoteScore: 1 });
    }
    if (exact.length > 0) return exact;
    const found = [];
    for (let size = quote.length - 2; size <= quote.length + 2; size++) {
      if (size < 1) continue;
      for (let start = 0; start + size <= text.length; start++) {
        const quoteScore = similarity(quote, text.slice(start, start + size));
        if (quoteScore >= MIN_QUOTE_SIMILARITY) found.push({ start, end: start + size, quoteScore });
      }
    }
    return found;
  }

  // The best weighted score of a record's quote and its context on one card, or 0.
  function scoreCard(card, record) {
    const text = card.text || "";
    if (!record.quote) return 0;
    let best = 0;
    for (const c of quoteCandidates(text, record.quote)) {
      const prefix = record.prefix || "";
      const suffix = record.suffix || "";
      const before = text.slice(Math.max(0, c.start - prefix.length), c.start);
      const after = text.slice(c.end, c.end + suffix.length);
      const total =
        QUOTE_WEIGHT * c.quoteScore +
        CONTEXT_WEIGHT * similarity(prefix, before) +
        CONTEXT_WEIGHT * similarity(suffix, after);
      if (total > best) best = total;
    }
    return best >= MIN_TOTAL_SCORE ? best : 0;
  }

  function unplaced(status) {
    return { status, slideId: null, cardId: null, elementId: null, box: null };
  }

  function placeOn(slide, card, record) {
    const element = record.elementId ? (card.elements || []).find((el) => el.id === record.elementId) : null;
    // A mark whose element is gone covers the whole card, since its share was measured against that element.
    const box = element || !record.elementId ? boxFromShare(record.share, element ? element.box : card.box) : { ...card.box };
    return {
      status: "placed",
      slideId: slide.id,
      cardId: card.id,
      elementId: element ? element.id : null,
      box,
    };
  }

  // Where a recorded mark sits on a (possibly revised) page: by card id first,
  // by quoted text second.
  function findAnchor(page, record) {
    const entries = allCards(page);
    const byId = entries.find((e) => e.card.id === record.cardId);
    if (byId) return placeOn(byId.slide, byId.card, record);
    if (!record.quote) return unplaced("removed");
    const scored = entries
      .map((e) => ({ e, score: scoreCard(e.card, record) }))
      .filter((s) => s.score > 0)
      .sort((a, b) => b.score - a.score);
    if (scored.length === 0) return unplaced("removed");
    if (scored.length > 1 && scored[0].score - scored[1].score < SCORE_TIE) return unplaced("ambiguous");
    return placeOn(scored[0].e.slide, scored[0].e.card, record);
  }

  // A moved or resized mark. A placement made by hand stays over an agent's move.
  function moveAnchor(record, share, by) {
    if (by !== "agent" && by !== "you") throw new Error(`unknown author ${by}`);
    if (by === "agent") {
      if (record.byHand) return record;
      return { ...record, share: { ...share } };
    }
    return { ...record, share: { ...share }, byHand: true };
  }

  return { recordAnchor, findAnchor, moveAnchor };
});
