// Tests for the review state list (`compass-review/machine.js`) and its loading
// by the Obsidian host: the table is one strict JSON object between its MACHINE
// markers, every reference in it resolves, every state can be reached and left,
// every refused action has a reason, every state the character shows is the one
// shown in some combination, and the page frame holds the table or an error.

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const Module = require("node:module");

const MACHINE_PATH = path.join(__dirname, "..", "compass-review", "machine.js");
const machine = require(MACHINE_PATH);
const M = machine.MACHINE;
const keyOf = (s) => `${s.part}.${s.id}`;
const clone = (value) => JSON.parse(JSON.stringify(value));
const stateOf = (key) => M.states.find((s) => keyOf(s) === key);

describe("machine.js: the table in the file", () => {
  it("holds one strict JSON object between its MACHINE markers, equal to the exported table", () => {
    const text = fs.readFileSync(MACHINE_PATH, "utf8");
    assert.equal(text.split("// MACHINE begin").length, 2, "one begin marker");
    assert.equal(text.split("// MACHINE end").length, 2, "one end marker");
    const marked = /\/\/ MACHINE begin\s*const MACHINE = ([\s\S]*?);\s*\/\/ MACHINE end/.exec(text);
    assert.ok(marked, "the table sits between the markers as a const");
    assert.deepEqual(JSON.parse(marked[1]), M);
  });

  it("reports no problems of its own", () => {
    assert.equal(machine.error, null);
    assert.deepEqual(machine.problems(M), []);
  });

  it("is plain ASCII, so Python and Node read the same bytes", () => {
    assert.ok(/^[\x00-\x7f]*$/.test(fs.readFileSync(MACHINE_PATH, "utf8")));
  });

  it("names every part, and every part's states are the states that name the part", () => {
    for (const [pid, part] of Object.entries(M.parts)) {
      const named = M.states.filter((s) => s.part === pid).map((s) => s.id);
      assert.deepEqual(part.states, named, pid);
      assert.ok(named.includes(part.initial), `${pid} starts in a state it lists`);
    }
  });

  it("holds no placeholder flag and records every pair of looks as decided separate", () => {
    const text = JSON.stringify(M);
    assert.ok(!/placeholder/.test(text), "no placeholder flag is left in the table");
    assert.equal(M.proposed_pairs, undefined);
    assert.equal(M.decided_pairs.length, 5);
    for (const pair of M.decided_pairs) {
      assert.equal(pair.decision, "separate");
      assert.equal(pair.looks.length, 2);
      assert.notEqual(pair.looks[0], pair.looks[1]);
      for (const id of pair.looks) assert.ok(M.looks[id], `${id} is a look of the table`);
    }
  });

  it("says for each action whether a refused button is greyed or hidden", () => {
    for (const [id, action] of Object.entries(M.actions)) assert.ok(["greyed", "hidden"].includes(action.when_refused), id);
    assert.equal(M.actions.use_tab.when_refused, "hidden");
    assert.equal(M.actions.send.when_refused, "greyed");
  });

  it("marks each state as read from the review files or as live", () => {
    for (const s of M.states) {
      assert.ok(s.read === "files" || s.read === "live", `${keyOf(s)} read`);
      if (s.read === "live") assert.ok(["service memory", "page memory", "agent turn"].includes(s.live_in), `${keyOf(s)} live_in`);
    }
  });

  it("has a state for listening, picking up, stopping, refusing, going stale, replacement, a second tab, saving unheard and stranding", () => {
    for (const key of ["agent.not_listening", "send.taken", "send.stopped", "send.refused", "page.stale", "lifecycle.replaced",
      "tab.other_tab", "send.saved_unheard", "send.stranded", "page.rebuilt", "agent.session_gone"]) {
      assert.ok(stateOf(key), `${key} is a state`);
    }
    assert.ok(M.events.some((e) => e.id === "answer_refused_working"), "a verdict refused while Compass works");
    assert.ok(M.events.some((e) => e.id === "finish_refused_working"), "Finish refused while Compass works");
  });

  it("refuses Approve and Finish review while questions are open, with the plain words", () => {
    const approve = M.events.find((e) => e.id === "approve_refused_open_questions");
    const finish = M.events.find((e) => e.id === "finish_refused_open_questions");
    assert.ok(approve && finish, "an event for each refused press");
    assert.equal(approve.kind, "refusal");
    assert.equal(finish.kind, "refusal");
    assert.equal(approve.part, "verdict");
    assert.equal(finish.part, "lifecycle");
    assert.equal(approve.to, "=");
    assert.equal(finish.to, "=");
    assert.deepEqual(approve.from, ["unanswered", "changes"], "Needs changes stays open to the person");
    assert.equal(approve.message, "Answer the {n} open questions first.");
    assert.ok(M.looks[approve.look] && M.looks[finish.look], "each event has a look");
    assert.deepEqual(machine.problems(M), []);
  });

  it("ties each reproduced fault and write path to a state or event through found_in", () => {
    const named = (run) => [...M.states.map(keyOf), ...M.events.map((e) => `event ${e.id}`)].filter((key) => {
      const item = key.startsWith("event ") ? M.events.find((e) => `event ${e.id}` === key) : stateOf(key);
      return item.found_in.includes(run);
    });
    assert.ok(named("run-1").includes("send.saved_unheard"), "no waiting command at Send");
    assert.ok(named("run-1").includes("send.stopped"), "working left by a gone agent");
    assert.ok(named("run-1").includes("event stale_done_ignored"), "an earlier done held over a new send");
    assert.ok(named("run-1").includes("event reload_keeps_send"), "a reload with an untaken send");
    assert.ok(named("run-1").includes("event delivery_repeated"), "a send printed twice");
    assert.ok(named("run-2").includes("tab.other_tab"), "a second tab");
    assert.ok(named("run-2").includes("connection.restarted"), "a restart on the same port");
    assert.ok(named("run-2").includes("connection.other_port"), "a start on another port");
    assert.ok(named("run-2").includes("event second_waiter_refused"), "two waiting commands, one send");
    assert.ok(named("run-2").includes("send.stranded"), "a review withdrawn with a send outstanding");
    assert.ok(named("run-4").includes("event answer_refused_ended"), "a verdict written for a closed review");
    assert.ok(named("run-4").includes("event newer_review"), "a replaced review left with no marker");
    assert.ok(named("run-4").includes("event rival_answer_refused"), "two surfaces answering one document");
    assert.ok(named("run-2").includes("event repeat_send_kept_once"), "a send whose answer was lost");
  });
});

