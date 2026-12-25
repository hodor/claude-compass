/* compass bar: script */
// Note layer of the Compass Review add-on.
//
// Anchoring: a mark is recorded against a plain-data model of a page:
//
//   page    = { slides: [slide] }
//   slide   = { id, title, number, cards: [card] }
//   card    = { id, title, text, box, runs: [run], elements: [element], blocks: [block] }
//   run     = { start, end, box }     a stretch of card.text and where it is drawn
//   block   = { start, end, box }     a text block with no id of its own, as offsets into card.text
//                                     and where it is drawn; the block is optional on a card
//   element = { id, kind, box }       a picture, diagram node or diagram edge
//   box     = { x, y, w, h }          page coordinates
//
// A record is { slideId, cardId, elementId, share, quote, prefix, suffix,
// slideTitle, cardTitle, byHand }. `share` is the area as fractions of the
// element's box (the card's box when elementId is null). Slide and card titles
// are kept for the agent's check and never place a mark.
//
// Interactive layer: mount(options) draws marks, threads, the Send button, the
// status line and the tour into the DOM it is given and returns the layer.
// boot(host) is the page script every host runs: it measures the page it runs
// in, mounts the layer on it with `host` and wires the page's slide navigation
// and resizing; `host` is { post(message), listen(handler) }.
//
//   options.doc        the document the layer builds elements with
//   options.root       the element the layer draws into
//   options.measure()  the page model above, read again on every view
//   options.host       { post(message) }
//   options.now()      milliseconds since the epoch
//   options.icons      the page's data-icons map: { note, good, bad, needs research, resolved, minimize, select, current, ready } -> symbol id
//   options.avoid()    the page's elements an open note panel stays off, as a list
//   options.userAgents the user agent texts that tell the host app, read from the page's window when absent
//   options.slide      id of the slide in view
//   options.goTo(id)   the page's own navigation to a slide
//   options.saved      the notes file as read: { notes, draft, draft_note, drafts, status, tour, tour_plan, answers };
//                      drafts maps each note id to the words typed in it and not yet sent
//   options.position   the position of this page's document in the review's list of documents
//   options.sends      how many sends earlier sessions made
//   options.seenRound  the highest round whose tour was already shown
//   options.finished   true when the review is closed: the layer shows "Review finished" and takes no
//                      new note, message, answer or send
//   options.widgets    a list of { type, factory }: widgets registered with their declared types
//                      (boot passes the page's CompassWidgets)
//   host.ackFinished  true when the host keeps the page drawn after the review finished: the layer then posts
//                      { type: "finished-seen" } once the finished words are closed
//   options.character  the character module (character.js; boot passes the page's CompassCharacter): the
//                      layer draws the character in the look of the review's state and gives it its words
//   options.answer     the state of the human's answer when the page loads: "idle", "saved_waiting" (an
//                      answer is written and Compass has not taken it) or "taken" (Compass took it and is
//                      acting); options.answers is how many answer files the review holds
//   options.machine    the review state list module (machine.js; boot passes the page's CompassMachine): it
//                      names the look and the words of each state and event the character shows
//
// Select mode: the toolbar's Select button turns it on. The smallest element under the pointer (a card,
// a text block of card.blocks, or a picture, diagram node or edge of card.elements, all on the slide in
// view) gets one outline (class "cn-outline"). The surface takes pointermove, click and keydown: ArrowUp
// moves the outline to the smallest element holding it whole, ArrowDown back down the way Up came,
// Enter or a click makes a note of the kind chosen on the whole outlined element, anchored as a drawn
// area over its box is, and Escape leaves select mode. A note ends select mode; a click with nothing
// outlined makes none and keeps it on.
//
// Layer methods: draw({ cardId, area, kind }) -> note id, say(noteId, text),
// setKind(noteId, kind), placeMark(noteId, area), markBox(noteId), viewSlide(slideId),
// refresh(), reposition(), receive(message), goWithRecommended() -> count set,
// openQuestions() -> { total, open, ids, first } (the questions with no choice and no text),
// addWidget(record, parent) -> widget, drawn through the factory registered for record.type.
// The layer's `widgets` is its registry, from createWidgetRegistry(): register(type, factory)
// with type { name, fields }, types(), fields(name), create(record, host). A widget has
// draw(parent), state(), save() -> { type, ...state }, restore(record). A record whose type
// has no factory is kept whole and drawn as a marker holding data-widget-missing.
//
// Kinds: note, good, bad and research ("Needs research"); a note of any other kind reads as note.
// Each kind has its own colour (blue, green, red, purple) and its own icon.
//
// Verdicts: each card on a slide in view gets a control at its top right with a Good, a Bad and a
// Needs research button and, once one is pressed, sure / maybe / guess. The verdict is one note
// anchored to the whole card (no element, no quote, the whole-card share) whose kind is the
// verdict. A press seeds the note with one human message holding the verdict word, so Compass
// sees the verdict as an open note at once, and opens the note with its text field focused so a
// comment can be typed. The confidence is a field of the note, `confidence` (sure, maybe, guess or
// null) with `confidence_at`, the time it was last set or cleared: pressing a word sets it and
// shows it pressed, pressing the pressed word clears it, and neither adds a message. A note whose
// confidence changed after its last message waits on Compass as one whose last message is the
// human's. A verdict note saved with no `confidence` field holds its confidence as human messages
// of the confidence words: on load the latest one is the confidence, and those messages go to
// `removed` and are not shown. Pressing the active verdict again deletes the note. The control is
// read from the notes, so it shows the saved state after a reload and after replies arrive, and is
// disabled when finished.
//
// An open note panel is placed by placePanel, which keeps it inside the viewport and
// off its own marker, the toolbar, the elements `options.avoid()` lists (boot lists the
// deck's navigation, DECK_NAV_SELECTOR) and, in a host that draws its own controls over
// the bottom of the page, off that strip (`hostBottomInset`).
//
// Answers: a fieldset with data-answer-id="<id>" holds radio inputs and one textarea. A fieldset
// with data-recommended="<value>" names its recommended choice; the toolbar's "Go with
// recommended" sets that choice on every answer with no choice yet and says how many it set.
// As the reader types or chooses, the answer widget saves its whole record and the layer posts
// widget { record: { type, id, choice, text }, rev }, choice being the chosen radio's value or "-"
// for none; the fieldset shows the answer of saved.answers ({ id: { choice, text, about, at } })
// and the record of saved.widgets on load and says Saving or Saved as the host's saved message
// arrives. An element with data-widget="<type>" and data-answer-id (or data-widget-id) is made
// into that type's widget the same way; its data-options holds the options of a choice.
//
// A finished review: the mount option `finished: true`, or the host message
// { type: "finished" } sent to an open page, draws "Review finished", switches Send, the
// Note / Good / Bad modes, the thread controls and the answer fields off, and posts nothing
// more. The notes stay drawn and readable.
//
// The character: it shows the look and says the words of the one state of the review state list that
// the page is in, the loudest one `machine.shown` names for the states the page knows. The page knows
//   lifecycle   open, or closed once the review finished
//   send        sending (Send pressed, no answer yet), refused (a message of type send-failed),
//               saved_waiting (a message of type send-saved, or a send found in the saved state when the
//               page opened), working and done (the status), touring (the tour plays), stranded (the
//               review finished with the send unanswered), idle
//   connection  reconnecting and connected again (messages of type connection)
//   page        stale and reloading (messages of type page)
//   answer      saved_waiting and taken (a message of type answer-state { state, answers?, local? }; the
//               page sends one with local true the moment an answer is accepted, and the service's own
//               readings follow); idle once a done status counts every answer handed on
// A change of state plays the look of the event that caused it once, with that event's words, and the
// character then settles into the look of the state shown. A state no event leads to is shown at once.
// Where no state is louder than the quiet ones the character shows the lifecycle state. A done status
// also makes it say "All done, thank you! N changes: the tour starts now." (N the steps of the tour) or
// "All done, thank you! Nothing changed on this page."; a finished review makes it say what it took,
// "Got it: 6 marked Good. Chosen: <label>." It keeps off the toolbar, the open notes, the notes list,
// the tour bar and the elements `options.avoid()` lists.
//
// The label of a note says Saved once the last save of the notes and the last draft of the note are stored.
//
// Messages to the host: questions { total, open, ids, first } (sent when the open questions change),
// notes { rev, notes }, send { n, at, notes }, draft
// { note, text, rev }, widget { record, rev }, tour { seen, round },
// tour-hand { position, order } (the next step of the tour is on another document),
// move-accepted { note, card_id }.
// Messages from the host: question-go { id } (bring that question into view), field-go { field, focus }
// (open the note or answer of `field`, which `heldField()` of another copy of the page gave, with the
// cursor where it was), saved { rev }, draft-saved { note, rev } (that draft is stored), replies { notes },
// status { status }, send-saved { n } (the host
// wrote send n), connection { state: "reconnecting" | "connected" } and page { state: "stale" |
// "reloading" | "idle", unsaved? } (the web host's stream and page file; idle: the file is again as the
// page shows it; `unsaved` true: words of the page that could not be stored hold the new version back,
// which a line over the bar says)
// (a done whose after_send is below the latest send is of an earlier round),
// tour { steps, plan }, tour-at { order } (play the tour from that step), move-proposal { note, card_id },
// send-failed { n, error } (the host could not save send n: Send turns back on, the page says the
// send did not go and why, and the next Send saves the notes again before it goes).
//
// A tour step is { note?, card?, text }: it shows its text inside the note it names, or, with no
// note on the page, in the tour bar over the card it names. `tour_plan` lists the document of each
// step of the review's whole tour; with it and `options.position` the page numbers its steps across
// the review, starts the tour only when it holds the first step, and hands Next or Back to the host
// when the step they reach is on another document.
//
// A saved note is { id, kind, anchor, resolved, deleted, messages, removed?, confidence?,
// confidence_at? } with
// messages { author: "human" | "compass", at, text }. `removed` lists { author, at } of each
// message the human deleted from the note: a message it names is left out of the note, also
// when a reply or a saved copy still holds it. Colours come from the page's CSS variables.
//
// Each message of the human in an open thread has a Delete button ("Delete this message"):
// it takes that message out of the note and saves; the note stays. A note left with no message
// is like a newly drawn one: Send leaves it out. Messages from Compass have no Delete button.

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

  // ---- document order of notes ----
  // A note's place in the document is its slide's index, then `spot`, the top left corner of its
  // mark on that slide: { y, x } as fractions of the box around the slide's measured cards. On a
  // slide whose cards have no size, the spot is { y: the card's index on the slide plus the mark's
  // share top, x: the share left }. The page writes the spot of each placed note into its anchor as
  // `anchor.spot`, so a reader with only the notes file and the page's slide list (reviewlib's
  // notes_in_page_order) orders the notes as the page does.

  function roundSpot(v) {
    return Math.round(v * 1e6) / 1e6;
  }

  // The spot of a mark whose box is `box` on card `cardId` of `slide`, `share` the mark's share of its card.
  function slideSpot(slide, cardId, box, share) {
    const sized = slide.cards.filter((c) => isRect(c.box) && c.box.w > 0 && c.box.h > 0);
    const card = slide.cards.find((c) => c.id === cardId);
    if (sized.length && card && sized.includes(card)) {
      const minX = Math.min(...sized.map((c) => c.box.x));
      const minY = Math.min(...sized.map((c) => c.box.y));
      const w = Math.max(...sized.map((c) => c.box.x + c.box.w)) - minX;
      const h = Math.max(...sized.map((c) => c.box.y + c.box.h)) - minY;
      return { y: roundSpot((box.y - minY) / h), x: roundSpot((box.x - minX) / w) };
    }
    const at = card ? slide.cards.indexOf(card) : 0;
    return { y: roundSpot(at + (share ? share.y : 0)), x: roundSpot(share ? share.x : 0) };
  }

  function isSpot(v) {
    return isObject(v) && Number.isFinite(v.y) && Number.isFinite(v.x);
  }

  // Orders keys { slideAt, spot, made }: by slide, then the spot's top, then its left (a note with
  // no spot after those with one on its slide), then `made`. Notes on no slide come last, by `made`.
  function compareOrderKeys(a, b) {
    const before = (p, q) => (p === q ? 0 : p < q ? -1 : 1);
    if (a.slideAt === Infinity || b.slideAt === Infinity) return before(a.slideAt, b.slideAt) || a.made - b.made;
    const top = (k) => (isSpot(k.spot) ? k.spot.y : Infinity);
    const left = (k) => (isSpot(k.spot) ? k.spot.x : Infinity);
    return before(a.slideAt, b.slideAt) || before(top(a), top(b)) || before(left(a), left(b)) || a.made - b.made;
  }

  // Saved notes in the page's order, given the page's slides as [{ id, cards: [card id] }]: the
  // slide is the one the anchor's slide_id names, else the first holding its card_id, and the spot
  // is `anchor.spot`. The same rule as reviewlib.notes_in_page_order.
  function notesInPageOrder(notes, slides) {
    const slideOf = (anchor) => {
      if (!isObject(anchor)) return Infinity;
      let at = nonEmptyString(anchor.slide_id) ? slides.findIndex((sl) => sl.id === anchor.slide_id) : -1;
      if (at < 0 && nonEmptyString(anchor.card_id)) at = slides.findIndex((sl) => sl.cards.includes(anchor.card_id));
      return at < 0 ? Infinity : at;
    };
    return notes
      .map((n, made) => {
        const anchor = isObject(n) ? n.anchor : null;
        return { n, key: { slideAt: slideOf(anchor), spot: isObject(anchor) && isSpot(anchor.spot) ? anchor.spot : null, made } };
      })
      .sort((a, b) => compareOrderKeys(a.key, b.key))
      .map((e) => e.n);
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

  // ======================================================================
  // Placing a panel
  // ======================================================================

  function areaOf(rect) {
    return Math.max(0, rect.w) * Math.max(0, rect.h);
  }

  function sharedArea(a, b) {
    const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > 0 && h > 0 ? w * h : 0;
  }

  function isRect(rect) {
    return !!rect && [rect.x, rect.y, rect.w, rect.h].every(Number.isFinite);
  }

  function clampTo(value, low, high) {
    return Math.max(low, Math.min(value, high));
  }

  // The bottom strip, in pixels, a host draws its own controls over: HOST_BOTTOM_INSET
  // when one of the user agent texts names the Claude desktop app, otherwise 0.
  function hostBottomInset(userAgents) {
    const list = Array.isArray(userAgents) ? userAgents : [userAgents];
    return list.some((agent) => typeof agent === "string" && HOST_AGENT.test(agent)) ? HOST_BOTTOM_INSET : 0;
  }

  // Where a panel of `spec.size` { w, h } sits so that it overlaps none of the
  // rectangles it must leave free, or overlaps them least.
  //
  //   spec.anchor      the rectangle the panel belongs to (its marker), or null
  //   spec.viewport    { x, y, w, h } the panel stays inside, less VIEWPORT_MARGIN on each side
  //   spec.bottomInset pixels at the bottom of the viewport the panel never enters
  //   spec.reserved    [{ x, y, w, h, weight }] rectangles to keep free; weight defaults to 1
  //   spec.gap         the space left between the panel and the anchor
  //
  // Candidates sit beside the anchor and beside every reserved rectangle, each moved
  // inside the viewport. Where a column of the viewport has a free gap between the
  // rectangles that is shorter than the panel but at least PANEL_MIN_HEIGHT (or the panel's
  // own height when that is less) high, a candidate cut to that gap joins them. The one with
  // the smallest weighted overlap wins; among equals the one cut least, then the one nearest
  // to the spot just below the anchor (sideways moves count double), then the first
  // generated. A panel taller or wider than the room is cut to it, so its own scrolling
  // holds the rest.
  // Returns { x, y, w, h, overlap }, `overlap` being the weighted area still covered.
  function placePanel(spec) {
    const size = spec && spec.size;
    const gap = spec && Number.isFinite(spec.gap) ? spec.gap : THREAD_GAP;
    const anchor = spec && isRect(spec.anchor) ? spec.anchor : null;
    const view = spec && isRect(spec.viewport) ? spec.viewport : null;
    const inset = spec && Number.isFinite(spec.bottomInset) && spec.bottomInset > 0 ? spec.bottomInset : 0;
    const base = anchor || { x: (view ? view.x : 0) + 12, y: (view ? view.y : 0) + 64 - gap, w: 0, h: 0 };
    const wanted = { x: base.x, y: base.y + base.h + gap };
    if (!isRect({ x: 0, y: 0, w: size && size.w, h: size && size.h })) return { x: wanted.x, y: wanted.y, w: 0, h: 0, overlap: 0 };
    if (!view || view.w <= 0 || view.h <= 0) return { x: wanted.x, y: wanted.y, w: size.w, h: size.h, overlap: 0 };
    const lo = { x: view.x + VIEWPORT_MARGIN, y: view.y + VIEWPORT_MARGIN };
    const hi = { x: view.x + view.w - VIEWPORT_MARGIN, y: view.y + view.h - inset - VIEWPORT_MARGIN };
    const w = Math.max(0, Math.min(size.w, hi.x - lo.x));
    const h = Math.max(0, Math.min(size.h, hi.y - lo.y));
    const keep = (rect) => ({ x: clampTo(rect.x, lo.x, Math.max(lo.x, hi.x - w)), y: clampTo(rect.y, lo.y, Math.max(lo.y, hi.y - h)) });
    const blocked = [];
    if (anchor) blocked.push({ ...anchor, weight: ANCHOR_WEIGHT });
    const others = Array.isArray(spec.reserved) ? spec.reserved.filter((r) => isRect(r) && areaOf(r) > 0) : [];
    for (const r of others) blocked.push({ x: r.x, y: r.y, w: r.w, h: r.h, weight: Number.isFinite(r.weight) && r.weight > 0 ? r.weight : 1 });
    const xs = [base.x, base.x + base.w - w, base.x + base.w + gap, base.x - w - gap, lo.x, hi.x - w];
    const ys = [base.y + base.h + gap, base.y - h - gap, base.y, base.y + base.h - h, lo.y, hi.y - h];
    for (const r of others) {
      xs.push(r.x - w - gap, r.x + r.w + gap);
      ys.push(r.y - h - gap, r.y + r.h + gap);
    }
    const ideal = keep(wanted);
    const minHeight = Math.min(h, PANEL_MIN_HEIGHT);
    let best = null;
    const consider = (x, y, height) => {
      const spot = { x, y, w, h: height };
      const overlap = blocked.reduce((sum, r) => sum + r.weight * sharedArea(spot, r), 0);
      const cut = h - height;
      const far = 2 * Math.abs(x - ideal.x) + Math.abs(y - ideal.y);
      const better = !best || overlap < best.overlap - EPSILON
        || (Math.abs(overlap - best.overlap) <= EPSILON && (cut < best.cut - EPSILON
          || (Math.abs(cut - best.cut) <= EPSILON && far < best.far - EPSILON)));
      if (better) best = { x, y, w, h: height, overlap, cut, far };
    };
    for (const y of ys) {
      for (const x of xs) {
        const at = keep({ x, y });
        consider(at.x, at.y, h);
      }
    }
    if (minHeight > 0) {
      for (const x of xs) {
        const left = clampTo(x, lo.x, Math.max(lo.x, hi.x - w));
        const column = blocked.filter((r) => r.x < left + w && left < r.x + r.w).sort((a, b) => a.y - b.y);
        let top = lo.y;
        const gaps = [];
        for (const r of column) {
          gaps.push({ top, bottom: r.y - gap });
          top = Math.max(top, r.y + r.h + gap);
        }
        gaps.push({ top, bottom: hi.y });
        for (const free of gaps) {
          const height = free.bottom - free.top;
          if (height >= minHeight - EPSILON && height < h - EPSILON) consider(left, free.top, height);
        }
      }
    }
    return { x: best.x, y: best.y, w: best.w, h: best.h, overlap: best.overlap };
  }

  // ======================================================================
  // The interactive layer
  // ======================================================================

  const SVG_NS = "http://www.w3.org/2000/svg";
  const KINDS = ["note", "good", "bad", "research"];
  const KIND_LABEL = { note: "Note", good: "Good", bad: "Bad", research: "Needs research" };
  // The icon meaning each kind is drawn with.
  const KIND_ICON = { note: "note", good: "good", bad: "bad", research: "needs research" };
  // The word a verdict press seeds its note with.
  const VERDICT_WORD = { good: "good", bad: "bad", research: "needs research" };
  // The words a card's verdict is given a confidence by, and the share of a card its note covers.
  const CONFIDENCES = ["sure", "maybe", "guess"];
  const VERDICT_KINDS = ["good", "bad", "research"];
  const WHOLE_CARD = { x: 0, y: 0, w: 1, h: 1 };
  const NOTE_FIELDS = ["id", "kind", "anchor", "resolved", "deleted", "messages", "removed", "confidence", "confidence_at", "proposal"];
  // Where a note with no recorded area sits on its card, as fractions of the card.
  const DEFAULT_SHARE = { x: 0.02, y: 0.02, w: 0.3, h: 0.08 };
  const MIN_DRAWN = 6;
  const MIN_MARK = 12;
  const DRAG_SLOP = 4;
  const NAME_WORDS = 8;
  const NAME_CHARS = 80;
  const TEXT_BLOCK_SELECTOR = "p,li,h1,h2,h3,h4,h5,h6,blockquote,pre,figcaption,dt,dd,td,th";
  const SELECT_LABEL = "Select an element to note: Up and Down change the element, Enter notes it, Escape leaves select mode";
  const SELECT_KEYS = ["Escape", "ArrowUp", "ArrowDown", "Enter"];
  const NAME_SCAN = 2000;
  // The width of a thread (26rem) and the height it needs before it is measured.
  const THREAD_WIDTH = 416;
  const THREAD_MIN_HEIGHT = 120;
  const THREAD_GAP = 8;
  // The space a panel keeps from the edges of the viewport.
  const VIEWPORT_MARGIN = 8;
  // What an unmeasured marker badge is taken to cover, above its mark's top left corner.
  const BADGE_ESTIMATE = { w: 96, h: 26 };
  // How much more covering the marker's badge costs than covering anything else.
  const BADGE_WEIGHT = 8;
  const ANCHOR_WEIGHT = 2;
  // The least height a panel is cut to when no free spot holds it whole; its thread scrolls
  // above a composer that stays in view.
  const PANEL_MIN_HEIGHT = 180;
  const CHARACTER_SIZE = { w: 64, h: 64 };
  const CHARACTER_MARGIN = 12;
  const MARK_WORDS = {
    good: (count) => `${count} marked Good`,
    bad: (count) => `${count} marked Bad`,
    research: (count) => `${count} ${count === 1 ? "needs" : "need"} research`,
    note: (count) => `${count} ${count === 1 ? "note" : "notes"}`,
  };
  // Elements of a slide deck that carry its navigation.
  const DECK_NAV_SELECTOR = ".deck-bar, nav.slides";
  // The Claude desktop app draws an annotation toolbar over this many pixels at the
  // bottom of the page; its user agent names it.
  const HOST_BOTTOM_INSET = 72;
  const HOST_AGENT = /Claude\/\d/;
  const mounted = new WeakMap();
  const STATE_WORDS = { waiting: "Waiting on Compass", replied: "Compass replied", resolved: "Resolved", removed: "Content removed" };
  const NOTE_FILTERS = [
    { key: "all", label: "All", keeps: () => true },
    { key: "open", label: "Open", keeps: (n) => !n.resolved },
    { key: "unread", label: "Unread", keeps: (n) => n.unread },
    { key: "resolved", label: "Resolved", keeps: (n) => n.resolved },
  ];

  const LAYER_CSS = [
    ".cn-layer{position:absolute;inset:0;pointer-events:none;z-index:2147483000;font:14px/1.45 var(--font-interface,system-ui,sans-serif);",
    "--cn-bg:var(--background-primary,var(--bg,var(--background,Canvas)));",
    "--cn-bg2:var(--background-secondary,var(--surface,var(--bg-2,var(--cn-bg))));",
    "--cn-fg:var(--text-normal,var(--fg,var(--text,var(--foreground,CanvasText))));",
    "--cn-muted:var(--text-muted,var(--muted,var(--cn-fg)));",
    "--cn-line:var(--background-modifier-border,var(--border,var(--line,GrayText)));",
    "--cn-accent:var(--interactive-accent,var(--accent,Highlight));",
    "--cn-on-accent:var(--text-on-accent,HighlightText);",
    "--cn-good:var(--color-green,var(--good,#2da44e));--cn-bad:var(--color-red,var(--bad,#e5534b));",
    "--cn-note:var(--color-blue,var(--note,#3b82f6));--cn-research:var(--color-purple,var(--research,#8b5cf6));",
    "color:var(--cn-fg)}",
    ".cn-layer *{box-sizing:border-box}",
    ".cn-layer [hidden]{display:none !important}",
    ".cn-layer [data-kind]{--cn-kind:var(--cn-note)}",
    ".cn-layer [data-kind=good]{--cn-kind:var(--cn-good)}",
    ".cn-layer [data-kind=bad]{--cn-kind:var(--cn-bad)}",
    ".cn-layer [data-kind=research]{--cn-kind:var(--cn-research)}",
    ".cn-layer button{font:inherit;color:var(--cn-fg);background:var(--cn-bg2);border:1px solid var(--cn-line);border-radius:6px;padding:4px 10px;cursor:pointer;pointer-events:auto;display:inline-flex;align-items:center;gap:6px}",
    ".cn-layer button:hover:not(:disabled){border-color:var(--cn-accent)}",
    ".cn-layer button:disabled{opacity:.55;cursor:not-allowed}",
    ".cn-layer button[aria-pressed=true]{background:var(--cn-accent);color:var(--cn-on-accent);border-color:var(--cn-accent)}",
    ".cn-layer button:focus-visible,.cn-layer textarea:focus-visible,.cn-thread:focus-visible{outline:2px solid var(--cn-accent);outline-offset:2px}",
    ".cn-icon{width:1em;height:1em;fill:currentColor;flex:none}",
    ".cn-bar,.cn-tour{position:fixed;left:50%;transform:translateX(-50%);display:flex;flex-wrap:wrap;gap:8px;align-items:center;max-width:calc(100vw - 24px);padding:8px 12px;background:var(--cn-bg2);color:var(--cn-fg);border:1px solid var(--cn-line);border-radius:10px;box-shadow:0 4px 18px rgba(0,0,0,.35);pointer-events:auto}",
    ".cn-bar{bottom:12px}",
    ".cn-dock{position:fixed;left:50%;bottom:12px;transform:translateX(-50%);display:flex;flex-direction:column-reverse;align-items:center;gap:8px;max-width:calc(100vw - 24px);pointer-events:none}",
    ".cn-dock .cn-bar{position:static;left:auto;bottom:auto;transform:none}",
    ".cn-notes-panel{display:flex;flex-direction:column;gap:8px;width:min(38rem,calc(100vw - 24px));max-height:min(60vh,34rem);padding:10px 12px;background:var(--cn-bg2);color:var(--cn-fg);border:1px solid var(--cn-line);border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.4);pointer-events:auto}",
    ".cn-notes-filters{display:flex;flex-wrap:wrap;gap:6px}",
    ".cn-notes-count{font-weight:700;opacity:.8}",
    ".cn-notes-list{display:flex;flex-direction:column;gap:6px;min-height:0;margin:0;padding:0;list-style:none;overflow-y:auto}",
    ".cn-notes-empty{color:var(--cn-muted)}",
    ".cn-layer .cn-notes-row{display:flex;flex-direction:column;align-items:stretch;gap:2px;width:100%;padding:6px 10px;text-align:left;background:var(--cn-bg);border-left:5px solid var(--cn-kind)}",
    ".cn-row-head,.cn-row-foot{display:flex;flex-wrap:wrap;align-items:center;gap:2px 10px}",
    ".cn-row-num{font-weight:700}",
    ".cn-row-where{flex:1 1 auto;min-width:0;overflow-wrap:anywhere;color:var(--cn-muted)}",
    ".cn-row-kind{display:inline-flex;align-items:center;gap:4px;font-weight:600;color:var(--cn-kind)}",
    ".cn-row-state{padding:0 8px;border:1px solid var(--cn-line);border-radius:999px;font-size:12px;font-weight:600}",
    ".cn-notes-row[data-state=replied] .cn-row-state{border-color:var(--cn-accent);color:var(--cn-accent)}",
    ".cn-notes-row[data-state=removed] .cn-row-state{border-color:var(--cn-bad);color:var(--cn-bad)}",
    ".cn-notes-row[data-state=resolved] .cn-row-state{color:var(--cn-muted)}",
    ".cn-row-new{padding:0 8px;border-radius:999px;background:var(--cn-kind);color:var(--cn-bg2);font-size:12px;font-weight:700}",
    ".cn-row-first{flex:1 1 12rem;min-width:0;overflow-wrap:anywhere}",
    ".cn-tour{top:12px;border-color:var(--cn-accent)}",
    ".cn-tour-text{max-width:36rem}",
    ".cn-tour-card{--cn-kind:var(--cn-accent)}",
    ".cn-status{font-weight:600}",
    ".cn-status-mark{display:inline-flex;align-items:center;justify-content:center;width:1.1em;height:1.1em;margin-right:.5em;vertical-align:-.2em;color:var(--cn-accent)}",
    ".cn-status-mark .cn-icon{width:100%;height:100%}",
    ".cn-status[data-state=working]:not([data-finished]) .cn-status-mark{animation:cn-spin 1.4s linear infinite}",
    ".cn-status[data-state=done] .cn-status-mark{animation:cn-settle .7s ease-out}",
    ".cn-status[data-state=working] .cn-status-mark:empty::before{content:\"\";width:.85em;height:.85em;border:2px solid currentColor;border-right-color:transparent;border-radius:50%}",
    ".cn-status[data-state=done] .cn-status-mark:empty::before{content:\"\\2713\"}",
    "@keyframes cn-spin{to{transform:rotate(360deg)}}",
    "@keyframes cn-settle{0%{transform:scale(.6);opacity:.4}60%{transform:scale(1.2);opacity:1}100%{transform:scale(1)}}",
    ".cn-band{position:fixed;top:0;left:0;right:0;height:5px;overflow:hidden;pointer-events:none;background-color:var(--cn-accent);background-color:color-mix(in srgb,var(--cn-accent) 30%,transparent);background-image:linear-gradient(90deg,transparent 0,var(--cn-accent) 35%,#fff 50%,var(--cn-accent) 65%,transparent 100%);background-size:40% 100%;background-repeat:no-repeat;background-position:50% 0;box-shadow:0 0 10px var(--cn-accent);animation:cn-sweep 1.8s ease-in-out infinite}",
    ".cn-held-back{margin:0;padding:6px 12px;border-radius:8px;background:#1d2a44;color:#9dc0ff;font-size:13px;pointer-events:none}",
    ".cn-band-words{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}",
    "@keyframes cn-sweep{from{background-position:-100% 0}to{background-position:200% 0}}",
    ".cn-finished{font-weight:600}",
    ".cn-surface{position:absolute;inset:0;pointer-events:none}",
    ".cn-layer[data-mode] .cn-surface{pointer-events:auto;cursor:crosshair}",
    ".cn-layer[data-select] .cn-surface{pointer-events:auto;cursor:pointer}",
    ".cn-surface:focus{outline:none}",
    ".cn-layer[data-select] .cn-surface:focus-visible{outline:2px solid var(--cn-accent);outline-offset:-2px}",
    ".cn-rubber{position:absolute;border:2px dashed var(--cn-kind);background:transparent;pointer-events:none}",
    ".cn-mark{position:absolute;pointer-events:none}",
    ".cn-verdict{position:absolute;display:flex;flex-wrap:wrap;justify-content:flex-end;align-items:center;gap:4px;padding:4px;pointer-events:none}",
    ".cn-verdict button{padding:2px 6px;font-size:12px}",
    ".cn-layer .cn-mode[data-kind],.cn-layer .cn-verdict button[data-kind]{border-color:var(--cn-kind)}",
    ".cn-layer .cn-mode[data-kind] .cn-icon,.cn-layer .cn-verdict button[data-kind] .cn-icon{color:var(--cn-kind)}",
    ".cn-layer .cn-mode[data-kind][aria-pressed=true],.cn-layer .cn-verdict button[data-kind][aria-pressed=true]{background:var(--cn-kind);border-color:var(--cn-kind);color:#fff}",
    ".cn-layer .cn-mode[data-kind][aria-pressed=true] .cn-icon,.cn-layer .cn-verdict button[data-kind][aria-pressed=true] .cn-icon{color:#fff}",
    ".cn-verdict-confidence{display:inline-flex;gap:4px}",
    ".cn-frame{position:absolute;inset:0;border:2px solid var(--cn-kind);border-radius:4px;background:transparent}",
    ".cn-outline{position:absolute;border:2px dashed var(--cn-kind);border-radius:4px;background:transparent;pointer-events:none}",
    ".cn-badge{position:absolute;left:-2px;top:-2px;transform:translateY(-100%);white-space:nowrap;border:2px solid var(--cn-kind);background:var(--cn-bg2);color:var(--cn-fg);padding:1px 8px;font-size:12px;font-weight:600}",
    ".cn-badge[data-unread=true]{background:var(--cn-kind);color:var(--cn-bg2)}",
    ".cn-grip{position:absolute;right:-6px;bottom:-6px;width:12px;height:12px;background:var(--cn-kind);border:2px solid var(--cn-bg2);border-radius:3px;cursor:nwse-resize;pointer-events:auto}",
    ".cn-tray{position:fixed;left:12px;top:12px;display:flex;flex-direction:column;gap:6px;pointer-events:none}",
    ".cn-tray .cn-mark{position:static}",
    ".cn-tray .cn-badge{position:static;transform:none}",
    ".cn-thread{position:absolute;width:min(26rem,calc(100vw - 24px));display:flex;flex-direction:column;gap:8px;overflow-y:auto;padding:10px 12px;background:var(--cn-bg2);color:var(--cn-fg);border:1px solid var(--cn-line);border-left:5px solid var(--cn-kind);border-radius:8px;box-shadow:0 6px 24px rgba(0,0,0,.4);pointer-events:auto}",
    ".cn-head{flex:none;display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;font-weight:600;padding-bottom:6px;border-bottom:2px solid var(--cn-kind)}",
    ".cn-title{flex:1 1 8rem;min-width:0;overflow-wrap:anywhere}",
    ".cn-kind-select{font:inherit;color:var(--cn-fg);background:var(--cn-bg);border:1px solid var(--cn-kind);border-radius:6px;padding:2px 6px;pointer-events:auto}",
    ".cn-save{font-weight:400;color:var(--cn-muted)}",
    ".cn-list{flex:1 1 auto;min-height:3rem;display:flex;flex-direction:column;gap:6px;max-height:45vh;overflow-y:auto}",
    ".cn-composer{flex:none;position:sticky;bottom:0;display:flex;flex-direction:column;gap:8px;background:var(--cn-bg2)}",
    ".cn-msg{padding:6px 8px;border-radius:6px;border:1px solid var(--cn-line);background:var(--cn-bg)}",
    ".cn-msg[data-author=compass]{border-left:3px solid var(--cn-accent)}",
    ".cn-who{font-size:12px;font-weight:600;color:var(--cn-muted);display:flex;align-items:center;gap:8px}",
    ".cn-msg-delete{margin-left:auto;display:inline-flex;align-items:center;gap:4px;font:inherit;font-size:12px;font-weight:400;color:var(--cn-muted);background:transparent;border:1px solid var(--cn-line);border-radius:6px;padding:0 6px;cursor:pointer}",
    ".cn-msg-delete:hover,.cn-msg-delete:focus-visible{color:var(--cn-fg);border-color:var(--cn-fg)}",
    ".cn-text{white-space:pre-wrap;overflow-wrap:anywhere}",
    ".cn-callout,.cn-proposal{padding:6px 8px;border-radius:6px;border:1px solid var(--cn-accent);background:var(--cn-bg)}",
    ".cn-thread textarea{width:100%;font:inherit;color:var(--cn-fg);background:var(--cn-bg);border:1px solid var(--cn-line);border-radius:6px;padding:6px 8px;resize:vertical}",
    ".cn-actions{display:flex;flex-wrap:wrap;gap:6px}",
    // The working band and spinner move as the state is entered, then stand still.
    ".cn-layer .cn-band{animation-iteration-count:3}",
    ".cn-layer .cn-status[data-state=working]:not([data-finished]) .cn-status-mark{animation-iteration-count:4}",
    "@media (prefers-reduced-motion:reduce){.cn-layer .cn-band,.cn-layer .cn-status .cn-status-mark{animation:none}}"
  ].join("\n");

  function cloneData(value) {
    return JSON.parse(JSON.stringify(value));
  }

  function isObject(value) {
    return !!value && typeof value === "object";
  }

  function nonEmptyString(value) {
    return typeof value === "string" && value !== "";
  }

  function missingWidget(host) {
    let kept = {};
    return {
      draw(parent) {
        const type = typeof kept.type === "string" ? kept.type : "";
        const marker = host.doc.createElement("div");
        marker.setAttribute("data-widget-missing", type);
        marker.textContent = type ? "Widget type not loaded: " + type : "Widget type not loaded";
        parent.appendChild(marker);
        return marker;
      },
      state() {
        const rest = cloneData(kept);
        delete rest.type;
        return rest;
      },
      save() {
        return cloneData(kept);
      },
      restore(record) {
        kept = isObject(record) ? cloneData(record) : {};
      },
    };
  }

  // A registry of widget factories, each registered with a declared type
  // { name, fields }. The type names the saved data the widget owns. A widget is
  // created only through the factory registered for the type a saved record names.
  function createWidgetRegistry() {
    const entries = new Map();

    function register(type, factory) {
      if (!isObject(type) || !nonEmptyString(type.name)) throw new Error("a widget type is { name, fields } with a name");
      if (!Array.isArray(type.fields) || type.fields.length === 0 || !type.fields.every(nonEmptyString)) {
        throw new Error("a widget type declares its fields as a list of names");
      }
      if (typeof factory !== "function") throw new Error("a widget is registered with a factory function");
      if (entries.has(type.name)) throw new Error("the widget type " + type.name + " is already registered");
      entries.set(type.name, { fields: type.fields.slice(), factory });
    }

    function types() {
      return Array.from(entries.keys());
    }

    function fields(name) {
      const entry = entries.get(name);
      return entry ? entry.fields.slice() : null;
    }

    function create(record, host) {
      const entry = isObject(record) && typeof record.type === "string" ? entries.get(record.type) : undefined;
      const widget = entry ? entry.factory(host) : missingWidget(host);
      widget.restore(record);
      return widget;
    }

    return { register, types, fields, create };
  }

  function pixels(value) {
    return `${Math.round(value * 100) / 100}px`;
  }

  function intersection(a, b) {
    const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > 0 && h > 0 ? w * h : 0;
  }

  // ---- message stamps: `YYYY-MM-DDTHH:MM:SS.ffffff+00:00`, sortable as text ----
  // Microseconds since the epoch of an ISO time; a time with no zone is UTC, and a zone offset
  // (`+02:00`, `-0500`, `Z`) is applied, so times written in different zones order by the moment.
  function parseStamp(text) {
    const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}(?::\d{2})?)(?:\.(\d+))?\s*(Z|z|[+-]\d{2}(?::?\d{2})?)?$/.exec(String(text).trim());
    if (!m) return NaN;
    const base = Date.parse(`${m[1]}T${m[2].length === 5 ? `${m[2]}:00` : m[2]}Z`);
    if (!Number.isFinite(base)) return NaN;
    let offset = 0;
    if (m[4] && m[4] !== "Z" && m[4] !== "z") {
      const z = /^([+-])(\d{2}):?(\d{2})?$/.exec(m[4]);
      offset = (z[1] === "-" ? -1 : 1) * (Number(z[2]) * 60 + Number(z[3] || 0)) * 60000;
    }
    return (base - offset) * 1000 + Number((m[3] || "").slice(0, 6).padEnd(6, "0"));
  }

  function formatStamp(micro) {
    const ms = Math.floor(micro / 1000);
    return `${new Date(ms).toISOString().slice(0, -1)}${String(micro - ms * 1000).padStart(3, "0")}+00:00`;
  }

  function compareMessages(a, b) {
    const ua = parseStamp(a.at);
    const ub = parseStamp(b.at);
    if (Number.isFinite(ua) && Number.isFinite(ub) && ua !== ub) return ua - ub;
    if (a.at !== b.at) return a.at < b.at ? -1 : 1;
    if (a.author !== b.author) return a.author < b.author ? -1 : 1;
    return a.text < b.text ? -1 : a.text > b.text ? 1 : 0;
  }

  function authorOf(value) {
    if (value === "human" || value === "you") return "human";
    if (value === "compass" || value === "agent") return "compass";
    return null;
  }

  // A message with a named author, a time and a text, keeping every other field
  // it carries, or null when it is not one.
  function cleanMessage(raw) {
    if (!isObject(raw)) return null;
    const author = authorOf(raw.author) || (nonEmptyString(raw.author) ? raw.author : null);
    if (!author || !nonEmptyString(raw.at) || typeof raw.text !== "string") return null;
    const extra = {};
    for (const key of Object.keys(raw)) if (key !== "author" && key !== "at" && key !== "text") extra[key] = cloneData(raw[key]);
    return { author, at: raw.at, text: raw.text, ...extra };
  }

  function authorLabel(author) {
    return author === "human" ? "You" : author === "compass" ? "Compass" : author;
  }

  // The latest stamp among messages, in microseconds, or 0.
  function latestStamp(messages) {
    let latest = 0;
    for (const m of messages) {
      const micro = parseStamp(m.at);
      if (Number.isFinite(micro) && micro > latest) latest = micro;
    }
    return latest;
  }

  function messageKey(m) {
    return `${m.author}|${m.at}`;
  }

  // The { author, at } entries of a note's `removed` list that are well formed.
  function cleanRemoved(raw) {
    if (!Array.isArray(raw)) return [];
    return raw.filter((r) => isObject(r) && nonEmptyString(r.author) && nonEmptyString(r.at)).map((r) => ({ author: r.author, at: r.at }));
  }

  // The union of two message lists keyed by author and time, in time order. A
  // message whose key is in `removed` is not added.
  function unionMessages(current, incoming, removed) {
    const seen = new Set(current.map(messageKey));
    if (removed) for (const key of removed) seen.add(key);
    const added = [];
    for (const raw of incoming) {
      const m = cleanMessage(raw);
      if (!m || seen.has(messageKey(m))) continue;
      seen.add(messageKey(m));
      added.push(m);
    }
    const joined = current.concat(added);
    const last = current[current.length - 1];
    const inOrder = added.every((m, i) => compareMessages(i === 0 ? last || m : added[i - 1], m) <= 0);
    return { messages: inOrder ? joined : joined.sort(compareMessages), added };
  }

  function recordOf(anchor) {
    return {
      slideId: nonEmptyString(anchor.slide_id) ? anchor.slide_id : null,
      cardId: nonEmptyString(anchor.card_id) ? anchor.card_id : null,
      elementId: nonEmptyString(anchor.element_id) ? anchor.element_id : null,
      share: isShare(anchor.share) ? anchor.share : DEFAULT_SHARE,
      quote: typeof anchor.quote === "string" ? anchor.quote : "",
      prefix: anchor.prefix,
      suffix: anchor.suffix,
      slideTitle: anchor.slide,
      cardTitle: anchor.card,
      byHand: !!anchor.by_hand,
    };
  }

  function anchorFields(record) {
    return {
      slide_id: record.slideId,
      card_id: record.cardId,
      element_id: record.elementId,
      card: record.cardTitle,
      slide: record.slideTitle,
      quote: record.quote,
      prefix: record.prefix,
      suffix: record.suffix,
      share: { x: record.share.x, y: record.share.y, w: record.share.w, h: record.share.h },
      by_hand: !!record.byHand,
    };
  }

  function cardEntry(page, cardId) {
    return allCards(page).find((e) => e.card.id === cardId) || null;
  }

  // The anchor record of a note that belongs to a whole card: no element, no quote.
  function cardRecord(entry, share) {
    return {
      slideId: entry.slide.id,
      cardId: entry.card.id,
      elementId: null,
      share,
      quote: "",
      prefix: "",
      suffix: "",
      slideTitle: entry.slide.title,
      cardTitle: entry.card.title,
      byHand: false,
    };
  }

  // The first words of a text, in at most NAME_CHARS characters.
  function firstWords(text) {
    const words = String(text.length > NAME_SCAN ? text.slice(0, NAME_SCAN) : text).split(/\s+/).filter(Boolean);
    let out = words.slice(0, NAME_WORDS).join(" ");
    let cut = words.length > NAME_WORDS || text.length > NAME_SCAN;
    if (out.length > NAME_CHARS) {
      let end = NAME_CHARS;
      if (isHigh(out.charCodeAt(end - 1))) end -= 1;
      out = out.slice(0, end);
      cut = true;
    }
    return out + (cut ? "..." : "");
  }

  const ANSWER_STATES = ["idle", "saved_waiting", "taken"];

  // The send state each status reads as when Compass waits on the human.
  const WAITING_SEND = { stopped: "stopped", session_gone: "stopped", handed_off: "handed_off", unheard: "saved_unheard" };
  const STATUS_STATES = ["working", "done", "taken", "rest", ...Object.keys(WAITING_SEND)];

  function validStatus(raw) {
    if (!isObject(raw) || !STATUS_STATES.includes(raw.state)) return null;
    const out = { state: raw.state, text: typeof raw.text === "string" ? raw.text : "", step: null, of: null, afterSend: null, afterAnswers: null };
    // A judged status is derived from the session and the files; `last` and `title` word a waiting one.
    out.judged = raw.judged === true;
    out.last = typeof raw.last === "string" ? raw.last : "";
    out.title = typeof raw.title === "string" ? raw.title : "";
    if (Number.isInteger(raw.after_send) && raw.after_send >= 0) out.afterSend = raw.after_send;
    if (Number.isInteger(raw.after_answers) && raw.after_answers >= 0) out.afterAnswers = raw.after_answers;
    if (Number.isInteger(raw.step) && Number.isInteger(raw.of) && raw.step >= 1 && raw.of >= raw.step) {
      out.step = raw.step;
      out.of = raw.of;
    }
    return out;
  }

  function validSteps(raw) {
    if (!Array.isArray(raw)) return [];
    const named = (v) => v === undefined || nonEmptyString(v);
    return raw
      .filter((s) => isObject(s) && nonEmptyString(s.text) && named(s.note) && named(s.card) && (nonEmptyString(s.note) || nonEmptyString(s.card)))
      .map((s) => {
        const step = { text: s.text, order: null };
        if (nonEmptyString(s.note)) step.note = s.note;
        if (nonEmptyString(s.card)) step.card = s.card;
        return step;
      });
  }

  function validPlan(raw) {
    return Array.isArray(raw) && raw.every((d) => Number.isInteger(d) && d >= 0) ? raw.slice() : [];
  }

  // Whether an anchor covers a whole card: no element, no quote, not placed by hand, the whole-card share.
  function isWholeCardAnchor(a) {
    const s = a.share;
    return !nonEmptyString(a.element_id) && !a.quote && a.by_hand !== true &&
      isObject(s) && s.x === WHOLE_CARD.x && s.y === WHOLE_CARD.y && s.w === WHOLE_CARD.w && s.h === WHOLE_CARD.h;
  }

  // A verdict note with no `confidence` field holds its confidence as human messages of the
  // confidence words: the latest becomes the confidence and those messages move to `removed`.
  function adoptConfidenceWords(n) {
    if (n.confidenceKnown || !VERDICT_KINDS.includes(n.kind) || !nonEmptyString(n.anchor.card_id) || !isWholeCardAnchor(n.anchor)) return false;
    const words = n.messages.filter((m) => m.author === "human" && CONFIDENCES.includes(m.text.trim().toLowerCase()));
    if (words.length === 0) return false;
    const last = words[words.length - 1];
    n.confidence = last.text.trim().toLowerCase();
    n.confidenceAt = last.at;
    n.confidenceKnown = true;
    n.messages = n.messages.filter((m) => !words.includes(m));
    n.removed = n.removed.concat(words.map((m) => ({ author: m.author, at: m.at })));
    return true;
  }

  function normalizeNote(raw) {
    if (!isObject(raw) || !nonEmptyString(raw.id)) return null;
    const extra = {};
    for (const key of Object.keys(raw)) if (!NOTE_FIELDS.includes(key)) extra[key] = cloneData(raw[key]);
    const rawMessages = Array.isArray(raw.messages) ? raw.messages : [];
    const removed = cleanRemoved(raw.removed);
    const gone = new Set(removed.map(messageKey));
    const messages = rawMessages.map(cleanMessage).filter((m) => m && !gone.has(messageKey(m))).sort(compareMessages);
    const stray = rawMessages.filter((m) => m !== undefined && cleanMessage(m) === null).map(cloneData);
    const proposal = isObject(raw.proposal) && nonEmptyString(raw.proposal.card_id)
      ? { card_id: raw.proposal.card_id, at: typeof raw.proposal.at === "string" ? raw.proposal.at : null }
      : null;
    const note = {
      id: raw.id,
      kind: KINDS.includes(raw.kind) ? raw.kind : "note",
      anchor: isObject(raw.anchor) ? cloneData(raw.anchor) : {},
      resolved: raw.resolved === true,
      deleted: raw.deleted === true,
      messages,
      removed,
      confidence: CONFIDENCES.includes(raw.confidence) ? raw.confidence : null,
      confidenceAt: nonEmptyString(raw.confidence_at) ? raw.confidence_at : null,
      confidenceKnown: Object.prototype.hasOwnProperty.call(raw, "confidence"),
      stray,
      floor: latestStamp(messages),
      proposal,
      extra,
      open: false,
      unread: false,
      place: null,
      view: null,
      suppressClick: false,
      // Whether the page was loaded with the note, and whether a save that held it is known to be stored.
      loaded: false,
      stored: false,
      // The number of the last text typed in the note and not said, until the host stored it.
      draftUnsaved: null,
      // The half typed words the page was loaded with, until something is typed in the note here.
      takenDraft: null,
    };
    adoptConfidenceWords(note);
    const stamp = parseStamp(note.confidenceAt);
    if (Number.isFinite(stamp) && stamp > note.floor) note.floor = stamp;
    return note;
  }

  function mount(options) {
    if (!options || !options.doc || !options.root) throw new Error("mount needs a doc and a root element");
    const doc = options.doc;
    const root = options.root;
    const host = options.host || null;
    const nowMs = typeof options.now === "function" ? options.now : () => Date.now();
    const iconIds = isObject(options.icons) ? options.icons : {};
    const saved = isObject(options.saved) ? options.saved : {};

    const notes = [];
    let rev = 0;
    // The rev of the last save of notes, and that of the newest one known to be stored.
    let notesRev = 0;
    let storedRev = 0;
    let draftRev = 0;
    let slide = nonEmptyString(options.slide) ? options.slide : null;
    let marksHidden = false;
    let mode = null;
    let status = validStatus(saved.status);
    let sendPending = false;
    let sends = Number.isInteger(options.sends) && options.sends > 0 ? options.sends : 0;
    let seenRound = Number.isInteger(options.seenRound) && options.seenRound > 0 ? options.seenRound : 0;
    const ownDocument = Number.isInteger(options.position) && options.position >= 0 ? options.position : null;
    let tourSteps = validSteps(saved.tour);
    let tourPlan = validPlan(saved.tour_plan);
    let tourCard = null;
    let tourList = [];
    let tourIdx = 0;
    let tourActive = false;
    let lastMicro = 0;
    let page = { slides: [] };
    let disposed = false;
    let finished = options.finished === true;
    let character = null;
    let spoken = null;
    let finishedSaid = false;
    const dismissed = new Set();

    function post(message) {
      if (!disposed && !finished && host && typeof host.post === "function") host.post(message);
    }

    const widgets = createWidgetRegistry();
    for (const entry of Array.isArray(options.widgets) ? options.widgets : []) {
      try {
        widgets.register(entry.type, entry.factory);
      } catch (e) {
        if (typeof console !== "undefined" && console.warn) console.warn("[compass-review] a widget was not registered", e);
      }
    }
    // `record` as it is saved: an inline video option keeps the head of its `data:` address. The page
    // lists the options whole, and the bytes of a video are past what a review service takes.
    function withoutInlineVideo(record) {
      if (!Array.isArray(record.options)) return record;
      const options = record.options.map((o) => (isObject(o) && o.kind === "video" && /^data:/i.test(o.src || "")
        ? { ...o, src: o.src.split(",")[0] }
        : o));
      return { ...record, options };
    }

    function saveWidget(record, view) {
      rev += 1;
      if (view) view.rev = rev;
      post({ type: "widget", record: withoutInlineVideo(record), rev });
      updateSaveState();
      reportQuestions();
    }

    function hostFor(element, view) {
      return { doc, element: element || null, save: (record) => saveWidget(record, view) };
    }

    // Draws the widget a saved record describes into `parent`; the record's type picks the factory.
    function addWidget(record, parent) {
      const widget = widgets.create(record, hostFor(null, null));
      widget.draw(parent);
      return widget;
    }

    function el(tag, className, text) {
      const e = doc.createElement(tag);
      if (className) e.className = className;
      if (text !== undefined) e.textContent = text;
      return e;
    }

    function button(label, onClick, extra) {
      const b = el("button", extra || "", label);
      b.setAttribute("type", "button");
      b.addEventListener("click", onClick);
      return b;
    }

    function iconFor(meaning) {
      const id = iconIds[KIND_ICON[meaning] || meaning];
      if (!nonEmptyString(id)) return null;
      const svg = doc.createElementNS(SVG_NS, "svg");
      svg.setAttribute("class", "cn-icon");
      svg.setAttribute("aria-hidden", "true");
      svg.setAttribute("focusable", "false");
      const use = doc.createElementNS(SVG_NS, "use");
      use.setAttribute("href", `#${id}`);
      svg.appendChild(use);
      return svg;
    }

    // A button that shows the meaning's icon alone, named by `ariaLabel` and with `word` as its
    // tooltip; with no icon for the meaning it shows `word`.
    function iconButton(meaning, word, ariaLabel, onClick, extra) {
      const icon = iconFor(meaning);
      const b = button(icon ? "" : word, onClick, extra);
      if (icon) b.appendChild(icon);
      b.setAttribute("aria-label", ariaLabel);
      b.setAttribute("title", word);
      return b;
    }

    function withIcon(meaning, label) {
      const parts = [];
      const icon = iconFor(meaning);
      if (icon) parts.push(icon);
      parts.push(el("span", "", label));
      return parts;
    }

    function measurePage() {
      let measured = null;
      try {
        measured = typeof options.measure === "function" ? options.measure() : null;
      } catch {
        measured = null;
      }
      return measured && Array.isArray(measured.slides) ? measured : { slides: [] };
    }

    function find(id) {
      return notes.find((n) => n.id === id) || null;
    }

    function live() {
      return notes.filter((n) => !n.deleted);
    }

    // ---- elements the layer owns ----
    const layerEl = el("div", "cn-layer");
    const styleEl = el("style", "", LAYER_CSS);
    styleEl.hidden = true;
    const surface = el("div", "cn-surface");
    const marksEl = el("div", "cn-marks");
    const verdictsEl = el("div", "cn-verdicts");
    const verdictViews = new Map();
    const tray = el("div", "cn-tray");
    const threadsEl = el("div", "cn-threads");
    const bar = el("div", "cn-bar");
    bar.setAttribute("role", "toolbar");
    bar.setAttribute("aria-label", "Review notes");
    const tourBar = el("div", "cn-tour");
    tourBar.setAttribute("role", "region");
    tourBar.setAttribute("aria-label", "Changes since your last review");
    tourBar.hidden = true;
    const statusEl = el("span", "cn-status");
    statusEl.setAttribute("role", "status");
    statusEl.setAttribute("aria-live", "polite");
    statusEl.hidden = true;
    const hintEl = el("span", "cn-hint");
    hintEl.setAttribute("role", "status");
    hintEl.setAttribute("aria-live", "polite");
    hintEl.hidden = true;
    const heldBackEl = el("p", "cn-held-back");
    heldBackEl.setAttribute("role", "status");
    heldBackEl.hidden = true;
    const bandEl = el("div", "cn-band");
    bandEl.setAttribute("role", "status");
    bandEl.appendChild(el("span", "cn-band-words", "Compass is working"));
    const finishedEl = el("span", "cn-finished", "Review finished");
    finishedEl.setAttribute("role", "status");
    finishedEl.setAttribute("aria-live", "polite");
    finishedEl.hidden = true;
    const selectOutline = el("div", "cn-outline");
    selectOutline.setAttribute("aria-hidden", "true");
    selectOutline.hidden = true;
    const modeButtons = {};
    for (const kind of KINDS) {
      const b = el("button", "cn-mode");
      b.setAttribute("type", "button");
      b.setAttribute("aria-pressed", "false");
      b.setAttribute("data-kind", kind);
      for (const part of withIcon(kind, KIND_LABEL[kind])) b.appendChild(part);
      modeButtons[kind] = b;
      bar.appendChild(b);
    }
    const selectBtn = el("button");
    selectBtn.setAttribute("type", "button");
    selectBtn.setAttribute("aria-pressed", "false");
    for (const part of withIcon("select", "Select")) selectBtn.appendChild(part);
    selectBtn.addEventListener("click", () => setSelecting(!selecting));
    bar.appendChild(selectBtn);
    if (widgets.fields("mark")) {
      widgets.create({ type: "mark", id: "mode", kind: "" }, {
        doc,
        element: bar,
        save: (record) => setMode(mode === record.kind ? null : record.kind),
      }).draw(bar);
    } else {
      for (const kind of KINDS) modeButtons[kind].addEventListener("click", () => setMode(mode === kind ? null : kind));
    }
    let listOpen = false;
    let listFilter = "all";
    const rowViews = new Map();
    let shownRows = [];
    const notesToggle = button("Notes (0)", () => setListOpen(!listOpen), "cn-notes-toggle");
    notesToggle.setAttribute("aria-expanded", "false");
    bar.appendChild(notesToggle);
    const marksToggle = button("Hide marks", () => {
      marksHidden = !marksHidden;
      refreshView();
    });
    marksToggle.setAttribute("aria-pressed", "false");
    const sendBtn = button("Send to Compass", () => send());
    const recommendedBtn = button("Go with recommended", () => goWithRecommended());
    recommendedBtn.setAttribute("data-action", "recommended");
    bar.appendChild(marksToggle);
    bar.appendChild(sendBtn);
    bar.appendChild(statusEl);
    bar.appendChild(hintEl);
    bar.appendChild(finishedEl);

    const notesPanel = el("div", "cn-notes-panel");
    notesPanel.setAttribute("role", "region");
    notesPanel.setAttribute("aria-label", "All notes");
    notesPanel.hidden = true;
    const filterBar = el("div", "cn-notes-filters");
    filterBar.setAttribute("role", "group");
    filterBar.setAttribute("aria-label", "Show notes");
    const filterViews = {};
    for (const f of NOTE_FILTERS) {
      const b = button("", () => {
        listFilter = f.key;
        renderNotesList();
      }, "cn-notes-filter");
      const count = el("span", "cn-notes-count");
      b.appendChild(el("span", "", f.label));
      b.appendChild(count);
      filterViews[f.key] = { b, count };
      filterBar.appendChild(b);
    }
    const notesList = el("ul", "cn-notes-list");
    notesList.setAttribute("role", "list");
    const notesEmpty = el("div", "cn-notes-empty");
    notesPanel.appendChild(filterBar);
    notesPanel.appendChild(notesList);
    notesPanel.appendChild(notesEmpty);
    notesPanel.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape" || !listOpen) return;
      ev.stopPropagation();
      setListOpen(false);
      notesToggle.focus();
    });
    const dock = el("div", "cn-dock");
    dock.appendChild(bar);
    dock.appendChild(notesPanel);
    dock.appendChild(heldBackEl);

    const tourLabel = el("span", "cn-tour-label");
    const tourText = el("span", "cn-tour-text");
    tourText.hidden = true;
    const tourOutline = el("div", "cn-outline cn-tour-card");
    tourOutline.setAttribute("aria-hidden", "true");
    tourOutline.hidden = true;
    const tourBack = button("Back", () => stepTour(-1));
    const tourNext = button("Next", () => stepTour(1));
    const tourEnd = button("End tour", () => endTour());
    tourBar.appendChild(tourLabel);
    tourBar.appendChild(tourText);
    tourBar.appendChild(tourBack);
    tourBar.appendChild(tourNext);
    tourBar.appendChild(tourEnd);

    for (const child of [styleEl, surface, selectOutline, tourOutline, marksEl, verdictsEl, tray, threadsEl, dock, tourBar]) layerEl.appendChild(child);
    const earlier = mounted.get(root);
    if (earlier) earlier();
    mounted.set(root, () => {
      disposed = true;
      if (character) character.dispose();
      layerEl.remove();
    });
    root.appendChild(layerEl);

    function layerBounds() {
      const r = layerEl.getBoundingClientRect();
      return { w: r.width || 0, h: r.height || 0 };
    }

    function layerOrigin() {
      const r = layerEl.getBoundingClientRect();
      return { x: r.left, y: r.top };
    }

    // Pointer events follow the element until the button comes up.
    function trackPointer(target, ev, onMove, onEnd) {
      if (ev.pointerId !== undefined && typeof target.setPointerCapture === "function") {
        try { target.setPointerCapture(ev.pointerId); } catch { /* the pointer is already gone */ }
      }
      const finish = (e, cancelled) => {
        target.removeEventListener("pointermove", onMove);
        target.removeEventListener("pointerup", release);
        target.removeEventListener("pointercancel", cancel);
        onEnd(e, cancelled);
      };
      const release = (e) => finish(e, false);
      const cancel = (e) => finish(e, true);
      target.addEventListener("pointermove", onMove);
      target.addEventListener("pointerup", release);
      target.addEventListener("pointercancel", cancel);
    }

    function setBox(target, box) {
      target.style.left = pixels(box.x);
      target.style.top = pixels(box.y);
      target.style.width = pixels(box.w);
      target.style.height = pixels(box.h);
    }

    function setMode(next) {
      mode = next;
      for (const kind of KINDS) modeButtons[kind].setAttribute("aria-pressed", kind === mode ? "true" : "false");
      if (mode) layerEl.setAttribute("data-mode", mode);
      else layerEl.removeAttribute("data-mode");
    }

    surface.addEventListener("pointerdown", (ev) => {
      if (selecting || !mode || (ev.button !== undefined && ev.button !== 0)) return;
      if (typeof ev.preventDefault === "function") ev.preventDefault();
      const origin = layerOrigin();
      const x0 = ev.clientX - origin.x;
      const y0 = ev.clientY - origin.y;
      const rubber = el("div", "cn-rubber");
      rubber.setAttribute("data-kind", mode);
      layerEl.appendChild(rubber);
      const areaAt = (e) => {
        const x1 = e.clientX - origin.x;
        const y1 = e.clientY - origin.y;
        return { x: Math.min(x0, x1), y: Math.min(y0, y1), w: Math.abs(x1 - x0), h: Math.abs(y1 - y0) };
      };
      trackPointer(surface, ev, (e) => setBox(rubber, areaAt(e)), (e, cancelled) => {
        rubber.remove();
        if (cancelled) return;
        const area = areaAt(e);
        if (area.w >= MIN_DRAWN && area.h >= MIN_DRAWN) drawOnPage(area);
      });
    });

    let selecting = false;
    let outlinedKey = null;
    let outlinePath = [];
    let lastPoint = null;

    function isBlock(card, block) {
      const length = typeof card.text === "string" ? card.text.length : 0;
      return isObject(block) && Number.isInteger(block.start) && Number.isInteger(block.end) && block.start >= 0 && block.start < block.end && block.end <= length;
    }

    function selectables() {
      const fresh = measurePage();
      const inView = fresh.slides.filter((s) => slide === null || s.id === slide);
      const out = [];
      const add = (cardId, key, box) => {
        if (isRect(box) && box.w > 0 && box.h > 0) out.push({ cardId, key, box: { x: box.x, y: box.y, w: box.w, h: box.h } });
      };
      for (const s of inView) {
        for (const card of s.cards) {
          add(card.id, `card:${card.id}`, card.box);
          for (const e of card.elements || []) if (isObject(e)) add(card.id, `element:${card.id}:${e.id}`, e.box);
          (card.blocks || []).forEach((b, i) => { if (isBlock(card, b)) add(card.id, `block:${card.id}:${i}`, b.box); });
        }
      }
      return out;
    }

    function smallestAt(list, point) {
      let best = null;
      for (const c of list) {
        const b = c.box;
        if (point.x < b.x || point.x > b.x + b.w || point.y < b.y || point.y > b.y + b.h) continue;
        if (best === null || areaOf(c.box) <= areaOf(best.box)) best = c;
      }
      return best;
    }

    function parentAt(list, at) {
      const current = list[at];
      let best = -1;
      for (let i = 0; i < list.length; i++) {
        if (i === at || !contains(list[i].box, current.box)) continue;
        const bigger = areaOf(list[i].box) > areaOf(current.box) || (areaOf(list[i].box) === areaOf(current.box) && i < at);
        if (!bigger) continue;
        if (best < 0 || areaOf(list[i].box) < areaOf(list[best].box) || (areaOf(list[i].box) === areaOf(list[best].box) && i > best)) best = i;
      }
      return best < 0 ? null : list[best];
    }

    function childAt(list, at) {
      const current = list[at];
      let best = -1;
      for (let i = 0; i < list.length; i++) {
        if (i === at || !contains(current.box, list[i].box)) continue;
        const smaller = areaOf(list[i].box) < areaOf(current.box) || (areaOf(list[i].box) === areaOf(current.box) && i > at);
        if (!smaller) continue;
        if (best < 0 || areaOf(list[i].box) > areaOf(list[best].box)) best = i;
      }
      return best < 0 ? null : list[best];
    }

    function showOutline() {
      const target = outlinedKey === null ? null : selectables().find((c) => c.key === outlinedKey) || null;
      if (target) {
        selectOutline.setAttribute("data-kind", mode || "note");
        setBox(selectOutline, target.box);
      }
      selectOutline.hidden = !target;
      return target;
    }

    function pointOf(ev) {
      if (!Number.isFinite(ev.clientX) || !Number.isFinite(ev.clientY)) return null;
      const origin = layerOrigin();
      return { x: ev.clientX - origin.x, y: ev.clientY - origin.y };
    }

    function pointAt(ev) {
      const point = selecting ? pointOf(ev) : null;
      if (!point) return;
      if (lastPoint && lastPoint.x === point.x && lastPoint.y === point.y) return;
      lastPoint = point;
      outlinePath = [];
      const hit = smallestAt(selectables(), point);
      outlinedKey = hit ? hit.key : null;
      showOutline();
    }

    function clearOutline() {
      outlinedKey = null;
      outlinePath = [];
      lastPoint = null;
      selectOutline.hidden = true;
    }

    function moveOutline(up) {
      const list = selectables();
      const at = list.findIndex((c) => c.key === outlinedKey);
      if (at < 0) {
        const first = list.find((c) => c.key.startsWith("card:"));
        if (!first) return;
        outlinedKey = first.key;
        outlinePath = [];
      } else if (up) {
        const parent = parentAt(list, at);
        if (!parent) return;
        outlinePath.push(outlinedKey);
        outlinedKey = parent.key;
      } else if (outlinePath.length) {
        outlinedKey = outlinePath.pop();
      } else {
        const child = childAt(list, at);
        if (!child) return;
        outlinedKey = child.key;
      }
      showOutline();
    }

    function setSelecting(on) {
      if (on && finished) return;
      selecting = on;
      clearOutline();
      selectBtn.setAttribute("aria-pressed", on ? "true" : "false");
      if (on) {
        layerEl.setAttribute("data-select", "true");
        surface.setAttribute("tabindex", "0");
        surface.setAttribute("role", "group");
        surface.setAttribute("aria-label", SELECT_LABEL);
        surface.focus();
      } else {
        layerEl.removeAttribute("data-select");
        surface.removeAttribute("tabindex");
        surface.removeAttribute("role");
        surface.removeAttribute("aria-label");
      }
    }

    function selectOutlined() {
      const target = showOutline();
      if (!target) return;
      const kind = mode || "note";
      setMode(null);
      setSelecting(false);
      draw({ cardId: target.cardId, area: target.box, kind });
    }

    layerEl.addEventListener("keydown", (ev) => {
      if (ev.key !== "Escape" || !selecting) return;
      ev.stopPropagation();
      if (typeof ev.preventDefault === "function") ev.preventDefault();
      const fromSurface = ev.target === surface;
      setSelecting(false);
      if (fromSurface || ev.target === bar) selectBtn.focus();
    }, true);
    surface.addEventListener("pointermove", pointAt);
    surface.addEventListener("pointerleave", () => {
      if (selecting) clearOutline();
    });
    surface.addEventListener("click", (ev) => {
      if (!selecting) return;
      const point = pointOf(ev);
      const held = outlinedKey === null || !point ? null : selectables().find((c) => c.key === outlinedKey);
      if (!held || point.x < held.box.x || point.x > held.box.x + held.box.w || point.y < held.box.y || point.y > held.box.y + held.box.h) pointAt(ev);
      selectOutlined();
    });
    surface.addEventListener("keydown", (ev) => {
      if (!selecting) return;
      if (!SELECT_KEYS.includes(ev.key) || ev.key === "Escape") return;
      if (typeof ev.preventDefault === "function") ev.preventDefault();
      if (ev.key === "Enter") selectOutlined();
      else moveOutline(ev.key === "ArrowUp");
    });

    // The card on the slide in view that the drawn area covers most.
    function drawOnPage(area) {
      const fresh = measurePage();
      const slides = fresh.slides.filter((s) => slide === null || s.id === slide);
      let best = null;
      let bestArea = 0;
      for (const s of slides.length ? slides : fresh.slides) {
        for (const card of s.cards) {
          const covered = intersection(card.box, area);
          if (covered > bestArea) { best = card; bestArea = covered; }
        }
      }
      const kind = mode;
      setMode(null);
      if (best) draw({ cardId: best.id, area, kind });
      else {
        hintEl.textContent = "Draw the mark over a card";
        hintEl.hidden = false;
      }
    }

    // ---- stamps ----
    // A stamp after every stamp the layer gave and every message of `note`.
    function stampFor(note) {
      const floor = Math.max(lastMicro, note ? note.floor : 0);
      let micro = Math.floor(nowMs()) * 1000;
      if (micro <= floor) micro = floor + 1;
      lastMicro = micro;
      if (note) note.floor = micro;
      return formatStamp(micro);
    }

    // ---- saving ----
    function serialize(n) {
      const out = {
        ...cloneData(n.extra),
        id: n.id,
        kind: n.kind,
        anchor: cloneData(n.anchor),
        resolved: n.resolved,
        deleted: n.deleted,
        messages: n.messages.map((m) => ({ ...m })).concat(n.stray.map(cloneData)),
      };
      const spot = n.deleted ? null : markSpot(n);
      if (spot) out.anchor.spot = spot;
      if (n.removed.length) out.removed = n.removed.map((r) => ({ author: r.author, at: r.at }));
      if (n.confidenceKnown) {
        out.confidence = n.confidence;
        out.confidence_at = n.confidenceAt;
      }
      if (n.proposal) out.proposal = { card_id: n.proposal.card_id, at: n.proposal.at };
      return out;
    }

    const humanKeys = (list) => list.filter((m) => m && m.author === "human").map(messageKey);
    // The saves of notes the host did not confirm yet: rev -> the ids of the notes it held.
    const unheard = new Map();

    function confirmSave(saved) {
      const held = unheard.get(saved);
      if (!held) return;
      storedRev = Math.max(storedRev, saved);
      for (const n of notes) if (held.has(n.id)) n.stored = true;
      for (const earlier of [...unheard.keys()]) if (earlier <= saved) unheard.delete(earlier);
    }

    function commit() {
      rev += 1;
      notesRev = rev;
      unheard.set(rev, new Set(notes.map((n) => n.id)));
      hintEl.hidden = true;
      post({ type: "notes", rev, notes: notes.map(serialize) });
      updateSaveState();
    }

    function postDraft(n, text) {
      draftRev += 1;
      n.draftUnsaved = draftRev;
      post({ type: "draft", note: n.id, text, rev: draftRev });
      updateSaveState();
    }

    // Empties the draft of a note whose words were said, or that was deleted: the save of the notes holds that.
    function clearDraft(n) {
      postDraft(n, "");
      n.draftUnsaved = null;
    }

    function updateSaveState() {
      for (const n of live()) {
        const isSaved = storedRev >= notesRev && n.draftUnsaved === null;
        n.view.thread.setAttribute("data-save", isSaved ? "saved" : "unsaved");
        n.view.save.textContent = isSaved ? "Saved" : "Saving";
      }
      for (const view of answerViews.values()) {
        if (view.rev === 0 && !view.stored) continue;
        const done = view.rev === 0 || view.storedRev === view.rev;
        view.set.setAttribute("data-save", done ? "saved" : "unsaved");
        view.state.textContent = done ? "Saved" : "Saving";
      }
    }

    const answerViews = new Map();

    function chosenOf(view) {
      const picked = view.radios.find((r) => r.checked);
      return picked && nonEmptyString(picked.value) ? picked.value : null;
    }

    // Sets the recommended choice (the fieldset's data-recommended) on every answer with no choice
    // yet; an answer that has a choice is left as it is. Returns how many it set.
    function goWithRecommended() {
      if (finished) return 0;
      let set = 0;
      for (const view of answerViews.values()) {
        const listed = view.set.getAttribute("data-recommended");
        if (!nonEmptyString(listed)) continue;
        const want = isOtherChoice(listed) ? "other" : listed;
        const record = view.widget.save();
        // A pick between options is drawn as tiles, the other answers as radios.
        let patch = null;
        if (Array.isArray(record.options)) {
          if (!nonEmptyString(record.picked) && record.options.some((o) => isObject(o) && o.id === want)) patch = { picked: want };
        } else if (chosenOf(view) === null && view.radios.some((r) => r.value === want)) patch = { choice: want };
        if (!patch) continue;
        view.widget.restore({ ...record, ...patch });
        saveWidget(view.widget.save(), view);
        set += 1;
      }
      hintEl.textContent = set === 0
        ? "Nothing to set: every answer has a choice or no recommendation"
        : `Set ${set} ${set === 1 ? "answer" : "answers"} to the recommended choice`;
      hintEl.hidden = false;
      return set;
    }

    function isOtherChoice(word) {
      return typeof word === "string" && word.trim().toLowerCase() === "other";
    }

    // Whether a widget record holds an answer: a choice other than none, or a text. Other is an
    // answer only with the text that explains it.
    function recordAnswered(record) {
      const word = isObject(record) ? (record.choice !== undefined ? record.choice : record.picked) : null;
      const text = isObject(record) ? record.text : null;
      const written = typeof text === "string" && text.trim() !== "";
      if (isOtherChoice(word)) return written;
      return (nonEmptyString(word) && word !== "-") || written;
    }

    // The questions of the page (the fieldsets named by data-answer-id) and those with no answer, in
    // page order; `first` is the first open one.
    function openQuestions() {
      let total = 0;
      const ids = [];
      for (const view of answerViews.values()) {
        if (!nonEmptyString(view.set.getAttribute("data-answer-id"))) continue;
        total += 1;
        if (!recordAnswered(view.widget.save())) ids.push(view.id);
      }
      return { total, open: ids.length, ids, first: ids.length ? ids[0] : null };
    }

    let reportedQuestions = null;
    // Tells the host the open questions whenever they differ from what it was last told.
    function reportQuestions() {
      const now = openQuestions();
      if (now.total === 0) return;
      const key = JSON.stringify(now.ids);
      if (key === reportedQuestions) return;
      reportedQuestions = key;
      post({ type: "questions", ...now });
    }

    // Brings the question `id` into view and puts the cursor in its first control. On a page of
    // slides, the question's slide is shown first.
    function goToQuestion(id) {
      const view = answerViews.get(id);
      if (!view) return;
      const held = typeof view.set.closest === "function" ? view.set.closest("[data-slide-id]") : null;
      if (held) showStepSlide(held.getAttribute("data-slide-id"));
      if (typeof view.set.scrollIntoView === "function") view.set.scrollIntoView({ block: "center" });
      // A widget that draws its own options marks each with the radio role.
      const option = typeof view.set.querySelector === "function" ? view.set.querySelector('[role="radio"]') : null;
      const control = option || view.radios[0] || view.area;
      if (control && typeof control.focus === "function") control.focus();
    }

    function savedWidget(type, id) {
      const held = Array.isArray(saved.widgets) ? saved.widgets : [];
      return held.find((r) => isObject(r) && r.type === type && r.id === id) || null;
    }

    function startRecord(type, id, set) {
      const record = { ...(savedWidget(type, id) || {}), type, id };
      const declared = widgets.fields(type) || [];
      let listed = null;
      try {
        listed = JSON.parse(set.getAttribute("data-options") || "null");
      } catch (e) {
        listed = null;
      }
      if (Array.isArray(listed) && declared.includes("options")) record.options = listed;
      const held = isObject(saved.answers) ? saved.answers : {};
      const have = isObject(held[id]) ? held[id] : null;
      if (have) {
        if (declared.includes("choice")) record.choice = typeof have.choice === "string" ? have.choice : "-";
        if (declared.includes("picked")) record.picked = typeof have.choice === "string" ? have.choice : null;
        if (declared.includes("text") && typeof have.text === "string") record.text = have.text;
      }
      if (declared.includes("picked") && Array.isArray(record.options) && record.picked !== null && record.picked !== undefined &&
          !isOtherChoice(record.picked) && !record.options.some((o) => isObject(o) && o.id === record.picked)) record.picked = null;
      return { record, stored: !!have || !!savedWidget(type, id) };
    }

    function startAnswers() {
      const sets = root.querySelectorAll("[data-answer-id], [data-widget]");
      for (let i = 0; i < sets.length; i++) {
        const set = sets[i];
        const id = set.getAttribute("data-answer-id") || set.getAttribute("data-widget-id");
        const type = set.getAttribute("data-widget") || "answer";
        const area = set.querySelector("textarea");
        if (!nonEmptyString(id) || answerViews.has(id)) continue;
        const radios = Array.from(set.querySelectorAll("input")).filter((r) => r.getAttribute("type") === "radio");
        const state = el("p", "answer-state");
        state.setAttribute("aria-live", "polite");
        const view = { id, set, area, radios, state, rev: 0, stored: false, widget: null };
        const start = startRecord(type, id, set);
        view.stored = start.stored;
        view.widget = widgets.create(start.record, hostFor(set, view));
        view.widget.draw(set);
        view.area = set.querySelector("textarea");
        view.radios = Array.from(set.querySelectorAll("input")).filter((r) => r.getAttribute("type") === "radio");
        set.appendChild(state);
        answerViews.set(id, view);
      }
      if (Array.from(answerViews.values()).some((v) => nonEmptyString(v.set.getAttribute("data-recommended")))) {
        bar.insertBefore(recommendedBtn, sendBtn);
      }
      reportQuestions();
    }

    // ---- geometry and what is shown ----
    function placedBox(n) {
      return n.place && n.place.status === "placed" ? n.place.box : null;
    }

    function noteSlide(n) {
      if (n.place && n.place.status === "placed") return n.place.slideId;
      return nonEmptyString(n.anchor.slide_id) ? n.anchor.slide_id : null;
    }

    function titleOf(n) {
      if (n.place && n.place.status === "placed") {
        const hit = cardEntry(page, n.place.cardId);
        if (hit) return hit.card.title;
      }
      return nonEmptyString(n.anchor.card) ? n.anchor.card : "this card";
    }

    // Whether the note's mark is on the slide in view and the marks are shown.
    function markShown(n) {
      const noteSlideId = noteSlide(n);
      return !marksHidden && (noteSlideId === null || slide === null || noteSlideId === slide);
    }

    function threadShown(n) {
      return n.open && markShown(n);
    }

    // The rectangle of an element in the layer's coordinates, or null when it takes no room.
    function layerRect(element, origin) {
      if (!element || typeof element.getBoundingClientRect !== "function") return null;
      const r = element.getBoundingClientRect();
      const rect = { x: (r.left === undefined ? r.x : r.left) - origin.x, y: (r.top === undefined ? r.y : r.top) - origin.y, w: r.width, h: r.height };
      return isRect(rect) && rect.w > 0 && rect.h > 0 ? rect : null;
    }

    function userAgents() {
      if (Array.isArray(options.userAgents)) return options.userAgents;
      try {
        const win = doc.defaultView;
        return win && win.navigator && typeof win.navigator.userAgent === "string" ? [win.navigator.userAgent] : [];
      } catch {
        return [];
      }
    }

    // Whether the page is the top window of its tab. A page inside a frame (a review bar's
    // frame, a window whose top cannot be read) sits where its embedder already keeps the
    // host's bottom strip clear.
    function isTopWindow() {
      const win = doc.defaultView;
      if (!win) return true;
      try {
        return win.top === win;
      } catch {
        return false;
      }
    }

    const bottomInset = isTopWindow() ? hostBottomInset(userAgents()) : 0;
    if (bottomInset > 0) dock.style.bottom = pixels(12 + bottomInset);

    // What the open panels are placed against: the viewport in the layer's coordinates and
    // the rectangles of the toolbar, the notes list, the tour bar and the deck's navigation.
    function placement() {
      const origin = layerOrigin();
      const bounds = layerBounds();
      const win = doc.defaultView;
      const sized = win && Number.isFinite(win.innerWidth) && Number.isFinite(win.innerHeight) && win.innerWidth > 0 && win.innerHeight > 0;
      const view = sized ? { x: -origin.x, y: -origin.y, w: win.innerWidth, h: win.innerHeight } : { x: 0, y: 0, w: bounds.w, h: bounds.h };
      const reserved = [];
      const hold = (element) => {
        const rect = layerRect(element, origin);
        if (rect) reserved.push(rect);
      };
      hold(bar);
      if (!notesPanel.hidden) hold(notesPanel);
      if (!tourBar.hidden) hold(tourBar);
      for (const element of pageAvoided()) hold(element);
      return { origin, view, reserved };
    }

    function pageAvoided() {
      if (typeof options.avoid !== "function") return [];
      try {
        return Array.from(options.avoid() || []);
      } catch {
        return [];
      }
    }

    // Where a note's panel sits: beside its marker, inside the viewport, off the toolbar and
    // the deck's navigation. The panel's own height is cut to the room it is given and its
    // message list scrolls inside it, the field and buttons staying at its foot.
    function placeThread(n, ctx) {
      const v = n.view;
      const box = placedBox(n);
      const room = Math.max(0, ctx.view.h - bottomInset - 2 * VIEWPORT_MARGIN);
      if (ctx.view.h > 0) v.thread.style.maxHeight = pixels(room);
      const size = v.thread.hidden ? { width: 0, height: 0 } : v.thread.getBoundingClientRect();
      const reserved = ctx.reserved.slice();
      let anchor = null;
      const badge = layerRect(v.badge, ctx.origin);
      if (box) {
        const shown = badge || { x: box.x - 2, y: box.y - 2 - BADGE_ESTIMATE.h, w: BADGE_ESTIMATE.w, h: BADGE_ESTIMATE.h };
        const left = Math.min(box.x, shown.x);
        const top = Math.min(box.y, shown.y);
        anchor = { x: left, y: top, w: Math.max(box.x + box.w, shown.x + shown.w) - left, h: Math.max(box.y + box.h, shown.y + shown.h) - top };
        reserved.push({ ...shown, weight: BADGE_WEIGHT });
      } else if (badge) {
        anchor = badge;
        reserved.push({ ...badge, weight: BADGE_WEIGHT });
      }
      const asked = { w: Math.min(size.width || THREAD_WIDTH, ctx.view.w > 0 ? ctx.view.w : Infinity), h: Math.min(size.height || THREAD_MIN_HEIGHT, ctx.view.h > 0 ? room : Infinity) };
      const spot = placePanel({
        anchor,
        size: asked,
        viewport: ctx.view,
        bottomInset,
        reserved,
        gap: THREAD_GAP,
      });
      if (spot.h < asked.h) v.thread.style.maxHeight = pixels(spot.h);
      v.thread.style.left = pixels(Math.max(0, spot.x));
      v.thread.style.top = pixels(Math.max(0, spot.y));
    }

    function placeNote(n) {
      try {
        n.place = findAnchor(page, recordOf(n.anchor));
      } catch {
        n.place = unplaced("removed");
      }
    }

    function relayout() {
      page = measurePage();
      for (const n of live()) placeNote(n);
      refreshView();
      placeTourCard();
    }

    function badgeName(n, num, state) {
      const kind = n.kind === "note" ? "" : ` (${KIND_LABEL[n.kind]})`;
      const extra = [];
      if (n.resolved) extra.push("resolved");
      if (state === "removed") extra.push("content removed");
      if (state === "ambiguous") extra.push("place unclear");
      if (n.unread) extra.push("new reply");
      const tail = extra.length ? ` (${extra.join(", ")})` : "";
      const first = n.messages.length ? firstWords(n.messages[0].text) : "no message yet";
      return `Note ${num} on ${titleOf(n)}${kind}${tail}: ${first}`;
    }

    function refreshView() {
      const list = inDocumentOrder();
      let ctx = null;
      for (let i = 0; i < list.length; i++) {
        const n = list[i];
        const v = n.view;
        const placed = !!placedBox(n);
        const state = placed ? "placed" : n.place ? n.place.status : "removed";
        const visible = markShown(n);
        if (v.inTray === placed || v.inTray === null) {
          (placed ? marksEl : tray).appendChild(v.mark);
          v.inTray = !placed;
        }
        const box = placedBox(n);
        if (box) {
          setBox(v.mark, box);
        }
        v.mark.setAttribute("data-kind", n.kind);
        v.thread.setAttribute("data-kind", n.kind);
        v.mark.hidden = !visible;
        v.outline.hidden = n.resolved || !placed;
        v.grip.hidden = n.resolved || !placed || isVerdict(n);
        const sig = `${n.kind}|${n.resolved}|${state}`;
        if (v.sig !== sig) {
          v.sig = sig;
          let label = n.resolved ? "Resolved" : KIND_LABEL[n.kind];
          if (state === "removed") label += ": content removed";
          if (state === "ambiguous") label += ": place unclear";
          v.badge.replaceChildren(...withIcon(n.resolved ? "resolved" : n.kind, label));
        }
        v.badge.setAttribute("data-kind", n.kind);
        v.badge.setAttribute("aria-label", badgeName(n, i + 1, state));
        v.badge.setAttribute("aria-expanded", n.open ? "true" : "false");
        if (n.unread) v.badge.setAttribute("data-unread", "true");
        else v.badge.removeAttribute("data-unread");
        v.thread.hidden = !(n.open && visible);
        if (!v.thread.hidden) {
          if (!ctx) ctx = placement();
          placeThread(n, ctx);
        }
        v.kinds.value = n.kind;
        v.thread.setAttribute("aria-label", `Note ${i + 1} on ${titleOf(n)}${n.kind === "note" ? "" : ` (${KIND_LABEL[n.kind]})`}`);
        v.title.textContent = `Note ${i + 1} on ${titleOf(n)}${typeof n.extra.carried_from === "string" ? " (from the last version)" : ""}`;
        v.resolve.textContent = n.resolved ? "Reopen" : "Resolve";
        const target = n.proposal ? cardEntry(page, n.proposal.card_id) : null;
        v.proposal.hidden = !target;
        if (target) v.proposalText.textContent = `Compass proposes moving this note to the card "${target.card.title}".`;
      }
      keepOrder(marksEl, list.map((n) => n.view.mark));
      keepOrder(tray, list.map((n) => n.view.mark));
      keepOrder(threadsEl, list.map((n) => n.view.thread));
      syncVerdicts();
      if (selecting) showOutline();
      marksToggle.textContent = marksHidden ? "Show marks" : "Hide marks";
      marksToggle.setAttribute("aria-pressed", marksHidden ? "true" : "false");
      const notesLabel = `Notes (${list.length})`;
      if (notesToggle.textContent !== notesLabel) notesToggle.textContent = notesLabel;
      if (listOpen) renderNotesList();
      renderStatus();
      placeCharacter();
    }

    function setListOpen(open) {
      listOpen = open;
      notesPanel.hidden = !open;
      notesToggle.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) renderNotesList();
      placeCharacter();
    }

    function noteState(n) {
      if (n.resolved) return "resolved";
      if (!n.place || n.place.status === "removed") return "removed";
      const last = n.messages[n.messages.length - 1];
      return last && last.author !== "human" ? "replied" : "waiting";
    }

    function cardLabel(n) {
      const title = titleOf(n);
      if (nonEmptyString(title)) return title;
      return nonEmptyString(n.anchor.card) ? n.anchor.card : "this card";
    }

    // The spot of a placed note's mark on its slide (see slideSpot), null for a note not placed.
    function markSpot(n) {
      const box = placedBox(n);
      const hit = box ? cardEntry(page, n.place.cardId) : null;
      return hit ? slideSpot(hit.slide, hit.card.id, box, recordOf(n.anchor).share) : null;
    }

    // The live notes in document order (compareOrderKeys): by slide, then the top of the mark on the
    // slide, then its left; a note with no place on the page comes after every placed one, and notes
    // at one spot keep the order they were made in. Every list of notes (numbers, threads, marks,
    // the notes list, Send) uses it, so a reply, a reload or a send never reorders them.
    function inDocumentOrder() {
      const entries = live().map((n, made) => {
        const spot = markSpot(n);
        const at = spot ? page.slides.findIndex((s) => s.id === n.place.slideId) : -1;
        return { n, key: { slideAt: at < 0 ? Infinity : at, spot, made } };
      });
      entries.sort((a, b) => compareOrderKeys(a.key, b.key));
      return entries.map((e) => e.n);
    }

    function listedNotes() {
      return inDocumentOrder().map((n, i) => ({ n, num: i + 1 }));
    }

    // Puts the children of `parent` that are among `elements` in the order of `elements`, after
    // its other children; nothing moves when they are in order. Focus inside a moved element is
    // given back to it.
    function keepOrder(parent, elements) {
      const mine = elements.filter((e) => e.parentNode === parent);
      const current = Array.from(parent.children).filter((e) => mine.includes(e));
      if (current.every((e, i) => e === mine[i])) return;
      const active = doc.activeElement;
      for (const e of mine) parent.appendChild(e);
      if (active && doc.activeElement !== active && typeof active.focus === "function" && mine.some((e) => e.contains(active))) active.focus();
    }

    function buildRow(n) {
      const li = el("li", "cn-notes-item");
      li.setAttribute("role", "listitem");
      const b = el("button", "cn-notes-row");
      b.setAttribute("type", "button");
      b.setAttribute("data-row-note-id", n.id);
      b.addEventListener("click", () => chooseNote(n));
      b.addEventListener("keydown", (ev) => {
        const step = ev.key === "ArrowDown" ? 1 : ev.key === "ArrowUp" ? -1 : 0;
        if (!step) return;
        ev.preventDefault();
        const at = Math.max(0, Math.min(shownRows.length - 1, shownRows.indexOf(b) + step));
        if (shownRows[at]) shownRows[at].focus();
      });
      li.appendChild(b);
      return { li, btn: b, sig: "" };
    }

    function fillRow(rv, entry) {
      const n = entry.n;
      const state = noteState(n);
      const hit = placedBox(n) ? page.slides.find((s) => s.id === n.place.slideId) : null;
      const slideNumber = hit ? (Number.isInteger(hit.number) ? hit.number : page.slides.indexOf(hit) + 1) : null;
      const parts = {
        num: `Note ${entry.num}`,
        slide: slideNumber === null ? "" : `Slide ${slideNumber}`,
        card: cardLabel(n),
        kind: KIND_LABEL[n.kind],
        state: STATE_WORDS[state],
        first: n.messages.length ? firstWords(n.messages[0].text) : "no message yet",
      };
      const b = rv.btn;
      b.setAttribute("data-kind", n.kind);
      b.setAttribute("data-state", state);
      if (n.unread) b.setAttribute("data-unread", "true");
      else b.removeAttribute("data-unread");
      const name = [parts.num, parts.slide, parts.card, parts.kind, parts.state, n.unread ? "new reply" : "", parts.first].filter(Boolean).join(", ");
      b.setAttribute("aria-label", name);
      const sig = JSON.stringify([parts, n.unread]);
      if (rv.sig === sig) return;
      rv.sig = sig;
      const head = el("div", "cn-row-head");
      head.appendChild(el("span", "cn-row-num", parts.num));
      const where = el("span", "cn-row-where");
      if (parts.slide) where.appendChild(el("span", "cn-row-slide", parts.slide));
      where.appendChild(el("span", "cn-row-card", parts.card));
      head.appendChild(where);
      const kind = el("span", "cn-row-kind");
      for (const part of withIcon(n.kind, parts.kind)) kind.appendChild(part);
      head.appendChild(kind);
      const foot = el("div", "cn-row-foot");
      foot.appendChild(el("span", "cn-row-state", parts.state));
      if (n.unread) foot.appendChild(el("span", "cn-row-new", "New reply"));
      foot.appendChild(el("span", "cn-row-first", parts.first));
      b.replaceChildren(head, foot);
    }

    function renderNotesList() {
      const heldRow = doc.activeElement && shownRows.includes(doc.activeElement) ? doc.activeElement : null;
      const before = shownRows;
      const entries = listedNotes();
      for (const f of NOTE_FILTERS) {
        const v = filterViews[f.key];
        const total = entries.filter((e) => f.keeps(e.n)).length;
        v.count.textContent = String(total);
        v.b.setAttribute("aria-pressed", f.key === listFilter ? "true" : "false");
      }
      const keeps = NOTE_FILTERS.find((f) => f.key === listFilter).keeps;
      const shown = entries.filter((e) => keeps(e.n));
      const present = new Set(entries.map((e) => e.n.id));
      for (const id of Array.from(rowViews.keys())) if (!present.has(id)) rowViews.delete(id);
      const items = shown.map((e) => {
        let rv = rowViews.get(e.n.id);
        if (!rv) {
          rv = buildRow(e.n);
          rowViews.set(e.n.id, rv);
        }
        fillRow(rv, e);
        return rv.li;
      });
      shownRows = shown.map((e) => rowViews.get(e.n.id).btn);
      // Only rows that left, joined or changed place touch the DOM, so the row holding the focus stays put.
      for (const li of Array.from(notesList.children)) if (!items.includes(li)) li.remove();
      items.forEach((li, i) => {
        const at = notesList.children[i];
        if (at !== li) notesList.insertBefore(li, at || null);
      });
      if (heldRow && !shownRows.includes(heldRow)) {
        const at = before.indexOf(heldRow);
        const next = before.slice(at + 1).concat(before.slice(0, at).reverse()).find((r) => shownRows.includes(r));
        (next || notesToggle).focus();
      }
      notesEmpty.hidden = items.length > 0;
      notesEmpty.textContent = entries.length === 0 ? "No notes yet" : "No notes match this filter";
    }

    function chooseNote(n) {
      const target = n.place && n.place.status === "removed" ? null : noteSlide(n);
      marksHidden = false;
      if (target) {
        viewSlide(target);
        if (typeof options.goTo === "function") options.goTo(target);
      }
      setListOpen(false);
      openNote(n, true);
    }

    // ---- the character's state ----
    const machine = options.machine && options.machine.MACHINE && typeof options.machine.shown === "function" ? options.machine : null;
    const heldStates = { connection: "connected", page: "idle" };
    let answerState = ANSWER_STATES.includes(options.answer) ? options.answer : "idle";
    let answerCount = Number.isInteger(options.answers) && options.answers > 0 ? options.answers : 0;
    let sendPosting = false;
    let sendFailed = false;
    let shownStates = null;
    let shownKey = null;
    let eventHint = null;

    // Whether the status was written after every answer was handed on; a status that counts none is read as
    // covering them.
    function answersCovered() {
      return !status || status.afterAnswers === null || status.afterAnswers >= answerCount;
    }

    function doneCurrent() {
      return !!status && status.state === "done" && (status.afterSend === null || status.afterSend >= sends) && answersCovered();
    }

    // Whether the status was written after the newest send.
    function sentBefore(of) {
      return of.afterSend === null || of.afterSend >= sends;
    }

    // The words of a status that waits on the human, or null.
    function waitingWords() {
      if (!machine || typeof options.machine.statusWords !== "function" || !status || !sentBefore(status)) return null;
      return options.machine.statusWords(status);
    }

    function sendState() {
      if (sendFailed) return "refused";
      if (finished && sends > 0 && !doneCurrent()) return "stranded";
      if (sendPosting) return "sending";
      if (status && WAITING_SEND[status.state] && sentBefore(status)) return WAITING_SEND[status.state];
      if (status && status.state === "working") return "working";
      if (status && status.state === "taken" && sentBefore(status) && sends > 0) return "taken";
      if (doneCurrent()) return tourActive ? "touring" : "done";
      if (status && status.state === "rest" && sentBefore(status)) return "idle";
      return sends > 0 ? "saved_waiting" : "idle";
    }

    function knownStates() {
      return {
        lifecycle: finished ? "closed" : "open",
        send: sendState(),
        answer: finished ? "idle" : answerState,
        connection: heldStates.connection,
        page: heldStates.page,
      };
    }

    function keyOf(states) {
      return machine.shown(states) || `lifecycle.${states.lifecycle}`;
    }

    function stateOfKey(key) {
      const [part, id] = key.split(".");
      return machine.MACHINE.states.find((s) => s.part === part && s.id === id) || null;
    }

    // The states and events of the send part that are worded by the status itself.
    const WORKING_LOOKS = ["working", "agent_working", "agent_returns", "reload_keeps_send"];
    const WAITING_LOOKS = ["stopped", "handed_off", "saved_unheard", "agent_stopped", "agent_hands_off", "reload_keeps_send"];
    let saidWords = null;

    function wordsOf(lookId) {
      if (!machine) return null;
      const item = machine.MACHINE.states.find((s) => s.look === lookId) || machine.MACHINE.events.find((e) => e.look === lookId);
      if (!item) return null;
      if (item.part === "send") {
        const waiting = waitingWords();
        if (waiting && WAITING_LOOKS.includes(item.id)) return waiting;
        if (status && status.state === "working" && status.text && WORKING_LOOKS.includes(item.id)) {
          return `Compass is working: ${status.text}`;
        }
      }
      return item.message;
    }

    // The event that moved a part from its earlier state to its present one: the one `hint` names when it
    // leads to the present state, else the first that starts from the earlier state and leads there.
    function eventFor(part, from, to, hint) {
      const events = machine.MACHINE.events.filter((e) => e.part === part && e.to === to && e.kind === "change");
      return events.find((e) => e.id === hint) || events.find((e) => e.from.includes(from)) || null;
    }

    function characterEvent(before, now, key, hint) {
      const parts = Object.keys(now).filter((part) => before[part] !== now[part]);
      const own = key.split(".")[0];
      parts.sort((a, b) => (a === own ? -1 : 0) - (b === own ? -1 : 0));
      for (const part of parts) {
        const found = eventFor(part, before[part], now[part], hint);
        if (found) return found;
      }
      return null;
    }

    function refreshCharacter() {
      if (!character || !machine) return;
      const hint = eventHint;
      eventHint = null;
      const now = knownStates();
      const key = keyOf(now);
      const state = stateOfKey(key);
      const words = state ? wordsOf(state.look) : null;
      if (key === shownKey) {
        shownStates = now;
        // New words for the state shown, such as a new progress text, are said over it.
        if (words && words !== saidWords && now.send !== "idle" && key.startsWith("send.")) character.say(words);
        saidWords = words;
        return;
      }
      const before = shownStates;
      shownStates = now;
      shownKey = key;
      saidWords = words;
      if (!state) return;
      const found = before ? characterEvent(before, now, key, hint) : null;
      if (found) character.playEvent(found.look, state.look);
      else character.setState(state.look);
    }

    // Plays the event `id` once over the state now shown, for something that happens while no state changes.
    function keepEvent(id) {
      if (!character || !machine || !shownKey) return;
      const found = machine.MACHINE.events.find((e) => e.id === id);
      const state = stateOfKey(shownKey);
      if (found && state) character.playEvent(found.look, state.look);
    }

    function startingLook() {
      const now = knownStates();
      shownStates = now;
      shownKey = keyOf(now);
      saidWords = wordsOf(stateOfKey(shownKey).look);
      return stateOfKey(shownKey).look;
    }

    function clientRect(element) {
      if (!element || typeof element.getBoundingClientRect !== "function") return null;
      const r = element.getBoundingClientRect();
      if (!(r.width > 0 && r.height > 0)) return null;
      return { x: r.left === undefined ? r.x : r.left, y: r.top === undefined ? r.y : r.top, w: r.width, h: r.height };
    }

    function placeCharacter() {
      if (!character || typeof options.character.place !== "function") return;
      const win = doc.defaultView;
      if (!win || !(win.innerWidth > 0) || !(win.innerHeight > 0)) return;
      const figure = character.el;
      const own = clientRect(figure);
      const avoid = [];
      const hold = (element) => {
        const rect = clientRect(element);
        if (rect) avoid.push(rect);
      };
      for (const element of [bar, notesPanel, tourBar, tray]) hold(element);
      for (const n of live()) if (n.view && !n.view.thread.hidden) hold(n.view.thread);
      for (const element of pageAvoided()) hold(element);
      if (bottomInset > 0) avoid.push({ x: 0, y: win.innerHeight - bottomInset, w: win.innerWidth, h: bottomInset });
      const spot = options.character.place({
        view: { x: CHARACTER_MARGIN, y: CHARACTER_MARGIN, w: win.innerWidth - 2 * CHARACTER_MARGIN, h: win.innerHeight - 2 * CHARACTER_MARGIN },
        size: own ? { w: own.w, h: own.h } : CHARACTER_SIZE,
        avoid,
      });
      figure.style.left = pixels(spot.x);
      figure.style.top = pixels(spot.y);
      figure.style.right = "auto";
      figure.style.bottom = "auto";
      figure.setAttribute("data-side", spot.x + spot.w / 2 < win.innerWidth / 2 ? "left" : "right");
    }

    function characterChanged() {
      placeCharacter();
      acknowledgeFinished();
    }

    function acknowledgeFinished() {
      if (!finishedSaid || !character || !host || host.ackFinished !== true || typeof host.post !== "function") return;
      const words = character.el.querySelector(".cn-character-message");
      if (words && !words.hidden) return;
      finishedSaid = false;
      host.post({ type: "finished-seen" });
    }

    function speak(words) {
      if (character) character.say(words);
    }

    function doneWords() {
      const count = planned() ? tourPlan.length : tourSteps.filter(stepAlive).length;
      if (count === 0) return "All done, thank you! Nothing changed on this page.";
      return `All done, thank you! ${count} ${count === 1 ? "change" : "changes"}: the tour starts now.`;
    }

    function speakRoundEnd() {
      if (!answersCovered()) return;
      const words = doneWords();
      if (words === spoken) return;
      spoken = words;
      speak(words);
    }

    function finishedWords() {
      const counts = { good: 0, bad: 0, research: 0, note: 0 };
      for (const n of live()) counts[KINDS.includes(n.kind) ? n.kind : "note"] += 1;
      const parts = ["good", "bad", "research", "note"].filter((kind) => counts[kind] > 0).map((kind) => MARK_WORDS[kind](counts[kind]));
      const chosen = [];
      for (const view of answerViews.values()) {
        let record = null;
        try {
          record = view.widget && typeof view.widget.save === "function" ? view.widget.save() : null;
        } catch {
          record = null;
        }
        if (!isObject(record) || !Array.isArray(record.options) || !nonEmptyString(record.picked)) continue;
        const option = record.options.find((o) => isObject(o) && o.id === record.picked);
        const label = option && nonEmptyString(option.label) ? option.label : option && nonEmptyString(option.text) ? option.text
          : isOtherChoice(record.picked) ? "Other" : record.picked;
        const words = label.replace(/[.\s]+$/, "");
        if (words !== "") chosen.push(`Chosen: ${words}.`);
      }
      if (parts.length === 0 && chosen.length === 0) return "Got it: your review is in.";
      return ["Got it:" + (parts.length ? ` ${parts.join(", ")}.` : ""), ...chosen].join(" ");
    }

    function renderStatus() {
      sendBtn.disabled = finished || busy();
      refreshCharacter();
      if (status && status.state === "working" && !finished) {
        if (!bandEl.parentNode) layerEl.appendChild(bandEl);
      } else bandEl.remove();
      if (finished) statusEl.setAttribute("data-finished", "true");
      else statusEl.removeAttribute("data-finished");
      if (!status || status.state === "rest") {
        statusEl.hidden = true;
        statusEl.textContent = "";
        statusEl.removeAttribute("data-state");
        return;
      }
      const waiting = waitingWords();
      if (!waiting && WAITING_SEND[status.state]) {
        statusEl.hidden = true;
        statusEl.textContent = "";
        statusEl.removeAttribute("data-state");
        return;
      }
      let text;
      if (waiting) text = waiting;
      else if (status.state === "done") text = "Compass is done: ready for your review";
      else if (status.state === "taken") text = "Compass has your notes";
      else {
        text = "Compass is working";
        if (status.text) text += `: ${status.text}`;
        if (status.step !== null) text += ` (step ${status.step} of ${status.of})`;
      }
      const mark = el("span", "cn-status-mark");
      mark.setAttribute("aria-hidden", "true");
      const markIcon = iconFor(status.state === "done" ? "ready" : waiting ? "waiting on you" : "current");
      if (markIcon) mark.appendChild(markIcon);
      statusEl.replaceChildren(mark, el("span", "cn-status-words", text));
      statusEl.setAttribute("data-state", status.state);
      statusEl.hidden = false;
    }

    function busy() {
      return sendPending || (!!status && status.state === "working");
    }

    function messageRow(n, m) {
      const row = el("div", "cn-msg");
      row.setAttribute("data-author", m.author);
      const who = el("div", "cn-who");
      who.appendChild(el("span", "", authorLabel(m.author)));
      if (m.author === "human") {
        const remove = button("", () => deleteMessage(n, m), "cn-msg-delete");
        for (const part of withIcon("delete", "Delete")) remove.appendChild(part);
        remove.setAttribute("aria-label", "Delete this message");
        remove.setAttribute("title", "Delete this message");
        remove.disabled = finished;
        who.appendChild(remove);
      }
      row.appendChild(who);
      row.appendChild(el("div", "cn-text", m.text));
      return row;
    }

    // Rows already drawn stay; only messages after them are added, unless the
    // list changed before its end.
    function renderMessages(n) {
      const v = n.view;
      const shown = v.shown;
      const unchanged = shown.length <= n.messages.length && shown.every((m, i) => m === n.messages[i]);
      if (!unchanged) {
        v.list.replaceChildren(...n.messages.map((m) => messageRow(n, m)));
        v.shown = n.messages.slice();
        return;
      }
      for (let i = shown.length; i < n.messages.length; i++) {
        v.list.appendChild(messageRow(n, n.messages[i]));
        shown.push(n.messages[i]);
      }
    }

    function sizeField(ta) {
      const lines = ta.value.split("\n").reduce((sum, line) => sum + Math.max(1, Math.ceil(line.length / 48)), 0);
      ta.setAttribute("rows", String(Math.max(2, lines)));
    }

    // ---- building a note's elements ----
    function buildView(n) {
      const mark = el("div", "cn-mark");
      const outline = el("div", "cn-frame");
      outline.setAttribute("aria-hidden", "true");
      const badge = el("button", "cn-badge");
      badge.setAttribute("type", "button");
      badge.setAttribute("data-note-id", n.id);
      const grip = el("span", "cn-grip");
      grip.setAttribute("aria-hidden", "true");
      mark.appendChild(outline);
      mark.appendChild(badge);
      mark.appendChild(grip);

      const thread = el("div", "cn-thread");
      thread.setAttribute("role", "comment");
      thread.setAttribute("tabindex", "0");
      thread.setAttribute("data-note-id", n.id);
      thread.hidden = true;
      const title = el("span", "cn-title");
      const save = el("span", "cn-save");
      const kinds = el("select", "cn-kind-select");
      kinds.setAttribute("aria-label", "Kind of this note");
      for (const kind of KINDS) {
        const option = el("option", "", KIND_LABEL[kind]);
        option.setAttribute("value", kind);
        kinds.appendChild(option);
      }
      kinds.value = n.kind;
      const minimize = iconButton("minimize", "Minimize", "Minimize this note", () => {
        closeNote(n);
        badge.focus();
      }, "cn-minimize");
      const head = el("div", "cn-head");
      head.appendChild(title);
      head.appendChild(kinds);
      head.appendChild(save);
      head.appendChild(minimize);
      const callout = el("div", "cn-callout");
      callout.hidden = true;
      const proposalText = el("div", "cn-proposal-text");
      const proposal = el("div", "cn-proposal");
      proposal.hidden = true;
      proposal.appendChild(proposalText);
      proposal.appendChild(button("Accept move", () => acceptMove(n)));
      proposal.appendChild(button("Keep here", () => declineMove(n)));
      const list = el("div", "cn-list");
      const ta = el("textarea", "cn-field");
      ta.setAttribute("aria-label", "Write a message in this note");
      ta.setAttribute("placeholder", "Write a message");
      ta.setAttribute("rows", "2");
      ta.style.setProperty("field-sizing", "content");
      const kindPicked = (kind) => {
        kinds.value = kind;
        setKind(n, kind);
        kinds.value = n.kind;
      };
      const draftTyped = (text) => {
        n.takenDraft = null;
        if (ta.value !== text) ta.value = text;
        sizeField(ta);
        postDraft(n, text);
        startTourIfReady();
      };
      ta.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) {
          ev.preventDefault();
          say(n.id, ta.value);
        }
      });
      const resolve = button("Resolve", () => setResolved(n, !n.resolved));
      const actions = el("div", "cn-actions");
      actions.appendChild(button("Add message", () => say(n.id, ta.value)));
      actions.appendChild(resolve);
      actions.appendChild(button("Delete note", () => deleteNote(n)));
      const composer = el("div", "cn-composer");
      composer.appendChild(ta);
      composer.appendChild(actions);
      for (const child of [head, callout, proposal, list, composer]) thread.appendChild(child);
      if (widgets.fields("note")) {
        widgets.create({ type: "note", id: n.id, kind: n.kind, text: "" }, {
          doc,
          element: thread,
          save: (record) => (record.kind !== n.kind ? kindPicked(record.kind) : draftTyped(record.text)),
        }).draw(thread);
      } else {
        kinds.addEventListener("change", () => kindPicked(kinds.value));
        ta.addEventListener("input", () => draftTyped(ta.value));
      }
      thread.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") {
          ev.stopPropagation();
          closeNote(n);
          badge.focus();
        }
      });

      badge.addEventListener("click", () => {
        if (n.suppressClick) { n.suppressClick = false; return; }
        if (n.open) closeNote(n);
        else openNote(n, true);
      });
      badge.addEventListener("keydown", (ev) => {
        if (ev.key === "Escape") { if (n.open) closeNote(n); return; }
        const step = ev.key === "ArrowRight" || ev.key === "ArrowDown" ? 1 : ev.key === "ArrowLeft" || ev.key === "ArrowUp" ? -1 : 0;
        if (!step) return;
        ev.preventDefault();
        const shown = inDocumentOrder().filter((o) => !isHiddenByAncestor(o.view.mark));
        const at = shown.indexOf(n) + step;
        if (at >= 0 && at < shown.length) shown[at].view.badge.focus();
      });
      badge.addEventListener("pointerdown", (ev) => beginMove(n, badge, ev, "move"));
      grip.addEventListener("pointerdown", (ev) => beginMove(n, grip, ev, "resize"));

      threadsEl.appendChild(thread);
      return { mark, outline, badge, grip, thread, title, save, kinds, minimize, callout, proposal, proposalText, list, ta, resolve, actions, composer, sig: "", inTray: null, shown: [] };
    }

    function isHiddenByAncestor(element) {
      for (let node = element; node && node.nodeType === 1; node = node.parentNode) if (node.hidden) return true;
      return false;
    }

    // Dragging a badge moves the mark; dragging its grip resizes it. A press that
    // does not travel is a click.
    function beginMove(n, target, ev, how) {
      n.suppressClick = false;
      const box = placedBox(n);
      if (!box || (ev.button !== undefined && ev.button !== 0)) return;
      if (how === "resize" && typeof ev.preventDefault === "function") ev.preventDefault();
      const x0 = ev.clientX;
      const y0 = ev.clientY;
      let moved = false;
      const areaAt = (e) => {
        const dx = e.clientX - x0;
        const dy = e.clientY - y0;
        return how === "move"
          ? { x: box.x + dx, y: box.y + dy, w: box.w, h: box.h }
          : { x: box.x, y: box.y, w: Math.max(MIN_MARK, box.w + dx), h: Math.max(MIN_MARK, box.h + dy) };
      };
      trackPointer(target, ev, (e) => {
        if (!moved && Math.hypot(e.clientX - x0, e.clientY - y0) < DRAG_SLOP) return;
        moved = true;
        setBox(n.view.mark, areaAt(e));
      }, (e, cancelled) => {
        if (!moved) return;
        if (cancelled) {
          refreshView();
          return;
        }
        // A drag that began on the badge ends in a click on it, which is not a toggle.
        if (how === "move") {
          n.suppressClick = true;
          if (typeof setTimeout === "function") setTimeout(() => { n.suppressClick = false; }, 0);
        }
        placeMark(n.id, areaAt(e));
      });
    }

    function boxesOverlap(a, b) {
      return !!a && !!b && overlaps(a, b);
    }

    function openNote(n, focus) {
      n.open = true;
      n.unread = false;
      const mine = placedBox(n);
      for (const o of live()) {
        if (o !== n && o.open && boxesOverlap(mine, placedBox(o))) o.open = false;
      }
      refreshView();
      if (focus && !n.view.thread.hidden) n.view.ta.focus();
    }

    function closeNote(n) {
      n.open = false;
      refreshView();
    }

    function setKind(n, kind) {
      if (finished || !n || n.deleted || !KINDS.includes(kind)) return;
      if (n.kind === kind) {
        n.view.kinds.value = kind;
        return;
      }
      if (isSeedOnly(n)) n.messages = [{ ...n.messages[0], text: VERDICT_WORD[kind] || kind }];
      n.kind = kind;
      refreshView();
      commit();
    }

    function setResolved(n, value) {
      n.resolved = value;
      if (value) n.open = false;
      refreshView();
      commit();
    }

    function deleteNote(n) {
      n.deleted = true;
      n.open = false;
      clearDraft(n);
      for (const part of [n.view.mark, n.view.thread]) part.remove();
      n.view = null;
      refreshView();
      pruneTour();
      commit();
      startTourIfReady();
    }

    // Takes one message of the human out of the note and records it in `removed`, so a
    // reply or a saved copy that still holds it does not bring it back. The note stays.
    function deleteMessage(n, m) {
      if (finished || !n || n.deleted || !m || m.author !== "human" || !n.messages.includes(m)) return;
      const at = n.messages.indexOf(m);
      n.messages = n.messages.filter((x) => x !== m);
      n.removed = n.removed.concat([{ author: m.author, at: m.at }]);
      if (n.view) {
        renderMessages(n);
        // Focus moves to the Delete button of the next message of the human, else the
        // nearest earlier one, else the text field.
        const rows = Array.from(n.view.list.children);
        const own = (i) => (rows[i] ? rows[i].querySelector(".cn-msg-delete") : null);
        let next = null;
        for (let i = at; i < rows.length && !next; i++) next = own(i);
        for (let i = at - 1; i >= 0 && !next; i--) next = own(i);
        (next || n.view.ta).focus();
      }
      refreshView();
      commit();
    }

    function acceptMove(n) {
      if (!n.proposal) return;
      const target = cardEntry(measurePage(), n.proposal.card_id);
      if (!target) return;
      Object.assign(n.anchor, anchorFields(cardRecord(target, DEFAULT_SHARE)));
      dismissed.add(`${n.id}|${n.proposal.card_id}`);
      post({ type: "move-accepted", note: n.id, card_id: n.proposal.card_id });
      n.proposal = null;
      relayout();
      commit();
    }

    function declineMove(n) {
      if (!n.proposal) return;
      dismissed.add(`${n.id}|${n.proposal.card_id}`);
      n.proposal = null;
      refreshView();
      commit();
    }

    function setProposal(n, cardId, at) {
      if (n.deleted || !nonEmptyString(cardId) || dismissed.has(`${n.id}|${cardId}`)) return;
      n.proposal = { card_id: cardId, at: typeof at === "string" ? at : null };
    }

    // ---- a verdict on a whole card ----
    // A card's verdict is the live note anchored to the whole card (no element, no quote, the
    // whole-card share); its kind is the verdict and its `confidence` field the confidence.
    function isVerdictNote(n, cardId) {
      return n.anchor.card_id === cardId && isWholeCardAnchor(n.anchor);
    }

    function isVerdict(n) {
      return nonEmptyString(n.anchor.card_id) && isVerdictNote(n, n.anchor.card_id);
    }

    function verdictNoteOf(cardId) {
      const found = live().filter((n) => isVerdictNote(n, cardId));
      return found.length ? found[found.length - 1] : null;
    }

    function confidenceOf(n) {
      return n.confidence;
    }

    // Whether the note's only message is the word its verdict press seeded it with.
    function isSeedOnly(n) {
      return n.messages.length === 1 && n.messages[0].author === "human" && n.messages[0].text === (VERDICT_WORD[n.kind] || n.kind) && isVerdict(n);
    }

    function pressVerdict(cardId, kind) {
      if (finished || !VERDICT_KINDS.includes(kind)) return;
      const existing = verdictNoteOf(cardId);
      if (existing) {
        if (existing.kind === kind) {
          deleteNote(existing);
          return;
        }
        setKind(existing, kind);
        openNote(existing, true);
        return;
      }
      const target = cardEntry(measurePage(), cardId);
      if (!target) return;
      const n = normalizeNote({ id: newId(), kind, anchor: anchorFields(cardRecord(target, WHOLE_CARD)), messages: [], confidence: null });
      n.messages = [{ author: "human", at: stampFor(n), text: VERDICT_WORD[kind] }];
      n.view = buildView(n);
      notes.push(n);
      renderMessages(n);
      relayout();
      openNote(n, true);
      commit();
    }

    // Sets the verdict's confidence to `word`, or clears it when `word` is the confidence it has,
    // and opens the note with its text field focused. The thread gets no message.
    function setConfidence(cardId, word) {
      const n = verdictNoteOf(cardId);
      if (finished || !n || !CONFIDENCES.includes(word)) return;
      n.confidence = n.confidence === word ? null : word;
      n.confidenceAt = stampFor(n);
      n.confidenceKnown = true;
      openNote(n, true);
      commit();
      startTourIfReady();
    }

    function buildVerdict(cardId) {
      const box = el("div", "cn-verdict");
      box.setAttribute("role", "group");
      const marks = {};
      for (const kind of VERDICT_KINDS) {
        const b = iconButton(kind, KIND_LABEL[kind], `Mark this card ${KIND_LABEL[kind].toLowerCase()}`, () => pressVerdict(cardId, kind), "cn-verdict-kind");
        b.setAttribute("data-kind", kind);
        b.setAttribute("aria-pressed", "false");
        marks[kind] = b;
        box.appendChild(b);
      }
      const confs = el("span", "cn-verdict-confidence");
      confs.setAttribute("role", "group");
      confs.setAttribute("aria-label", "How sure you are");
      const words = {};
      for (const word of CONFIDENCES) {
        const b = button(word, () => setConfidence(cardId, word), "cn-verdict-sure");
        b.setAttribute("aria-pressed", "false");
        words[word] = b;
        confs.appendChild(b);
      }
      box.appendChild(confs);
      return { box, marks, confs, words };
    }

    // Draws each card's verdict control at the card's top right from the card's verdict note.
    function syncVerdicts() {
      const seen = new Set();
      for (const s of page.slides) {
        for (const card of s.cards) {
          seen.add(card.id);
          let v = verdictViews.get(card.id);
          if (!v) {
            v = buildVerdict(card.id);
            verdictViews.set(card.id, v);
            verdictsEl.appendChild(v.box);
          }
          const b = card.box;
          const shown = isRect(b) && b.w > 0 && b.h > 0 && (slide === null || s.id === slide);
          v.box.hidden = !shown;
          if (shown) {
            v.box.style.left = pixels(b.x);
            v.box.style.top = pixels(b.y);
            v.box.style.width = pixels(b.w);
          }
          v.box.setAttribute("aria-label", `Verdict on ${card.title}`);
          const n = verdictNoteOf(card.id);
          const kind = n && VERDICT_KINDS.includes(n.kind) ? n.kind : null;
          const word = n ? confidenceOf(n) : null;
          for (const k of VERDICT_KINDS) {
            v.marks[k].setAttribute("aria-pressed", kind === k ? "true" : "false");
            v.marks[k].disabled = finished;
          }
          v.confs.hidden = !kind;
          for (const c of CONFIDENCES) {
            v.words[c].setAttribute("aria-pressed", word === c ? "true" : "false");
            v.words[c].disabled = finished;
          }
        }
      }
      for (const [id, v] of verdictViews) {
        if (seen.has(id)) continue;
        v.box.remove();
        verdictViews.delete(id);
      }
    }

    // ---- the layer's calls ----
    function newId() {
      let counter = 0;
      for (const n of notes) {
        const m = /^n(\d+)$/.exec(n.id);
        if (m) counter = Math.max(counter, Number(m[1]));
      }
      do { counter += 1; } while (find(`n${counter}`));
      return `n${counter}`;
    }

    function draw(spec) {
      if (finished) return null;
      const kind = spec && KINDS.includes(spec.kind) ? spec.kind : "note";
      const fresh = measurePage();
      const record = recordAnchor(fresh, { cardId: spec && spec.cardId, area: spec && spec.area });
      const n = normalizeNote({ id: newId(), kind, anchor: anchorFields(record), messages: [] });
      n.view = buildView(n);
      notes.push(n);
      renderMessages(n);
      relayout();
      openNote(n, true);
      commit();
      return n.id;
    }

    function say(noteId, text) {
      const n = find(noteId);
      if (finished || !n || n.deleted || typeof text !== "string" || text.trim() === "") return;
      n.messages = n.messages.concat([{ author: "human", at: stampFor(n), text }]);
      n.view.ta.value = "";
      sizeField(n.view.ta);
      clearDraft(n);
      renderMessages(n);
      refreshView();
      commit();
      startTourIfReady();
    }

    function changeKind(noteId, kind) {
      setKind(find(noteId), kind);
    }

    function placeMark(noteId, area) {
      const n = find(noteId);
      if (!n || n.deleted) return;
      const cardId = n.place && n.place.status === "placed" ? n.place.cardId : n.anchor.card_id;
      let record;
      try {
        record = recordAnchor(measurePage(), { cardId, area });
      } catch {
        return;
      }
      record = moveAnchor(record, record.share, "you");
      Object.assign(n.anchor, anchorFields(record));
      relayout();
      commit();
    }

    function markBox(noteId) {
      const n = find(noteId);
      if (!n || n.deleted) return null;
      let found;
      try {
        found = findAnchor(measurePage(), recordOf(n.anchor));
      } catch {
        return null;
      }
      return found.status === "placed" ? found.box : null;
    }

    function viewSlide(slideId) {
      if (!nonEmptyString(slideId)) return;
      slide = slideId;
      if (selecting) clearOutline();
      relayout();
    }

    // ---- Send to Compass ----
    // Notes that wait on Compass: not resolved, with a message, and either their last message is the
    // human's or their confidence changed after it.
    function openNotes() {
      return inDocumentOrder().filter((n) => {
        if (n.resolved || n.messages.length === 0) return false;
        const last = n.messages[n.messages.length - 1];
        return last.author === "human" || parseStamp(n.confidenceAt) > parseStamp(last.at);
      });
    }

    // The answers as last sent: { id: [choice, text] } as JSON, null before the first send of this page.
    let sentAnswers = null;
    // The answers as sent before the send in flight, put back when the host could not save that send.
    let answersBeforeSend = null;
    // True after the host could not save a send: the next Send saves the notes again before it goes.
    let resaveNotes = false;

    function answerValues() {
      const values = {};
      for (const [id, view] of answerViews) {
        const record = view.widget ? view.widget.save() : {};
        const choice = typeof record.choice === "string" && record.choice !== "-" ? record.choice
          : typeof record.picked === "string" ? record.picked : null;
        const text = typeof record.text === "string" ? record.text.trim() : "";
        if (choice !== null || text !== "") values[id] = [choice, text];
      }
      return JSON.stringify(values);
    }

    function answersToSend() {
      const now = answerValues();
      return now !== (sentAnswers === null ? "{}" : sentAnswers);
    }

    function sayDrafts() {
      for (const n of live()) {
        if (!n.resolved && n.view && n.view.ta && n.view.ta.value.trim() !== "") say(n.id, n.view.ta.value);
      }
    }

    function send() {
      if (finished || busy()) return;
      sayDrafts();
      if (resaveNotes) {
        resaveNotes = false;
        commit();
      }
      const ids = openNotes().map((n) => n.id);
      if (ids.length === 0 && !answersToSend()) {
        hintEl.textContent = "Nothing to send: no open notes and no changed answers";
        hintEl.hidden = false;
        keepEvent("send_refused_nothing");
        return;
      }
      answersBeforeSend = sentAnswers;
      sentAnswers = answerValues();
      hintEl.hidden = true;
      sends += 1;
      const at = stampFor(null);
      sendPending = true;
      sendPosting = true;
      sendFailed = false;
      eventHint = "send_pressed";
      tourSteps = [];
      if (tourActive) endTour();
      post({ type: "send", n: sends, at, notes: ids });
      spoken = null;
      if (character) character.dismiss();
      renderStatus();
    }

    // ---- the tour ----
    function typing() {
      return live().some((n) => n.view.ta.value.trim() !== "");
    }

    function noteAlive(step) {
      const n = nonEmptyString(step.note) ? find(step.note) : null;
      return !!n && !n.deleted;
    }

    function stepAlive(step) {
      return noteAlive(step) || (nonEmptyString(step.card) && !!cardEntry(page, step.card));
    }

    // Numbers the page's steps across the review's tour when the plan holds exactly as many
    // steps of this document as the page has; otherwise the steps are numbered on this page alone.
    function numberSteps() {
      const mine = [];
      tourPlan.forEach((d, i) => { if (d === ownDocument) mine.push(i + 1); });
      const fits = ownDocument !== null && tourPlan.length > 0 && mine.length === tourSteps.length;
      tourSteps.forEach((s, i) => { s.order = fits ? mine[i] : null; });
    }

    function planned() {
      return tourSteps.length > 0 && tourSteps.every((s) => s.order !== null);
    }

    function claimRound() {
      const round = Math.max(sends, 1);
      if (round <= seenRound) return;
      seenRound = round;
      post({ type: "tour", seen: true, round });
    }

    function startTourIfReady() {
      // A review opened with a stored tour and no send yet plays it as round 1,
      // so a revised page shows its tour the first time it is opened.
      const round = Math.max(sends, 1);
      if (finished || tourActive || !status || status.state !== "done" || !answersCovered() || round <= seenRound) return;
      if (typing()) return;
      if (planned() && !tourSteps.some((s) => s.order === 1)) return;
      const list = tourSteps.filter(stepAlive);
      if (list.length === 0) return;
      claimRound();
      tourList = list;
      tourIdx = 0;
      tourActive = true;
      eventHint = "tour_starts";
      refreshCharacter();
      showTourStep();
    }

    // Plays the tour from the step numbered `order`, handed over from another document.
    function tourAt(order) {
      if (finished || !Number.isInteger(order) || !planned()) return;
      const list = tourSteps.filter(stepAlive);
      const at = list.findIndex((s) => s.order >= order);
      if (at < 0) return;
      claimRound();
      tourList = list;
      tourIdx = at;
      tourActive = true;
      eventHint = "tour_starts";
      refreshCharacter();
      showTourStep();
    }

    function clearCallouts() {
      for (const n of live()) {
        n.view.callout.hidden = true;
        n.view.callout.textContent = "";
      }
      tourText.hidden = true;
      tourText.textContent = "";
      tourCard = null;
      placeTourCard();
    }

    function placeTourCard() {
      const hit = tourCard ? cardEntry(page, tourCard) : null;
      tourOutline.hidden = !hit || hit.slide.id !== slide;
      if (hit) setBox(tourOutline, hit.card.box);
    }

    // Shows a slide through the page's own navigation, also when it is the slide in view, so a
    // page that covers its slides (the "Since your last review" box) shows the slide.
    function showStepSlide(target) {
      if (!target) return;
      if (target !== slide) viewSlide(target);
      if (typeof options.goTo === "function") options.goTo(target);
    }

    function showTourStep() {
      clearCallouts();
      const step = tourList[tourIdx];
      if (noteAlive(step)) {
        const n = find(step.note);
        showStepSlide(noteSlide(n));
        n.view.callout.textContent = `What changed: ${step.text}`;
        n.view.callout.hidden = false;
        marksHidden = false;
        openNote(n, false);
      } else {
        const hit = cardEntry(page, step.card);
        if (hit) showStepSlide(hit.slide.id);
        tourText.textContent = `What changed: ${step.text}`;
        tourText.hidden = false;
        tourCard = step.card;
        placeTourCard();
      }
      renderTourBar();
    }

    function renderTourBar() {
      const step = tourList[tourIdx];
      if (planned()) {
        tourLabel.textContent = `Step ${step.order} of ${tourPlan.length}`;
        tourBack.disabled = step.order === 1;
        tourNext.hidden = step.order >= tourPlan.length;
      } else {
        tourLabel.textContent = `Step ${tourIdx + 1} of ${tourList.length}`;
        tourBack.disabled = tourIdx === 0;
        tourNext.hidden = tourIdx >= tourList.length - 1;
      }
      tourBar.hidden = false;
      placeCharacter();
    }

    // Drops the steps whose note was deleted and whose card is not on the page; the step in view
    // moves on to the next one when it is the one dropped.
    function pruneTour() {
      if (!tourActive) return;
      const kept = tourList.filter(stepAlive);
      if (kept.length === tourList.length) return;
      const current = tourList[tourIdx];
      const stays = kept.includes(current);
      const before = tourList.slice(0, tourIdx).filter((s) => kept.includes(s)).length;
      if (kept.length === 0) {
        endTour();
        return;
      }
      tourList = kept;
      tourIdx = Math.min(before, kept.length - 1);
      if (stays) renderTourBar();
      else showTourStep();
    }

    function stepTour(by) {
      if (!tourActive) return;
      if (!planned()) {
        const next = tourIdx + by;
        if (next < 0 || next >= tourList.length) return;
        tourIdx = next;
        showTourStep();
        return;
      }
      for (let order = tourList[tourIdx].order + by; order >= 1 && order <= tourPlan.length; order += by) {
        const mine = tourSteps.find((s) => s.order === order);
        if (!mine) {
          post({ type: "tour-hand", position: tourPlan[order - 1], order });
          endTour();
          return;
        }
        const at = tourList.indexOf(mine);
        if (at >= 0) {
          tourIdx = at;
          showTourStep();
          return;
        }
      }
    }

    function endTour() {
      tourActive = false;
      eventHint = "tour_ends";
      refreshCharacter();
      tourBar.hidden = true;
      clearCallouts();
      placeCharacter();
    }

    // ---- messages from the host ----
    // The file's notes as the host last sent them, by id.
    const heard = new Map();

    // Whether the file's note `entry` is another page's, stored under the id this page gave its note
    // `n`. A note the page was loaded with is the file's, and so is one that holds words said here, those
    // deleted since included. Of the others, only a mark that is known to be stored and has no words here
    // is this one: words said here would be in the file, and a note not known to be stored is not. An
    // entry with no place and no words of the human names a note without describing it.
    function isAnothers(n, entry) {
      if (n.loaded || !Array.isArray(entry.messages)) return false;
      const words = humanKeys(entry.messages.map(cleanMessage).concat(cleanRemoved(entry.removed)));
      if (words.length === 0 && !isObject(entry.anchor)) return false;
      const own = humanKeys(n.messages.concat(n.removed));
      return !own.some((key) => words.includes(key)) && (own.length > 0 || !n.stored);
    }

    function mergeReplies(entry) {
      if (isObject(entry) && nonEmptyString(entry.id)) heard.set(entry.id, entry);
      const n = isObject(entry) ? find(entry.id) : null;
      if (!n || !Array.isArray(entry.messages) || isAnothers(n, entry)) return false;
      const merged = unionMessages(n.messages, entry.messages, n.removed.map(messageKey));
      const confidence = Object.prototype.hasOwnProperty.call(entry, "confidence") ? entry.confidence : undefined;
      if ((confidence === null || CONFIDENCES.includes(confidence)) && nonEmptyString(entry.confidence_at) &&
          (n.confidenceAt === null || parseStamp(entry.confidence_at) > parseStamp(n.confidenceAt))) {
        n.confidence = confidence;
        n.confidenceAt = entry.confidence_at;
        n.confidenceKnown = true;
        const stamp = parseStamp(entry.confidence_at);
        if (Number.isFinite(stamp)) n.floor = Math.max(n.floor, stamp);
      }
      if (merged.added.length > 0) {
        n.messages = merged.messages;
        // The words this page took over half typed were said on another one.
        if (n.view && n.takenDraft !== null && n.view.ta.value === n.takenDraft &&
            merged.added.some((m) => m.author === "human" && m.text === n.takenDraft)) {
          n.takenDraft = null;
          n.view.ta.value = "";
          sizeField(n.view.ta);
        }
        adoptConfidenceWords(n);
        n.floor = Math.max(n.floor, latestStamp(merged.added));
        if (!n.deleted && !threadShown(n) && merged.added.some((m) => m.author !== "human")) n.unread = true;
        if (!n.deleted) renderMessages(n);
      }
      if (isObject(entry.proposal)) setProposal(n, entry.proposal.card_id, entry.proposal.at);
      return true;
    }

    function finish() {
      finished = true;
      setMode(null);
      setSelecting(false);
      selectBtn.disabled = true;
      if (tourActive) endTour();
      for (const kind of KINDS) modeButtons[kind].disabled = true;
      recommendedBtn.disabled = true;
      for (const n of notes) {
        const v = n.view;
        if (!v) continue;
        v.ta.disabled = true;
        v.kinds.disabled = true;
        for (const b of v.actions.querySelectorAll("button")) b.disabled = true;
        for (const b of v.list.querySelectorAll("button")) b.disabled = true;
        for (const b of v.proposal.querySelectorAll("button")) b.disabled = true;
      }
      for (const view of answerViews.values()) {
        if (view.area) view.area.disabled = true;
        for (const r of view.radios) r.disabled = true;
      }
      hintEl.hidden = true;
      finishedEl.hidden = false;
      syncVerdicts();
      renderStatus();
    }

    function receiveAnswerState(message) {
      if (finished || !ANSWER_STATES.includes(message.state)) return;
      if (message.local === true) {
        if (answerState !== "idle") return;
        answerCount += 1;
      } else if (Number.isInteger(message.answers) && message.answers >= 0) answerCount = message.answers;
      if (answerState === message.state) return;
      answerState = message.state;
      eventHint = answerState === "saved_waiting" ? "answer_written" : answerState === "taken" ? "waiter_takes_answer" : "agent_done_with_answer";
      renderStatus();
      if (answerState === "idle" && doneCurrent()) {
        spoken = null;
        speakRoundEnd();
        startTourIfReady();
      }
    }

    function receive(message) {
      if (!isObject(message)) return;
      if (message.type === "finished") {
        const words = finished ? null : finishedWords();
        finish();
        if (words) {
          spoken = null;
          finishedSaid = true;
          speak(words);
        }
      } else if (message.type === "saved") {
        if (Number.isInteger(message.rev) && message.rev >= 0 && message.rev <= rev) {
          confirmSave(message.rev);
          for (const view of answerViews.values()) if (view.rev === message.rev) view.storedRev = message.rev;
          updateSaveState();
        }
      } else if (message.type === "draft-saved") {
        const n = nonEmptyString(message.note) ? find(message.note) : null;
        if (!n || n.draftUnsaved !== message.rev) return;
        n.draftUnsaved = null;
        updateSaveState();
      } else if (message.type === "replies") {
        if (!Array.isArray(message.notes)) return;
        for (const entry of message.notes) mergeReplies(entry);
        refreshView();
      } else if (message.type === "status") {
        if (message.status === null) status = null;
        else {
          const next = validStatus(message.status);
          if (!next) return;
          // A done written before the latest send belongs to an earlier round.
          if (next.state === "done" && next.afterSend !== null && next.afterSend < sends) return;
          // A done written before the newest answer was handed on does not answer it.
          if (next.state === "done" && next.afterAnswers !== null && next.afterAnswers < answerCount) return;
          const wasWaiting = !!status && !!WAITING_SEND[status.state];
          status = next;
          // Compass no longer answers the newest send: the human can send again.
          if (next.state === "done" || (next.judged && WAITING_SEND[next.state] && sentBefore(next))) sendPending = false;
          sendPosting = false;
          eventHint = next.state === "done" ? "agent_done" : next.state === "handed_off" ? "agent_hands_off"
            : WAITING_SEND[next.state] ? "agent_stopped" : wasWaiting ? "agent_returns" : "agent_working";
        }
        renderStatus();
        startTourIfReady();
        if (!finished) {
          if (status && status.state === "done" && (!status.judged || tourSteps.length > 0)) speakRoundEnd();
          else spoken = null;
        }
      } else if (message.type === "tour") {
        if (!Array.isArray(message.steps) || tourActive) return;
        tourSteps = validSteps(message.steps);
        tourPlan = validPlan(message.plan);
        numberSteps();
        startTourIfReady();
        if (status && status.state === "done" && !finished) speakRoundEnd();
      } else if (message.type === "send-failed") {
        if (finished || !sendPending || message.n !== sends) return;
        sendPending = false;
        sendPosting = false;
        sendFailed = true;
        eventHint = "send_failed";
        sends -= 1;
        sentAnswers = answersBeforeSend;
        const why = nonEmptyString(message.error) ? `: ${message.error}` : "";
        hintEl.textContent = `Not sent${why}. Press Send to Compass again.`;
        hintEl.hidden = false;
        resaveNotes = true;
        renderStatus();
      } else if (message.type === "question-go") {
        if (nonEmptyString(message.id)) goToQuestion(message.id);
      } else if (message.type === "field-go") {
        goToField(message.field, message.focus === true);
      } else if (message.type === "send-saved") {
        if (finished || !sendPosting || message.n !== sends) return;
        sendPosting = false;
        renderStatus();
      } else if (message.type === "connection") {
        if (message.state !== "reconnecting" && message.state !== "connected") return;
        heldStates.connection = message.state;
        eventHint = message.state === "connected" ? "stream_back" : "stream_lost";
        refreshCharacter();
      } else if (message.type === "page") {
        if (!["stale", "reloading", "idle"].includes(message.state)) return;
        heldStates.page = message.state;
        if (message.state !== "idle") eventHint = message.state === "stale" ? "page_file_changed" : "reload_when_quiet";
        heldBackEl.textContent = message.state === "stale" && message.unsaved === true ? "A new version waits until your text is stored." : "";
        heldBackEl.hidden = heldBackEl.textContent === "";
        refreshCharacter();
      } else if (message.type === "answer-state") {
        receiveAnswerState(message);
      } else if (message.type === "tour-at") {
        tourAt(message.order);
      } else if (message.type === "move-proposal") {
        const n = nonEmptyString(message.note) ? find(message.note) : null;
        const entry = n && heard.get(n.id);
        if (n && !(entry && isAnothers(n, entry))) setProposal(n, message.card_id, null);
        refreshView();
      }
    }

    // The field that has the focus: its note as the page holds it, or the id of its answer, with the text
    // and the place of the cursor. Null when no such field has it.
    function heldField() {
      const at = doc.activeElement;
      const n = live().find((held) => held.view && held.view.ta === at);
      const answer = Array.from(answerViews.values()).find((view) => view.area && view.area === at);
      if (!n && !answer) return null;
      const field = { text: at.value, start: at.selectionStart, end: at.selectionEnd };
      if (!n) return { ...field, answer: answer.id };
      return { ...field, note: { id: n.id, anchor: n.anchor, words: n.messages.map(messageKey) } };
    }

    // The note that a field of another copy of the page was in. Two copies may name one note by two ids, so
    // it is known by one of its messages. A note with none is known by its half typed text, or, when nothing
    // is typed in it either, by its place, and is only taken for another note with no message.
    function noteOfField(field) {
      const was = field.note;
      if (!isObject(was) || !Array.isArray(was.words) || !isObject(was.anchor)) return null;
      const place = (anchor) => JSON.stringify(recordOf(anchorFields({ ...recordOf(anchor), slideId: null })));
      const found = live().filter((n) => {
        const words = n.messages.map(messageKey);
        if (was.words.length > 0) return words.some((key) => was.words.includes(key));
        return words.length === 0 && n.view.ta.value === field.text &&
          (field.text !== "" || place(n.anchor) === place(was.anchor));
      });
      return found.find((n) => n.id === was.id) || found[0] || null;
    }

    function goToField(field, focus) {
      if (finished || !isObject(field)) return;
      const n = noteOfField(field);
      const answer = nonEmptyString(field.answer) ? answerViews.get(field.answer) : null;
      const area = n ? n.view.ta : answer && answer.area;
      if (!area) return;
      if (n) {
        showStepSlide(noteSlide(n));
        openNote(n, focus);
      } else {
        const held = answer.set.closest("[data-slide-id]");
        if (held) showStepSlide(held.getAttribute("data-slide-id"));
        if (focus) area.focus();
      }
      if (!focus || !Number.isInteger(field.start) || !Number.isInteger(field.end)) return;
      const last = area.value.length;
      area.setSelectionRange(Math.min(field.start, last), Math.min(field.end, last));
    }

    // ---- start ----
    for (const raw of Array.isArray(saved.notes) ? saved.notes : []) {
      const n = normalizeNote(raw);
      if (!n || find(n.id)) continue;
      n.loaded = true;
      notes.push(n);
      if (!n.deleted) {
        n.view = buildView(n);
        renderMessages(n);
      }
    }
    if (options.character && typeof options.character.create === "function") {
      try {
        character = options.character.create({
          doc,
          root: layerEl,
          look: machine ? startingLook() : undefined,
          words: wordsOf,
          onChange: characterChanged,
        });
      } catch (e) {
        if (typeof console !== "undefined" && console.warn) console.warn("[compass-review] the character was not drawn", e);
      }
    }
    if (character && (sendState() === "saved_waiting" || sendState() === "working")) keepEvent("reload_keeps_send");
    numberSteps();
    relayout();
    const heldDrafts = isObject(saved.drafts) ? { ...saved.drafts } : {};
    if (nonEmptyString(saved.draft_note) && typeof saved.draft === "string" && saved.draft !== "") {
      heldDrafts[saved.draft_note] = saved.draft;
    }
    for (const [noteId, text] of Object.entries(heldDrafts)) {
      const held = find(noteId);
      if (!held || held.deleted || !held.view || typeof text !== "string" || text === "") continue;
      held.view.ta.value = text;
      held.takenDraft = text;
      sizeField(held.view.ta);
    }
    const draftNote = nonEmptyString(saved.draft_note) ? find(saved.draft_note) : null;
    if (draftNote && !draftNote.deleted && draftNote.view && draftNote.view.ta.value !== "") openNote(draftNote, false);
    startAnswers();
    updateSaveState();
    renderStatus();
    const tourUnseen = Math.max(sends, 1) > seenRound;
    startTourIfReady();
    if (status && status.state === "done" && !finished && tourUnseen && tourSteps.length > 0) speakRoundEnd();
    if (finished) finish();

    return { draw, say, setKind: changeKind, placeMark, markBox, viewSlide, refresh: relayout, reposition: refreshView, receive, heldField, goWithRecommended, openQuestions, widgets, addWidget };
  }

  const NOT_TEXT = ["button", "checkbox", "color", "file", "hidden", "image", "radio", "range", "reset", "submit"];
  // Whether `element` is a field that a person types text in.
  function takesText(element) {
    if (!element) return false;
    if (element.isContentEditable === true || element.localName === "textarea") return true;
    return element.localName === "input" && !NOT_TEXT.includes(element.getAttribute("type"));
  }

  // How long after the last key a person who is still in the field counts as typing.
  const TYPING_REST = 5000;

  // Tells when a person types in a text field of `doc`: `tell(true)` at each key, input or step of a
  // composition in the field that has the focus, and `tell(false)` once, when the field is left or
  // nothing came for `TYPING_REST` milliseconds. An open composition counts as typing for as long as
  // its field has the focus. A window that loses the focus has not left its field. Returns a function
  // that ends the typing at once.
  function watchTyping(doc, tell) {
    let field = null;
    let composing = false;
    let timer = null;
    const end = () => {
      clearTimeout(timer);
      composing = false;
      if (field === null) return;
      field = null;
      tell(false);
    };
    const rest = () => {
      clearTimeout(timer);
      timer = setTimeout(() => (composing && doc.activeElement === field ? rest() : end()), TYPING_REST);
    };
    const typed = (ev) => {
      if (ev.target !== doc.activeElement || !takesText(ev.target)) return;
      field = ev.target;
      if (ev.type === "compositionstart") composing = true;
      if (ev.type === "compositionend") composing = false;
      tell(true);
      rest();
    };
    for (const type of ["keydown", "input", "compositionstart", "compositionupdate", "compositionend"]) doc.addEventListener(type, typed, true);
    doc.addEventListener("focusout", (ev) => {
      if (ev.target === field && doc.activeElement !== field) end();
    }, true);
    return end;
  }

  const bootedLayers = new WeakMap();

  // Measures the page (slides, cards, card words and where they are drawn, text blocks,
  // pictures and diagram parts with an id), mounts the layer and wires it to the page's slide navigation
  // and to `host`, { post(message), listen(handler) }: `post` takes each message the layer
  // sends, `listen` takes a handler called with each message object for the layer. A second
  // call on the same document returns the first layer. Reads the page's document, window,
  // NodeFilter and state block ("compass-notes-state").
  function boot(host) {
    if (bootedLayers.has(document)) return bootedLayers.get(document);
    let state = {};
    try {
      state = JSON.parse(document.getElementById("compass-notes-state").textContent) || {};
    } catch (e) {
      state = {};
    }
    let icons = {};
    try {
      icons = JSON.parse(document.body.getAttribute("data-icons") || "{}") || {};
    } catch (e) {
      icons = {};
    }
    const skipped = /^(script|style|noscript|title)$/i;

    function boxOf(target, origin) {
      const r = target.getBoundingClientRect();
      return { x: r.left - origin.left, y: r.top - origin.top, w: r.width, h: r.height };
    }

    function headingOf(el, fallback) {
      const h = el.querySelector("h1,h2,h3,h4");
      const text = ((h ? h.textContent : el.getAttribute("aria-label")) || "").replace(/\s+/g, " ").trim();
      return text || fallback;
    }

    function measureCard(card, origin) {
      const id = card.getAttribute("data-card-id");
      const box = boxOf(card, origin);
      const drawn = box.w > 0 && box.h > 0;
      let text = "";
      const runs = [];
      const spans = [];
      const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT, null);
      let node;
      while ((node = walker.nextNode())) {
        const holder = node.parentNode;
        if (!holder || skipped.test(holder.nodeName) || (holder.closest && (holder.closest(".cn-layer") || holder.closest("[data-answer-id]")))) continue;
        const words = /\S+/g;
        let hit;
        let span = null;
        while ((hit = words.exec(node.nodeValue))) {
          const start = text.length ? text.length + 1 : 0;
          if (!span) {
            span = { node, start, end: start };
            spans.push(span);
          }
          text += (text.length ? " " : "") + hit[0];
          span.end = text.length;
          if (!drawn) continue;
          const range = document.createRange();
          range.setStart(node, hit.index);
          range.setEnd(node, hit.index + hit[0].length);
          const wordBox = boxOf(range, origin);
          if (wordBox.w > 0 && wordBox.h > 0) runs.push({ start, end: start + hit[0].length, box: wordBox });
        }
      }
      const elements = [];
      const withIds = card.querySelectorAll("[id]");
      for (let i = 0; i < withIds.length; i++) {
        const el = withIds[i];
        const tag = el.nodeName.toLowerCase();
        const inSvg = !!(el.closest && el.closest("svg"));
        if (!el.id || (tag !== "svg" && tag !== "img" && !inSvg)) continue;
        const kind = tag === "svg" || tag === "img" ? "picture" : /edge|arrow|link/i.test(el.id + " " + (el.getAttribute("class") || "")) ? "edge" : "node";
        elements.push({ id: el.id, kind, box: boxOf(el, origin) });
      }
      const blocks = [];
      if (drawn) {
        const found = card.querySelectorAll(TEXT_BLOCK_SELECTOR);
        for (let i = 0; i < found.length; i++) {
          const holder = found[i];
          if (holder.closest(".cn-layer") || holder.closest("[data-answer-id]") || holder.closest("svg")) continue;
          const inside = spans.filter((sp) => holder.contains(sp.node));
          if (!inside.length) continue;
          const blockBox = boxOf(holder, origin);
          if (blockBox.w > 0 && blockBox.h > 0) blocks.push({ start: inside[0].start, end: inside[inside.length - 1].end, box: blockBox });
        }
      }
      return { id, title: headingOf(card, id), text, box, runs, elements, blocks };
    }

    function measure() {
      const layerEl = document.querySelector(".cn-layer");
      const origin = (layerEl || document.documentElement).getBoundingClientRect();
      const slides = [];
      const found = document.querySelectorAll("[data-slide-id]");
      for (let i = 0; i < found.length; i++) {
        const inner = found[i].querySelectorAll("[data-card-id]");
        const cards = [];
        for (let j = 0; j < inner.length; j++) cards.push(measureCard(inner[j], origin));
        slides.push({ id: found[i].getAttribute("data-slide-id"), title: headingOf(found[i], ""), number: i + 1, cards });
      }
      return { slides };
    }

    const layer = api.mount({
      doc: document,
      root: document.body,
      measure,
      host,
      now: () => Date.now(),
      icons,
      avoid: () => document.querySelectorAll(DECK_NAV_SELECTOR),
      slide: typeof window.deckCurrent === "function" ? window.deckCurrent() : null,
      goTo: (id) => {
        if (typeof window.deckGoTo === "function") window.deckGoTo(id);
      },
      saved: state.saved || {},
      sends: state.sends || 0,
      seenRound: state.seen_round || 0,
      position: state.document,
      finished: state.finished === true,
      answer: state.answer,
      answers: state.answers,
      widgets: Array.isArray(window.CompassWidgets) ? window.CompassWidgets : [],
      character: window.CompassCharacter || null,
      machine: window.CompassMachine || null,
    });
    host.listen((message) => layer.receive(message));
    document.addEventListener("deck:slide", (event) => {
      layer.viewSlide(event.detail && event.detail.id);
    });
    window.addEventListener("resize", () => {
      layer.refresh();
    });
    let repositioning = false;
    window.addEventListener("scroll", () => {
      if (repositioning) return;
      repositioning = true;
      const again = () => {
        repositioning = false;
        layer.reposition();
      };
      if (typeof window.requestAnimationFrame === "function") window.requestAnimationFrame(again);
      else again();
    });
    bootedLayers.set(document, layer);
    return layer;
  }

  const api = { recordAnchor, findAnchor, moveAnchor, placePanel, hostBottomInset, mount, boot, createWidgetRegistry, notesInPageOrder, watchTyping };
  return api;
});

