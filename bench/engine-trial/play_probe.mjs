// Drives the installed Edge or Chrome through Playwright and measures one animation page.
//
//   node play_probe.mjs --work <folder> --check <page.html>
//       load the page headless, wait for the animation to register, print {registered, errors}
//   node play_probe.mjs --work <folder> --shots <page.html> --out <prefix>
//       play the page and write <prefix>-first.png, <prefix>-mid.png and <prefix>-last.png of the animation
//   node play_probe.mjs --work <folder> --page <page.html> --host file|served --content <id>
//                       [--served <page.served.html>] [--seconds <animation length>] [--out <file.json>]
//       measure the page in one host and print the result as JSON
//
// Measured per host: whether it opens, the network requests it makes, whether it plays, replays
// and pauses, the seconds to the first frame, and whether reduced motion leaves the last step
// still. The served host also runs the note check: a note drawn on the card saves with the
// card's id and its mark stays inside the card through a replay and a resize; a note placed on a
// moving element is recorded apart. The browser is Edge or Chrome because Playwright's own
// Chromium has no H.264 decoder for the video baseline. Ports 8770 to 8969 are never used.
import { createRequire } from "node:module";
import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { pathToFileURL } from "node:url";

const args = Object.fromEntries(process.argv.slice(2).reduce((pairs, value, index, all) =>
  value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1] && !all[index + 1].startsWith("--") ? all[index + 1] : "true"]] : pairs, []));
if (!args.work || !(args.check || args.page || args.shots)) {
  console.error("usage: node play_probe.mjs --work <folder> (--check <page> | --page <page> --host file|served --content <id>)");
  process.exit(2);
}
const { chromium } = createRequire(path.join(path.resolve(args.work), "package.json"))("playwright-core");
// A PNG of a dark empty frame this size is under 4 KB; a drawn frame is larger.
const BLANK_PNG_BYTES = 4000;
const REGISTER_WAIT_MS = 20000;
const FORBIDDEN_PORTS = [8770, 8969];

async function launch() {
  for (const channel of ["msedge", "chrome"]) {
    try { return await chromium.launch({ channel, headless: true }); } catch (error) { /* try the next browser */ }
  }
  throw new Error("neither Edge nor Chrome could be started");
}

async function waitRegistered(page) {
  try {
    await page.waitForFunction(() => window.__motion && (window.__motion.registered || window.__motion.errors.length), null, { timeout: REGISTER_WAIT_MS });
  } catch (error) { /* the state read below says what happened */ }
  try { await page.waitForFunction(() => window.__motion && (window.__motion.firstFrameAt !== null || !window.__motion.registered), null, { timeout: 3000 }); } catch (error) { /* no first frame */ }
  return page.evaluate(() => window.__motion ? { registered: window.__motion.registered, errors: window.__motion.errors.slice(), firstFrameAt: window.__motion.firstFrameAt } : { registered: false, errors: ["the page runtime did not load"], firstFrameAt: null });
}

async function shoot(page) {
  const box = await page.locator("#compass-motion-root").boundingBox();
  return page.screenshot({ clip: box, animations: "allow" });
}

const same = (a, b) => Buffer.compare(a, b) === 0;

// Polls the animation every 150 ms for up to 4 s and returns the first screenshot that differs from
// `base`, or null when the picture never changes (a step may hold still for a second before it moves).
async function waitForChange(page, base, limitMs = 4000) {
  const started = Date.now();
  while (Date.now() - started < limitMs) {
    await page.waitForTimeout(150);
    const current = await shoot(page);
    if (!same(base, current)) return current;
  }
  return null;
}

// Waits until two screenshots 700 ms apart are the same: the animation has reached its last step.
// Returns the settled screenshot and the seconds it took, or null when it never settles in 25 s.
async function settle(page, limitMs = 25000) {
  const started = Date.now();
  let previous = await shoot(page);
  while (Date.now() - started < limitMs) {
    await page.waitForTimeout(700);
    const current = await shoot(page);
    if (same(previous, current)) return { shot: current, seconds: (Date.now() - started) / 1000 };
    previous = current;
  }
  return null;
}