describe("machine.js: every event and state is sound", () => {
  it("has a source and a target that exist, in the part the event belongs to", () => {
    for (const e of M.events) {
      assert.ok(M.parts[e.part], `${e.id} part`);
      assert.ok(e.from.length > 0, `${e.id} has a source`);
      for (const f of e.from) assert.ok(stateOf(`${e.part}.${f}`), `${e.id} source ${f}`);
      assert.ok(e.to === "=" || stateOf(`${e.part}.${e.to}`), `${e.id} target ${e.to}`);
      assert.ok(["change", "refusal", "keeps"].includes(e.kind), `${e.id} kind`);
      assert.ok(e.when && e.by, `${e.id} has a condition and an owner`);
      assert.ok(!(e.kind === "change" && e.to === "="), `${e.id} changes a state`);
    }
  });

  it("can reach every state from the start of its part", () => {
    for (const [pid, part] of Object.entries(M.parts)) {
      const reached = new Set([part.initial]);
      for (let moved = true; moved;) {
        moved = false;
        for (const e of M.events.filter((x) => x.part === pid && x.to !== "=")) {
          if (e.from.some((f) => reached.has(f)) && !reached.has(e.to)) { reached.add(e.to); moved = true; }
        }
      }
      assert.deepEqual([...reached].sort(), part.states.slice().sort(), `${pid} states left unreached`);
    }
  });

  it("gives every state that is not final a way out", () => {
    for (const s of M.states) {
      const out = M.events.some((e) => e.part === s.part && e.to !== "=" && e.to !== s.id && e.from.includes(s.id));
      assert.equal(out || s.final, true, `${keyOf(s)} is a dead end`);
      if (s.final) assert.ok(!out, `${keyOf(s)} is final and has an exit`);
    }
  });

  it("gives every refused action a reason", () => {
    for (const [aid, action] of Object.entries(M.actions)) {
      for (const pid of action.parts) {
        for (const s of M.states.filter((x) => x.part === pid)) {
          if (s.allows.includes(aid)) continue;
          const reason = (s.refusals && s.refusals[aid]) || s.refusal;
          assert.ok(typeof reason === "string" && reason.length > 0, `${keyOf(s)} refuses ${aid} with no reason`);
        }
      }
    }
  });

  it("gives every state and event its own look and its own message", () => {
    const items = [...M.states.map((s) => [keyOf(s), s]), ...M.events.map((e) => [`event ${e.id}`, e])];
    assert.equal(new Set(items.map(([, i]) => i.look)).size, items.length, "looks are distinct");
    assert.equal(new Set(items.map(([, i]) => i.message)).size, items.length, "messages are distinct");
    for (const [name, item] of items) {
      assert.ok(M.looks[item.look], `${name} look exists`);
      assert.ok(item.message.length > 0 && item.message.length <= 80, `${name} message length`);
    }
    assert.equal(Object.keys(M.looks).length, items.length, "no look is left over");
  });

  it("has no dash character in any message", () => {
    for (const text of [...M.states.map((s) => s.message), ...M.events.map((e) => e.message)]) assert.ok(!/[\u2013\u2014]/.test(text), text);
  });
});