// Built-in widgets of the Compass Review layer.
//
// A widget is made by a factory registered with a declared type (see
// createWidgetRegistry in notes.js). Each factory takes a host, { doc, save(record) },
// and returns a widget with draw(parent), state(), save() and restore(record).
// save() returns { type, ...state() }; a widget calls host.save(widget.save())
// after the human changes it.
//
// The module exports { builtIns }, a list of { type, factory }. In a page that loads it
// as a script, the same list is appended to the global CompassWidgets.
//
// A host may hold `element`, markup the page already carries for the widget. A
// widget that can use it binds to it, and its draw(parent) leaves the markup in
// place and returns it.
//
// Types and their saved fields:
//   note     { id, kind, text }              a note with its kind and words
//   mark     { id, kind }                    a Good or Bad mark
//   answer   { id, choice, text }            a question's answer: one word and a text field;
//                                            a choice of "-" means none was chosen
//   choice   { id, options, picked, text }   a pick between pictures, texts or videos, and a text field
//   waiting  { id, choice, text }            a point waiting on you with its status choices
//   verdict  { id, choice, text }            the bar's verdict: approve or changes, and a note
//   done     { id, done }                    the finish control
//
// The answer of a question (not of a marked guess) and the choice between options always offer
// Other, recorded as `other`, which the text field explains.
//
// A choice whose markup holds data-sync="yes" plays its videos in step: they carry no controls of
// their own, and one play, pause and seek control drives them all.