function startServer(html, store) {
  return new Promise((resolve, reject) => {
    const server = http.createServer((request, response) => {
      const pathname = request.url.split("?")[0];
      if (pathname === "/p/doc") { response.writeHead(200, { "content-type": "text/html; charset=utf-8" }); return response.end(html); }
      if (pathname === "/p/doc/events") { response.writeHead(200, { "content-type": "text/event-stream" }); return response.write(": open\n\n"); }
      if (pathname === "/p/doc/message" && request.method === "POST") {
        let body = "";
        request.on("data", (chunk) => { body += chunk; });
        request.on("end", () => {
          const message = JSON.parse(body);
          store.push(message);
          response.writeHead(200, { "content-type": "application/json" });
          response.end(JSON.stringify({ type: "saved", rev: message.rev }));
        });
        return undefined;
      }
      if (pathname !== "/favicon.ico") store.stray = (store.stray || 0) + 1;
      response.writeHead(404);
      return response.end();
    });
    const tryPort = (attempt) => {
      const port = 9100 + Math.floor(Math.random() * 800);
      server.once("error", () => (attempt < 20 ? tryPort(attempt + 1) : reject(new Error("no free port"))));
      server.listen(port, "127.0.0.1", () => resolve({ server, port }));
    };
    tryPort(0);
  });
}

async function checkMode() {
  const browser = await launch();
  const page = await browser.newPage({ viewport: { width: 1300, height: 1000 } });
  const consoleErrors = [];
  page.on("pageerror", (error) => page.evaluate((m) => window.__motion && window.__motion.errors.push(m), String(error)).catch(() => {}));
  page.on("console", (message) => { if (message.type() === "error" && !/Failed to load resource/.test(message.text())) consoleErrors.push(message.text().slice(0, 200)); });
  await page.goto(pathToFileURL(path.resolve(args.check)).href);
  const state = await waitRegistered(page);
  const errors = state.errors.slice();
  if (state.registered && !errors.length) {
    // The animation must draw something and play without an error: scene engines run the
    // scene only when it plays, and report a failure in the console.
    await page.locator("#compass-motion-root").scrollIntoViewIfNeeded();
    const first = await shoot(page);
    await page.click("#motion-play");
    await page.waitForTimeout(1800);
    const later = await shoot(page);
    if (first.length <= BLANK_PNG_BYTES && later.length <= BLANK_PNG_BYTES) errors.push("the picture is blank: nothing was drawn in the first 1.8 seconds of playing");
    errors.push(...consoleErrors);
    const after = await page.evaluate(() => window.__motion.errors.slice());
    for (const message of after) if (!errors.includes(message)) errors.push(message);
  }
  await browser.close();
  console.log(JSON.stringify({ registered: state.registered, errors }));
}

async function shotsMode() {
  const browser = await launch();
  const { context, page } = await openPage(browser, pathToFileURL(path.resolve(args.shots)).href, false, [], null);
  const state = await waitRegistered(page);
  if (state.registered) {
    await page.locator("#compass-motion-root").scrollIntoViewIfNeeded();
    const clip = await page.locator("#compass-motion-root").boundingBox();
    const write = async (name) => fs.writeFileSync(`${args.out}-${name}.png`, await page.screenshot({ clip }));
    await write("first");
    await page.click("#motion-play");
    await page.waitForTimeout(2200);
    await write("mid");
    const ended = await settle(page);
    await write("last");
    console.log(JSON.stringify({ registered: true, seconds_to_last_step: ended ? ended.seconds : null }));
  } else {
    console.log(JSON.stringify({ registered: false, errors: state.errors }));
  }
  await context.close();
  await browser.close();
}

async function openPage(browser, url, reduced, requests, base) {
  const context = await browser.newContext({ viewport: { width: 1300, height: 1000 }, reducedMotion: reduced ? "reduce" : "no-preference" });
  const page = await context.newPage();
  page.on("request", (request) => {
    const target = request.url();
    if (/^(data|blob|about):/.test(target)) return;
    if (base === null) { if (!target.startsWith("file:")) requests.push(target); return; }
    if (target.startsWith(base) || target.endsWith("/favicon.ico")) return;
    requests.push(target);
  });
  page.on("pageerror", (error) => page.evaluate((m) => window.__motion && window.__motion.errors.push(m), String(error)).catch(() => {}));
  page.consoleErrors = [];
  page.on("console", (message) => { if (message.type() === "error" || message.type() === "warning") page.consoleErrors.push(message.text().slice(0, 200)); });
  await page.goto(url);
  return { context, page };
}