// A combination holds one state of each part the character speaks for. It is reachable
// when each state is reachable in its part and `only_with` of every state accepts the
// others.
function combinationFor(target) {
  const pickerParts = Object.keys(M.parts).filter((p) => M.parts[p].picker);
  const [targetPart, targetId] = target.split(".");
  const rank = (key) => (M.priority.includes(key) ? M.priority.indexOf(key) : Infinity);
  const compatible = (combo) => Object.entries(combo).every(([pa, ia]) => {
    const rule = stateOf(`${pa}.${ia}`).only_with || {};
    return Object.entries(rule).every(([pb, list]) => combo[pb] === undefined || list.includes(combo[pb]));
  });
  const walk = (index, combo) => {
    if (index === pickerParts.length) return shownIn(combo) === target ? combo : null;
    const pid = pickerParts[index];
    if (pid === targetPart) return compatible({ ...combo, [pid]: targetId }) ? walk(index + 1, { ...combo, [pid]: targetId }) : null;
    for (const s of M.states.filter((x) => x.part === pid)) {
      if (rank(keyOf(s)) < rank(target)) continue;
      const next = { ...combo, [pid]: s.id };
      if (!compatible(next)) continue;
      const found = walk(index + 1, next);
      if (found) return found;
    }
    return null;
  };
  return walk(0, {});
}
const shownIn = (combo) => machine.shown(combo);

describe("machine.js: the one state the character shows", () => {
  it("lists exactly the states of the parts it speaks for that are not quiet, ending in the rest state", () => {
    const loud = M.states.filter((s) => M.parts[s.part].picker && !s.quiet).map(keyOf).sort();
    assert.deepEqual(M.priority.slice().sort(), loud);
    assert.equal(M.priority[M.priority.length - 1], M.rest);
  });

  it("shows every state of the priority in at least one reachable combination", () => {
    for (const key of M.priority) {
      const combo = combinationFor(key);
      assert.ok(combo, `${key} is never the shown state`);
      assert.equal(machine.shown(combo), key);
    }
  });

  it("shows the rest state when every part is quiet, and a quiet state is never shown beside a loud one", () => {
    const quiet = {};
    for (const pid of Object.keys(M.parts).filter((p) => M.parts[p].picker)) {
      const pick = M.states.find((s) => s.part === pid && (s.quiet || keyOf(s) === M.rest));
      quiet[pid] = pick.id;
    }
    assert.equal(machine.shown(quiet), M.rest);
    for (const s of M.states.filter((x) => x.quiet && M.parts[x.part].picker)) {
      assert.ok(!M.priority.includes(keyOf(s)), `${keyOf(s)} is quiet and in the priority`);
    }
  });

  it("shows the louder of two states and never a quieter one", () => {
    assert.equal(machine.shown({ send: "saved_unheard", agent: "not_listening", lifecycle: "open" }), "send.saved_unheard");
    assert.equal(machine.shown({ send: "working", tab: "other_tab" }), "tab.other_tab");
    assert.equal(machine.shown({ send: "working", connection: "reconnecting" }), "connection.reconnecting");
    assert.equal(machine.shown({ send: "idle", agent: "not_listening" }), "agent.not_listening");
    assert.equal(machine.shown({ send: "idle", agent: "listening" }), "agent.listening");
    assert.equal(machine.shown({ send: "stranded", lifecycle: "replaced" }), "send.stranded");
  });
});

