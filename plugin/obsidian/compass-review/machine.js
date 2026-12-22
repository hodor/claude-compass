// The review state list: every part of a review, its states, the events that move it, the
// actions each state allows, the reason for each action it refuses, and the look and message of
// each state and event. The pages and the command line read this one table.
//
// The table is one strict JSON object between the MACHINE begin and MACHINE end lines;
// plugin/cli/reviewlib.py `load_machine()` and the Obsidian host read the same text.
//
//   parts      id -> { label, read, picker, initial, states }. `read` is "files" for a part held in
//              the review's files, "live" for a part held in service memory, page memory or the
//              agent's turn, "mixed" when its states differ (each state carries its own `read`).
//              `picker` is false for a part that the character does not speak for.
//   states     { id, part, label, read, live_in, quiet, final, look, message, allows, refusal,
//              refusals, only_with, found_in }. `allows` lists the actions the state allows;
//              every other action its part governs has a reason in `refusals[action]` or
//              `refusal`. `quiet` marks a normal condition the character has nothing to add to.
//              `only_with` names the states of another part this state can sit beside.
//   events     { id, part, from, to, by, when, kind, look, message, found_in }. `to` is "=" for
//              an event that leaves the state as it is; `kind` is "change", "refusal" or "keeps".
//   actions    id -> { label, parts, when_refused }: the parts whose state decides whether it is
//              allowed; `when_refused` is "greyed" (shown off, with the reason beside it) or
//              "hidden" (an action that does not apply in this review).
//   looks      id -> {}: one entry for each look id of a state or event. The art of the look is
//              drawn by bench/compass-character/draw.py (`STATE_LOOKS`) and shipped in character.js;
//              the words of the look are the `message` of its state or event. Hovering the character
//              shows the look id, so the id names the state or event to change.
//   decided_pairs  pairs of look ids ("state_<part>_<id>", "event_<part>_<id>") that could have
//              shared one look; the human decided each pair stays separate, each member with its
//              own look.
//   priority   the states the character can show, loudest first; the first one present in a
//              combination of part states is the one shown. `rest` is the last of them.
//   stall_seconds, turn_quiet_seconds, wake_grace_seconds
//              how long a claim that Compass works stands with nothing to back it, how long a
//              turn reads as running with no hook event, and how long a woken session does.
//
//   problems(machine) -> [text]  the broken references, missing reasons and repeated names
//   shown(combo)      -> "part.state" | null   the state shown for { part: state }
//   can(action, combo) -> { ok, reason, by }   whether the action is allowed beside these states
//   judgeFacts(facts) -> [state, again]   what Compass is doing on a review, from its facts
//   statusWords(status) -> text | null    the words of a status that waits on the human
//   readShown(io, requestPath, now)       the judged status of a review, read from its files
//   error             -> text | null   the problems of the table in this file

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CompassMachine = api;
})(typeof self !== "undefined" ? self : this, function () {
  // MACHINE begin
  const MACHINE = {
   "version": 1,
 "stall_seconds": 600,
"revise_seconds": 86400,
 "turn_quiet_seconds": 900,
 "wake_grace_seconds": 120,
   "decided_pairs": [
    {"looks": ["state_lifecycle_withdrawn", "state_lifecycle_replaced"], "decision": "separate"},
    {"looks": ["state_connection_restarted", "state_connection_other_port"], "decision": "separate"},
    {"looks": ["state_page_stale", "state_page_reloading"], "decision": "separate"},
    {"looks": ["event_lifecycle_finish_pressed", "event_lifecycle_close_command"], "decision": "separate"},
    {"looks": ["event_lifecycle_cancelled", "event_next_cancel_drops_next"], "decision": "separate"}
   ],
   "parts": {
    "lifecycle": {"label": "The review", "read": "files", "picker": true, "initial": "requested", "states": ["requested", "open", "part_answered", "all_answered", "closed", "withdrawn", "replaced"]},
    "send": {"label": "One send round", "read": "mixed", "picker": true, "initial": "idle", "states": ["idle", "sending", "refused", "saved_waiting", "saved_unheard", "taken", "working", "stopped", "handed_off", "done", "touring", "stranded"]},
    "answer": {"label": "The answer you gave", "read": "files", "picker": true, "initial": "idle", "states": ["idle", "saved_waiting", "taken"]},
    "agent": {"label": "The agent's side", "read": "live", "picker": true, "initial": "listening", "states": ["listening", "not_listening", "busy", "session_gone", "ended"]},
    "connection": {"label": "Page, service and address", "read": "live", "picker": true, "initial": "connected", "states": ["connected", "reconnecting", "service_down", "restarted", "other_port", "wrong_project"]},
    "page": {"label": "The page layer", "read": "live", "picker": true, "initial": "idle", "states": ["idle", "writing", "stale", "reloading", "rebuilt", "offer_newer"]},
    "tab": {"label": "Browser tabs of one review", "read": "live", "picker": true, "initial": "owner", "states": ["owner", "other_tab"]},
    "verdict": {"label": "One document's answer", "read": "files", "picker": false, "initial": "unanswered", "states": ["unanswered", "approved", "changes"]},
    "next": {"label": "The next version", "read": "files", "picker": false, "initial": "no_next", "states": ["no_next", "preparing", "next_ready"]}
   },
   "actions": {
    "send": {"label": "Send to Compass", "parts": ["lifecycle", "send", "tab", "connection"], "when_refused": "greyed"},
    "note": {"label": "Add or change a note", "parts": ["lifecycle", "tab"], "when_refused": "greyed"},
    "approve": {"label": "Approve this document", "parts": ["lifecycle", "send", "tab", "verdict"], "when_refused": "greyed"},
    "changes": {"label": "Needs changes", "parts": ["lifecycle", "send", "tab", "verdict"], "when_refused": "greyed"},
    "finish": {"label": "Finish review", "parts": ["lifecycle", "send", "tab"], "when_refused": "greyed"},
    "use_tab": {"label": "Use this tab", "parts": ["tab"], "when_refused": "hidden"}
   },
   "states": [
    {"id": "requested", "part": "lifecycle", "label": "Asked for, no page open", "read": "files", "quiet": true, "final": false, "look": "state_lifecycle_requested", "message": "Your review is ready to open.", "allows": ["send", "note", "approve", "changes", "finish"], "found_in": ["research-8"]},
    {"id": "open", "part": "lifecycle", "label": "Open", "read": "files", "quiet": true, "final": false, "look": "state_lifecycle_open", "message": "Waiting on you.", "allows": ["send", "note", "approve", "changes", "finish"], "found_in": ["research-8"]},
    {"id": "part_answered", "part": "lifecycle", "label": "Some documents answered", "read": "files", "quiet": true, "final": false, "look": "state_lifecycle_part_answered", "message": "Some documents are answered, others wait for you.", "allows": ["send", "note", "approve", "changes", "finish"], "found_in": ["research-8"]},
    {"id": "all_answered", "part": "lifecycle", "label": "Every document answered", "read": "files", "quiet": true, "final": false, "look": "state_lifecycle_all_answered", "message": "Every document is answered. You can still change an answer.", "allows": ["send", "note", "approve", "changes", "finish"], "found_in": ["research-8"]},
    {"id": "closed", "part": "lifecycle", "label": "Finished", "read": "files", "quiet": false, "final": true, "look": "state_lifecycle_closed", "message": "Review finished. Nothing more to do here.", "allows": [], "found_in": ["research-8", "run-4"], "refusal": "This review is finished."},
    {"id": "withdrawn", "part": "lifecycle", "label": "Withdrawn", "read": "files", "quiet": false, "final": true, "look": "state_lifecycle_withdrawn", "message": "Compass withdrew this review.", "allows": [], "found_in": ["research-8", "run-2"], "refusal": "This review was withdrawn."},
    {"id": "replaced", "part": "lifecycle", "label": "Replaced by a newer review", "read": "files", "quiet": false, "final": true, "look": "state_lifecycle_replaced", "message": "A newer review replaced this one.", "allows": [], "found_in": ["research-8", "run-2", "run-4"], "refusal": "A newer review replaced this one."},
    {"id": "idle", "part": "send", "label": "No send", "read": "files", "quiet": true, "final": false, "look": "state_send_idle", "message": "Nothing sent yet.", "allows": ["send", "approve", "changes", "finish"], "found_in": ["research-8"]},
    {"id": "sending", "part": "send", "label": "Sending", "read": "live", "quiet": false, "final": false, "look": "state_send_sending", "message": "Sending your notes to Compass.", "allows": [], "found_in": ["research-8"], "live_in": "page memory", "refusal": "Your notes are on their way to Compass.", "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "refused", "part": "send", "label": "Send did not go", "read": "live", "quiet": false, "final": false, "look": "state_send_refused", "message": "Not sent. Press Send to Compass again.", "allows": ["send", "approve", "changes", "finish"], "found_in": ["research-8", "run-1"], "live_in": "page memory", "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "saved_waiting", "part": "send", "label": "Saved, a waiting command is there", "read": "files", "quiet": false, "final": false, "look": "state_send_saved_waiting", "message": "Saved. Compass will pick it up soon.", "allows": [], "found_in": ["research-8", "run-1"], "refusal": "Compass has not picked up your send yet.", "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "saved_unheard", "part": "send", "label": "Saved, nobody listens", "read": "files", "quiet": false, "final": false, "look": "state_send_saved_unheard", "message": "Saved. Send Claude Code any message and Compass takes it.", "allows": ["finish"], "found_in": ["run-1", "decision-3"], "refusal": "Compass has not read your notes yet.", "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "taken", "part": "send", "label": "Picked up", "read": "files", "quiet": false, "final": false, "look": "state_send_taken", "message": "Compass has your notes.", "allows": [], "found_in": ["research-8", "run-1", "run-2"], "refusal": "Compass is working on your send.", "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "working", "part": "send", "label": "Compass working", "read": "files", "quiet": false, "final": false, "look": "state_send_working", "message": "Compass is working on your notes.", "allows": [], "found_in": ["research-8", "decision-4"], "refusal": "Compass is working on your send.", "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "stopped", "part": "send", "label": "Stopped without finishing", "read": "files", "quiet": false, "final": false, "look": "state_send_stopped", "message": "Compass stopped.", "allows": ["send", "approve", "changes", "finish"], "found_in": ["run-1", "fault-stuck-working"], "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "handed_off", "part": "send", "label": "Waiting on another review", "read": "files", "quiet": false, "final": false, "look": "state_send_handed_off", "message": "Waiting for your answer in another review.", "allows": ["send", "approve", "changes", "finish"], "found_in": ["fault-stuck-working"], "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "done", "part": "send", "label": "Done", "read": "files", "quiet": false, "final": false, "look": "state_send_done", "message": "All done. Ready for your review.", "allows": ["send", "approve", "changes", "finish"], "found_in": ["research-8"]},
    {"id": "touring", "part": "send", "label": "Touring the changes", "read": "live", "quiet": false, "final": false, "look": "state_send_touring", "message": "Here is what changed.", "allows": ["send", "approve", "changes", "finish"], "found_in": ["research-8"], "live_in": "page memory"},
    {"id": "stranded", "part": "send", "label": "Send left without an answer", "read": "files", "quiet": false, "final": true, "look": "state_send_stranded", "message": "This send got no answer because the review ended.", "allows": [], "found_in": ["run-1", "run-2"], "refusal": "The review ended before this send was answered.", "only_with": {"lifecycle": ["closed", "withdrawn", "replaced"]}},
    {"id": "idle", "part": "answer", "label": "No answer waits on Compass", "read": "files", "quiet": true, "final": false, "look": "state_answer_idle", "message": "No answer is waiting on Compass.", "allows": [], "found_in": ["fault-answer-state"]},
    {"id": "saved_waiting", "part": "answer", "label": "Answer saved, Compass has not taken it", "read": "files", "quiet": false, "final": false, "look": "state_answer_saved_waiting", "message": "Answer saved. Waiting for Compass to take it.", "allows": [], "found_in": ["fault-answer-state"], "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "taken", "part": "answer", "label": "Compass took the answer and is acting", "read": "files", "quiet": false, "final": false, "look": "state_answer_taken", "message": "Compass took your answer and is acting on it.", "allows": [], "found_in": ["fault-answer-state"], "only_with": {"lifecycle": ["open", "part_answered", "all_answered"]}},
    {"id": "listening", "part": "agent", "label": "Listening", "read": "live", "quiet": false, "final": false, "look": "state_agent_listening", "message": "Compass is listening.", "allows": [], "found_in": ["research-8", "decision-2"], "live_in": "agent turn", "only_with": {"lifecycle": ["requested", "open", "part_answered", "all_answered"]}},
    {"id": "not_listening", "part": "agent", "label": "Not listening", "read": "live", "quiet": false, "final": false, "look": "state_agent_not_listening", "message": "Compass is not listening.", "allows": [], "found_in": ["run-1", "decision-2"], "live_in": "agent turn", "only_with": {"lifecycle": ["requested", "open", "part_answered", "all_answered"]}},
    {"id": "busy", "part": "agent", "label": "Busy with a send", "read": "live", "quiet": true, "final": false, "look": "state_agent_busy", "message": "Claude Code is open and busy with your send.", "allows": [], "found_in": ["research-8", "decision-2"], "live_in": "agent turn"},
    {"id": "session_gone", "part": "agent", "label": "Claude Code closed", "read": "live", "quiet": false, "final": false, "look": "state_agent_session_gone", "message": "Compass is not running. Open Claude Code here and send any message.", "allows": [], "found_in": ["run-1", "decision-2"], "live_in": "agent turn"},
    {"id": "ended", "part": "agent", "label": "Waiting command ended with the review", "read": "live", "quiet": true, "final": true, "look": "state_agent_ended", "message": "Compass stopped listening because the review ended.", "allows": [], "found_in": ["research-8"], "live_in": "agent turn", "only_with": {"lifecycle": ["closed", "withdrawn", "replaced"]}},
    {"id": "connected", "part": "connection", "label": "Connected", "read": "live", "quiet": true, "final": false, "look": "state_connection_connected", "message": "Connected to the review service.", "allows": ["send"], "found_in": ["research-8"], "live_in": "service memory"},
    {"id": "reconnecting", "part": "connection", "label": "Connection lost", "read": "live", "quiet": false, "final": false, "look": "state_connection_reconnecting", "message": "Lost the review service. Trying again.", "allows": [], "found_in": ["research-8"], "live_in": "page memory", "refusal": "The page is not connected to the review service."},
    {"id": "service_down", "part": "connection", "label": "Service stopped", "read": "live", "quiet": false, "final": false, "look": "state_connection_service_down", "message": "The review service is not running.", "allows": [], "found_in": ["research-8", "run-2"], "live_in": "service memory", "refusal": "The review service is not running."},
    {"id": "restarted", "part": "connection", "label": "Service restarted", "read": "live", "quiet": false, "final": false, "look": "state_connection_restarted", "message": "The review service restarted. Your page is catching up.", "allows": [], "found_in": ["research-8", "run-1", "run-2"], "live_in": "service memory", "refusal": "The page is catching up with the restarted service."},
    {"id": "other_port", "part": "connection", "label": "Service at another address", "read": "live", "quiet": false, "final": false, "look": "state_connection_other_port", "message": "The review service moved to another address.", "allows": [], "found_in": ["research-8", "run-2"], "live_in": "service memory", "refusal": "The review service runs at another address."},
    {"id": "wrong_project", "part": "connection", "label": "Address held by another project", "read": "live", "quiet": false, "final": false, "look": "state_connection_wrong_project", "message": "Another project now holds this review address.", "allows": [], "found_in": ["research-8"], "live_in": "service memory", "refusal": "Another project holds the address of this review."},
    {"id": "idle", "part": "page", "label": "Idle", "read": "live", "quiet": true, "final": false, "look": "state_page_idle", "message": "Ready for your notes.", "allows": [], "found_in": ["research-8"], "live_in": "page memory"},
    {"id": "writing", "part": "page", "label": "Writing a note", "read": "live", "quiet": true, "final": false, "look": "state_page_writing", "message": "Saving your note.", "allows": [], "found_in": ["research-8"], "live_in": "page memory"},
    {"id": "stale", "part": "page", "label": "Out of date", "read": "live", "quiet": false, "final": false, "look": "state_page_stale", "message": "This page is out of date and will reload.", "allows": [], "found_in": ["research-8", "run-2"], "live_in": "service memory"},
    {"id": "reloading", "part": "page", "label": "Reloading", "read": "live", "quiet": false, "final": false, "look": "state_page_reloading", "message": "Reloading the page.", "allows": [], "found_in": ["research-8"], "live_in": "page memory"},
    {"id": "rebuilt", "part": "page", "label": "Rebuilt page", "read": "live", "quiet": false, "final": false, "look": "state_page_rebuilt", "message": "The page was rebuilt. Your drafts are kept.", "allows": [], "found_in": ["research-8"], "live_in": "page memory"},
    {"id": "offer_newer", "part": "page", "label": "Newer review waits", "read": "live", "quiet": false, "final": true, "look": "state_page_offer_newer", "message": "A newer review is waiting. Open it.", "allows": [], "found_in": ["research-8"], "live_in": "page memory", "only_with": {"lifecycle": ["replaced"]}},
    {"id": "owner", "part": "tab", "label": "This tab takes notes", "read": "live", "quiet": true, "final": false, "look": "state_tab_owner", "message": "This tab takes your notes.", "allows": ["send", "note", "approve", "changes", "finish"], "found_in": ["run-2", "decision-5"], "live_in": "service memory", "refusal": "This tab already holds the review."},
    {"id": "other_tab", "part": "tab", "label": "Open in another tab", "read": "live", "quiet": false, "final": false, "look": "state_tab_other_tab", "message": "This review is open in another tab.", "allows": ["use_tab"], "found_in": ["run-2", "decision-5"], "live_in": "service memory", "refusal": "This review is open in another tab."},
    {"id": "unanswered", "part": "verdict", "label": "Not answered", "read": "files", "quiet": true, "final": false, "look": "state_verdict_unanswered", "message": "Not answered yet.", "allows": ["approve", "changes"], "found_in": ["research-8"]},
    {"id": "approved", "part": "verdict", "label": "Approved", "read": "files", "quiet": true, "final": false, "look": "state_verdict_approved", "message": "You approved this document.", "allows": ["changes"], "found_in": ["research-8", "run-4"], "refusal": "Already approved."},
    {"id": "changes", "part": "verdict", "label": "Changes asked", "read": "files", "quiet": true, "final": false, "look": "state_verdict_changes", "message": "You asked for changes.", "allows": ["approve"], "found_in": ["research-8", "run-4"], "refusal": "Already asked for changes."},
    {"id": "no_next", "part": "next", "label": "No next version", "read": "files", "quiet": true, "final": false, "look": "state_next_no_next", "message": "No next version yet.", "allows": [], "found_in": ["research-8"]},
    {"id": "preparing", "part": "next", "label": "Preparing the next version", "read": "files", "quiet": false, "final": false, "look": "state_next_preparing", "message": "Compass is preparing the next version.", "allows": [], "found_in": ["research-8"]},
    {"id": "next_ready", "part": "next", "label": "Next version ready", "read": "files", "quiet": false, "final": false, "look": "state_next_next_ready", "message": "The next version is ready.", "allows": [], "found_in": ["research-8"]}
   ],
   "events": [
    {"id": "page_claims", "part": "lifecycle", "from": ["requested"], "to": "open", "by": "page", "when": "a page, bar or editor window opens the review and writes the seen mark", "kind": "change", "look": "event_lifecycle_page_claims", "message": "You opened the review.", "found_in": ["research-8", "run-4"]},
    {"id": "first_answer", "part": "lifecycle", "from": ["open"], "to": "part_answered", "by": "human", "when": "one document of several is answered", "kind": "change", "look": "event_lifecycle_first_answer", "message": "Answer saved for one document.", "found_in": ["research-8"]},
    {"id": "only_answer", "part": "lifecycle", "from": ["open"], "to": "all_answered", "by": "human", "when": "the only document, or every document at once, is answered", "kind": "change", "look": "event_lifecycle_only_answer", "message": "Your answer is saved.", "found_in": ["research-8"]},
    {"id": "last_answer", "part": "lifecycle", "from": ["part_answered"], "to": "all_answered", "by": "human", "when": "the last open document is answered", "kind": "change", "look": "event_lifecycle_last_answer", "message": "Last document answered.", "found_in": ["research-8"]},
    {"id": "answer_revised", "part": "lifecycle", "from": ["all_answered"], "to": "=", "by": "human", "when": "a document is answered again with another verdict", "kind": "keeps", "look": "event_lifecycle_answer_revised", "message": "Answer changed. Compass keeps the old one on record.", "found_in": ["research-8"]},
    {"id": "finish_pressed", "part": "lifecycle", "from": ["requested", "open", "part_answered", "all_answered"], "to": "closed", "by": "human", "when": "Finish review or Done is pressed and Compass is not working; the service route and the library do not require a page to have claimed the review, so a review nobody opened can be finished", "kind": "change", "look": "event_lifecycle_finish_pressed", "message": "Review finished. Compass has your answers.", "found_in": ["research-8"]},
    {"id": "finish_refused_working", "part": "lifecycle", "from": ["requested", "open", "part_answered", "all_answered"], "to": "=", "by": "human", "when": "Finish review is pressed while Compass works on a send", "kind": "refusal", "look": "event_lifecycle_finish_refused_working", "message": "Finish refused: Compass is still working on your send.", "found_in": ["research-8"]},
    {"id": "finish_refused_open_questions", "part": "lifecycle", "from": ["requested", "open", "part_answered", "all_answered"], "to": "=", "by": "service", "when": "Finish review is pressed while a question card of a listed document has no answer; the service refuses it", "kind": "refusal", "look": "event_lifecycle_finish_refused_open_questions", "message": "Finish refused: questions are still open.", "found_in": ["spec-052"]},
    {"id": "close_command", "part": "lifecycle", "from": ["requested", "open", "part_answered", "all_answered"], "to": "closed", "by": "agent", "when": "the agent runs the close command", "kind": "change", "look": "event_lifecycle_close_command", "message": "Compass closed the review.", "found_in": ["research-8"]},
    {"id": "time_closes", "part": "lifecycle", "from": ["all_answered"], "to": "closed", "by": "time", "when": "a day passes after the last answer and Compass has taken every answer and send", "kind": "change", "look": "event_lifecycle_time_closes", "message": "Closed after a day with no change.", "found_in": ["research-8"]},
    {"id": "cancelled", "part": "lifecycle", "from": ["requested", "open", "part_answered"], "to": "withdrawn", "by": "agent", "when": "the agent cancels the review and removes the request; a withdrawn review lists no document, so its verdict part holds no state and no document asks for changes", "kind": "change", "look": "event_lifecycle_cancelled", "message": "Compass withdrew the review.", "found_in": ["research-8", "run-2"]},
    {"id": "newer_review", "part": "lifecycle", "from": ["requested", "open", "part_answered", "all_answered"], "to": "replaced", "by": "agent", "when": "a newer review lists the same documents; the older review gets a moved mark and a closed mark from the service and from the editor window alike (the editor window writes neither today)", "kind": "change", "look": "event_lifecycle_newer_review", "message": "A newer review took over these documents.", "found_in": ["research-8", "run-2", "run-4"]},
    {"id": "answer_refused_ended", "part": "lifecycle", "from": ["closed", "withdrawn", "replaced"], "to": "=", "by": "human", "when": "a verdict arrives after the review ended, from the page or from an editor window", "kind": "refusal", "look": "event_lifecycle_answer_refused_ended", "message": "Answer refused: the review has ended.", "found_in": ["run-4"]},
    {"id": "send_pressed", "part": "send", "from": ["idle", "done", "touring", "refused", "stopped", "handed_off"], "to": "sending", "by": "human", "when": "the page holds notes to send, no round is open and this tab holds the review", "kind": "change", "look": "event_send_send_pressed", "message": "You pressed Send to Compass.", "found_in": ["research-8"]},
    {"id": "save_with_listener", "part": "send", "from": ["sending"], "to": "saved_waiting", "by": "service", "when": "the send file is written and a waiting command runs", "kind": "change", "look": "event_send_save_with_listener", "message": "Your send is saved for Compass to pick up.", "found_in": ["research-8", "run-1"]},
    {"id": "save_without_listener", "part": "send", "from": ["sending"], "to": "saved_unheard", "by": "service", "when": "the send file is written and no waiting command runs", "kind": "change", "look": "event_send_save_without_listener", "message": "Your send is saved. Nobody is listening yet.", "found_in": ["run-1", "decision-3"]},
    {"id": "send_failed", "part": "send", "from": ["sending"], "to": "refused", "by": "service", "when": "the service refuses, does not answer, or the editor host cannot write the send file", "kind": "change", "look": "event_send_send_failed", "message": "The send did not go through.", "found_in": ["research-8", "run-1", "run-2"]},
    {"id": "reload_during_send", "part": "send", "from": ["sending"], "to": "refused", "by": "page", "when": "the page reloads while the send is in flight", "kind": "change", "look": "event_send_reload_during_send", "message": "The page reloaded while sending.", "found_in": ["run-1"]},
    {"id": "repeat_send_kept_once", "part": "send", "from": ["refused"], "to": "=", "by": "service", "when": "a send was saved but its answer was lost, and the same notes are sent again", "kind": "keeps", "look": "event_send_repeat_send_kept_once", "message": "The same send arrived twice and was kept once.", "found_in": ["run-2"]},
    {"id": "send_back_on", "part": "send", "from": ["refused"], "to": "idle", "by": "page", "when": "the page turns Send on again after a failed send", "kind": "change", "look": "event_send_send_back_on", "message": "Send is on again.", "found_in": ["research-8"]},
    {"id": "listener_lost", "part": "send", "from": ["saved_waiting"], "to": "saved_unheard", "by": "agent", "when": "the waiting command stops before it takes the send", "kind": "change", "look": "event_send_listener_lost", "message": "Compass stopped listening before it took your send.", "found_in": ["run-1"]},
    {"id": "waiter_takes_send", "part": "send", "from": ["saved_waiting", "saved_unheard"], "to": "taken", "by": "agent", "when": "a waiting command claims the send before printing it and writes its marker", "kind": "change", "look": "event_send_waiter_takes_send", "message": "Compass picked up your notes.", "found_in": ["research-8", "run-1", "decision-3"]},
    {"id": "second_waiter_refused", "part": "send", "from": ["taken"], "to": "=", "by": "agent", "when": "a second waiting command asks for a send that is already claimed", "kind": "refusal", "look": "event_send_second_waiter_refused", "message": "A second request for this send was refused.", "found_in": ["run-2"]},
    {"id": "delivery_repeated", "part": "send", "from": ["saved_waiting"], "to": "=", "by": "agent", "when": "a waiting command stopped after printing and before its marker, so the next one prints the send again", "kind": "keeps", "look": "event_send_delivery_repeated", "message": "The same send was given to Compass a second time.", "found_in": ["run-1", "run-2"]},
    {"id": "agent_working", "part": "send", "from": ["taken"], "to": "working", "by": "agent", "when": "the agent sets the working status", "kind": "change", "look": "event_send_agent_working", "message": "Compass started on your notes.", "found_in": ["research-8"]},
    {"id": "agent_done", "part": "send", "from": ["taken", "working", "stopped", "handed_off"], "to": "done", "by": "agent", "when": "the agent sets the done status for this round", "kind": "change", "look": "event_send_agent_done", "message": "Compass finished your round.", "found_in": ["research-8"]},
    {"id": "stale_done_ignored", "part": "send", "from": ["saved_waiting", "saved_unheard"], "to": "=", "by": "files", "when": "a done status of an earlier round is held while the new send is untaken", "kind": "keeps", "look": "event_send_stale_done_ignored", "message": "The earlier round's finish was ignored for your new send.", "found_in": ["run-1"]},
    {"id": "agent_stopped", "part": "send", "from": ["idle", "taken", "working"], "to": "stopped", "by": "files", "when": "the turn of the owning session ends with the work unfinished, or with no turn record a working status goes stall_seconds with no progress and no waiting command", "kind": "change", "look": "event_send_agent_stopped", "message": "Compass stopped without finishing.", "found_in": ["run-1"]},
    {"id": "agent_hands_off", "part": "send", "from": ["idle", "taken", "working", "stopped"], "to": "handed_off", "by": "files", "when": "after a changes answer the same session asks for another review that waits on the human and no newer review lists these documents", "kind": "change", "look": "event_send_agent_hands_off", "message": "Compass put this off until you answer another review.", "found_in": ["fault-stuck-working"]},
    {"id": "agent_returns", "part": "send", "from": ["stopped", "handed_off"], "to": "working", "by": "files", "when": "a turn of the owning session runs again, or a working status is written, once no other review is waited on", "kind": "change", "look": "event_send_agent_returns", "message": "Compass came back to your notes.", "found_in": ["decision-3"]},
    {"id": "tour_starts", "part": "send", "from": ["done"], "to": "touring", "by": "page", "when": "a tour of the changes is stored and not yet seen", "kind": "change", "look": "event_send_tour_starts", "message": "The tour of changes starts.", "found_in": ["research-8"]},
    {"id": "tour_ends", "part": "send", "from": ["touring"], "to": "done", "by": "page", "when": "the tour is ended or finished", "kind": "change", "look": "event_send_tour_ends", "message": "The tour of changes ended.", "found_in": ["research-8"]},
    {"id": "send_stranded", "part": "send", "from": ["saved_waiting", "saved_unheard", "taken", "working", "stopped", "handed_off"], "to": "stranded", "by": "files", "when": "the review is withdrawn or replaced while the send is outstanding", "kind": "change", "look": "event_send_send_stranded", "message": "The review ended with your send unanswered.", "found_in": ["run-1", "run-2"]},
    {"id": "send_refused_nothing", "part": "send", "from": ["idle", "done"], "to": "=", "by": "page", "when": "Send is pressed with no open notes and no changed answers", "kind": "refusal", "look": "event_send_send_refused_nothing", "message": "Nothing to send: no open notes and no changed answers.", "found_in": ["research-8"]},
    {"id": "reload_keeps_send", "part": "send", "from": ["saved_waiting", "saved_unheard", "taken", "working", "stopped", "handed_off"], "to": "=", "by": "page", "when": "the page reloads and reads the send state from the files", "kind": "keeps", "look": "event_send_reload_keeps_send", "message": "The reloaded page shows the saved send.", "found_in": ["run-1"]},
    {"id": "wait_started", "part": "agent", "from": ["not_listening", "busy"], "to": "listening", "by": "agent", "when": "the agent starts a waiting command", "kind": "change", "look": "event_agent_wait_started", "message": "Compass started listening.", "found_in": ["research-8"]},
    {"id": "wait_stopped", "part": "agent", "from": ["listening"], "to": "not_listening", "by": "agent", "when": "the waiting command stops without handing on a send", "kind": "change", "look": "event_agent_wait_stopped", "message": "Compass stopped listening.", "found_in": ["run-1", "decision-2"]},
    {"id": "wait_hands_on", "part": "agent", "from": ["listening"], "to": "busy", "by": "agent", "when": "the waiting command hands on a send or an answer", "kind": "change", "look": "event_agent_wait_hands_on", "message": "Your send was passed on to Compass to work on.", "found_in": ["research-8"]},
    {"id": "turn_ends", "part": "agent", "from": ["busy"], "to": "not_listening", "by": "agent", "when": "the agent ends its turn without a new waiting command", "kind": "change", "look": "event_agent_turn_ends", "message": "Compass finished and is not listening.", "found_in": ["run-1"]},
    {"id": "session_ends", "part": "agent", "from": ["listening", "busy", "not_listening"], "to": "session_gone", "by": "agent", "when": "Claude Code is closed or crashes", "kind": "change", "look": "event_agent_session_ends", "message": "Claude Code was closed.", "found_in": ["run-1", "decision-2"]},
    {"id": "session_returns", "part": "agent", "from": ["session_gone"], "to": "not_listening", "by": "agent", "when": "Claude Code is opened again on the project", "kind": "change", "look": "event_agent_session_returns", "message": "Claude Code was opened again.", "found_in": ["decision-3"]},
    {"id": "wait_sees_end", "part": "agent", "from": ["listening"], "to": "ended", "by": "files", "when": "the waiting command finds the review closed, withdrawn or replaced", "kind": "change", "look": "event_agent_wait_sees_end", "message": "Compass saw the review end and stopped listening.", "found_in": ["research-8"]},
    {"id": "stream_lost", "part": "connection", "from": ["connected"], "to": "reconnecting", "by": "page", "when": "the page loses its event stream", "kind": "change", "look": "event_connection_stream_lost", "message": "The connection to the service dropped.", "found_in": ["research-8"]},
    {"id": "stream_back", "part": "connection", "from": ["reconnecting"], "to": "connected", "by": "page", "when": "the browser reconnects and the service knows the page", "kind": "change", "look": "event_connection_stream_back", "message": "The connection is back.", "found_in": ["research-8"]},
    {"id": "service_stops", "part": "connection", "from": ["reconnecting"], "to": "service_down", "by": "service", "when": "the service stops after idle time, crashes or is stopped", "kind": "change", "look": "event_connection_service_stops", "message": "The review service stopped.", "found_in": ["research-8", "run-2"]},
    {"id": "service_respawns", "part": "connection", "from": ["reconnecting"], "to": "restarted", "by": "service", "when": "the service restarts on the same address with empty page memory", "kind": "change", "look": "event_connection_service_respawns", "message": "The review service restarted on the same address.", "found_in": ["research-8", "run-2"]},
    {"id": "restart_catches_up", "part": "connection", "from": ["restarted"], "to": "connected", "by": "page", "when": "the page reconnects and the service rebuilds its page memory from the files and merges the page's notes with the saved ones, keeping resolved marks", "kind": "change", "look": "event_connection_restart_catches_up", "message": "The page caught up with the restarted service.", "found_in": ["run-2"]},
    {"id": "service_moves", "part": "connection", "from": ["service_down"], "to": "other_port", "by": "service", "when": "a new service starts on another address", "kind": "change", "look": "event_connection_service_moves", "message": "A review service started at another address.", "found_in": ["research-8", "run-2"]},
    {"id": "port_taken", "part": "connection", "from": ["service_down"], "to": "wrong_project", "by": "service", "when": "another project's service now holds the address", "kind": "change", "look": "event_connection_port_taken", "message": "Another project took the address.", "found_in": ["research-8"]},
    {"id": "page_follows", "part": "connection", "from": ["other_port"], "to": "connected", "by": "page", "when": "the page reads the new address from the service file", "kind": "change", "look": "event_connection_page_follows", "message": "The page found the new address.", "found_in": ["run-2"]},
    {"id": "port_freed", "part": "connection", "from": ["wrong_project"], "to": "reconnecting", "by": "service", "when": "the other project's service stops", "kind": "change", "look": "event_connection_port_freed", "message": "The address is free again.", "found_in": ["research-8"]},
    {"id": "service_back", "part": "connection", "from": ["service_down"], "to": "connected", "by": "service", "when": "the service runs again on the same address", "kind": "change", "look": "event_connection_service_back", "message": "The review service is running again.", "found_in": ["research-8"]},
    {"id": "answer_written", "part": "answer", "from": ["idle", "taken"], "to": "saved_waiting", "by": "the page", "when": "the human presses Approve or Needs changes and the answer is written to the review's files", "kind": "change", "look": "event_answer_answer_written", "message": "Your answer was saved for Compass.", "found_in": ["fault-answer-state"]},
    {"id": "waiter_takes_answer", "part": "answer", "from": ["saved_waiting"], "to": "taken", "by": "a waiting command", "when": "a waiting command hands the answer on and writes its taken marker", "kind": "change", "look": "event_answer_waiter_takes_answer", "message": "Compass picked up your answer.", "found_in": ["fault-answer-state"]},
    {"id": "agent_done_with_answer", "part": "answer", "from": ["taken"], "to": "idle", "by": "agent", "when": "the agent sets the done status after it took the answer", "kind": "change", "look": "event_answer_agent_done_with_answer", "message": "Compass finished acting on your answer.", "found_in": ["fault-answer-state"]},
    {"id": "answer_ends_with_review", "part": "answer", "from": ["saved_waiting", "taken"], "to": "idle", "by": "files", "when": "the review is closed, withdrawn or replaced while an answer waits", "kind": "change", "look": "event_answer_answer_ends_with_review", "message": "The review ended, so no answer waits on Compass.", "found_in": ["fault-answer-state"]},
    {"id": "note_typed", "part": "page", "from": ["idle"], "to": "writing", "by": "human", "when": "the human types or changes a note", "kind": "change", "look": "event_page_note_typed", "message": "You are typing a note.", "found_in": ["research-8"]},
    {"id": "note_saved", "part": "page", "from": ["writing"], "to": "idle", "by": "page", "when": "the note is saved through the service or the editor host", "kind": "change", "look": "event_page_note_saved", "message": "Your note is saved.", "found_in": ["research-8"]},
    {"id": "page_file_changed", "part": "page", "from": ["idle", "writing"], "to": "stale", "by": "service", "when": "the page file differs from the one the page was served", "kind": "change", "look": "event_page_page_file_changed", "message": "The page was changed on disk while it was open.", "found_in": ["research-8", "run-2"]},
    {"id": "reload_when_quiet", "part": "page", "from": ["stale"], "to": "reloading", "by": "page", "when": "Compass is not working on a send and the posts are saved", "kind": "change", "look": "event_page_reload_when_quiet", "message": "Compass is not working, so the page reloads.", "found_in": ["research-8"]},
    {"id": "reload_finished", "part": "page", "from": ["reloading"], "to": "idle", "by": "page", "when": "the page boots from the saved state", "kind": "change", "look": "event_page_reload_finished", "message": "The page reloaded with your saved state.", "found_in": ["research-8"]},
    {"id": "rebuilt_replays", "part": "page", "from": ["reloading"], "to": "rebuilt", "by": "page", "when": "the rebuilt page boots with kept drafts and an unseen tour", "kind": "change", "look": "event_page_rebuilt_replays", "message": "The rebuilt page opened with your drafts and the tour.", "found_in": ["research-8"]},
    {"id": "replay_done", "part": "page", "from": ["rebuilt"], "to": "idle", "by": "page", "when": "the drafts are back in place and the tour has played or been skipped", "kind": "change", "look": "event_page_replay_done", "message": "Drafts and tour are back on the page.", "found_in": ["research-8"]},
    {"id": "newer_with_unsaved", "part": "page", "from": ["idle", "writing"], "to": "offer_newer", "by": "page", "when": "a newer review exists and the page holds unsaved text", "kind": "change", "look": "event_page_newer_with_unsaved", "message": "A newer review waits while you have unsaved text.", "found_in": ["research-8"]},
    {"id": "second_tab_opens", "part": "tab", "from": ["owner"], "to": "=", "by": "page", "when": "another tab opens this review", "kind": "keeps", "look": "event_tab_second_tab_opens", "message": "A second tab opened this review.", "found_in": ["run-2", "decision-5"]},
    {"id": "tab_loses_review", "part": "tab", "from": ["owner"], "to": "other_tab", "by": "service", "when": "another tab takes the review", "kind": "change", "look": "event_tab_tab_loses_review", "message": "Another tab took over this review.", "found_in": ["run-2", "decision-5"]},
    {"id": "use_this_tab", "part": "tab", "from": ["other_tab"], "to": "owner", "by": "human", "when": "the human presses Use this tab", "kind": "change", "look": "event_tab_use_this_tab", "message": "You took the review into this tab.", "found_in": ["decision-5"]},
    {"id": "rival_answer_refused", "part": "verdict", "from": ["unanswered", "approved", "changes"], "to": "=", "by": "service", "when": "another surface already wrote an answer for this document and the later answer would replace it", "kind": "refusal", "look": "event_verdict_rival_answer_refused", "message": "Another window already answered, so this answer was refused.", "found_in": ["run-4"]},
    {"id": "approve_pressed", "part": "verdict", "from": ["unanswered", "changes"], "to": "approved", "by": "human", "when": "Approve this document is pressed and Compass is not working", "kind": "change", "look": "event_verdict_approve_pressed", "message": "Approval saved.", "found_in": ["research-8", "run-4"]},
    {"id": "changes_pressed", "part": "verdict", "from": ["unanswered", "approved"], "to": "changes", "by": "human", "when": "Needs changes is pressed with a note and Compass is not working", "kind": "change", "look": "event_verdict_changes_pressed", "message": "Request for changes saved.", "found_in": ["research-8", "run-4"]},
    {"id": "same_answer_again", "part": "verdict", "from": ["approved"], "to": "=", "by": "human", "when": "the same verdict is sent twice", "kind": "refusal", "look": "event_verdict_same_answer_again", "message": "The same answer was already sent to Compass.", "found_in": ["research-8", "run-4"]},
    {"id": "finish_approves", "part": "verdict", "from": ["unanswered", "changes"], "to": "approved", "by": "human", "when": "Finish review approves what is still open", "kind": "change", "look": "event_verdict_finish_approves", "message": "Finish review approved what was left.", "found_in": ["research-8"]},
    {"id": "answer_refused_working", "part": "verdict", "from": ["unanswered", "approved", "changes"], "to": "=", "by": "human", "when": "a verdict is pressed while Compass works on a send", "kind": "refusal", "look": "event_verdict_answer_refused_working", "message": "Answer refused: Compass is working on your send.", "found_in": ["decision-4", "research-8"]},
    {"id": "approve_refused_open_questions", "part": "verdict", "from": ["unanswered", "changes"], "to": "=", "by": "service", "when": "Approve this document is pressed while a question card of the document has no answer; the page keeps the button off and the service refuses the answer, and Needs changes stays available", "kind": "refusal", "look": "event_verdict_approve_refused_open_questions", "message": "Answer the {n} open questions first.", "found_in": ["spec-052"]},
    {"id": "changes_pending", "part": "next", "from": ["no_next"], "to": "preparing", "by": "agent", "when": "a document holds changes and no next review exists yet", "kind": "change", "look": "event_next_changes_pending", "message": "A document holds changes, so Compass starts the next version.", "found_in": ["research-8"]},
    {"id": "next_exists", "part": "next", "from": ["preparing"], "to": "next_ready", "by": "agent", "when": "the next review is written", "kind": "change", "look": "event_next_next_exists", "message": "The next version exists.", "found_in": ["research-8"]},
    {"id": "last_changes_approved", "part": "next", "from": ["preparing"], "to": "no_next", "by": "human", "when": "the last document asking for changes is answered approved, by an Approve press or by Finish review, so no next version is wanted", "kind": "change", "look": "event_next_last_changes_approved", "message": "No document asks for changes now, so no next version is needed.", "found_in": ["run-tests"]},
    {"id": "time_drops_next", "part": "next", "from": ["preparing"], "to": "no_next", "by": "time", "when": "a day passes after the last answer and the review is closed by time with no next review written", "kind": "change", "look": "event_next_time_drops_next", "message": "A day passed with no next version, so Compass dropped it.", "found_in": ["run-tests"]},
    {"id": "cancel_drops_next", "part": "next", "from": ["preparing"], "to": "no_next", "by": "agent", "when": "the review is withdrawn while a next version is being prepared; a withdrawn review lists no document, so none asks for changes", "kind": "change", "look": "event_next_cancel_drops_next", "message": "The review was withdrawn, so no next version is coming.", "found_in": ["run-tests"]},
    {"id": "next_opened", "part": "next", "from": ["next_ready"], "to": "no_next", "by": "human", "when": "the human moves to the next version", "kind": "change", "look": "event_next_next_opened", "message": "You moved to the next version.", "found_in": ["research-8"]}
   ],
   "looks": {
    "state_lifecycle_requested": {},
    "state_lifecycle_open": {},
    "state_lifecycle_part_answered": {},
    "state_lifecycle_all_answered": {},
    "state_lifecycle_closed": {},
    "state_lifecycle_withdrawn": {},
    "state_lifecycle_replaced": {},
    "state_send_idle": {},
    "state_send_sending": {},
    "state_send_refused": {},
    "state_send_saved_waiting": {},
    "state_send_saved_unheard": {},
    "state_send_taken": {},
    "state_send_working": {},
    "state_send_stopped": {},
    "state_send_handed_off": {},
    "state_send_done": {},
    "state_send_touring": {},
    "state_send_stranded": {},
    "state_answer_idle": {},
    "state_answer_saved_waiting": {},
    "state_answer_taken": {},
    "event_answer_answer_written": {},
    "event_answer_waiter_takes_answer": {},
    "event_answer_agent_done_with_answer": {},
    "event_answer_answer_ends_with_review": {},
    "state_agent_listening": {},
    "state_agent_not_listening": {},
    "state_agent_busy": {},
    "state_agent_session_gone": {},
    "state_agent_ended": {},
    "state_connection_connected": {},
    "state_connection_reconnecting": {},
    "state_connection_service_down": {},
    "state_connection_restarted": {},
    "state_connection_other_port": {},
    "state_connection_wrong_project": {},
    "state_page_idle": {},
    "state_page_writing": {},
    "state_page_stale": {},
    "state_page_reloading": {},
    "state_page_rebuilt": {},
    "state_page_offer_newer": {},
    "state_tab_owner": {},
    "state_tab_other_tab": {},
    "state_verdict_unanswered": {},
    "state_verdict_approved": {},
    "state_verdict_changes": {},
    "state_next_no_next": {},
    "state_next_preparing": {},
    "state_next_next_ready": {},
    "event_lifecycle_page_claims": {},
    "event_lifecycle_first_answer": {},
    "event_lifecycle_only_answer": {},
    "event_lifecycle_last_answer": {},
    "event_lifecycle_answer_revised": {},
    "event_lifecycle_finish_pressed": {},
    "event_lifecycle_finish_refused_working": {},
    "event_lifecycle_finish_refused_open_questions": {},
    "event_lifecycle_close_command": {},
    "event_lifecycle_time_closes": {},
    "event_lifecycle_cancelled": {},
    "event_lifecycle_newer_review": {},
    "event_lifecycle_answer_refused_ended": {},
    "event_send_send_pressed": {},
    "event_send_save_with_listener": {},
    "event_send_save_without_listener": {},
    "event_send_send_failed": {},
    "event_send_reload_during_send": {},
    "event_send_repeat_send_kept_once": {},
    "event_send_send_back_on": {},
    "event_send_listener_lost": {},
    "event_send_waiter_takes_send": {},
    "event_send_second_waiter_refused": {},
    "event_send_delivery_repeated": {},
    "event_send_agent_working": {},
    "event_send_agent_done": {},
    "event_send_stale_done_ignored": {},
    "event_send_agent_stopped": {},
    "event_send_agent_returns": {},
    "event_send_agent_hands_off": {},
    "event_send_tour_starts": {},
    "event_send_tour_ends": {},
    "event_send_send_stranded": {},
    "event_send_send_refused_nothing": {},
    "event_send_reload_keeps_send": {},
    "event_agent_wait_started": {},
    "event_agent_wait_stopped": {},
    "event_agent_wait_hands_on": {},
    "event_agent_turn_ends": {},
    "event_agent_session_ends": {},
    "event_agent_session_returns": {},
    "event_agent_wait_sees_end": {},
    "event_connection_stream_lost": {},
    "event_connection_stream_back": {},
    "event_connection_service_stops": {},
    "event_connection_service_respawns": {},
    "event_connection_restart_catches_up": {},
    "event_connection_service_moves": {},
    "event_connection_port_taken": {},
    "event_connection_page_follows": {},
    "event_connection_port_freed": {},
    "event_connection_service_back": {},
    "event_page_note_typed": {},
    "event_page_note_saved": {},
    "event_page_page_file_changed": {},
    "event_page_reload_when_quiet": {},
    "event_page_reload_finished": {},
    "event_page_rebuilt_replays": {},
    "event_page_replay_done": {},
    "event_page_newer_with_unsaved": {},
    "event_tab_second_tab_opens": {},
    "event_tab_tab_loses_review": {},
    "event_tab_use_this_tab": {},
    "event_verdict_rival_answer_refused": {},
    "event_verdict_approve_pressed": {},
    "event_verdict_changes_pressed": {},
    "event_verdict_same_answer_again": {},
    "event_verdict_finish_approves": {},
    "event_verdict_answer_refused_working": {},
    "event_verdict_approve_refused_open_questions": {},
    "event_next_changes_pending": {},
    "event_next_next_exists": {},
    "event_next_last_changes_approved": {},
    "event_next_time_drops_next": {},
    "event_next_cancel_drops_next": {},
    "event_next_next_opened": {}
   },
   "priority": [
    "tab.other_tab",
    "page.offer_newer",
    "send.stranded",
    "lifecycle.replaced",
    "lifecycle.withdrawn",
    "lifecycle.closed",
    "connection.wrong_project",
    "connection.service_down",
    "connection.other_port",
    "connection.restarted",
    "connection.reconnecting",
    "page.stale",
    "page.reloading",
    "page.rebuilt",
    "send.refused",
    "send.stopped",
    "send.handed_off",
    "agent.session_gone",
    "send.sending",
    "send.saved_unheard",
    "send.saved_waiting",
    "send.taken",
    "send.working",
    "answer.saved_waiting",
    "answer.taken",
    "send.touring",
    "send.done",
    "agent.not_listening",
    "agent.listening"
   ],
   "rest": "agent.listening"
  };
  // MACHINE end

  const RECHECK_SECONDS = 30;

  // Whether a `done` status was written after every send and answer handed on.
  function covers(status, facts) {
    return [["after_send", facts.taken_send], ["after_answers", facts.taken_answers]]
      .every(([field, count]) => !Number.isInteger(status[field]) || status[field] >= count);
  }

  // What Compass is doing on a review, from the facts the review's files hold:
  // [state, again]. The state is working, taken, done, stopped, handed_off,
  // session_gone, unheard or rest, or null where the status file says it all;
  // `again` is the seconds after which time alone may change it. The same rule
  // is `judge` in plugin/cli/reviewlib.py, which names each fact.
  function judgeFacts(facts, m = MACHINE) {
    const [state, again] = judgeWork(facts, m);
    const claims = state === "working" || (state === null && !!facts.status && facts.status.state === "working");
    return facts.ended && claims ? ["rest", null] : [state, again];
  }

  // Whether the running turn of the owning session works on this review:
  // Compass wrote a `working` status during the turn, or the turn is the first
  // one begun after the newest answer or send. Where the record does not say
  // which turn is the first, it is a turn begun after them with no turn ended
  // since they were handed on.
  function turnWorksOn(facts, takenAt) {
    const { status, turn } = facts;
    const ended = turn.ended_at;
    const since = turn.started_at === null ? ended : turn.started_at;
    if (status && status.state === "working" && (since === null || (status.at !== null && status.at >= since))) {
      return true;
    }
    if (turn.started_at !== null && facts.asked_at !== null) {
      if (turn.started_at < facts.asked_at) return false;
      if (turn.prior_started_at !== null) return turn.prior_started_at < facts.asked_at;
    }
    return takenAt === null || ended === null || ended < takenAt;
  }

  function judgeWork(facts, m) {
    const { now, status, turn } = facts;
    if (facts.followed || (!facts.newest_send && !facts.answers)) return [null, null];
    const running = !!turn && turn.running && now - turn.at < m.turn_quiet_seconds;
    const pending = facts.newest_send > facts.taken_send || facts.answers > facts.taken_answers;
    if (!pending && status && status.state === "done" && covers(status, facts)) return [null, null];
    if (facts.handoff && !pending) return ["handed_off", RECHECK_SECONDS];
    if (pending) {
      if (!turn || facts.waiter) return [null, turn ? RECHECK_SECONDS : null];
      if (turn.gone) return ["session_gone", null];
      return running ? [null, RECHECK_SECONDS] : ["unheard", null];
    }
    if (facts.settled) return [(facts.answer_taken_at || 0) >= (facts.send_taken_at || 0) ? "rest" : "done", null];
    const taken = [facts.send_taken_at, facts.answer_taken_at].filter((t) => t !== null);
    const takenAt = taken.length ? Math.max(...taken) : null;
    if (!turn) {
      if (!status || status.state !== "working" || !facts.answers) return [null, null];
      const since = [status.at, facts.answered_at, takenAt].filter((t) => t !== null);
      const left = (since.length ? Math.max(...since) : now) + m.stall_seconds - now;
      if (left > 0) return [null, left];
      return facts.waiter ? [null, RECHECK_SECONDS] : ["stopped", null];
    }
    if (turn.gone) return facts.waiter ? [null, RECHECK_SECONDS] : ["session_gone", null];
    if (running && turnWorksOn(facts, takenAt)) return ["working", RECHECK_SECONDS];
    if (takenAt === null) return [null, running ? RECHECK_SECONDS : null];
    const ended = turn.running && !running ? turn.at : turn.ended_at;
    if (ended === null || ended < takenAt) {
      if (running) return ["taken", RECHECK_SECONDS];
      const left = takenAt + m.stall_seconds - now;
      return left > 0 ? ["taken", left] : ["stopped", null];
    }
    if ((facts.answer_taken_at || 0) >= (facts.send_taken_at || 0)) return [facts.verdict === "changes" ? "stopped" : "rest", null];
    return [facts.open_notes ? "stopped" : "done", null];
  }

  const WAITING_STATES = {
    stopped: ["send", "stopped"], session_gone: ["agent", "session_gone"],
    handed_off: ["send", "handed_off"], unheard: ["send", "saved_unheard"],
  };

  // What a page says of a status that waits on the human (stopped,
  // session_gone, handed_off or unheard), or null for any other. The same
  // words as `word_status` in plugin/cli/reviewlib.py.
  function statusWords(status, m = MACHINE) {
    const key = status && Object.prototype.hasOwnProperty.call(WAITING_STATES, status.state)
      ? WAITING_STATES[status.state] : null;
    if (!key) return null;
    if (status.state === "handed_off") return `Waiting for your answer in ${String(status.title || "").replace(/\.+$/, "")}.`;
    const words = m.states.find((s) => s.part === key[0] && s.id === key[1]).message;
    return status.last ? `${words} Last words: ${status.last}` : words;
  }

  const LAST_WORDS_CHARS = 240;

  // What a page is told of Compass on the review at `requestPath`, gathered
  // from the files of the review folder and the turn records beside it: the
  // judged status object, or null where the status file says it all. `now` is in
  // seconds. `io` reads the files, with paths separated by "/": read(path) and
  // list(folder) (the file paths) reject for what is not there, mtime(path)
  // gives milliseconds or null, alive(pid) tells whether a process runs.
  // `gather_facts` and `judge_status` in plugin/cli/reviewlib.py read the same.
  async function readShown(io, requestPath, now, m = MACHINE) {
    const isObject = (v) => !!v && typeof v === "object" && !Array.isArray(v);
    const json = async (path) => {
      try {
        const value = JSON.parse(await io.read(path));
        return isObject(value) ? value : null;
      } catch (e) {
        return null;
      }
    };
    const namesIn = async (folder) => {
      try {
        return (await io.list(folder)).map((path) => path.slice(path.lastIndexOf("/") + 1));
      } catch (e) {
        return [];
      }
    };
    const request = await json(requestPath);
    if (!request || request.read_only) return null;
    const dir = requestPath.slice(0, requestPath.lastIndexOf("/"));
    const suffix = ".request.json";
    const id = requestPath.slice(dir.length + 1, -suffix.length);
    const at = (name) => `${dir}/${name}`;
    const names = await namesIn(dir);
    const held = new Set(names);
    const listed = (req) => (Array.isArray(req.files) ? req.files.map((f) => f.file) : [req.file]);
    const files = listed(request);

    const numbered = (kind) => names
      .filter((n) => n.startsWith(`${id}.${kind}.`))
      .map((name) => ({ name, rest: /^(\d+(?:\.\d+)?)\.json$/.exec(name.slice(id.length + kind.length + 2)) }))
      .filter((e) => e.rest)
      .map((e) => ({ name: e.name, order: e.rest[1].split(".").map(Number) }))
      .sort((a, b) => a.order[0] - b.order[0] || (a.order[1] || 0) - (b.order[1] || 0));
    const taken = (name) => name.replace(/\.json$/, ".taken");
    const mtime = async (name) => {
      const time = await io.mtime(at(name));
      return typeof time === "number" ? time / 1000 : null;
    };
    const stamped = async (body, name) => {
      const stamp = body && typeof body.at === "string" && /(Z|[+-]\d\d:?\d\d)$/.test(body.at) ? Date.parse(body.at) : NaN;
      return Number.isNaN(stamp) ? mtime(name) : stamp / 1000;
    };
    const newest = (times) => {
      const known = times.filter((t) => typeof t === "number");
      return known.length ? Math.max(...known) : null;
    };

    // A file counts when it is a well-formed send or answer of its review, as `reviewlib` reads it.
    const isWord = (word) => word === "approved" || word === "changes";
    const isMark = (e) => isObject(e) && typeof e.file === "string" && typeof e.read === "boolean"
      && (e.note === undefined || e.note === null || typeof e.note === "string") && (!("verdict" in e) || isWord(e.verdict));
    const isAnswer = (body, req) => isObject(body) && body.id === req.id && isWord(body.verdict)
      && ["comments", "edited", "files"].every((key) => body[key] === undefined || Array.isArray(body[key]))
      && (body.files || []).every(isMark);
    const isPartial = (body, req) => {
      if (!isAnswer(body, req) || !body.files || !body.files.length) return false;
      const indexes = body.files.map((e) => e.index);
      const count = listed(req).length;
      return indexes.every((i) => Number.isInteger(i) && i >= 0 && i < count) && new Set(indexes).size === indexes.length;
    };

    // A newer review holds the documents it lists, and the record or page paired with each.
    const stamp = id.slice(0, 15);
    const others = [];
    for (const name of names) {
      // Only a review asked for no earlier than this one can take it over or be waited for.
      if (!name.endsWith(suffix) || name === `${id}${suffix}` || name.slice(0, 15) < stamp) continue;
      const other = await json(at(name));
      if (other) others.push({ id: name.slice(0, -suffix.length), request: other });
    }
    const later = new Set(others.filter((o) => o.id.slice(0, 15) > stamp && o.request.read_only !== true)
      .flatMap((o) => listed(o.request)));
    const partnerOf = { ".md": ".html", ".html": ".md" };
    const split = (name) => {
      const dot = name.lastIndexOf(".");
      return dot > name.lastIndexOf("/") ? [name.slice(0, dot), name.slice(dot)] : [name, ""];
    };
    const paired = (a, b) => split(a)[0] === split(b)[0] && partnerOf[split(a)[1].toLowerCase()] === split(b)[1].toLowerCase();
    const left = new Set(files.map((f, i) => i).filter((i) => !held.has(`${id}.moved.${i}`)
      && !files.some((f, j) => (j === i || paired(files[i], f)) && later.has(f))));
    const followed = !left.size;

    const sends = [];
    const sendNames = [];
    for (const e of numbered("send").filter((x) => x.order.length === 1)) {
      const body = await json(at(e.name));
      if (!body || !Number.isInteger(body.n) || !Number.isInteger(body.index)) continue;
      sendNames.push(e.name);
      if (left.has(body.index)) sends.push(e);
    }
    const takenSends = sends.filter((s) => held.has(taken(s.name)));
    const every = [];
    const words = new Map();
    const keep = (name, body) => every.push({ name, body });
    const whole = held.has(`${id}.verdict.json`) ? await json(at(`${id}.verdict.json`)) : null;
    if (isAnswer(whole, request)) {
      keep(`${id}.verdict.json`, whole);
      files.forEach((f, i) => words.set(i, ((whole.files || [])[i] || {}).verdict || whole.verdict));
    }
    for (const e of numbered("verdict").filter((x) => x.order.length === 1)) {
      const body = await json(at(e.name));
      if (!isPartial(body, request)) continue;
      keep(e.name, body);
      for (const entry of body.files) if (!words.has(entry.index)) words.set(entry.index, entry.verdict || body.verdict);
    }
    const answered = new Set(words.keys());
    for (const e of numbered("revision").filter((x) => x.order.length === 2)) {
      const [index, number] = e.order;
      const body = await json(at(e.name));
      if (number < 1 || !answered.has(index) || !isPartial(body, request) || body.files.length !== 1
        || body.files[0].index !== index) continue;
      keep(e.name, body);
      words.set(index, body.files[0].verdict || body.verdict);
    }
    const covers = (a) => (a.name === `${id}.verdict.json` ? files.map((f, i) => i) : a.body.files.map((e) => e.index));
    const answers = every.filter((a) => covers(a).some((i) => left.has(i)));
    const closedMark = held.has(`${id}.closed`);
    if (!sends.length && !answers.length && !closedMark && !followed) return null;

    const notes = [];
    for (const e of numbered("notes")) notes.push({ name: e.name, index: e.order[0], body: await json(at(e.name)) });
    let status = null;
    let statusName = null;
    for (const file of [...notes, { name: `${id}.progress.json`, body: null }]) {
      const body = file.body || (file.name.endsWith(".progress.json") && held.has(file.name) ? { status: await json(at(file.name)) } : null);
      const found = body && isObject(body.status) ? body.status : null;
      if (found && (found.state === "working" || found.state === "done")) {
        status = found;
        statusName = file.name;
        break;
      }
    }

    const ownerOf = async (reviewId, req) => {
      let session = "";
      try {
        session = (await io.read(at(`${reviewId}.owner`))).trim();
      } catch (e) {
        session = "";
      }
      return session || (typeof req.session === "string" ? req.session : "");
    };
    const session = await ownerOf(id, request);
    const verdict = answers.length
      ? ([...words].some(([i, word]) => left.has(i) && word === "changes") ? "changes" : "approved") : null;
    const answeredAt = newest(await Promise.all(answers.map((a) => stamped(a.body, a.name))));
    const askedAt = newest([answeredAt, ...await Promise.all(sends.slice(-1).map(async (s) =>
      stamped(await json(at(s.name)), s.name)))]);
    const answeredAll = held.has(`${id}.verdict.json`)
      || (files.length > 1 && files.every((f, i) => words.has(i) || held.has(`${id}.moved.${i}`)));
    const newestAnswer = newest(await Promise.all(every.map((a) => stamped(a.body, a.name))));
    const untaken = (sendNames.length && !held.has(taken(sendNames[sendNames.length - 1])))
      || every.some((a) => !held.has(taken(a.name)));
    const timedOut = newestAnswer !== null && now - newestAnswer >= m.revise_seconds && !untaken;
    const replaced = followed && files.some((f) => later.has(f));
    const ended = closedMark || (answeredAll && (request.revisable !== true || replaced || timedOut));

    // The newest review the same session asked for after the answer that still waits on the human.
    let handoff = null;
    if (verdict === "changes" && session && answeredAt !== null) {
      for (const other of others.filter((o) => o.id.slice(0, 15) >= stamp).sort((a, b) => (a.id < b.id ? 1 : -1))) {
        const written = await mtime(`${other.id}${suffix}`);
        if (written === null || written < answeredAt || other.request.read_only) continue;
        if ((await ownerOf(other.id, other.request)) !== session) continue;
        if (held.has(`${other.id}.closed`)) continue;
        if (held.has(`${other.id}.verdict.json`) && isAnswer(await json(at(`${other.id}.verdict.json`)), other.request)) continue;
        const covered = new Set();
        for (const name of names.filter((n) => n.startsWith(`${other.id}.verdict.`) && n.endsWith(".json"))) {
          const body = await json(at(name));
          if (isPartial(body, other.request)) for (const entry of body.files) covered.add(entry.index);
        }
        if (covered.size >= listed(other.request).length) continue;
        const first = listed(other.request).find((f) => typeof f === "string");
        const title = typeof other.request.title === "string" && other.request.title.trim()
          ? other.request.title : first ? first.split("/").pop() : other.id;
        handoff = { id: other.id, title: title.split(/\s+/).filter(Boolean).join(" ") };
        break;
      }
    }

    let turn = null;
    let last = "";
    if (/^[A-Za-z0-9_-]{1,100}$/.test(session)) {
      const body = await json(`${dir.slice(0, dir.lastIndexOf("/"))}/turns/${session}.json`);
      if (body && typeof body.at === "number") {
        const running = body.state === "running" || (body.state === "woken" && now - body.at < m.wake_grace_seconds);
        const gone = body.state === "closed" || (Number.isInteger(body.pid) && body.pid > 0 && !io.alive(body.pid));
        const time = (name) => (typeof body[name] === "number" ? body[name] : null);
        turn = { running, at: body.at, gone, started_at: time("started_at"),
          prior_started_at: time("prior_started_at"), ended_at: time("ended_at") };
        if (typeof body.last === "string") last = body.last.split(/\s+/).filter(Boolean).join(" ").slice(0, LAST_WORDS_CHARS);
      }
    }

    let statusFacts = null;
    if (status) {
      statusFacts = { state: status.state, at: await stamped(status, statusName), after_send: status.after_send,
        after_answers: status.after_answers };
    }
    const settledMark = await json(at(`${id}.settled`));
    const open = (n) => {
      if (!isObject(n) || n.resolved || n.deleted || !Array.isArray(n.messages)) return false;
      const lastMessage = n.messages[n.messages.length - 1];
      if (!isObject(lastMessage)) return false;
      return lastMessage.author === "human" || Date.parse(n.confidence_at) > Date.parse(lastMessage.at);
    };
    const takenAnswers = answers.filter((a) => held.has(taken(a.name)));
    const sendNumber = (list) => (list.length ? Math.max(...list.map((s) => s.order[0])) : 0);
    const facts = {
      now,
      status: statusFacts,
      newest_send: sendNumber(sends),
      taken_send: sendNumber(takenSends),
      answers: answers.length,
      taken_answers: takenAnswers.length,
      verdict,
      answered_at: answeredAt,
      asked_at: askedAt,
      ended,
      send_taken_at: newest(await Promise.all(takenSends.map((s) => mtime(taken(s.name))))),
      answer_taken_at: newest(await Promise.all(takenAnswers.map((a) => mtime(taken(a.name))))),
      open_notes: notes.some((f) => left.has(f.index) && f.body && Array.isArray(f.body.notes) && f.body.notes.some(open)),
      followed,
      settled: false,
      handoff: !!handoff,
      waiter: names.some((n) => n.startsWith(`${id}.waiter.`) && /^\d+$/.test(n.slice(id.length + 8)) &&
        io.alive(Number(n.slice(id.length + 8)))),
      turn,
    };
    facts.settled = !!settledMark && Number.isInteger(settledMark.send) && settledMark.send >= facts.taken_send &&
      Number.isInteger(settledMark.answers) && settledMark.answers >= facts.taken_answers;
    const state = judgeFacts(facts, m)[0];
    if (state === null) return null;
    const working = !!status && status.state === "working";
    const text = status && typeof status.text === "string" ? status.text.trim() : "";
    const shown = { state, text, step: working ? status.step : null, of: working ? status.of : null,
      after_send: facts.newest_send, after_answers: facts.answers, judged: true };
    if (state === "stopped" || state === "session_gone" || state === "handed_off") shown.last = text || last;
    if (state === "handed_off") {
      shown.waiting_on = handoff.id;
      shown.title = handoff.title;
    }
    return shown;
  }

  const keyOf = (s) => `${s.part}.${s.id}`;

  function problems(m) {
    const out = [];
    if (!m || typeof m !== "object" || Array.isArray(m)) return ["the state list is not an object"];
    const parts = m.parts || {};
    const states = Array.isArray(m.states) ? m.states : [];
    const events = Array.isArray(m.events) ? m.events : [];
    const looks = m.looks || {};
    const actions = m.actions || {};
    const byKey = new Map();
    for (const s of states) {
      if (!parts[s.part]) out.push(`state ${s.id} names unknown part ${s.part}`);
      if (byKey.has(keyOf(s))) out.push(`state ${keyOf(s)} is listed twice`);
      byKey.set(keyOf(s), s);
    }
    for (const [pid, p] of Object.entries(parts)) {
      if (!byKey.has(`${pid}.${p.initial}`)) out.push(`part ${pid} starts in unknown state ${p.initial}`);
      for (const sid of p.states || []) if (!byKey.has(`${pid}.${sid}`)) out.push(`part ${pid} lists unknown state ${sid}`);
    }
    const hasState = (pid, sid) => byKey.has(`${pid}.${sid}`);
    for (const e of events) {
      if (!parts[e.part]) out.push(`event ${e.id} names unknown part ${e.part}`);
      for (const f of e.from || []) if (!hasState(e.part, f)) out.push(`event ${e.id} starts from unknown state ${f}`);
      if (e.to !== "=" && !hasState(e.part, e.to)) out.push(`event ${e.id} ends in unknown state ${e.to}`);
      if (!looks[e.look]) out.push(`event ${e.id} names unknown look ${e.look}`);
      if (typeof e.message !== "string" || !e.message) out.push(`event ${e.id} has no message`);
    }
    for (const s of states) {
      if (!looks[s.look]) out.push(`state ${keyOf(s)} names unknown look ${s.look}`);
      if (typeof s.message !== "string" || !s.message) out.push(`state ${keyOf(s)} has no message`);
      for (const [pid, list] of Object.entries(s.only_with || {})) {
        if (!parts[pid]) out.push(`state ${keyOf(s)} names unknown part ${pid}`);
        for (const sid of list) if (!hasState(pid, sid)) out.push(`state ${keyOf(s)} names unknown state ${sid}`);
      }
      for (const a of s.allows || []) if (!actions[a]) out.push(`state ${keyOf(s)} allows unknown action ${a}`);
    }
    for (const [aid, a] of Object.entries(actions)) {
      for (const pid of a.parts || []) {
        if (!parts[pid]) { out.push(`action ${aid} names unknown part ${pid}`); continue; }
        for (const s of states.filter((x) => x.part === pid)) {
          if ((s.allows || []).includes(aid)) continue;
          const reason = (s.refusals && s.refusals[aid]) || s.refusal;
          if (typeof reason !== "string" || !reason) out.push(`state ${keyOf(s)} refuses ${aid} with no reason`);
        }
      }
    }
    const seen = new Set();
    for (const key of m.priority || []) {
      if (!byKey.has(key)) out.push(`priority names unknown state ${key}`);
      if (seen.has(key)) out.push(`priority lists ${key} twice`);
      seen.add(key);
    }
    const loud = states.filter((s) => parts[s.part] && parts[s.part].picker && !s.quiet).map(keyOf);
    for (const key of loud) if (!seen.has(key)) out.push(`priority leaves out state ${key}`);
    for (const key of seen) if (byKey.has(key) && !loud.includes(key)) out.push(`priority lists quiet state ${key}`);
    if (!byKey.has(m.rest)) out.push(`rest names unknown state ${m.rest}`);
    else if ((m.priority || [])[(m.priority || []).length - 1] !== m.rest) out.push(`rest ${m.rest} is not the last of the priority`);
    const lookUsers = new Map();
    for (const item of [...states.map((s) => [s.look, keyOf(s)]), ...events.map((e) => [e.look, `event ${e.id}`])]) {
      if (lookUsers.has(item[0])) out.push(`look ${item[0]} is used by ${lookUsers.get(item[0])} and ${item[1]}`);
      lookUsers.set(item[0], item[1]);
    }
    const words = new Map();
    for (const item of [...states.map((s) => [s.message, keyOf(s)]), ...events.map((e) => [e.message, `event ${e.id}`])]) {
      if (words.has(item[0])) out.push(`message "${item[0]}" is used by ${words.get(item[0])} and ${item[1]}`);
      words.set(item[0], item[1]);
    }
    return out;
  }

  function shown(combo, m = MACHINE) {
    for (const key of m.priority) {
      const [part, id] = key.split(".");
      if (combo[part] === id) return key;
    }
    return null;
  }

  function can(action, combo, m = MACHINE) {
    const a = m.actions[action];
    if (!a) return { ok: false, reason: `unknown action ${action}`, by: null };
    let worst = null;
    for (const pid of a.parts) {
      const id = combo[pid];
      if (id === undefined) continue;
      const s = m.states.find((x) => x.part === pid && x.id === id);
      if (!s || (s.allows || []).includes(action)) continue;
      const key = keyOf(s);
      const rank = m.priority.includes(key) ? m.priority.indexOf(key) : m.priority.length;
      if (!worst || rank < worst.rank) {
        worst = { rank, ok: false, reason: (s.refusals && s.refusals[action]) || s.refusal, by: key };
      }
    }
    return worst ? { ok: false, reason: worst.reason, by: worst.by } : { ok: true, reason: null, by: null };
  }

  const found = problems(MACHINE);
  return { MACHINE, problems, shown, can, judgeFacts, statusWords, readShown,
    error: found.length ? found.join("; ") : null };
});