async function measureHost(browser, host, seconds) {
  const requests = [];
  const stored = [];
  let server = null;
  let url;
  let base = null;
  if (host === "served") {
    const html = fs.readFileSync(path.resolve(args.served || args.page), "utf8");
    const started = await startServer(html, stored);
    server = started.server;
    if (started.port >= FORBIDDEN_PORTS[0] && started.port <= FORBIDDEN_PORTS[1]) throw new Error("a forbidden port was chosen");
    base = `http://127.0.0.1:${started.port}/p/doc`;
    url = base;
  } else {
    url = pathToFileURL(path.resolve(args.page)).href;
  }
  const result = { opens: false, network_requests: 0, plays: false, replays: false, pauses: false, first_frame_seconds: null, reduced_motion_last_step: false };
  const { context, page } = await openPage(browser, url, false, requests, base);
  const state = await waitRegistered(page);
  result.opens = state.registered && state.errors.length === 0;
  result.errors = state.errors;
  if (state.firstFrameAt !== null) result.first_frame_seconds = Math.round(state.firstFrameAt) / 1000;
  let endShot = null;
  if (result.opens) {
    await page.locator("#compass-motion-root").scrollIntoViewIfNeeded();
    const first = await shoot(page);
    await page.click("#motion-play");
    const moving = await waitForChange(page, first);
    result.plays = moving !== null;
    // Pause at two moments; each must hold the picture still for 700 ms. A picture that looks like
    // the first frame at the pause is still a held picture, so the pause is not compared with it.
    let holds = moving !== null;
    for (let moment = 0; moment < 2 && holds; moment += 1) {
      await page.click("#motion-pause");
      await page.waitForTimeout(80);
      const frozen = await shoot(page);
      await page.waitForTimeout(700);
      holds = same(frozen, await shoot(page));
      if (moment === 0 && holds) {
        await page.click("#motion-play");
        await page.waitForTimeout(500);
      }
    }
    result.pauses = holds;
    result.drawn_first_frame = first.length > BLANK_PNG_BYTES;
    await page.click("#motion-play");
    const ended = await settle(page);
    endShot = ended ? ended.shot : null;
    result.seconds_to_last_step = ended ? Math.round(ended.seconds * 10) / 10 : null;
    result.drawn_last_step = !!ended && ended.shot.length > BLANK_PNG_BYTES;
    if (endShot) {
      await page.click("#motion-replay");
      await page.waitForTimeout(300);
      const restarted = await shoot(page);
      const again = await settle(page);
      result.replays = !same(endShot, restarted) && !!again && same(endShot, again.shot);
    }
  }
  result.console_messages = page.consoleErrors.slice(0, 5);
  await context.close();
  if (result.opens && endShot) {
    const reduced = await openPage(browser, url, true, [], base);
    const rState = await waitRegistered(reduced.page);
    if (rState.registered) {
      await reduced.page.waitForTimeout(500);
      const one = await shoot(reduced.page);
      await reduced.page.waitForTimeout(900);
      const two = await shoot(reduced.page);
      result.reduced_motion_last_step = same(one, two) && same(one, endShot);
    }
    await reduced.context.close();
  }
  result.network_requests = requests.length;
  if (requests.length) result.network_urls = requests.slice(0, 5);
  if (stored.stray) { result.network_requests += stored.stray; }
  if (host === "served" && result.opens) result.note = await measureNote(browser, url, base, stored, args.content, seconds);
  if (server) server.close();
  return result;
}

const overlap = (inner, outer) => {
  const width = Math.min(inner.x + inner.width, outer.x + outer.width) - Math.max(inner.x, outer.x);
  const height = Math.min(inner.y + inner.height, outer.y + outer.height) - Math.max(inner.y, outer.y);
  return width > 0 && height > 0 ? (width * height) / (outer.width * outer.height) : 0;
};
const inside = (inner, outer) => inner.x >= outer.x - 2 && inner.y >= outer.y - 2 &&
  inner.x + inner.width <= outer.x + outer.width + 2 && inner.y + inner.height <= outer.y + outer.height + 2;