describe("machine.js: what each state allows", () => {
  const open = { lifecycle: "open", send: "idle", tab: "owner", connection: "connected", verdict: "unanswered", agent: "listening" };

  it("allows every action in the ordinary open review", () => {
    for (const action of ["send", "note", "approve", "changes", "finish"]) assert.equal(machine.can(action, open).ok, true, action);
    assert.equal(machine.can("use_tab", open).ok, false);
  });

  it("refuses an answer and Finish review while Compass works on a send, with the reason", () => {
    for (const send of ["saved_waiting", "saved_unheard", "taken", "working"]) {
      for (const action of ["approve", "changes", "finish"]) {
        if (send === "saved_unheard" && action === "finish") continue;
        const got = machine.can(action, { ...open, send });
        assert.equal(got.ok, false, `${action} while ${send}`);
        assert.ok(got.reason && got.by === `send.${send}`, `${action} while ${send}: ${got.reason}`);
      }
    }
    assert.equal(machine.can("approve", { ...open, send: "done" }).ok, true);
  });

  it("lets a stopped send be sent again and a review be finished while nobody listens", () => {
    assert.equal(machine.can("send", { ...open, send: "stopped" }).ok, true);
    assert.ok(M.events.find((e) => e.id === "send_pressed").from.includes("stopped"));
    assert.equal(machine.can("finish", { ...open, send: "saved_unheard" }).ok, true);
  });

  it("saves a send while nobody listens instead of refusing it", () => {
    assert.equal(machine.can("send", { ...open, agent: "not_listening" }).ok, true);
    assert.equal(machine.can("send", { ...open, agent: "session_gone" }).ok, true);
    assert.ok(M.events.some((e) => e.id === "save_without_listener" && e.to === "saved_unheard"));
  });

  it("lets one tab take notes and answers, and offers the other tab Use this tab", () => {
    const second = { ...open, tab: "other_tab" };
    for (const action of ["send", "note", "approve", "changes", "finish"]) {
      const got = machine.can(action, second);
      assert.equal(got.ok, false, action);
      assert.equal(got.reason, "This review is open in another tab.");
    }
    assert.equal(machine.can("use_tab", second).ok, true);
  });

  it("refuses everything once the review ended and names why", () => {
    for (const lifecycle of ["closed", "withdrawn", "replaced"]) {
      const got = machine.can("note", { ...open, lifecycle });
      assert.equal(got.ok, false);
      assert.ok(got.reason);
    }
  });

  it("refuses the same verdict twice and an unknown action", () => {
    assert.equal(machine.can("approve", { ...open, verdict: "approved" }).ok, false);
    assert.equal(machine.can("changes", { ...open, verdict: "approved" }).ok, true);
    assert.equal(machine.can("no_such_action", open).ok, false);
  });

  it("refuses a send while the service is not reachable", () => {
    for (const connection of ["reconnecting", "service_down", "restarted", "other_port", "wrong_project"]) {
      assert.equal(machine.can("send", { ...open, connection }).ok, false, connection);
    }
  });
});

describe("machine.js: a broken table is named", () => {
  it("names an unknown state an event refers to", () => {
    const broken = clone(M);
    broken.events[0].to = "nowhere";
    const found = machine.problems(broken);
    assert.ok(found.some((p) => p.includes("nowhere")), found.join("; "));
  });

  it("names an unknown state in the priority, an unknown look, a repeated message and a refusal with no reason", () => {
    const broken = clone(M);
    broken.priority[0] = "tab.ghost";
    broken.states[1].look = "ph_missing";
    broken.events[1].message = broken.events[2].message;
    delete broken.states.find((s) => s.id === "closed").refusal;
    const found = machine.problems(broken).join("; ");
    assert.ok(found.includes("tab.ghost"), found);
    assert.ok(found.includes("ph_missing"), found);
    assert.ok(found.includes(`"${broken.events[2].message}"`), found);
    assert.ok(found.includes("lifecycle.closed refuses"), found);
  });

  it("names a state missing from the priority and a part that starts in an unknown state", () => {
    const broken = clone(M);
    broken.priority = broken.priority.filter((k) => k !== "send.working");
    broken.parts.tab.initial = "ghost";
    const found = machine.problems(broken).join("; ");
    assert.ok(found.includes("send.working"), found);
    assert.ok(found.includes("ghost"), found);
  });

  it("rejects what is not an object", () => {
    assert.deepEqual(machine.problems(null), ["the state list is not an object"]);
  });
});