(function (root, factory) {
  const builtIns = factory();
  if (typeof module === "object" && module.exports) module.exports = { builtIns };
  else root.CompassWidgets = (Array.isArray(root.CompassWidgets) ? root.CompassWidgets : []).concat(builtIns);
})(typeof self !== "undefined" ? self : this, function () {
  const copy = (value) => JSON.parse(JSON.stringify(value));

  function make(doc, tag, className, text) {
    const e = doc.createElement(tag);
    if (className) e.setAttribute("class", className);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function field(doc, label, onInput) {
    const ta = make(doc, "textarea", "cw-text");
    ta.setAttribute("aria-label", label);
    ta.addEventListener("input", () => onInput(ta.value));
    return ta;
  }

  function radio(doc, id, onPick) {
    const r = make(doc, "div", "cw-option");
    r.setAttribute("role", "radio");
    r.setAttribute("tabindex", "0");
    r.setAttribute("data-option", id);
    r.setAttribute("aria-checked", "false");
    r.addEventListener("click", () => onPick(id));
    r.addEventListener("keydown", (ev) => {
      if (ev.target === r && (ev.key === "Enter" || ev.key === " ")) {
        ev.preventDefault();
        onPick(id);
      }
    });
    return r;
  }

  const OTHER = "other";
  const OTHER_WORDS = "Other";
  const isOtherChoice = (word) => typeof word === "string" && word.trim().toLowerCase() === OTHER;
  // The answer of a marked guess is named `<card id>.g<number>`.
  const GUESS_ID = /\.g\d+$/;

  // Returns a function that marks the text field as the place where Other is explained, and unmarks it.
  function explainer(area) {
    const usual = area.getAttribute("placeholder");
    return (wanted) => {
      if (wanted) {
        area.setAttribute("aria-required", "true");
        area.setAttribute("placeholder", "Explain what you mean");
        return;
      }
      area.removeAttribute("aria-required");
      if (usual === null) area.removeAttribute("placeholder");
      else area.setAttribute("placeholder", usual);
    };
  }

  function widgetOf(type, blank, view) {
    return function factory(host) {
      const data = copy(blank);
      let shown = null;
      const widget = {
        draw(parent) {
          shown = view(host.doc, data, change, host.element || null);
          shown.sync();
          if (!shown.adopted) parent.appendChild(shown.root);
          return shown.root;
        },
        state() {
          return copy(data);
        },
        save() {
          return Object.assign({ type: type.name }, copy(data));
        },
        restore(record) {
          for (const name of type.fields) {
            if (record && record[name] !== undefined) data[name] = copy(record[name]);
          }
          if (shown) shown.sync();
        },
      };
      function change(patch) {
        Object.assign(data, patch);
        host.save(widget.save());
      }
      return widget;
    };
  }

  const NOTE = { name: "note", fields: ["id", "kind", "text"] };
  const MARK = { name: "mark", fields: ["id", "kind"] };
  const ANSWER = { name: "answer", fields: ["id", "choice", "text"] };
  const CHOICE = { name: "choice", fields: ["id", "options", "picked", "text"] };
  const WAITING = { name: "waiting", fields: ["id", "choice", "text"] };
  const VERDICT = { name: "verdict", fields: ["id", "choice", "text"] };
  const DONE = { name: "done", fields: ["id", "done"] };

  function adoptVerdict(data, change, element) {
    const approve = element.querySelector("[data-action=approve]");
    const changes = element.querySelector("[data-action=changes]");
    const area = element.querySelector("textarea");
    if (!approve || !changes || !area) return null;
    approve.addEventListener("click", () => change({ choice: "approve", text: area.value }));
    changes.addEventListener("click", () => change({ choice: "changes", text: area.value }));
    return { root: element, adopted: true, sync() {} };
  }

  const verdictWords = wordsView(VERDICT, ["approve", "changes"], "Verdict");

  function verdictView(doc, data, change, element) {
    return (element && adoptVerdict(data, change, element)) || verdictWords(doc, data, change, null);
  }

  function adoptNote(data, change, element) {
    const kinds = element.querySelector(".cn-kind-select");
    const area = element.querySelector("textarea");
    if (!kinds || !area) return null;
    kinds.addEventListener("change", () => change({ kind: kinds.value, text: area.value }));
    area.addEventListener("input", () => change({ kind: kinds.value, text: area.value }));
    return { root: element, adopted: true, sync() {} };
  }

  function noteView(doc, data, change, element) {
    const adopted = element && adoptNote(data, change, element);
    if (adopted) return adopted;
    const rootEl = make(doc, "div", "cw-note");
    rootEl.setAttribute("data-widget", NOTE.name);
    const badge = make(doc, "span", "cw-kind");
    const ta = field(doc, "Your note", (text) => change({ text }));
    rootEl.appendChild(badge);
    rootEl.appendChild(ta);
    return {
      root: rootEl,
      sync() {
        badge.textContent = data.kind;
        ta.value = data.text;
      },
    };
  }

  function adoptMark(data, change, element) {
    const buttons = Array.from(element.querySelectorAll("[data-kind]"));
    if (!buttons.length) return null;
    for (const b of buttons) b.addEventListener("click", () => change({ kind: b.getAttribute("data-kind") }));
    return { root: element, adopted: true, sync() {} };
  }

  function markView(doc, data, change, element) {
    const adopted = element && adoptMark(data, change, element);
    if (adopted) return adopted;
    const rootEl = make(doc, "div", "cw-mark");
    rootEl.setAttribute("data-widget", MARK.name);
    rootEl.setAttribute("role", "group");
    rootEl.setAttribute("aria-label", "Mark");
    const buttons = [];
    for (const [kind, label] of [["good", "Good"], ["bad", "Bad"]]) {
      const b = make(doc, "button", "cw-mark-" + kind, label);
      b.setAttribute("type", "button");
      b.setAttribute("data-kind", kind);
      b.addEventListener("click", () => {
        change({ kind });
        paint();
      });
      rootEl.appendChild(b);
      buttons.push(b);
    }
    function paint() {
      for (const b of buttons) b.setAttribute("aria-pressed", b.getAttribute("data-kind") === data.kind ? "true" : "false");
    }
    return { root: rootEl, sync: paint };
  }

  function wordsView(widgetType, words, label) {
    return function (doc, data, change, element) {
      const radios = element ? Array.from(element.querySelectorAll("input")).filter((r) => r.getAttribute("type") === "radio") : [];
      const area = element ? element.querySelector("textarea") : null;
      const offersOther = () => widgetType === ANSWER && !GUESS_ID.test(data.id);
      if (area && radios.length) {
        return adoptWords(data, change, element, offersOther() ? withOtherRadio(doc, radios) : radios, area);
      }
      const rootEl = make(doc, "div", "cw-" + widgetType.name);
      rootEl.setAttribute("data-widget", widgetType.name);
      const group = make(doc, "div", "cw-choices");
      group.setAttribute("role", "radiogroup");
      group.setAttribute("aria-label", label);
      const ta = field(doc, "Your words", (text) => change({ text }));
      rootEl.appendChild(group);
      rootEl.appendChild(ta);
      const explain = explainer(ta);
      function paint() {
        const other = offersOther() && isOtherChoice(data.choice);
        const chosen = other ? OTHER : data.choice;
        for (const r of group.children) r.setAttribute("aria-checked", r.getAttribute("data-option") === chosen ? "true" : "false");
        explain(other);
      }
      return {
        root: rootEl,
        sync() {
          let shownWords = words.slice();
          if (data.choice && data.choice !== "-" && !shownWords.includes(data.choice)) shownWords.push(data.choice);
          if (offersOther()) shownWords = shownWords.filter((word) => !isOtherChoice(word)).concat(OTHER);
          group.replaceChildren();
          for (const word of shownWords) {
            const r = radio(doc, word, (picked) => {
              if (ta.disabled) return;
              change({ choice: picked });
              paint();
              if (offersOther() && picked === OTHER) ta.focus();
            });
            r.textContent = word === OTHER ? OTHER_WORDS : word;
            group.appendChild(r);
          }
          ta.value = data.text;
          paint();
        },
      };
    };
  }

  // The page's radios with Other last: the one the card lists, moved there, else one added.
  function withOtherRadio(doc, radios) {
    const holderOf = (r) => (r.parentNode.localName === "label" ? r.parentNode : r);
    const last = radios[radios.length - 1];
    const beside = holderOf(last);
    let other = radios.find((r) => isOtherChoice(r.value));
    let holder = other ? holderOf(other) : null;
    if (!other) {
      holder = make(doc, "label", (beside !== last && beside.getAttribute("class")) || "choice");
      other = make(doc, "input");
      other.setAttribute("type", "radio");
      if (last.getAttribute("name")) other.setAttribute("name", last.getAttribute("name"));
      other.checked = false;
      holder.appendChild(other);
      holder.appendChild(make(doc, "span", "", OTHER_WORDS));
    }
    other.setAttribute("value", OTHER);
    other.value = OTHER;
    if (holder !== beside) {
      const siblings = Array.from(beside.parentNode.childNodes);
      beside.parentNode.insertBefore(holder, siblings[siblings.indexOf(beside) + 1] || null);
    }
    return radios.filter((r) => r !== other).concat(other);
  }

  function adoptWords(data, change, element, radios, area) {
    const explain = explainer(area);
    const otherRadio = radios.find((r) => r.value === OTHER);
    const otherChosen = () => !!otherRadio && isOtherChoice(data.choice);
    // An arrow key moves through a radio group by picking each radio it passes; the cursor stays on
    // the radios then, so the keys can go on past Other.
    let arrowing = false;
    for (const r of radios) {
      r.addEventListener("keydown", (ev) => { arrowing = String(ev.key).startsWith("Arrow"); });
      r.addEventListener("keyup", () => { arrowing = false; });
      (r.parentNode.localName === "label" ? r.parentNode : r).addEventListener("pointerdown", () => { arrowing = false; });
      r.addEventListener("change", () => {
        change({ choice: r.value });
        explain(otherChosen());
        if (r === otherRadio && !arrowing) area.focus();
      });
    }
    area.addEventListener("input", () => change({ text: area.value }));
    return {
      root: element,
      adopted: true,
      sync() {
        for (const r of radios) r.checked = r === otherRadio ? isOtherChoice(data.choice) : r.value === data.choice;
        area.value = data.text;
        explain(otherChosen());
      },
    };
  }

  function optionBody(doc, option, synced) {
    const label = typeof option.label === "string" ? option.label : "";
    const body = make(doc, "div", "cw-body");
    const media = make(doc, "div", "cw-media");
    if (option.kind === "picture" || option.kind === "video") {
      const medium = make(doc, option.kind === "picture" ? "img" : "video");
      medium.setAttribute("src", String(option.src || ""));
      if (option.kind === "picture") medium.setAttribute("alt", label);
      else {
        if (synced) {
          medium.setAttribute("preload", "auto");
          medium.setAttribute("playsinline", "");
        } else medium.setAttribute("controls", "");
        medium.setAttribute("aria-label", label);
      }
      media.setAttribute("class", "cw-media cw-media-visual");
      media.appendChild(medium);
    } else {
      media.appendChild(make(doc, "span", "cw-words", typeof option.text === "string" ? option.text : label));
    }
    body.appendChild(media);
    if (label && (option.kind !== "text" || option.text)) body.appendChild(make(doc, "div", "cw-label", label));
    return body;
  }


  // The options to draw, with Other last: the card's own option whose id, label or text says so, else
  // one added. `listedAs` is the id the card gives its own.
  function withOtherOption(options) {
    const usable = (Array.isArray(options) ? options : []).filter((option) => option && typeof option.id === "string");
    const listed = usable.find((option) => [option.id, option.label, option.text].some(isOtherChoice));
    const other = listed ? Object.assign({}, listed, { id: OTHER }) : { id: OTHER, kind: "text", text: OTHER_WORDS };
    return { shown: usable.filter((option) => option !== listed).concat(other), listedAs: listed ? listed.id : null };
  }

  // How far in seconds a video may run from the leading one before it is moved back to it.
  const DRIFT = 0.1;
  // How near its end in seconds a video counts as finished.
  const END = 0.05;

  const lengthOf = (video) => (Number.isFinite(video.duration) ? video.duration : 0);
  const heldTo = (video, at) => (lengthOf(video) ? Math.min(at, lengthOf(video)) : at);
  const finished = (video, at) => lengthOf(video) > 0 && at >= lengthOf(video) - END;
  const clock = (seconds) => Math.floor(seconds / 60) + ":" + String(Math.floor(seconds % 60)).padStart(2, "0");

  // One play, pause and seek control for the videos given to attach(). The longest video leads:
  // its timeupdate events move the others back to it, so nothing runs while the videos are paused.
  function syncedPlayer(doc) {
    const bar = make(doc, "div", "cw-sync");
    const play = make(doc, "button", "cw-play", "Play");
    play.setAttribute("type", "button");
    const seek = make(doc, "input", "cw-seek");
    seek.setAttribute("type", "range");
    seek.setAttribute("min", "0");
    seek.setAttribute("max", "0");
    seek.setAttribute("step", "any");
    seek.setAttribute("aria-label", "Seek all videos");
    const time = make(doc, "span", "cw-time");
    for (const part of [play, seek, time]) bar.appendChild(part);
    let videos = [];
    let playing = false;

    const leader = () => videos.reduce((best, v) => (lengthOf(v) > lengthOf(best) ? v : best), videos[0]);

    function paint() {
      const lead = leader();
      if (!lead) return;
      const at = lead.currentTime || 0;
      play.textContent = playing ? "Pause" : "Play";
      seek.setAttribute("max", String(lengthOf(lead)));
      seek.value = String(at);
      time.textContent = clock(at) + " / " + clock(lengthOf(lead));
    }

    function moveAll(at, tolerance, but) {
      for (const v of videos) {
        const target = heldTo(v, at);
        if (v !== but && Math.abs(v.currentTime - target) > tolerance) v.currentTime = target;
      }
    }

    function halt() {
      playing = false;
      for (const v of videos) v.pause();
      const lead = leader();
      if (lead) moveAll(lead.currentTime, 0, lead);
      paint();
    }

    // play() on an ended video starts it from the beginning, so an ended one is left alone.
    function start(video, at) {
      if (video.ended || finished(video, at)) return;
      const started = video.play();
      // A pause cuts a pending start short; any other refusal stops every video.
      if (started && started.catch) started.catch((e) => { if (!e || e.name !== "AbortError") halt(); });
    }

    play.addEventListener("click", () => {
      if (playing) return halt();
      const lead = leader();
      if (!lead) return;
      if (finished(lead, lead.currentTime)) moveAll(0, 0);
      else moveAll(lead.currentTime, 0, lead);
      playing = true;
      for (const v of videos) start(v, lead.currentTime);
      paint();
    });

    seek.addEventListener("input", () => {
      moveAll(Number(seek.value), 0);
      paint();
    });

    function follow(video) {
      const lead = leader();
      if (video !== lead) return;
      if (playing) {
        const at = lead.currentTime;
        moveAll(at, DRIFT, lead);
        for (const v of videos) if (v !== lead && v.paused) start(v, at);
      }
      paint();
    }

    return {
      root: bar,
      attach(list) {
        const replaced = videos;
        videos = list;
        for (const video of replaced) video.pause();
        playing = false;
        videos.forEach((video, i) => {
          // One sound track is heard: the first video's.
          if (i > 0) video.muted = true;
          video.addEventListener("loadedmetadata", paint);
          video.addEventListener("timeupdate", () => follow(video));
          video.addEventListener("ended", () => {
            if (playing && video === leader()) halt();
          });
          video.addEventListener("pause", () => {
            if (playing && video.paused && !video.ended && video === leader()) halt();
          });
        });
        paint();
      },
    };
  }

  const CHOICE_CSS = [
    ".cw-options{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:var(--gap,1rem);margin:0 0 .75rem}",
    ".cw-option{position:relative;display:flex;flex-direction:column;box-sizing:border-box;min-width:0;overflow:hidden;cursor:pointer;",
    "border:2px solid var(--border,#46546a);border-radius:10px;background:var(--surface,#1b212a);color:var(--fg,#f1f4f8)}",
    ".cw-option:hover{border-color:var(--muted,#b9c3d0)}",
    ".cw-option:focus-visible{outline:3px solid var(--accent,#82c4ff);outline-offset:2px}",
    ".cw-option.cw-picked,.cw-option[aria-checked=true]{border-color:var(--accent,#82c4ff)}",
    ".cw-body{display:flex;flex:1 1 auto;flex-direction:column;min-width:0}",
    ".cw-media{flex:1 1 auto;display:flex;align-items:stretch;background:var(--bg,#12161c)}",
    ".cw-media-visual{aspect-ratio:16/9;flex:none}",
    ".cw-media img,.cw-media video{display:block;width:100%;height:100%;object-fit:cover}",
    ".cw-words{display:block;padding:2.25rem .85rem .85rem;font-size:var(--fs-small,1.05rem);line-height:1.4}",
    ".cw-label{padding:.5rem .85rem .65rem;font-size:var(--fs-small,1.05rem);color:var(--muted,#b9c3d0)}",
    ".cw-dot{position:absolute;top:.55rem;left:.55rem;z-index:1;width:1.15rem;height:1.15rem;box-sizing:border-box;pointer-events:none;",
    "border:2px solid var(--fg,#f1f4f8);border-radius:50%;background:rgba(18,22,28,.75)}",
    ".cw-option.cw-picked .cw-dot,.cw-option[aria-checked=true] .cw-dot{border-color:var(--accent,#82c4ff);background:var(--accent,#82c4ff);",
    "box-shadow:inset 0 0 0 .2rem var(--bg,#12161c)}",
    ".cw-choice .cw-text,.cw-text{display:block;width:100%;box-sizing:border-box;min-height:4.5rem;padding:.6rem .75rem;resize:vertical;",
    "border:1px solid var(--border,#46546a);border-radius:8px;background:var(--surface,#1b212a);color:var(--fg,#f1f4f8);font:inherit}",
    ".cw-synced{grid-column:1/-1;min-width:0}",
    ".cw-synced .cw-options{grid-template-columns:repeat(var(--cw-videos,2),minmax(0,1fr))}",
    ".cw-synced .cw-option:not([data-media=video]){grid-column:1/-1;order:1}",
    ".cw-synced .cw-media video{object-fit:contain}",
    ".cw-sync{display:flex;align-items:center;gap:.75rem;margin:0 0 .75rem}",
    ".cw-play{min-width:6rem;padding:.4rem .9rem;cursor:pointer;font:inherit;border:1px solid var(--border,#46546a);border-radius:8px;",
    "background:var(--surface-2,#252e3a);color:var(--fg,#f1f4f8)}",
    ".cw-play:hover{border-color:var(--accent,#82c4ff)}",
    ".cw-seek{flex:1 1 auto;min-width:0;accent-color:var(--accent,#82c4ff)}",
    ".cw-time{font-size:var(--fs-small,1.05rem);font-variant-numeric:tabular-nums;color:var(--muted,#b9c3d0)}",
    "@media (max-width:40rem){.cw-synced .cw-options{grid-template-columns:minmax(0,1fr)}}",
  ].join("");
  const styled = new WeakSet();

  function ensureStyle(doc) {
    if (styled.has(doc)) return;
    styled.add(doc);
    const parent = doc.head || doc.body || doc.documentElement;
    if (!parent) return;
    const style = make(doc, "style", "", CHOICE_CSS);
    style.setAttribute("data-widget-style", CHOICE.name);
    parent.appendChild(style);
  }

  function choiceView(doc, data, change, element) {
    ensureStyle(doc);
    const rootEl = element || make(doc, "div", "cw-choice");
    if (element) {
      for (const child of Array.from(element.childNodes)) if (child.localName !== "legend") element.removeChild(child);
    }
    rootEl.setAttribute("data-widget", CHOICE.name);
    const synced = !!element && element.getAttribute("data-sync") === "yes";
    const player = synced ? syncedPlayer(doc) : null;
    if (synced) rootEl.setAttribute("class", ((rootEl.getAttribute("class") || "") + " cw-synced").trim());
    const group = make(doc, "div", "cw-options");
    group.setAttribute("role", "radiogroup");
    group.setAttribute("aria-label", "Options");
    const ta = field(doc, "Your words", (text) => change({ text }));
    ta.setAttribute("placeholder", "Why (optional)");
    if (player) rootEl.appendChild(player.root);
    rootEl.appendChild(group);
    rootEl.appendChild(ta);
    const explain = explainer(ta);
    function paint() {
      const picked = isOtherChoice(data.picked) ? OTHER : data.picked;
      for (const r of group.children) {
        const on = r.getAttribute("data-option") === picked;
        r.setAttribute("aria-checked", on ? "true" : "false");
        r.setAttribute("class", on ? "cw-option cw-picked" : "cw-option");
      }
      explain(picked === OTHER);
    }
    return {
      root: rootEl,
      adopted: !!element,
      sync() {
        group.replaceChildren();
        const { shown, listedAs } = withOtherOption(data.options);
        // A pick stored under the card's own id for Other is Other.
        if (data.picked !== null && data.picked === listedAs) data.picked = OTHER;
        const videos = [];
        for (const option of shown) {
          const r = radio(doc, option.id, (picked) => {
            if (ta.disabled) return;
            if (data.picked !== picked) {
              change({ picked });
              paint();
            }
            if (picked === OTHER) ta.focus();
          });
          r.appendChild(make(doc, "span", "cw-dot"));
          r.lastChild.setAttribute("aria-hidden", "true");
          r.appendChild(optionBody(doc, option, synced));
          if (option.kind === "video") {
            r.setAttribute("data-media", "video");
            videos.push(r.querySelector("video"));
          }
          group.appendChild(r);
        }
        if (player) {
          group.setAttribute("style", "--cw-videos:" + videos.length);
          player.attach(videos);
        }
        ta.value = data.text;
        paint();
      },
    };
  }

  function doneView(doc, data, change, element) {
    if (element) {
      element.addEventListener("click", () => change({ done: true }));
      return { root: element, adopted: true, sync() {} };
    }
    const b = make(doc, "button", "cw-done", "Finish review");
    b.setAttribute("type", "button");
    b.setAttribute("data-widget", DONE.name);
    b.addEventListener("click", () => {
      change({ done: !data.done });
      paint();
    });
    function paint() {
      b.setAttribute("aria-pressed", data.done ? "true" : "false");
    }
    return { root: b, sync: paint };
  }

  return [
    { type: NOTE, factory: widgetOf(NOTE, { id: "", kind: "note", text: "" }, noteView) },
    { type: MARK, factory: widgetOf(MARK, { id: "", kind: "" }, markView) },
    { type: ANSWER, factory: widgetOf(ANSWER, { id: "", choice: "-", text: "" }, wordsView(ANSWER, ["Yes", "No", "Not sure"], "Answer")) },
    { type: CHOICE, factory: widgetOf(CHOICE, { id: "", options: [], picked: null, text: "" }, choiceView) },
    { type: WAITING, factory: widgetOf(WAITING, { id: "", choice: "-", text: "" }, wordsView(WAITING, ["Right", "Wrong", "Not sure"], "Status")) },
    { type: VERDICT, factory: widgetOf(VERDICT, { id: "", choice: "-", text: "" }, verdictView) },
    { type: DONE, factory: widgetOf(DONE, { id: "", done: false }, doneView) },
  ];
});


// The bar's side of its pages' messages. A page runs in an origin of its own and calls nothing on the
// service: the bar posts the note layer's messages for it, opens its event stream and hands it what
// both answer. A page is heard only from its own frame and with that frame's channel key, and only
// the address the bar gave the frame is ever called.
(function () {
  var scope = typeof window !== "undefined" ? window : {};
  if (!scope.addEventListener || typeof document === "undefined") return;
  var RELAYED = ["notes", "draft", "send", "tour", "move-accepted", "answer", "widget"];
  var ANSWERED = ["notes", "answer", "widget"];
  var WRITTEN = { notes: "notes are", answer: "answer is", widget: "answer is" };
  var FIRST_WAIT = 1000;
  var LONGEST_WAIT = 30000;
  var links = [];
  function frames() { return Array.prototype.slice.call(document.querySelectorAll(".stage iframe")); }
  function linkOf(frame) {
    for (var k = 0; k < links.length; k++) if (links[k].frame === frame) return links[k];
    var link = { frame: frame, turn: Promise.resolve(), away: false, written: 0, posting: 0, left: null, asking: null, source: null, instance: null, open: false };
    forget(link);
    links.push(link);
    return link;
  }
  function tell(link, message) {
    if (link.open && link.frame.contentWindow) link.frame.contentWindow.postMessage(message, "*");
  }
  // The box of the page: the service does not answer (`link.away`), or it answers and refuses again and
  // again what the person wrote.
  function notice(link) {
    var kept = link.failed.filter(function (post) { return post.refused && WRITTEN[post.message.type]; })[0];
    if (kept) tell(link, { type: "compass-notice", show: true, words: "Your " + WRITTEN[kept.message.type] +
      " not saved yet. Compass keeps trying. Leave this tab open." });
    else tell(link, { type: "compass-notice", show: link.away });
  }
  function close(link) {
    if (link.source) link.source.close();
    link.source = null;
    if (link.retry) clearTimeout(link.retry);
    link.retry = 0;
    link.refused = 0;
  }
  // The page in the frame is gone: what its frame shows next is told nothing until it asks.
  function leave(link) {
    close(link);
    link.open = false;
    link.instance = null;
    forget(link);
    showWaiting();
  }
  // Of the page in the frame: the newest post of each thing it writes (`newest`, by `placeOf`), the posts
  // that were not stored (`failed`), whether its file changed since it loaded, and whether the person
  // types in one of its fields.
  function forget(link) {
    (link.failed || []).forEach(function (post) { clearTimeout(post.timer); });
    stopAsking(link);
    link.newest = {};
    link.failed = [];
    link.changed = false;
    link.typing = false;
  }
  // Whether the person types in a field of the bar.
  var typingHere = false;
  // The one rule for when a page may give way to its new copy: all it posted is stored, the service
  // answers, and the person types neither on it nor in the bar.
  function mayGo(link) {
    return link.posting === 0 && link.failed.length === 0 && !link.away && !link.typing && !typingHere;
  }
  // The line of the bar that says why a changed page is still the one on screen.
  var waiting = null;
  function showWaiting() {
    var on = links.some(function (link) {
      return link.changed && link.failed.length === 0 && !link.away && (link.typing || typingHere);
    });
    if (on === (waiting !== null)) return;
    if (!on) {
      waiting.remove();
      waiting = null;
      return;
    }
    waiting = document.createElement("p");
    waiting.setAttribute("role", "status");
    waiting.setAttribute("data-new-version", "");
    waiting.setAttribute("style", "position:fixed;left:50%;top:56px;transform:translateX(-50%);z-index:50;margin:0;" +
      "padding:6px 12px;border-radius:8px;background:#1d2a44;color:#9dc0ff;font-size:13px;pointer-events:none");
    waiting.textContent = "New version ready. It loads when you stop typing.";
    document.body.appendChild(waiting);
  }
  function setTyping(link, on) {
    if (link) link.typing = on;
    else typingHere = on;
    if (!on) links.forEach(function (held) { if (held.changed) reloadWhenSaved(held); });
    showWaiting();
  }
  if (scope.CompassNotes && scope.CompassNotes.watchTyping) {
    scope.CompassNotes.watchTyping(document, function (on) { setTyping(null, on); });
    // A page is not told that its field was left for the bar: the field keeps the focus inside its frame.
    document.addEventListener("focusin", function (event) {
      if (event.target && event.target.localName === "iframe") return;
      links.forEach(function (link) { if (link.typing) setTyping(link, false); });
    });
  }
  // How often the page in `frame` wrote something so far, or -1 while something it wrote is on its way: a
  // copy asked for now may be made before that is stored.
  scope.compassWritten = function (frame) {
    var link = linkOf(frame);
    return link.posting > 0 ? -1 : link.written;
  };
  // Asks whether the page in `frame` can be taken away: `go(field)` when it wrote nothing since `written`
  // and `mayGo` allows it, else `stay()`, and the page is told to load again once `mayGo` does. `field` is
  // the one the person has the cursor in, or null. The page takes no more input before it answers, so
  // what it wrote until then has arrived. One that does not answer is judged after a moment.
  scope.compassLeave = function (frame, written, go, stay) {
    var link = linkOf(frame);
    var timer = null;
    function mustStay() { return link.written !== written || !mayGo(link); }
    function end(field) {
      if (link.left !== end) return;
      link.left = null;
      clearTimeout(timer);
      if (!mustStay()) return go(field && typeof field === "object" ? field : null);
      tell(link, { type: "compass-stay" });
      link.changed = true;
      reloadWhenSaved(link);
      stay();
    }
    link.left = end;
    if (mustStay() || !link.open) return end();
    timer = setTimeout(function () { end(); }, 500);
    tell(link, { type: "compass-leave" });
  };
  scope.compassDrop = function (frame) {
    for (var k = links.length - 1; k >= 0; k--) {
      if (links[k].frame !== frame) continue;
      leave(links[k]);
      links.splice(k, 1);
    }
  };
  function lost(status) {
    return status >= 500 || status === 403 || status === 404 || status === 410;
  }
  // The thing a message writes: all the notes of the page, the draft of one note, one answer, or, for
  // any other message, a thing that the next post of any kind takes the place of.
  function placeOf(message) {
    if (message.type === "notes") return "notes";
    if (message.type === "draft") return "draft " + message.note;
    var held = message.type === "answer" ? message : message.type === "widget" ? message.record : null;
    return held && held.id ? "answer " + held.id : "last";
  }
  function isNewest(link, message) { return link.newest[placeOf(message)] === message; }
  // A changed page loads again once `mayGo` allows it. One with a failed post stays until that post is
  // saved or something newer is written in its place.
  function reloadWhenSaved(link) {
    var waited = link.turn;
    waited.then(function () {
      if (link.turn !== waited) reloadWhenSaved(link);
      else if (link.changed && mayGo(link)) {
        link.changed = false;
        tell(link, { type: "compass-reload-now" });
      }
      showWaiting();
    });
  }
  // A browser connects a dropped stream again by itself, and ends one that is refused for good. A
  // refused one is opened again here, later each time, until its page leaves. The browser does not say
  // how it was refused, so the address is asked: one that opens nothing any more is given up.
  function listenAgain(link, served, view) {
    var source = link.source;
    var wait = Math.min(LONGEST_WAIT, FIRST_WAIT * Math.pow(2, link.refused));
    link.refused += 1;
    link.retry = setTimeout(function () {
      link.retry = 0;
      listen(link, served, view);
    }, wait);
    fetch(link.frame.getAttribute("src") + "/events", { cache: "no-store" }).then(function (response) {
      if (response.body) response.body.cancel();
      if ([403, 404, 410].indexOf(response.status) < 0 || link.source !== source) return;
      close(link);
      // The service answers: only a post that is not stored is still a reason for the box of the page.
      link.away = link.failed.length > 0 || link.asking !== null;
      notice(link);
    }, function () {});
  }
  function listen(link, served, view) {
    var dropped = false;
    var asked = [served && "page=" + served, view && "view=" + view].filter(Boolean).join("&");
    var source = new EventSource(link.frame.getAttribute("src") + "/events" + (asked ? "?" + asked : ""));
    link.source = source;
    dropped = link.refused > 0;
    source.onopen = function () {
      link.refused = 0;
      link.away = false;
      notice(link);
      if (dropped) {
        tell(link, { type: "connection", state: "connected" });
        link.failed.slice().forEach(function (post) { if (post.timer) again(link, post); });
      }
      dropped = false;
      if (link.changed) reloadWhenSaved(link);
    };
    source.onerror = function () {
      link.away = true;
      notice(link);
      if (!dropped) tell(link, { type: "connection", state: "reconnecting" });
      dropped = true;
      if (source.readyState === 2 && link.source === source && !link.retry) listenAgain(link, served, view);
    };
    source.onmessage = function (event) {
      var message;
      try { message = JSON.parse(event.data); } catch (e) { return; }
      if (!message || typeof message !== "object") return;
      tell(link, message);
      if (message.type === "page-changed") {
        close(link);
        link.changed = true;
        reloadWhenSaved(link);
      } else if (message.type === "finished") close(link);
    };
  }
  function stopAsking(link) {
    clearTimeout(link.asking);
    link.asking = null;
  }
  // Asks after `wait` whether the service is there again, when no post that is made again will tell.
  function askLater(link, wait) {
    var timer = link.asking = setTimeout(function () {
      if (!link.away) return;
      fetch("/ping", { cache: "no-store" }).then(function (response) { return response.ok; }, function () {
        return false;
      }).then(function (there) {
        if (!link.away || link.asking !== timer) return;
        if (!there) return askLater(link, Math.min(LONGEST_WAIT, wait * 2));
        stopAsking(link);
        link.away = false;
        notice(link);
        if (link.changed) reloadWhenSaved(link);
      });
    }, wait);
  }
  // Notes the outcome of a post. One that was not stored is made again after a wait that doubles, but
  // for a send, which holds no words: the page tells it as failed and the person presses it again. A
  // review that is closed (410) is not asked again.
  function settle(link, post, status) {
    var saved = status >= 200 && status < 300;
    var isSend = post.message.type === "send";
    stopAsking(link);
    link.failed = link.failed.filter(function (held) { return held !== post && isNewest(link, held.message); });
    if (isSend && status >= 500) link.away = link.away && link.failed.length > 0;
    else link.away = status === 0 || lost(status);
    if (isSend && status === 0) askLater(link, FIRST_WAIT);
    if (!saved && !isSend && isNewest(link, post.message)) {
      post.refused = status !== 0 && status !== 410 && post.tries > 0;
      link.failed.push(post);
      if (status !== 410) {
        post.timer = setTimeout(function () { again(link, post); }, Math.min(LONGEST_WAIT, FIRST_WAIT * Math.pow(2, post.tries)));
      }
    }
    notice(link);
    if (link.changed) reloadWhenSaved(link);
  }
  function again(link, post) {
    clearTimeout(post.timer);
    post.timer = null;
    post.tries += 1;
    queue(link, post);
  }
  function post(link, message) {
    link.written += 1;
    link.newest.last = link.newest[placeOf(message)] = message;
    queue(link, { message: message, tries: 0, refused: false, timer: null });
  }
  // The posts of one page follow one another, in the order the page made them. A post made again is
  // left out when the page wrote something newer in its place, or is gone.
  function queue(link, post) {
    var message = post.message;
    var address = link.frame.getAttribute("src") + "/message";
    function failed(error) {
      if (message.type === "send") tell(link, { type: "send-failed", n: message.n, error: error });
    }
    link.posting += 1;
    link.turn = link.turn.then(function () {
      if (post.tries > 0 && !isNewest(link, message)) return null;
      return fetch(address, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(message),
        cache: "no-store",
        referrerPolicy: "no-referrer"
      }).then(function (response) {
        if (!response.ok) {
          settle(link, post, response.status);
          if (message.type !== "send") return null;
          return response.json().catch(function () { return null; }).then(function (refusal) {
            failed(refusal && typeof refusal.error === "string" ? refusal.error : "the service answered " + response.status);
          });
        }
        return response.json().then(function (answer) {
          settle(link, post, response.status);
          if (message.type === "send") tell(link, { type: "send-saved", n: message.n });
          if (message.type === "draft") tell(link, { type: "draft-saved", note: message.note, rev: message.rev });
          if (answer && answer.type === "saved" && ANSWERED.indexOf(message.type) >= 0) tell(link, answer);
        });
      }).catch(function () {
        settle(link, post, 0);
        failed("the review service did not answer");
      });
    }).then(function () { link.posting -= 1; });
  }
  scope.addEventListener("message", function (event) {
    var data = event.data;
    if (!event.source || !data || typeof data !== "object") return;
    var frame = frames().filter(function (held) { return held.contentWindow === event.source; })[0];
    if (!frame) return;
    var key = frame.getAttribute("data-channel");
    if (!key || data.channel !== key) return;
    var link = linkOf(frame);
    if (data.type === "compass-ready") {
      link.open = true;
      tell(link, { type: "compass-relay" });
      if (link.instance === data.instance) return;
      close(link);
      if (link.instance) forget(link);
      link.instance = data.instance;
      link.open = true;
      var served = typeof data.page === "string" && /^[0-9a-f]{64}$/.test(data.page) ? data.page : "";
      var view = typeof data.view === "string" && /^[A-Za-z0-9]{8,40}$/.test(data.view) ? data.view : "";
      if (data.finished !== true) listen(link, served, view);
    } else if (data.type === "compass-bye") leave(link);
    else if (data.type === "compass-left") { if (link.left) link.left(data.field); }
    else if (data.type === "compass-typing") setTyping(link, data.on === true);
    else if (data.type === "compass-post" && data.message && typeof data.message === "object" &&
             RELAYED.indexOf(data.message.type) >= 0) {
      link.open = true;
      post(link, data.message);
    }
  });
  // A page that booted before this script listens is asked to say it is there.
  frames().forEach(function (frame) {
    if (frame.contentWindow) frame.contentWindow.postMessage({ type: "compass-hello" }, "*");
  });
})();


