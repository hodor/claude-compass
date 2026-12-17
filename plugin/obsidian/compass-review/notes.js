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
  // The weighted quote and context similarity a card needs to take a mark. A
  // quote hit alone stays below it, so the text before and after must agree too.
  const MIN_TOTAL_SCORE = 0.85;
  // A window that only resembles the quote also needs each side's context this similar.
  const MIN_CONTEXT_FOR_SIMILAR_QUOTE = 0.9;
  const QUOTE_WEIGHT = 0.4;
  const CONTEXT_WEIGHT = 0.3;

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

  // Fractions of a box; an axis with no extent has no fractions to take, so they are 0.
  function shareOf(area, box) {
    const along = (offset, extent) => (extent > 0 ? offset / extent : 0);
    return {
      x: along(area.x - box.x, box.w),
      y: along(area.y - box.y, box.h),
      w: along(area.w, box.w),
      h: along(area.h, box.h),
    };
  }

  function isShare(share) {
    return !!share && ["x", "y", "w", "h"].every((k) => typeof share[k] === "number" && Number.isFinite(share[k]));
  }

  function isHigh(code) {
    return code >= 0xd800 && code <= 0xdbff;
  }

  function isLow(code) {
    return code >= 0xdc00 && code <= 0xdfff;
  }

  // The up to CONTEXT_CHARS characters before `at`, without a split surrogate pair.
  function contextBefore(text, at) {
    let from = Math.max(0, at - CONTEXT_CHARS);
    if (from > 0 && isLow(text.charCodeAt(from))) from += 1;
    return text.slice(from, at);
  }

  // The up to CONTEXT_CHARS characters from `at`, without a split surrogate pair.
  function contextAfter(text, at) {
    let to = Math.min(text.length, at + CONTEXT_CHARS);
    if (to < text.length && isHigh(text.charCodeAt(to - 1))) to -= 1;
    return text.slice(at, to);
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
  function recordAnchor(page, spec) {
    const { cardId, area } = spec || {};
    if (!area || ![area.x, area.y, area.w, area.h].every((n) => typeof n === "number" && Number.isFinite(n))) {
      throw new Error("recordAnchor needs an area with finite x, y, w and h");
    }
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
      prefix = contextBefore(card.text, start);
      suffix = contextAfter(card.text, end);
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

  function exactCandidates(text, quote) {
    const found = [];
    for (let at = text.indexOf(quote); at !== -1; at = text.indexOf(quote, at + 1)) {
      found.push({ start: at, end: at + quote.length, quoteScore: 1 });
    }
    return found;
  }

  // Positions where some stretch of the text ends within `maxEdits` edits of the
  // quote (Sellers' approximate substring match, one pass over the text).
  function fuzzyEnds(text, quote, maxEdits) {
    const ends = [];
    let column = [];
    for (let i = 0; i <= quote.length; i++) column.push(i);
    for (let j = 1; j <= text.length; j++) {
      const next = [0];
      const code = text.charCodeAt(j - 1);
      for (let i = 1; i <= quote.length; i++) {
        const cost = quote.charCodeAt(i - 1) === code ? 0 : 1;
        next[i] = Math.min(column[i] + 1, next[i - 1] + 1, column[i - 1] + cost);
      }
      if (next[quote.length] <= maxEdits) ends.push(j);
      column = next;
    }
    return ends;
  }

  // Every window of about the quote's length that is similar enough to it.
  function fuzzyCandidates(text, quote) {
    const maxEdits = Math.floor((1 - MIN_QUOTE_SIMILARITY) * (quote.length + 2));
    const seen = new Set();
    const found = [];
    for (const end of fuzzyEnds(text, quote, maxEdits)) {
      for (let size = Math.max(1, quote.length - 2); size <= quote.length + 2; size++) {
        const start = end - size;
        if (start < 0 || seen.has(start * (text.length + 1) + end)) continue;
        seen.add(start * (text.length + 1) + end);
        const quoteScore = similarity(quote, text.slice(start, end));
        if (quoteScore >= MIN_QUOTE_SIMILARITY) found.push({ start, end, quoteScore });
      }
    }
    return found;
  }

  // The best weighted score of a record's quote and its context on one card, or 0.
  // Windows similar to the quote are only tried when `fuzzy` is set and the card
  // holds no exact copy of it. A field the record lacks counts as a match.
  function scoreCard(card, record, fuzzy) {
    const text = card.text || "";
    const quote = record.quote;
    let candidates = exactCandidates(text, quote);
    if (candidates.length === 0 && fuzzy) candidates = fuzzyCandidates(text, quote);
    const prefix = typeof record.prefix === "string" ? record.prefix : null;
    const suffix = typeof record.suffix === "string" ? record.suffix : null;
    let best = 0;
    for (const c of candidates) {
      const before = prefix === null ? 1 : similarity(prefix, text.slice(Math.max(0, c.start - prefix.length), c.start));
      const after = suffix === null ? 1 : similarity(suffix, text.slice(c.end, c.end + suffix.length));
      if (c.quoteScore < 1 && Math.min(before, after) < MIN_CONTEXT_FOR_SIMILAR_QUOTE) continue;
      const total = QUOTE_WEIGHT * c.quoteScore + CONTEXT_WEIGHT * before + CONTEXT_WEIGHT * after;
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

  // The cards that take the mark on their text, best first. Exact copies of the
  // quote are tried on every card before any similar window is searched for.
  function scoredCards(entries, record) {
    for (const fuzzy of [false, true]) {
      const scored = entries
        .map((e) => ({ e, score: scoreCard(e.card, record, fuzzy) }))
        .filter((s) => s.score > 0)
        .sort((a, b) => b.score - a.score);
      if (scored.length > 0) return scored;
    }
    return [];
  }

  // Where a recorded mark sits on a (possibly revised) page: by card id first,
  // by quoted text second.
  function findAnchor(page, record) {
    const entries = allCards(page);
    const hasId = record.cardId !== undefined && record.cardId !== null;
    const byId = hasId ? entries.find((e) => e.card.id === record.cardId) : null;
    if (byId) return placeOn(byId.slide, byId.card, record);
    if (!record.quote) return unplaced("removed");
    const scored = scoredCards(entries, record);
    if (scored.length === 0) return unplaced("removed");
    if (scored.length > 1 && scored[0].score - scored[1].score < SCORE_TIE) return unplaced("ambiguous");
    return placeOn(scored[0].e.slide, scored[0].e.card, record);
  }

  // A moved or resized mark. A placement made by hand stays over an agent's move.
  // The result never shares storage with the record or the share given.
  function moveAnchor(record, share, by) {
    if (by !== "agent" && by !== "you") throw new Error(`unknown author ${by}`);
    if (!isShare(share)) throw new Error("a move needs a share with finite x, y, w and h");
    if (by === "agent") {
      if (record.byHand) return { ...record, share: { ...record.share } };
      return { ...record, share: { x: share.x, y: share.y, w: share.w, h: share.h } };
    }
    return { ...record, share: { x: share.x, y: share.y, w: share.w, h: share.h }, byHand: true };
  }

  return { recordAnchor, findAnchor, moveAnchor };
});