describe("main.js: the page frame holds the table or an error", () => {
  const stubs = {
    obsidian: {
      Plugin: class { constructor(app, manifest) { this.app = app; this.manifest = manifest; } },
      ItemView: class {}, MarkdownView: class {}, Notice: class {},
      loadMermaid: async () => ({}), addIcon() {}, setIcon() {},
    },
    electron: { remote: {} },
  };
  const origResolve = Module._resolveFilename;
  Module._resolveFilename = function (req, ...rest) { return stubs[req] ? req : origResolve.call(this, req, ...rest); };
  for (const [name, exp] of Object.entries(stubs)) require.cache[name] = { id: name, filename: name, loaded: true, exports: exp };
  const CompassReview = require(path.join(__dirname, "..", "compass-review", "main.js"));
  const DIR = ".obsidian/plugins/compass-review";
  const PAGE = "<!doctype html><html><head></head><body><p>page</p></body></html>";

  async function srcdoc(files) {
    const adapter = {
      async read(p) {
        if (!(p in files)) throw new Error(`ENOENT ${p}`);
        return files[p];
      },
    };
    const plugin = new CompassReview({ vault: { adapter } }, { id: "compass-review", dir: DIR, version: "0.0.0" });
    const warn = console.warn;
    console.warn = () => {};
    try {
      return await plugin.pageSrcdoc({}, PAGE);
    } finally {
      console.warn = warn;
    }
  }
  const layerFiles = { [`${DIR}/notes.js`]: "/* NOTES-LAYER */", [`${DIR}/widgets/index.js`]: "/* WIDGETS */", [`${DIR}/character.js`]: "/* CHARACTER */" };
  const machineText = fs.readFileSync(MACHINE_PATH, "utf8");

  it("puts the machine before the note layer in the frame, with no error banner raised by the host", async () => {
    const doc = await srcdoc({ ...layerFiles, [`${DIR}/machine.js`]: machineText });
    const at = doc.indexOf("// MACHINE begin");
    assert.ok(at > 0, "the table is in the frame");
    assert.ok(at < doc.indexOf("/* NOTES-LAYER */"), "the machine comes before the note layer");
    assert.ok(doc.includes("state_send_saved_unheard"), "its states are in the frame");
    assert.ok(doc.includes("})(null);"), "the host passes no error");
  });

  it("shows an error, never a page without the machine, when machine.js is missing", async () => {
    const doc = await srcdoc({ ...layerFiles });
    assert.ok(!doc.includes("// MACHINE begin"));
    assert.ok(doc.includes("compass-machine-error"), "the error banner is in the frame");
    assert.ok(doc.includes("machine.js cannot be read"), "the error says what failed");
    assert.ok(doc.includes("/* NOTES-LAYER */"), "the page still loads its layer");
  });

  it("shows an error when machine.js holds no table or a table that is not JSON", async () => {
    const none = await srcdoc({ ...layerFiles, [`${DIR}/machine.js`]: "// nothing here" });
    assert.ok(none.includes("holds no table between its MACHINE markers"));
    const bad = await srcdoc({ ...layerFiles, [`${DIR}/machine.js`]: "// MACHINE begin\nconst MACHINE = {nope};\n// MACHINE end\n" });
    assert.ok(bad.includes("is not valid JSON"));
    assert.ok(!bad.includes("const MACHINE = {nope}"), "the broken table is left out");
  });

  it("shows an error when the table lacks its parts, states or events", async () => {
    const thin = await srcdoc({ ...layerFiles, [`${DIR}/machine.js`]: "// MACHINE begin\nconst MACHINE = {\"parts\": {}};\n// MACHINE end\n" });
    assert.ok(thin.includes("lacks its parts, states or events"));
  });
});