(function () {
  var scope = typeof window !== "undefined" ? window : {};
  var widgets = scope.CompassNotes ? scope.CompassNotes.createWidgetRegistry() : null;
  if (widgets) (scope.CompassWidgets || []).forEach(function (entry) {
    try { widgets.register(entry.type, entry.factory); } catch (e) { console.warn("a widget was not registered", e); }
  });
  scope.compassWidgets = widgets;
  if (typeof navigator !== "undefined" && /Claude\/\d+/.test(navigator.userAgent)) document.documentElement.classList.add("in-claude-app");
  var base = location.pathname.replace(/\/+$/, "");
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role=tab]'));
  var words = { approved: "You approved this document", changes: "You asked for changes" };
  function panel(i) { return document.getElementById("panel-" + i); }
  var closed = document.body.hasAttribute("data-finished");
  var sent = {};
  function say(i, text, phase, verdict) {
    var line = panel(i).querySelector(".state");
    line.textContent = text;
    if (phase) line.setAttribute("data-phase", phase); else line.removeAttribute("data-phase");
    if (verdict) line.setAttribute("data-verdict", verdict); else line.removeAttribute("data-verdict");
  }
  function aside(i, text) { panel(i).querySelector(".aside").textContent = text; }
  function answerButton(i, verdict) {
    return panel(i).querySelector("[data-action=" + (verdict === "approved" ? "approve" : "changes") + "]");
  }
  var openIds = {};
  var heldByQuestions = false;
  var wordsHolder = document.querySelector("[data-open-words]");
  var openWords = wordsHolder ? wordsHolder.getAttribute("data-open-words") : "";
  function openText(count) {
    var words = openWords.replace("{n}", String(count));
    return count === 1 ? words.replace("questions", "question") : words;
  }
  function hasOpen(i) { return (openIds[i] || []).length > 0; }
  function totalOpen() {
    return tabs.reduce(function (sum, tab) { return sum + (openIds[tab.getAttribute("data-document")] || []).length; }, 0);
  }
  function firstOpen() {
    for (var k = 0; k < tabs.length; k++) {
      var at = tabs[k].getAttribute("data-document");
      if (hasOpen(at)) return { document: at, id: openIds[at][0] };
    }
    return null;
  }
  function drawOpenLine(line, count) {
    if (!line) return;
    line.hidden = closed || count === 0;
    line.setAttribute("data-count", String(count));
    var words = line.querySelector(".open-words");
    if (words) words.textContent = count ? openText(count) : "";
  }
  function syncQuestions() {
    var total = totalOpen();
    tabs.forEach(function (tab) {
      var at = tab.getAttribute("data-document");
      var count = (openIds[at] || []).length;
      drawOpenLine(panel(at).querySelector(".open-questions"), count);
      if (!closed) {
        var approve = answerButton(at, "approved");
        if (count > 0) approve.disabled = true;
        else if (approve.hasAttribute("disabled") && approve.getAttribute("data-held-by") === "questions") approve.disabled = false;
        if (count > 0) approve.setAttribute("data-held-by", "questions"); else approve.removeAttribute("data-held-by");
      }
    });
    drawOpenLine(document.querySelector(".open-questions-all"), total);
    var first = firstOpen();
    var link = document.querySelector(".open-questions-all [data-go]");
    if (link && first) link.setAttribute("data-document", first.document);
    if (!doneButton || closed) return;
    if (total > 0) {
      if (!doneButton.disabled) heldByQuestions = true;
      doneButton.disabled = true;
    } else if (heldByQuestions) {
      doneButton.disabled = false;
      heldByQuestions = false;
    }
  }
  function goToQuestion(i) {
    var at = openIds[i] && openIds[i].length ? i : (firstOpen() || {}).document;
    if (at === undefined || !hasOpen(at)) return;
    show(at);
    var frame = panel(at).querySelector(".stage iframe");
    if (!frame) return;
    // A sandboxed frame takes the focus only when its parent gives it.
    if (frame.focus) frame.focus();
    tellPage(frame, { type: "compass-question-go", id: openIds[at][0] });
  }
  // An address that ends in `#first-question` moves to the first open question one time, when every
  // page of the review has said it listens (`pageReady` on its frame). A page that says it started
  // its change tour keeps the review where the tour takes it. A press or a key in the bar before
  // that leaves the human where they are.
  var landing = location.hash === "#first-question";
  function land() {
    if (!landing) return;
    var first = firstOpen();
    var pages = Array.prototype.slice.call(document.querySelectorAll(".stage iframe"));
    if (first && !pages.every(function (page) { return page.pageReady; })) return;
    landing = false;
    if (first) goToQuestion(first.document);
  }
  ["pointerdown", "keydown"].forEach(function (type) {
    if (document.addEventListener) document.addEventListener(type, function () { landing = false; }, true);
  });
  // The fragment added to the address of an open bar loads nothing, so it lands from here.
  if (scope.addEventListener) scope.addEventListener("hashchange", function () {
    landing = location.hash === "#first-question";
    land();
  });
  function busy(i, on) {
    if (closed) return;
    ["approved", "changes"].forEach(function (word) {
      answerButton(i, word).disabled = on || (word === "approved" && hasOpen(i));
    });
  }
  function markSent(i, verdict) {
    sent[i] = verdict;
    ["approved", "changes"].forEach(function (word) {
      var button = answerButton(i, word);
      if (word === verdict) {
        button.setAttribute("data-sent", "true");
        button.setAttribute("aria-disabled", "true");
      } else {
        button.removeAttribute("data-sent");
        button.removeAttribute("aria-disabled");
      }
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[role=tabpanel]"), function (section) {
    var line = section.querySelector(".state");
    var held = line.getAttribute("data-verdict");
    if (held && line.getAttribute("data-settled") !== "false") markSent(section.getAttribute("data-document"), held);
  });
  function show(i) {
    tabs.forEach(function (tab) {
      var on = tab.getAttribute("data-document") === String(i);
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      panel(tab.getAttribute("data-document")).hidden = !on;
    });
    renderDeck();
  }
  var deckNav = document.querySelector(".deck-nav");
  function shownFrame() {
    return document.querySelector("[role=tabpanel]:not([hidden]) .stage iframe");
  }
  function renderDeck() {
    if (!deckNav) return;
    var frame = shownFrame();
    var seen = frame && frame.deckState;
    deckNav.hidden = !seen;
    if (!seen) return;
    deckNav.querySelector(".deck-count").textContent = seen.sinceOpen ? "" : (seen.count || "");
    deckNav.querySelector("[data-deck=previous]").disabled = !!(seen.sinceOpen || seen.first);
    deckNav.querySelector("[data-deck=next]").disabled = !!(!seen.sinceOpen && seen.last);
    var since = deckNav.querySelector("[data-deck=since]");
    since.hidden = !seen.since;
    since.setAttribute("aria-pressed", seen.sinceOpen ? "true" : "false");
  }
  function frameOfWindow(source) {
    var frames = Array.prototype.slice.call(document.querySelectorAll(".stage iframe"));
    for (var k = 0; k < frames.length; k++) if (frames[k].contentWindow === source) return frames[k];
    return null;
  }
  // A message for the page in `frame`. While its new copy loads, the message waits for that copy.
  function tellPage(frame, message) {
    if (frame.queued) frame.queued.push(message);
    else if (frame.contentWindow) frame.contentWindow.postMessage(message, "*");
  }
  // Gives the messages that waited on `old` to the page that loaded in `frame`.
  function handOver(old, frame) {
    var held = old.queued || [];
    old.swapping = false;
    old.queued = null;
    held.forEach(function (message) { tellPage(frame, message); });
  }
  // Opens in the page of `frame` the field the person had the cursor in, with the focus when they had it.
  function giveField(frame, field, focused) {
    if (!field) return;
    if (focused) frame.focus();
    tellPage(frame, { type: "compass-field", field: field, focus: focused });
  }
  // A page that is about to reload asks for it here: the new copy loads in a frame nobody sees and
  // takes the old one's place once it has loaded, so the stage never shows a blank frame. The new
  // frame stays where it was added: a frame moved in the document loads its page again. A page on which
  // something was written meanwhile, or the person types, stays and asks again later (`compassLeave`).
  function swapFrame(old, source) {
    source.postMessage({ type: "compass-reload-ack" }, "*");
    if (old.swapping) return;
    old.swapping = true;
    old.queued = old.queued || [];
    var written = scope.compassWritten ? scope.compassWritten(old) : 0;
    function takeAway(go) {
      function stay() {
        dropNext();
        handOver(old, old);
      }
      if (scope.compassLeave) scope.compassLeave(old, written, go, stay);
      else go();
    }
    function dropNext() {
      if (scope.compassDrop) scope.compassDrop(next);
      if (next.remove) next.remove();
    }
    var next = document.createElement("iframe");
    next.setAttribute("title", old.getAttribute("title") || "");
    // The new copy is held as the old one is, from before it loads.
    ["sandbox", "allow", "data-channel"].forEach(function (name) {
      var value = old.getAttribute(name);
      if (value) next.setAttribute(name, value);
    });
    next.setAttribute("style", "position:absolute;left:0;top:0;width:100%;height:100%;border:0;visibility:hidden");
    var settled = false;
    var timer = setTimeout(function () {
      if (settled) return;
      settled = true;
      takeAway(function (field) {
        var focused = document.activeElement === old;
        dropNext();
        old.swapping = false;
        old.onload = function () {
          old.onload = null;
          if (old.swapping) return;
          handOver(old, old);
          giveField(old, field, focused);
        };
        old.setAttribute("src", old.getAttribute("src"));
      });
    }, 15000);
    next.addEventListener("load", function () {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      takeAway(function (field) {
        var focused = document.activeElement === old;
        next.removeAttribute("style");
        if (scope.compassDrop) scope.compassDrop(old);
        old.remove();
        handOver(old, next);
        renderDeck();
        giveField(next, field, focused);
      });
    });
    next.setAttribute("src", old.getAttribute("src"));
    old.parentNode.appendChild(next);
  }
  function tellFrames(message) {
    Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
      if (frame.contentWindow) frame.contentWindow.postMessage(message, "*");
      if (frame.queued) frame.queued.push(message);
    });
  }
  if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("message", function (event) {
    var data = event.data;
    if (data && data.type === "compass-reload") {
      var old = frameOfWindow(event.source);
      if (old) swapFrame(old, event.source);
      return;
    }
    if (data && data.type === "compass-tour") {
      var from = Array.prototype.some.call(document.querySelectorAll(".stage iframe"), function (frame) {
        return frame.contentWindow === event.source;
      });
      // Only the page on screen moves the human to another document.
      var section = from && frameOfWindow(event.source).closest("[role=tabpanel]");
      if (from && !(section && section.hidden)) moveTour(data);
      return;
    }
    if (data && data.type === "compass-questions") {
      Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
        if (frame.contentWindow !== event.source || !Array.isArray(data.ids)) return;
        var section = frame.closest ? frame.closest("[role=tabpanel]") : null;
        if (!section) return;
        openIds[section.getAttribute("data-document")] = data.ids.filter(function (id) { return typeof id === "string"; });
        syncQuestions();
      });
      return;
    }
    // A page says it is ready once it has booted, and again when the bar asks for it.
    if (data && data.type === "compass-ready") {
      var ready = frameOfWindow(event.source);
      if (!ready) return;
      ready.pageReady = true;
      if (data.toured === true) landing = false;
      land();
      return;
    }
    if (!data || data.type !== "compass-deck") return;
    Array.prototype.forEach.call(document.querySelectorAll(".stage iframe"), function (frame) {
      if (frame.contentWindow !== event.source) return;
      frame.deckState = data;
      if (!data.hosted) event.source.postMessage({ type: "compass-deck-host" }, "*");
    });
    renderDeck();
  });
  function frameOf(position) {
    var frames = Array.prototype.slice.call(document.querySelectorAll(".stage iframe"));
    for (var k = 0; k < frames.length; k++) {
      var at = /\/r\/[^\/]+\/([0-9]+)\//.exec(frames[k].getAttribute("src") || "");
      if (at && Number(at[1]) === position) return frames[k];
    }
    return null;
  }
  function moveTour(data) {
    if (typeof data.document !== "number") return;
    var frame = frameOf(data.document);
    if (!frame) return;
    var section = frame.closest ? frame.closest("[role=tabpanel]") : null;
    if (section) show(section.getAttribute("data-document"));
    tellPage(frame, { type: "compass-tour-at", order: data.order });
  }
  if (deckNav) {
    Array.prototype.forEach.call(deckNav.querySelectorAll("[data-deck]"), function (button) {
      button.addEventListener("click", function () {
        var frame = shownFrame();
        if (frame && frame.contentWindow) {
          frame.contentWindow.postMessage({ type: "compass-deck-command", command: button.getAttribute("data-deck") }, "*");
        }
      });
    });
  }
  tabs.forEach(function (tab, at) {
    tab.addEventListener("click", function () { show(tab.getAttribute("data-document")); });
    tab.addEventListener("keydown", function (event) {
      var to = event.key === "ArrowRight" ? at + 1 : event.key === "ArrowLeft" ? at - 1 : null;
      if (to === null) return;
      to = (to + tabs.length) % tabs.length;
      show(tabs[to].getAttribute("data-document"));
      tabs[to].focus();
      event.preventDefault();
    });
  });
  function post(tail, body) {
    return fetch(base + "/" + tail, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
      referrerPolicy: "no-referrer"
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (answer) {
        return { status: response.status, answer: answer };
      });
    });
  }
  var doneButton = document.querySelector('[data-action=done]');
  var doneNote = document.querySelector('.done-note');
  function finish() {
    doneButton.disabled = true;
    post("done", {}).then(function (result) {
      if (result.status === 200 || result.status === 410) { reviewClosed(); return; }
      doneButton.disabled = false;
      var why = result.answer && typeof result.answer.error === "string" ? result.answer.error : "";
      doneNote.textContent = result.status === 409 && /open question/.test(why) ? why
        : result.status === 409
        ? "Compass is still working on your send. Finish review is ready when Compass is done."
        : "Not finished. Run compass review --serve.";
      syncQuestions();
    }).catch(function () {
      doneButton.disabled = false;
      doneNote.textContent = "Not finished. Run compass review --serve.";
    });
  }
  var banner = document.querySelector(".review-state");
  var band = document.querySelector(".review-band");
  var bandOn = !!band;
  var bandStyled = !!band;
  var pollDelay = 3000;
  var lastBar = null;
  var movable = false;
  // Each look at the bar belongs to one generation; starting a new one (watchSoon) drops the
  // looks of the older one, so one chain of looks runs at a time.
  var pollGeneration = 0;
  // A look is scheduled or running (`looking`), or was put off while the tab was hidden (`paused`).
  var looking = false;
  var paused = false;
  function lookAfter(delay) {
    if (document.hidden) { paused = true; return; }
    var generation = pollGeneration;
    looking = true;
    setTimeout(function () { if (generation === pollGeneration) watch(); }, delay);
  }
  function pollAgain() {
    if (!pushed()) lookAgain();
  }
  // A read of the bar that failed is tried again, further apart each time.
  function lookAgain() {
    lookAfter(pollDelay);
    pollDelay = Math.min(pollDelay * 2, 30000);
  }
  function unescapeText(text) {
    return text.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
      .replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
  }
  function readBanner(text) {
    var found = /<p class="review-state"([^>]*)>([\s\S]*?)<\/p>/.exec(text);
    if (!found) return null;
    var state = /data-state="([^"]*)"/.exec(found[1]);
    var next = /data-next="([^"]*)"/.exec(found[1]);
    return {
      state: state ? state[1] : "",
      next: next ? unescapeText(next[1]) : "",
      text: unescapeText(found[2].replace(/<a[\s\S]*$/, "").trim())
    };
  }
  function showBanner(seen) {
    if (!banner) return;
    banner.setAttribute("data-state", seen.state);
    if (seen.next) banner.setAttribute("data-next", seen.next); else banner.removeAttribute("data-next");
    banner.textContent = seen.text;
    banner.setAttribute("title", seen.text);
    if (seen.next && document.createElement) {
      var link = document.createElement("a");
      link.setAttribute("href", seen.next);
      link.textContent = seen.state === "handed_off" ? "Open it" : "Open the next version";
      banner.appendChild(document.createTextNode(" "));
      banner.appendChild(link);
    }
  }
  function syncBand(seen) {
    var works = seen.state === "working" || seen.state === "preparing";
    if (works && !bandOn) {
      if (!bandStyled && document.createElement && document.head && document.head.appendChild) {
        var sheet = document.createElement("style");
        sheet.textContent = "\n.review-band { position: fixed; top: 0; left: 0; right: 0; height: 5px; overflow: hidden; z-index: 10;\n  pointer-events: none; background-color: #3a66c4; background-color: color-mix(in srgb, #3a66c4 30%, transparent);\n  background-image: linear-gradient(90deg, transparent 0, #3a66c4 35%, #9dc0ff 50%, #3a66c4 65%, transparent 100%);\n  background-size: 40% 100%; background-repeat: no-repeat; background-position: 50% 0;\n  box-shadow: 0 0 12px #6c9bff; animation: review-sweep 1.8s ease-in-out 3; }\n.review-band span { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0);\n  white-space: nowrap; }\n@keyframes review-sweep { from { background-position: -100% 0; } to { background-position: 200% 0; } }\n@media (prefers-reduced-motion: reduce) {\n  .review-band, .review-state[data-state=working]::before, .review-state[data-state=preparing]::before,\n  .review-state[data-state=acting]::before {\n    animation: none; }\n}\n";
        document.head.appendChild(sheet);
        bandStyled = true;
      }
      if (!band && document.createElement) {
        band = document.createElement("div");
        band.setAttribute("class", "review-band");
        band.setAttribute("role", "status");
        var words = document.createElement("span");
        words.textContent = "Compass is working";
        band.appendChild(words);
      }
      if (band && document.body.insertBefore) {
        document.body.insertBefore(band, document.body.firstChild);
        bandOn = true;
      }
    } else if (!works && bandOn) {
      if (band.remove) band.remove(); else band.hidden = true;
      bandOn = false;
    }
  }
  // After an answer Compass usually starts work at once, so the bar looks again within a second
  // and then at the first interval.
  // A service that pushes tells of that work itself.
  function watchSoon() {
    if (pushed()) return;
    pollDelay = 3000;
    pollGeneration += 1;
    lookAfter(1000);
  }
  function moveTo(next) {
    if (/^\/r\/[^\/]+\/[^\/]+$/.test(next)) location.href = next;
  }
  var waitingList = document.querySelector(".waiting-on-you");
  // A bar that carries the mark of its review (`data-at`) hears of every change from its `live`
  // request, so it looks on no timer.
  function pushed() {
    return Boolean(waitingList && waitingList.getAttribute && waitingList.getAttribute("data-at"));
  }
  // The review of the page, when it waits, counts in the tab title beside the listed ones.
  var own = waitingList && waitingList.getAttribute && waitingList.getAttribute("data-own") ? 1 : 0;
  // The list of other reviews waiting on the human and the tab title's count come from each new
  // copy of the bar.
  function showWaiting(text) {
    var found = /<nav class="waiting-on-you" data-count="(\d+)"([^>]*)>([\s\S]*?)<\/nav>/.exec(text);
    if (!found || !waitingList) return;
    own = / data-own="/.test(found[2]) ? 1 : 0;
    // A pushed bar keeps its list, with what it was asked to show, by difference.
    if (!pushed()) {
      waitingList.innerHTML = found[3];
      waitingList.setAttribute("data-count", found[1]);
      waitingList.hidden = found[1] === "0";
      bindMore();
    }
    var title = /<title>([\s\S]*?)<\/title>/.exec(text);
    if (title) document.title = unescapeText(title[1]);
  }
  // The list holds the newest of the reviews waiting: `20`, or as many as the
  // human has asked to see (`asked`).
  var asked = 0;
  // The bar holds no token but its own: a link to another review goes through the bar's `go` route.
  function goTo(review) { return base + "?go=" + encodeURIComponent(review) + "#first-question"; }
  function waitingItems() {
    var list = waitingList.getElementsByTagName("ul")[0];
    if (!list) {
      waitingList.appendChild(document.createElement("p"));
      list = document.createElement("ul");
      waitingList.appendChild(list);
    }
    return list;
  }
  function dropWaiting(list, review) {
    var address = goTo(review);
    var links = list.getElementsByTagName("a");
    for (var k = links.length - 1; k >= 0; k--) {
      if (links[k].getAttribute("href") === address) list.removeChild(links[k].parentNode);
    }
  }
  function waitingItem(entry) {
    var item = document.createElement("li");
    var link = document.createElement("a");
    link.setAttribute("href", goTo(entry[0]));
    link.textContent = entry[1];
    item.appendChild(link);
    return item;
  }
  function bindMore() {
    var button = waitingList && waitingList.getElementsByTagName && waitingList.getElementsByTagName("button")[0];
    if (button) button.onclick = showMore;
    return button;
  }
  function showCount(count) {
    var shown = waitingItems().getElementsByTagName("a").length;
    waitingList.getElementsByTagName("p")[0].textContent = "Waiting on you (" + count + ")";
    var button = bindMore();
    if (!button && count > shown) {
      button = document.createElement("button");
      button.setAttribute("type", "button");
      button.textContent = "Show more";
      button.onclick = showMore;
      waitingList.appendChild(button);
    }
    if (button) button.hidden = count <= shown;
    waitingList.setAttribute("data-count", String(count));
    waitingList.hidden = count === 0;
    var title = String(document.title || "").replace(/^\(\d+ waiting\) /, "");
    var waits = count + own;
    document.title = waits ? "(" + waits + " waiting) " + title : title;
  }
  function showMore() {
    var from = waitingItems().getElementsByTagName("a").length;
    fetch(base + "/waiting?after=" + from, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      return response.json();
    }).then(function (more) {
      var list = waitingItems();
      more.items.forEach(function (entry) {
        dropWaiting(list, entry[0]);
        list.appendChild(waitingItem(entry));
      });
      asked = list.getElementsByTagName("a").length;
      showCount(more.count);
    }).catch(function () {});
  }
  bindMore();
  // The reviews waiting on the human change by difference: `news` adds and removes links, newest
  // first, and says how many there are.
  scope.compassWaiting = function (news) {
    if (!waitingList || !document.createElement) return;
    var list = waitingItems();
    if (news.reset) { list.textContent = ""; asked = 0; }
    (news.remove || []).forEach(function (review) { dropWaiting(list, review); });
    (news.add || []).slice().reverse().forEach(function (entry) {
      dropWaiting(list, entry[0]);
      list.insertBefore(waitingItem(entry), list.firstChild);
    });
    var links = list.getElementsByTagName("a");
    for (var k = links.length - 1; k >= Math.max(20, asked); k--) {
      list.removeChild(links[k].parentNode);
    }
    showCount(typeof news.count === "number" ? news.count : list.getElementsByTagName("a").length);
  };
  // The service's word that this review changed (`live`): read the bar once, or on the tab's
  // return.
  scope.compassChanged = function () {
    pollDelay = 3000;
    pollGeneration += 1;
    lookAfter(0);
  };
  if (document.addEventListener) document.addEventListener("visibilitychange", function () {
    if (document.hidden) {
      if (looking) { pollGeneration += 1; looking = false; paused = true; }
      return;
    }
    if (paused) { paused = false; pollDelay = 3000; pollGeneration += 1; lookAfter(0); }
  });
  function watch() {
    var generation = pollGeneration;
    fetch(base, { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      if (response.status >= 500) throw new Error("not served");
      return response.text();
    }).then(function (text) {
      if (generation !== pollGeneration) return;
      showWaiting(text);
      if (/<body[^>]*data-finished/.test(text) && !document.body.hasAttribute("data-finished")) { reviewClosed(); return; }
      if (lastBar !== null && text !== lastBar) pollDelay = 3000;
      lastBar = text;
      var seen = readBanner(text);
      looking = false;
      if (!seen) { pollAgain(); return; }
      var tag = /<button[^>]*data-action=.done.[^>]*>/.exec(text);
      if (tag && !/\bdisabled\b/.test(tag[0]) && doneButton.disabled && !closed && totalOpen() === 0) {
        doneButton.disabled = false;
        doneNote.textContent = "";
      }
      showBanner(seen);
      syncBand(seen);
      if (seen.state === "ready" && seen.next && movable) { moveTo(seen.next); return; }
      if (seen.state === "closed" || seen.state === "ready") return;
      if (seen.state === "working" || seen.state === "preparing") movable = true;
      pollAgain();
    }).catch(function () { if (generation === pollGeneration) lookAgain(); });
  }
  function failure(i, verdict, result) {
    var status = result ? result.status : 0;
    var why = result && result.answer && result.answer.error ? String(result.answer.error).replace(/[.\s]+$/, "") : "";
    if (status === 409 && /already holds/.test(why)) {
      markSent(i, verdict);
      say(i, words[verdict] + ". Already sent to Compass.", "sent", verdict);
    } else if (status === 409) say(i, "Not sent: " + (why || "Compass already has this answer") + ".", "failed");
    else if (status === 410) {
      closed = true;
      var banner = document.querySelector(".review-state");
      if (banner) {
        banner.setAttribute("data-state", "closed");
        banner.textContent = "Review finished: closed, read-only";
      }
      ["approved", "changes"].forEach(function (word) { answerButton(i, word).disabled = true; });
      say(i, "Not sent: this review is closed.", "failed");
    }
    else if (status === 503) say(i, "Not sent: Compass could not save it just now. Try again.", "failed");
    else if (status === 400 || status === 404) say(i, "Not sent: " + (why || "Compass refused it") + ".", "failed");
    else say(i, "Not sent: could not reach Compass. Run compass review --serve.", "failed");
  }
  function answer(i, verdict) {
    if (sent[i] === verdict) {
      say(i, words[verdict] + ". Already sent to Compass.", "sent", verdict);
      return;
    }
    var box = panel(i).querySelector("textarea");
    var note = box.value;
    if (verdict === "changes" && !note.trim()) {
      say(i, "Say what should change, then choose Needs changes.", "failed");
      box.focus();
      return;
    }
    say(i, "Sending...", "sending");
    busy(i, true);
    post("verdict", { document: Number(i), verdict: verdict, note: note }).then(function (result) {
      busy(i, false);
      if (result.status !== 200) return failure(i, verdict, result);
      [Number(i)].concat((result.answer && result.answer.documents) || []).forEach(function (at) {
        if (!panel(at)) return;
        markSent(at, verdict);
        say(at, words[verdict] + ". Sent to Compass.", "sent", verdict);
      });
      showBanner({ state: "saved", next: "", text: "Answer saved. Waiting for Compass to take it." });
      tellFrames({ type: "compass-answered", verdict: verdict });
      watchSoon();
    }, function () { busy(i, false); failure(i, verdict, null); }).catch(function () {
      busy(i, false);
      say(i, words[verdict] + ". Sent to Compass.", "sent", verdict);
    });
  }
  function open(i) {
    post("open", { document: Number(i) }).then(function (result) {
      var answer = result.answer || {};
      var why = answer.error ? String(answer.error).replace(/[.\s]+$/, "") : "";
      if (answer.type === "blocked") aside(i, "Not opened: " + (why || "launches are off in this service") + ".");
      else if (result.status === 200) aside(i, "Opened in " + (answer.editor || "your Markdown editor") + ".");
      else aside(i, "Could not open the editor" + (why ? ": " + why : "") + ".");
    }).catch(function () { aside(i, "Could not open the editor: the service did not answer."); });
  }
  var records = {};
  var working = {};
  function recordArea(i) { return panel(i).querySelector(".editor"); }
  function recordBox(i) { return panel(i).querySelector(".editor textarea"); }

  var PREVIEW_LIMIT = 200000;
  var LINE_LIMIT = 4000;
  var PREVIEW_PAUSE_MS = 150;
  var TABLE_COLUMNS = 40;
  var TABLE_ROWS = 1000;
  var PUNCTUATION = "\\`*_{}[]()#+-.!|~<>&\"'";
  var ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  var HEADING = /^\s{0,3}(#{1,6})\s+(.*)$/;
  var FENCE = /^\s{0,3}(`{3,}|~{3,})/;
  var QUOTE = /^\s{0,3}>/;
  var QUOTE_MARK = /^\s{0,3}>\s?/;
  function esc(text) {
    return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function isWord(ch) { return ch !== "" && /[A-Za-z0-9]/.test(ch); }
  function linkAddress(raw) {
    var first = raw.trim().split(/\s/)[0];
    return /^(https?:\/\/|mailto:)\S+$/i.test(first) || /^#\S*$/.test(first) ? first : "";
  }
  function inline(text, depth, noLinks) {
    if (text.length > LINE_LIMIT || depth > 3) return esc(text);
    var out = "";
    var run = "";
    var i = 0;
    var n = text.length;
    var gone = {};
    function put(html) {
      if (run) { out += esc(run); run = ""; }
      out += html;
    }
    function find(needle, from) {
      if (gone[needle]) return -1;
      var at = text.indexOf(needle, from);
      if (at < 0) gone[needle] = true;
      return at;
    }
    function linkAt(start) {
      var close = find("]", start + 1);
      if (close < 0 || text.charAt(close + 1) !== "(") return null;
      var end = find(")", close + 2);
      if (end < 0) return null;
      return { label: text.slice(start + 1, close), url: text.slice(close + 2, end), end: end + 1 };
    }
    while (i < n) {
      var c = text.charAt(i);
      var next = text.charAt(i + 1);
      var found;
      if (c === "\\" && next !== "" && PUNCTUATION.indexOf(next) >= 0) { run += next; i += 2; continue; }
      if (c === "`") {
        var k = 1;
        while (text.charAt(i + k) === "`") k++;
        var ticks = text.slice(i, i + k);
        var stop = find(ticks, i + k);
        if (stop > i + k) { put("<code>" + esc(text.slice(i + k, stop).trim()) + "</code>"); i = stop + k; continue; }
        run += ticks;
        i += k;
        continue;
      }
      if (c === "!" && next === "[") {
        found = linkAt(i + 1);
        if (found) { put('<span class="image">' + esc("[image: " + found.label + "]") + "</span>"); i = found.end; continue; }
      }
      if (c === "[") {
        if (next === "[") {
          var shut = find("]]", i + 2);
          if (shut > 0) { put('<span class="wikilink">' + esc(text.slice(i, shut + 2)) + "</span>"); i = shut + 2; continue; }
        }
        found = noLinks ? null : linkAt(i);
        if (found) {
          var label = inline(found.label, depth + 1, true) || esc(found.url);
          var address = linkAddress(found.url);
          put(address ? '<a href="' + esc(address) + '" rel="noopener noreferrer" target="_blank">' + label + "</a>" : label);
          i = found.end;
          continue;
        }
      }
      if (c === "*" || c === "_" || c === "~") {
        var mark = c + c;
        var intraword = c === "_" && isWord(text.charAt(i - 1));
        if (next === c) {
          var shutTwo = intraword ? -1 : find(mark, i + 2);
          if (shutTwo > i + 2) {
            var tag = c === "~" ? "del" : "strong";
            put("<" + tag + ">" + inline(text.slice(i + 2, shutTwo), depth + 1, noLinks) + "</" + tag + ">");
            i = shutTwo + 2;
            continue;
          }
        } else if (c !== "~" && !intraword && !/\s/.test(next)) {
          var shutOne = find(c, i + 1);
          if (shutOne > i + 1 && !/\s/.test(text.charAt(shutOne - 1)) && !(c === "_" && isWord(text.charAt(shutOne + 1)))) {
            put("<em>" + inline(text.slice(i + 1, shutOne), depth + 1, noLinks) + "</em>");
            i = shutOne + 1;
            continue;
          }
        }
      }
      run += c;
      i++;
    }
    put("");
    return out;
  }
  function cellsOf(line) {
    var s = line.trim().replace(/\\\|/g, "\u0001");
    if (s.charAt(0) === "|") s = s.slice(1);
    if (s.charAt(s.length - 1) === "|") s = s.slice(0, -1);
    return s.split("|").map(function (cell) { return cell.replace(/\u0001/g, "|").trim(); });
  }
  function isSeparator(line) {
    if (line.indexOf("-") < 0) return false;
    return cellsOf(line).every(function (cell) { return /^:?-+:?$/.test(cell); });
  }
  function tableAt(lines, p) {
    return p + 1 < lines.length && lines[p].indexOf("|") >= 0 && isSeparator(lines[p + 1]) &&
      cellsOf(lines[p]).length === cellsOf(lines[p + 1]).length;
  }
  function isRule(line) {
    var s = line.replace(/\s+/g, "");
    return s.length >= 3 && /^([-*_])\1+$/.test(s);
  }
  function startsBlock(line, depth) {
    return FENCE.test(line) || HEADING.test(line) || isRule(line) || (depth < 5 && QUOTE.test(line)) || ITEM.test(line);
  }
  function nest(items, k, base, level) {
    var ordered = items[k].ordered;
    var tag = ordered ? "ol" : "ul";
    var html = "<" + tag + ">";
    while (k < items.length && items[k].indent >= base && !(items[k].indent === base && items[k].ordered !== ordered)) {
      var item = items[k];
      var li = "<li>" + inline(item.text, 0, false);
      k++;
      if (level < 6 && k < items.length && items[k].indent > item.indent) {
        var inner = nest(items, k, items[k].indent, level + 1);
        li += inner.html;
        k = inner.next;
      }
      html += li + "</li>";
    }
    return { html: html + "</" + tag + ">", next: k };
  }
  function listAt(lines, p, depth) {
    var items = [];
    var n = lines.length;
    while (p < n) {
      var m = ITEM.exec(lines[p]);
      if (m) {
        items.push({ indent: m[1].replace(/\t/g, "    ").length, ordered: /\d/.test(m[2].charAt(0)), text: m[3] });
        p++;
      } else if (lines[p].trim() && items.length && !startsBlock(lines[p], depth)) {
        items[items.length - 1].text += " " + lines[p].trim();
        p++;
      } else if (!lines[p].trim()) {
        var q = p;
        while (q < n && !lines[q].trim()) q++;
        if (q < n && ITEM.test(lines[q])) p = q; else break;
      } else break;
    }
    var html = "";
    var k = 0;
    while (k < items.length) {
      var part = nest(items, k, items[k].indent, 0);
      html += part.html;
      k = part.next;
    }
    return { html: html, next: p };
  }
  function blocks(lines, depth) {
    var out = "";
    var p = 0;
    var n = lines.length;
    while (p < n) {
      var line = lines[p];
      if (!line.trim()) { p++; continue; }
      var fence = FENCE.exec(line);
      if (fence) {
        var code = [];
        var mark = fence[1];
        p++;
        while (p < n) {
          var shut = lines[p].trim();
          if (shut.length >= mark.length && shut.charAt(0) === mark.charAt(0) && shut.split(mark.charAt(0)).join("") === "") break;
          code.push(lines[p]);
          p++;
        }
        p++;
        out += "<pre><code>" + esc(code.join("\n")) + "</code></pre>";
        continue;
      }
      var heading = HEADING.exec(line);
      if (heading) {
        var title = heading[2].trim();
        var cut = title.length;
        while (cut > 0 && title.charAt(cut - 1) === "#") cut--;
        if (cut < title.length && (cut === 0 || /\s/.test(title.charAt(cut - 1)))) title = title.slice(0, cut).trim();
        out += "<h" + heading[1].length + ">" + inline(title, 0, false) + "</h" + heading[1].length + ">";
        p++;
        continue;
      }
      if (isRule(line)) { out += "<hr>"; p++; continue; }
      if (depth < 5 && QUOTE.test(line)) {
        var inner = [];
        while (p < n && QUOTE.test(lines[p])) { inner.push(lines[p].replace(QUOTE_MARK, "")); p++; }
        var callout = /^\[!([A-Za-z-]+)\][+-]?\s*(.*)$/.exec(inner[0]);
        if (callout) {
          out += '<div class="callout"><p class="callout-title"><strong>' + esc(callout[1]) + "</strong>" +
            (callout[2] ? " " + inline(callout[2], 0, false) : "") + "</p>" + blocks(inner.slice(1), depth + 1) + "</div>";
        } else {
          out += "<blockquote>" + blocks(inner, depth + 1) + "</blockquote>";
        }
        continue;
      }
      if (ITEM.test(line)) {
        var list = listAt(lines, p, depth);
        out += list.html;
        p = list.next;
        continue;
      }
      if (tableAt(lines, p)) {
        var head = cellsOf(line).slice(0, TABLE_COLUMNS);
        var rows = "";
        var shownRows = 0;
        var skipped = 0;
        p += 2;
        while (p < n && lines[p].trim() && lines[p].indexOf("|") >= 0) {
          if (shownRows < TABLE_ROWS) {
            var cells = cellsOf(lines[p]);
            rows += "<tr>";
            for (var c = 0; c < head.length; c++) rows += "<td>" + inline(cells[c] || "", 1, false) + "</td>";
            rows += "</tr>";
            shownRows++;
          } else skipped++;
          p++;
        }
        out += "<table><thead><tr>" + head.map(function (cell) { return "<th>" + inline(cell, 1, false) + "</th>"; }).join("") +
          "</tr></thead><tbody>" + rows + "</tbody></table>" +
          (skipped ? '<p class="preview-note">' + skipped + " more table rows are not shown in the preview.</p>" : "");
        continue;
      }
      var para = [line];
      p++;
      while (p < n && lines[p].trim() && !startsBlock(lines[p], depth) && !tableAt(lines, p)) { para.push(lines[p]); p++; }
      out += "<p>" + para.map(function (text) { return inline(text, 0, false); }).join("<br>") + "</p>";
    }
    return out;
  }
  function renderPreview(source) {
    var text = String(source);
    var notes = [];
    if (text.length > PREVIEW_LIMIT) {
      notes.push("The preview shows the first " + PREVIEW_LIMIT + " of " + text.length + " characters.");
      text = text.slice(0, PREVIEW_LIMIT);
    }
    var lines = text.replace(/^\ufeff/, "").split(/\r\n|\r|\n/);
    var longLine = false;
    lines = lines.map(function (line) {
      if (line.length <= LINE_LIMIT) return line;
      longLine = true;
      return line.slice(0, LINE_LIMIT);
    });
    if (longLine) notes.push("Lines longer than " + LINE_LIMIT + " characters are cut in the preview.");
    var html = notes.length ? '<p class="preview-note">' + esc(notes.join(" ")) + "</p>" : "";
    if (lines.length && lines[0].trim() === "---") {
      var end = 1;
      while (end < lines.length && lines[end].trim() !== "---" && lines[end].trim() !== "...") end++;
      if (end < lines.length) {
        html += "<details><summary>Frontmatter</summary><pre>" + esc(lines.slice(1, end).join("\n")) + "</pre></details>";
        lines = lines.slice(end + 1);
      }
    }
    return html + blocks(lines, 0);
  }
  var previewTimers = {};
  function previewArea(i) { return panel(i).querySelector(".editor-preview"); }
  function drawPreview(i) {
    var view = previewArea(i);
    var box = recordBox(i);
    if (!view || !box) return;
    try { view.innerHTML = renderPreview(box.value); }
    catch (failure) { view.textContent = "The preview could not be drawn. Your text is unchanged."; }
  }
  function schedulePreview(i) {
    if (!previewArea(i) || typeof setTimeout !== "function") return;
    if (typeof clearTimeout === "function") clearTimeout(previewTimers[i]);
    previewTimers[i] = setTimeout(function () { drawPreview(i); }, PREVIEW_PAUSE_MS);
  }
  tabs.forEach(function (tab) {
    var box = recordBox(tab.getAttribute("data-document"));
    if (box && box.addEventListener) box.addEventListener("input", function () { schedulePreview(tab.getAttribute("data-document")); });
  });

  function recordSay(i, text, phase) {
    var line = panel(i).querySelector(".editor-state");
    if (!line) return;
    line.textContent = text;
    if (phase) line.setAttribute("data-phase", phase); else line.removeAttribute("data-phase");
  }
  function recordShown(i, on) {
    var area = recordArea(i);
    if (area) area.hidden = !on;
    if (on) panel(i).setAttribute("data-editing", ""); else panel(i).removeAttribute("data-editing");
    if (on) drawPreview(i);
  }
  function recordBusy(i, on) {
    working[i] = on;
    ["save-record", "reload-record"].forEach(function (name) {
      var button = panel(i).querySelector("[data-action=" + name + "]");
      if (button) button.disabled = on;
    });
  }
  function recordWhy(result) {
    var answer = result && result.answer;
    return answer && answer.error ? String(answer.error).replace(/[.\s]+$/, "") : "";
  }
  function splitLines(text) {
    var out = [];
    var pattern = /([^\r\n]*)(\r\n|\n|\r|$)/g;
    var found;
    while ((found = pattern.exec(text)) !== null && found[0] !== "") {
      out.push({ text: found[1], eol: found[2] });
      if (found[2] === "") break;
    }
    return out;
  }
  function dominantEol(lines) {
    var counts = {};
    var best = "\n";
    var top = 0;
    lines.forEach(function (line) {
      if (!line.eol) return;
      counts[line.eol] = (counts[line.eol] || 0) + 1;
      if (counts[line.eol] > top) { top = counts[line.eol]; best = line.eol; }
    });
    return best;
  }
  function commonLines(left, right) {
    var rows = left.length + 1;
    var cols = right.length + 1;
    if (rows * cols > 1000000) return [];
    var table = [];
    for (var a = 0; a < rows; a++) table.push(new Array(cols).fill(0));
    for (var x = left.length - 1; x >= 0; x--) {
      for (var y = right.length - 1; y >= 0; y--) {
        table[x][y] = left[x].text === right[y].text ? table[x + 1][y + 1] + 1 : Math.max(table[x + 1][y], table[x][y + 1]);
      }
    }
    var pairs = [];
    var i = 0;
    var j = 0;
    while (i < left.length && j < right.length) {
      if (left[i].text === right[j].text) { pairs.push([i, j]); i++; j++; }
      else if (table[i + 1][j] >= table[i][j + 1]) i++;
      else j++;
    }
    return pairs;
  }
  function asShown(text) { return text.replace(/\r\n?/g, "\n"); }
  function sendable(held, shown) {
    var original = splitLines(held.original);
    var edited = splitLines(shown);
    var fallback = dominantEol(original);
    var head = 0;
    while (head < original.length && head < edited.length && original[head].text === edited[head].text) head++;
    var tailO = original.length;
    var tailE = edited.length;
    while (tailO > head && tailE > head && original[tailO - 1].text === edited[tailE - 1].text) { tailO--; tailE--; }
    var ends = new Array(edited.length);
    var k;
    for (k = 0; k < head; k++) ends[k] = original[k].eol;
    for (k = 0; k < edited.length - tailE; k++) ends[tailE + k] = original[tailO + k].eol;
    var middleO = original.slice(head, tailO);
    var middleE = edited.slice(head, tailE);
    var pairs = commonLines(middleO, middleE).concat([[middleO.length, middleE.length]]);
    var at = 0;
    var to = 0;
    pairs.forEach(function (pair) {
      for (var step = 0; to + step < pair[1]; step++) {
        if (at + step < pair[0]) ends[head + to + step] = middleO[at + step].eol;
      }
      if (pair[0] < middleO.length) ends[head + pair[1]] = middleO[pair[0]].eol;
      at = pair[0] + 1;
      to = pair[1] + 1;
    });
    return edited.map(function (line, n) {
      if (line.eol === "") return line.text;
      return line.text + (ends[n] ? ends[n] : fallback);
    }).join("");
  }
  function unsaved(i) {
    var held = records[i];
    var box = held ? recordBox(i) : null;
    return !!(box && box.value !== held.shown);
  }
  function anyUnsaved() {
    return tabs.some(function (tab) { return unsaved(tab.getAttribute("data-document")); });
  }
  scope.compassUnsaved = anyUnsaved;
  function reviewClosed() {
    syncBand({ state: "closed" });
    if (!anyUnsaved()) { location.reload(); return; }
    closed = true;
    tabs.forEach(function (tab) {
      var i = tab.getAttribute("data-document");
      var edit = panel(i).querySelector("[data-action=edit]");
      var save = panel(i).querySelector("[data-action=save-record]");
      if (edit) edit.disabled = true;
      if (save) save.disabled = true;
      if (unsaved(i)) recordSay(i, "The review is closed, so this text can no longer be saved. It is kept here: copy it if you need it.", "failed");
    });
  }
  function loadRecord(i) {
    if (working[i]) return;
    recordBusy(i, true);
    aside(i, "Loading the record...");
    fetch(base + "/record?document=" + encodeURIComponent(i), { cache: "no-store", referrerPolicy: "no-referrer" })
      .then(function (response) {
        return response.json().catch(function () { return {}; }).then(function (answer) {
          return { status: response.status, answer: answer };
        });
      }).then(function (result) {
        recordBusy(i, false);
        var answer = result.answer;
        if (result.status !== 200 || !answer || typeof answer.text !== "string" || typeof answer.hash !== "string") {
          aside(i, "Could not load the record" + (recordWhy(result) ? ": " + recordWhy(result) : "") + ".");
          return;
        }
        aside(i, "");
        var box = recordBox(i);
        box.value = answer.text;
        records[i] = { hash: answer.hash, shown: box.value, original: answer.text };
        recordShown(i, true);
        recordSay(i, "", "");
        box.focus();
      }).catch(function () { recordBusy(i, false); aside(i, "Could not load the record."); });
  }
  function editRecord(i) {
    if (closed || working[i]) return;
    var box = recordBox(i);
    if (unsaved(i)) {
      recordShown(i, true);
      recordSay(i, "Your unsaved text is back. Save it, or reload to take the record as it is now.", "");
      box.focus();
      return;
    }
    loadRecord(i);
  }
  function recordFailure(i, result) {
    var status = result ? result.status : 0;
    var why = recordWhy(result);
    if (status === 409 && /changed/.test(why)) {
      recordSay(i, "Not saved: the record changed since you opened it. Your text is kept here. " +
        "Choose Discard my text and reload to take the record as it is now.", "failed");
    } else if (status === 409) {
      recordSay(i, "Not saved: Compass is working on your send. Your text is kept here. Try again when it is done.", "failed");
    } else if (status === 410) {
      closed = true;
      reviewClosed();
      recordSay(i, "Not saved: this review is closed. Your text is kept here.", "failed");
    } else if (status === 400 || status === 404 || status === 413 || status === 422) {
      recordSay(i, "Not saved: " + (why || "Compass refused it") + ". Your text is kept here.", "failed");
    } else if (status === 503) {
      recordSay(i, "Not saved: Compass could not write the record just now. Your text is kept here. Try again.", "failed");
    } else {
      recordSay(i, "Not saved: could not reach Compass. Your text is kept here. Run compass review --serve.", "failed");
    }
  }
  function saveRecord(i) {
    var held = records[i];
    var box = recordBox(i);
    if (working[i]) return;
    if (!held) { recordSay(i, "Not saved: the record is not loaded.", "failed"); return; }
    if (!box.value.trim()) {
      recordSay(i, "Not saved: an empty text would empty the record.", "failed");
      return;
    }
    var shown = box.value;
    var text = sendable(held, shown);
    recordSay(i, "Saving...", "sending");
    recordBusy(i, true);
    post("record", { document: Number(i), text: text, base: held.hash }).then(function (result) {
      recordBusy(i, false);
      if (result.status === 200 && result.answer && typeof result.answer.hash === "string") {
        records[i] = { hash: result.answer.hash, shown: shown, original: text };
        recordSay(i, "Saved.", "saved");
        return;
      }
      recordFailure(i, result);
    }, function () { recordBusy(i, false); recordFailure(i, null); });
  }
  function reloadRecord(i) {
    if (working[i]) return;
    delete records[i];
    loadRecord(i);
  }
  var asWidgets = !!(widgets && widgets.fields("done") && widgets.fields("verdict"));
  var plainActions = { open: true, edit: true, "save-record": true, "reload-record": true, "close-record": true };
  Array.prototype.forEach.call(document.querySelectorAll("[data-action]"), function (button) {
    var i = button.getAttribute("data-document");
    var action = button.getAttribute("data-action");
    if (asWidgets && !plainActions[action]) return;
    button.addEventListener("click", function () {
      if (action === "done") finish();
      else if (action === "open") open(i);
      else if (action === "edit") editRecord(i);
      else if (action === "save-record") saveRecord(i);
      else if (action === "reload-record") reloadRecord(i);
      else if (action === "close-record") recordShown(i, false);
      else answer(i, action === "approve" ? "approved" : "changes");
    });
  });
  if (asWidgets) {
    widgets.create({ type: "done", id: "review" }, {
      doc: document, element: doneButton, save: function (record) { if (record.done) finish(); }
    }).draw(doneButton.parentNode);
    Array.prototype.forEach.call(document.querySelectorAll("[role=tabpanel]"), function (section) {
      var i = section.getAttribute("data-document");
      widgets.create({ type: "verdict", id: i }, {
        doc: document, element: section,
        save: function (record) { answer(i, record.choice === "approve" ? "approved" : "changes"); }
      }).draw(section);
    });
  }
  Array.prototype.forEach.call(document.querySelectorAll("[data-go=first-question]"), function (link) {
    link.addEventListener("click", function (event) {
      if (event.preventDefault) event.preventDefault();
      goToQuestion(link.getAttribute("data-document"));
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll(".open-questions[data-ids]"), function (line) {
    var section = line.closest ? line.closest("[role=tabpanel]") : null;
    var ids = [];
    try { ids = JSON.parse(line.getAttribute("data-ids")) || []; } catch (e) { ids = []; }
    if (section) openIds[section.getAttribute("data-document")] = ids;
  });
  land();
  heldByQuestions = totalOpen() > 0 && !!doneButton && doneButton.disabled &&
    !(banner && (banner.getAttribute("data-state") === "working" || banner.getAttribute("data-state") === "preparing"));
  var typesElement = document.querySelector("[data-widget-types]");
  if (widgets && typesElement) typesElement.setAttribute("data-widget-types", widgets.types().join(" "));
  var startState = banner ? banner.getAttribute("data-state") : null;
  if (startState === "working" || startState === "preparing" ||
      (doneButton.disabled && !document.body.hasAttribute("data-finished"))) {
    movable = startState === "preparing" || startState === "working";
    watch();
  } else if (startState !== null && startState !== "closed" && startState !== "ready") {
    pollAgain();
  }
  show(tabs.length ? tabs[0].getAttribute("data-document") : 0);
})();


(function () {
  if (typeof fetch !== "function" || typeof location === "undefined") return;
  var scope = typeof window !== "undefined" ? window : {};
  var base = location.pathname.replace(/\/+$/, "");
  var letters = "abcdefghijklmnopqrstuvwxyz0123456789";
  // A reload keeps the page's id, so a move queued for the page reaches it: the id is set down
  // when the page is left, and the page that loads at this address in the same tab takes it.
  var slot = "compass-page:" + base;
  var id = "";
  try { id = sessionStorage.getItem(slot) || ""; sessionStorage.removeItem(slot); } catch (error) {}
  while (id.length < 20) id += letters.charAt(Math.floor(Math.random() * letters.length));
  if (scope.addEventListener) scope.addEventListener("pagehide", function () {
    try { sessionStorage.setItem(slot, id); } catch (error) {}
  });
  var notice = null;
  function offer(address) {
    if (!document.createElement || !document.body) return;
    if (!notice) {
      notice = document.createElement("p");
      notice.setAttribute("class", "review-waiting");
      notice.setAttribute("role", "status");
      notice.appendChild(document.createTextNode("A new review is waiting "));
      var link = document.createElement("a");
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener");
      link.textContent = "Open it";
      notice.appendChild(link);
      document.body.insertBefore(notice, document.body.firstChild);
    }
    notice.getElementsByTagName("a")[0].setAttribute("href", address);
  }
  var nav = document.querySelector ? document.querySelector(".waiting-on-you") : null;
  // The bar was drawn at version `data-seen` of the waiting list with `data-at` as its review's
  // mark; the answer is news when either differs.
  function address() {
    var query = base + "/live?page=" + id;
    var seen = nav && nav.getAttribute && nav.getAttribute("data-seen");
    var at = nav && nav.getAttribute && nav.getAttribute("data-at");
    if (seen) query += "&seen=" + seen;
    if (at) query += "&at=" + at;
    return query;
  }
  // A request that failed is sent again, in a hidden tab too, further apart each time, and at once
  // when the tab comes into view. `waiting` is the timer of that next try.
  var retry = 1000;
  var waiting = 0;
  function sendAgain() {
    waiting = 0;
    live();
  }
  if (document.addEventListener) document.addEventListener("visibilitychange", function () {
    if (!document.hidden && waiting) { clearTimeout(waiting); sendAgain(); }
  });
  function live() {
    var asked = Date.now();
    fetch(address(), { cache: "no-store", referrerPolicy: "no-referrer" }).then(function (response) {
      if (!response.ok) throw new Error("refused");
      return response.json();
    }).then(function (answer) {
      retry = 1000;
      var move = answer && answer.move;
      if (typeof move === "string" && /^\/r\/[^\/]+\/[^\/]+$/.test(move)) {
        if (typeof scope.compassUnsaved === "function" && scope.compassUnsaved()) offer(move);
        else { location.replace(move); return; }
      }
      if (answer && answer.changed && nav) {
        nav.setAttribute("data-at", answer.changed);
        if (typeof scope.compassChanged === "function") scope.compassChanged();
      }
      if (answer && answer.waiting && nav) {
        nav.setAttribute("data-seen", String(answer.waiting.seen));
        if (typeof scope.compassWaiting === "function") scope.compassWaiting(answer.waiting);
      }
      if (Date.now() - asked < 250) setTimeout(live, 250); else live();
    }).catch(function () {
      waiting = setTimeout(sendAgain, retry);
      retry = Math.min(retry * 2, 30000);
    });
  }
  live();
})();