async function markBox(page) {
  return page.evaluate(() => { const m = document.querySelector(".cn-mark"); if (!m) return null; const r = m.getBoundingClientRect(); return { x: r.x, y: r.y, width: r.width, height: r.height }; });
}

async function measureNote(browser, url, base, stored, contentId, seconds) {
  const note = { saves: false, stays_on_card: false, stays_on_moving_element: null };
  const cardId = `c-${contentId}`;
  const { context, page } = await openPage(browser, url, false, [], base);
  try {
    const state = await waitRegistered(page);
    if (!state.registered) return note;
    await page.locator("#compass-motion-root").scrollIntoViewIfNeeded();
    const box = await page.locator("#compass-motion-root").boundingBox();
    await page.getByRole("button", { name: "Note", exact: true }).click();
    await page.mouse.move(box.x + 60, box.y + 60);
    await page.mouse.down();
    await page.mouse.move(box.x + 220, box.y + 170, { steps: 5 });
    await page.mouse.up();
    await page.locator("textarea").first().fill("A note on this card");
    await page.waitForTimeout(900);
    const saved = stored.filter((m) => m.type === "notes").flatMap((m) => m.notes);
    note.saves = saved.some((n) => n.anchor && n.anchor.card_id === cardId);
    await page.click("#motion-play");
    await settle(page);
    await page.click("#motion-replay");
    await page.waitForTimeout(600);
    const during = await markBox(page);
    await page.setViewportSize({ width: 900, height: 900 });
    await page.waitForTimeout(500);
    const after = await markBox(page);
    const card = await page.locator(`[data-card-id="${cardId}"]`).boundingBox();
    note.stays_on_card = !!(during && after && card && inside(after, card) && saved.length > 0);
    note.mark_box_after_resize = after;
    note.card_box_after_resize = card;
  } catch (error) {
    note.error = String(error).slice(0, 300);
  }
  await context.close();
  try { note.stays_on_moving_element = await measureMovingElement(browser, url, base, stored, seconds); } catch (error) { note.moving_error = String(error).slice(0, 300); }
  return note;
}

async function measureMovingElement(browser, url, base, stored, seconds) {
  const { context, page } = await openPage(browser, url, false, [], base);
  try {
    const state = await waitRegistered(page);
    if (!state.registered) return null;
    await page.locator("#compass-motion-root").scrollIntoViewIfNeeded();
    const ids = await page.evaluate(() => [...document.querySelectorAll("#compass-motion-root [id^='m-']")].map((e) => e.id));
    if (!ids.length) return null;
    await page.click("#motion-play");
    await settle(page);
    const target = ids[0];
    const element = page.locator(`#${target}`);
    const here = await element.boundingBox();
    if (!here) return null;
    await page.getByRole("button", { name: "Select", exact: true }).click();
    await page.mouse.move(here.x + here.width / 2, here.y + here.height / 2);
    await page.waitForTimeout(200);
    await page.mouse.click(here.x + here.width / 2, here.y + here.height / 2);
    await page.waitForTimeout(600);
    const hasNote = await page.evaluate(() => !!document.querySelector(".cn-mark"));
    if (!hasNote) return null;
    await page.click("#motion-replay");
    await page.waitForTimeout(Math.round(seconds * 500));
    await page.click("#motion-pause");
    await page.setViewportSize({ width: 900, height: 900 });
    await page.waitForTimeout(500);
    const mark = await markBox(page);
    const now = await element.boundingBox();
    return !!(mark && now && overlap(mark, now) >= 0.5);
  } finally {
    await context.close();
  }
}

async function measureMode() {
  const browser = await launch();
  const seconds = Number(args.seconds || 5);
  const out = await measureHost(browser, args.host || "file", seconds);
  await browser.close();
  const text = JSON.stringify(out, null, 2);
  if (args.out) fs.writeFileSync(path.resolve(args.out), text); else console.log(text);
}

if (args.check) await checkMode(); else if (args.shots) await shotsMode(); else await measureMode();
