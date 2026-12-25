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

// The Compass character of the review pages, drawn for every state and event of the review state
// list (plugin/obsidian/compass-review/machine.js). The figure is Pixel Buddy: a round blue buddy
// with its eyes and mouth on its head and a Map App disc on its belly whose arrow turns.
//
// This file is written by bench/compass-character/export_character.py: the code around the ART
// statement is bench/compass-character/preview_character.js and the pixels in ART come from the
// looks of bench/compass-character/draw.py (`STATE_LOOKS`). The words of each look are held by
// plugin/obsidian/compass-review/machine.js; the page hands them over through `words`.
//
// A look is a list of steps, each a pose, a heading of the arrow in degrees and a time in
// milliseconds. A state's look plays for a few seconds and rests on its first step. An event's look plays once, holds its last step and then
// gives way to the look of the state it leads to (its `settle`). The figure is an inline SVG on a
// 32 by 32 grid of whole-cell rects with crisp edges, drawn at 64 by 64 pixels. A pose is two
// layers, `under` (body, disc and shadow) and `over` (arms, face and mark), with the arrow between
// them. Each layer keeps one group of pixels for each pose it shows, and an animate on opacity
// shows one group at a time, so every frame is a crisp pixel picture. Only CSS and SMIL move it.
//
// With the reader's reduced-motion setting on, a state holds still on its first step and an event
// shows its held reaction.
//
//   create({ doc, root, look, onChange, words, timer }) -> { el, setState(id), playEvent(id, settle),
//                                                          say(text), dismiss(), dispose() }
//     draws one element of class "cn-character" into `root`. It carries data-look, the id of the
//     look shown, and holds the figure (class "cn-character-art", role "img", named by the look)
//     and the message (class "cn-character-message", role "status", aria-live "polite"). The
//     figure carries a title attribute (and an svg title element) holding the id of the look
//     shown, so hovering it names the state or event. `look` is a state id; any other value
//     starts in the rest state. setState(id) shows a state's look and ignores an id that is not
//     a state. playEvent(id, settle) plays an event's look once and returns true, then settles
//     into the state it leads to, or into the state look `settle` names when it is given; a
//     second event cancels the first settle; an id that is not an event returns false and
//     changes nothing. `words(id)` gives the line to say for a look, or nothing. `timer` is
//     { set(fn, ms), clear(id) }; it defaults to the window's timers. A click, Enter, Space or
//     Escape on the message hides it.
//   place({ view, size, avoid }) -> { x, y, w, h, overlap }
//     the spot of a box `size` inside `view` ({ x, y, w, h }, x and y 0 when absent) that
//     covers the least area of the rects in `avoid`. A spot that only touches a rect is free.
//     `overlap` is the area still shared with `avoid`, 0 when a free spot exists. Among
//     equal spots the one nearest the bottom right corner wins. An entry of `avoid` that is
//     not a rect is ignored.
//   STATES, EVENTS, LOOKS  the ids of the state looks, the event looks and all looks.
//
// Loaded as a script, the module is the global CompassCharacter.

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.CompassCharacter = api;
})(typeof self !== "undefined" ? self : this, function () {
  const SVG_NS = "http://www.w3.org/2000/svg";
  // ART begin
  const ART = {
    "grid": 32,
    "palette": {"B": "#4a86c4", "b": "#82c4ff", "d": "#252e3a", "g": "#62d68f", "n": "#ff5a52", "o": "#0b1118", "p": "#ff9eb5", "v": "#c4a5ff", "w": "#f1f4f8", "x": "#9aa5b4", "y": "#ffd166", "z": "#5d6b80"},
    "arrow": {
      "0": [
        "................",
        "................",
        "................",
        ".......nn.......",
        ".......nn.......",
        "......nnnn......",
        "......nnnn......",
        ".....nnnnnn.....",
        ".....xxxxxx.....",
        "......xxxx......",
        "......xxxx......",
        ".......xx.......",
        ".......xx.......",
        "................",
        "................",
        "................"
      ],
      "15": [
        "................",
        "................",
        ".........n......",
        "........nn......",
        "........nn......",
        ".......nnn......",
        "......nnnn......",
        ".....xnnnnn.....",
        ".....xxxxxn.....",
        "......xxxx......",
        "......xxx.......",
        "......xx........",
        "......xx........",
        "......x.........",
        "................",
        "................"
      ],
      "30": [
        "................",
        "................",
        "................",
        "..........n.....",
        "........nnn.....",
        ".......nnnn.....",
        "......nnnnn.....",
        ".....xxnnnn.....",
        ".....xxxxnn.....",
        ".....xxxxx......",
        ".....xxxx.......",
        ".....xxx........",
        ".....x..........",
        "................",
        "................",
        "................"
      ],
      "45": [
        "................",
        "................",
        "................",
        "................",
        "..........nn....",
        ".......nnnnn....",
        "......nnnnn.....",
        ".....xxnnnn.....",
        ".....xxxnnn.....",
        ".....xxxxn......",
        "....xxxxx.......",
        "....xx..........",
        "................",
        "................",
        "................",
        "................"
      ],
      "60": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nnnnnn...",
        "......xnnnnn....",
        ".....xxxnnnn....",
        "....xxxxnnn.....",
        "....xxxxxn......",
        "...xxxxxx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "75": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nn.......",
        "......xxnnnnnn..",
        ".....xxxnnnnn...",
        "...xxxxxnnn.....",
        "..xxxxxxnn......",
        ".......xx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "90": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xn.......",
        ".....xxxnnn.....",
        "...xxxxxnnnnn...",
        "...xxxxxnnnnn...",
        ".....xxxnnn.....",
        ".......xn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "105": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xx.......",
        "..xxxxxxnn......",
        "...xxxxxnnn.....",
        ".....xxxnnnnn...",
        "......xxnnnnnn..",
        ".......nn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "120": [
        "................",
        "................",
        "................",
        "................",
        "................",
        "...xxxxxx.......",
        "....xxxxxn......",
        "....xxxxnnn.....",
        ".....xxxnnnn....",
        "......xnnnnn....",
        ".......nnnnnn...",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "135": [
        "................",
        "................",
        "................",
        "................",
        "....xx..........",
        "....xxxxx.......",
        ".....xxxxn......",
        ".....xxxnnn.....",
        ".....xxnnnn.....",
        "......nnnnn.....",
        ".......nnnnn....",
        "..........nn....",
        "................",
        "................",
        "................",
        "................"
      ],
      "150": [
        "................",
        "................",
        "................",
        ".....x..........",
        ".....xxx........",
        ".....xxxx.......",
        ".....xxxxx......",
        ".....xxxxnn.....",
        ".....xxnnnn.....",
        "......nnnnn.....",
        ".......nnnn.....",
        "........nnn.....",
        "..........n.....",
        "................",
        "................",
        "................"
      ],
      "165": [
        "................",
        "................",
        "......x.........",
        "......xx........",
        "......xx........",
        "......xxx.......",
        "......xxxx......",
        ".....xxxxxn.....",
        ".....xnnnnn.....",
        "......nnnn......",
        ".......nnn......",
        "........nn......",
        "........nn......",
        ".........n......",
        "................",
        "................"
      ],
      "180": [
        "................",
        "................",
        "................",
        ".......xx.......",
        ".......xx.......",
        "......xxxx......",
        "......xxxx......",
        ".....xxxxxx.....",
        ".....nnnnnn.....",
        "......nnnn......",
        "......nnnn......",
        ".......nn.......",
        ".......nn.......",
        "................",
        "................",
        "................"
      ],
      "195": [
        "................",
        "................",
        ".........x......",
        "........xx......",
        "........xx......",
        ".......xxx......",
        "......xxxx......",
        ".....nxxxxx.....",
        ".....nnnnnx.....",
        "......nnnn......",
        "......nnn.......",
        "......nn........",
        "......nn........",
        "......n.........",
        "................",
        "................"
      ],
      "210": [
        "................",
        "................",
        "................",
        "..........x.....",
        "........xxx.....",
        ".......xxxx.....",
        "......xxxxx.....",
        ".....nnxxxx.....",
        ".....nnnnxx.....",
        ".....nnnnn......",
        ".....nnnn.......",
        ".....nnn........",
        ".....n..........",
        "................",
        "................",
        "................"
      ],
      "225": [
        "................",
        "................",
        "................",
        "................",
        "..........xx....",
        ".......xxxxx....",
        "......xxxxx.....",
        ".....nnxxxx.....",
        ".....nnnxxx.....",
        ".....nnnnx......",
        "....nnnnn.......",
        "....nn..........",
        "................",
        "................",
        "................",
        "................"
      ],
      "240": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xxxxxx...",
        "......nxxxxx....",
        ".....nnnxxxx....",
        "....nnnnxxx.....",
        "....nnnnnx......",
        "...nnnnnn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "255": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......xx.......",
        "......nnxxxxxx..",
        ".....nnnxxxxx...",
        "...nnnnnxxx.....",
        "..nnnnnnxx......",
        ".......nn.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "270": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nx.......",
        ".....nnnxxx.....",
        "...nnnnnxxxxx...",
        "...nnnnnxxxxx...",
        ".....nnnxxx.....",
        ".......nx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "285": [
        "................",
        "................",
        "................",
        "................",
        "................",
        ".......nn.......",
        "..nnnnnnxx......",
        "...nnnnnxxx.....",
        ".....nnnxxxxx...",
        "......nnxxxxxx..",
        ".......xx.......",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "300": [
        "................",
        "................",
        "................",
        "................",
        "................",
        "...nnnnnn.......",
        "....nnnnnx......",
        "....nnnnxxx.....",
        ".....nnnxxxx....",
        "......nxxxxx....",
        ".......xxxxxx...",
        "................",
        "................",
        "................",
        "................",
        "................"
      ],
      "315": [
        "................",
        "................",
        "................",
        "................",
        "....nn..........",
        "....nnnnn.......",
        ".....nnnnx......",
        ".....nnnxxx.....",
        ".....nnxxxx.....",
        "......xxxxx.....",
        ".......xxxxx....",
        "..........xx....",
        "................",
        "................",
        "................",
        "................"
      ],
      "330": [
        "................",
        "................",
        "................",
        ".....n..........",
        ".....nnn........",
        ".....nnnn.......",
        ".....nnnnn......",
        ".....nnnnxx.....",
        ".....nnxxxx.....",
        "......xxxxx.....",
        ".......xxxx.....",
        "........xxx.....",
        "..........x.....",
        "................",
        "................",
        "................"
      ],
      "345": [
        "................",
        "................",
        "......n.........",
        "......nn........",
        "......nn........",
        "......nnn.......",
        "......nnnn......",
        ".....nnnnnx.....",
        ".....nxxxxx.....",
        "......xxxx......",
        ".......xxx......",
        "........xx......",
        "........xx......",
        ".........x......",
        "................",
        "................"
      ]
    },
    "rows": [
      "................................",
      "..........bbbbbbbbbbbb..........",
      "........bbbbbbbbbbbbbbbb........",
      ".......bbbbbbbbbbbbbbbbbb.......",
      ".....bbbbbbbbbbbbbbbbbbbbbb.....",
      "....bbbbbbbbbbbbbbbbbbbbbbbb....",
      "....bbbbbbbbbbbbbbbbbbbbbbbb.B..",
      "...bbbbbbbbbbbbbbbbbbbbbbbbbBB..",
      "..bbbbbbbbbbbyyyyyybbbbbbbbBBB..",
      "..bbbbbbbbbyywwwwwwyybbbbbBBBBB.",
      "..bbbbbbbbyywwwwwwwwyybbbBBBBBB.",
      "..bbbbbbbbywwwwwwwwwwybbbBBBBBB.",
      "..bbbbbbbywwwwwwwwwwwwybbBBBBBB.",
      "..bbbbbbbywwwwwwwwwwwwybBBBBBB..",
      "...bbbbbbbywwwwwwwwwwybbBBBBBB..",
      "....bbbbbbyywwwwwwwwyybBBBBBBB..",
      "....bbbbbbbyywwwwwwyybBBBBBBB...",
      ".....bbbbbbbbyyyyyybBBBBBBBB....",
      ".......bbbbbbBBBBBBBBBBBBBBB....",
      "........bbbbBBBBBBBBBBBBBBB.....",
      "..........bBBBBBBBBBBBBBBB......",
      "..........BBBBBBBBBBBBBB........",
      ".............................y..",
      "............................yyy.",
      "...........................yyyyy",
      "..ww......ooo......ooo..........",
      "..ww.....owwwo....owwwo.........",
      "..BB.....owowo....owowo.........",
      "..BBB....owowo....owowo.........",
      "...BB.....oooo....oooo..........",
      "...BB.........oooo..............",
      "...BB...........................",
      "...BBB..........................",
      "....BB..........................",
      "....BB.....................BB...",
      "...........................BBB..",
      "............................BBB.",
      ".............................BB.",
      ".............................BBB",
      "..............................ww",
      "..bbbbbbbbbbbwwwwwwbbbbbbbbBBB..",
      "..bbbbbbbbbwwwwwwwwwwbbbbbBBBBB.",
      "..bbbbbbbbwwwwwwwwwwwwbbbBBBBBB.",
      "..bbbbbbbwwwwwwwwwwwwwwbbBBBBBB.",
      "..bbbbbbbwwwwwwwwwwwwwwbBBBBBB..",
      "...bbbbbbbwwwwwwwwwwwwbbBBBBBB..",
      "....bbbbbbwwwwwwwwwwwwbBBBBBBB..",
      "....bbbbbbbwwwwwwwwwwbBBBBBBB...",
      ".....bbbbbbbbwwwwwwbBBBBBBBB....",
      "...........wo......ow...........",
      "...........oo......oo...........",
      ".............o....o.............",
      "..............oooo..............",
      "...BBB.....................BBB..",
      "..BBB.......................BBB.",
      "..BB.........................BB.",
      ".BBB.........................BBB",
      ".ww...........................ww",
      "..........ooo......ooo..........",
      "..bbbbbbbbbbbbbbbbbbbbbbbbbBBB..",
      "..bbbbbbbbbbbwwwwwwbbbbbbbBBBBB.",
      "..bbbbbbbbbbwwwwwwwwbbbbbBBBBBB.",
      "..bbbbbbbbbwwwwwwwwwwbbbbBBBBBB.",
      "..bbbbbbbbwwwwwwwwwwwwbbBBBBBB..",
      "...bbbbbbbbwwwwwwwwwwbbbBBBBBB..",
      "....bbbbbbbbwwwwwwwwbbbBBBBBBB..",
      "....bbbbbbbbbwwwwwwbbbBBBBBBB...",
      ".....bbbbbbbbbbbbbbbBBBBBBBB....",
      "....gg..........................",
      "...gg...........................",
      "g.gg............................",
      ".gg.............................",
      "..g.............................",
      ".............................ww.",
      "...........wo......ow........ww.",
      "...........oo......oo........BB.",
      "...........oo......oo.......BBB.",
      ".............o....o.........BB..",
      "..............oooo..........BB..",
      "............................BB..",
      "...........................BB...",
      "..BBB...........................",
      "..BB............................",
      ".BBB............................",
      ".ww.............................",
      ".................gg.............",
      "................gg..............",
      ".............g.gg...............",
      "..............gg................",
      "...............g................",
      "...........o........o...........",
      "..........o.o......o.o..........",
      ".........BddddddddddddB.........",
      "...BB.......................BB..",
      ".www............................",
      "w...w...........................",
      "wwwww...........................",
      "wwowx...........................",
      "..........owoo....oowo..........",
      "....BBB...................BBB...",
      ".....BB...................BB....",
      ".....BBB.................BBB....",
      "......ww.................ww.....",
      "..........xxxxxxxxxxxx..........",
      "........xxxxxxxxxxxxxxxx........",
      ".......xxxxxxxxxxxxxxxxxx.......",
      ".....xxxxxxxxxxxxxxxxxxxxxx.....",
      "....xxxxxxxxxxxxxxxxxxxxxxxx....",
      "....xxxxxxxxxxxxxxxxxxxxxxxx.z..",
      "...xxxxxxxxxxxxxxxxxxxxxxxxxzz..",
      "..xxxxxxxxxxxxxxxxxxxxxxxxxzzz..",
      "..xxxxxxxxxxxwwwwwwxxxxxxxzzzzz.",
      "..xxxxxxxxxxwwwwwwwwxxxxxzzzzzz.",
      "..xxxxxxxxxwwwwwwwwwwxxxxzzzzzz.",
      "..xxxxxxxxwwwwwwwwwwwwxxxzzzzzz.",
      "..xxxxxxxxwwwwwwwwwwwwxxzzzzzz..",
      "...xxxxxxxxwwwwwwwwwwxxxzzzzzz..",
      "....xxxxxxxxwwwwwwwwxxxzzzzzzz..",
      "....xxxxxxxxxwwwwwwxxxzzzzzzz...",
      ".....xxxxxxxxxxxxxxxzzzzzzzz....",
      ".......xxxxxxzzzzzzzzzzzzzzz....",
      "........xxxxzzzzzzzzzzzzzzz.....",
      "..........xzzzzzzzzzzzzzzz......",
      "..........zzzzzzzzzzzzzz........",
      "n...n...........................",
      ".n.n............................",
      "..n.............................",
      ".........owwwo....owwwo.........",
      ".........owowo....owowo.........",
      "..........ooo..oo..ooo..........",
      "..............o..o..............",
      "ww.............................w",
      "wwB...........................Bw",
      "..bbbbbbbbbbbvvvvvvbbbbbbbbBBB..",
      "..bbbbbbbbbvvwwwwwwvvbbbbbBBBBB.",
      "..bbbbbbbbvvwwwwwwwwvvbbbBBBBBB.",
      "..bbbbbbbbvwwwwwwwwwwvbbbBBBBBB.",
      "..bbbbbbbvwwwwwwwwwwwwvbbBBBBBB.",
      "..bbbbbbbvwwwwwwwwwwwwvbBBBBBB..",
      "...bbbbbbbvwwwwwwwwwwvbbBBBBBB..",
      "....bbbbbbvvwwwwwwwwvvbBBBBBBB..",
      "....bbbbbbbvvwwwwwwvvbBBBBBBB...",
      ".....bbbbbbbbvvvvvvbBBBBBBBB....",
      "..........................w.....",
      ".........................wwwwwww",
      "..........................w....w",
      ".........................w....w.",
      "..............................w.",
      ".........owwoo....oowwo.........",
      "..........ooo....o.ooo..........",
      "..............ooo...............",
      ".........................wxwwwxw",
      ".........................wwxwxww",
      ".........................wwwxwww",
      "..........o..........o.......ww.",
      "...........o........o........BB.",
      "..........ooo......ooo......BBB.",
      "..............o.............BB..",
      "...............ooo..........BB..",
      "..bbbbbbbbbbbnnnnnnbbbbbbbbBBB..",
      "..bbbbbbbbbnnwwwwwwnnbbbbbBBBBB.",
      "..bbbbbbbbnnwwwwwwwwnnbbbBBBBBB.",
      "..bbbbbbbbnwwwwwwwwwwnbbbBBBBBB.",
      "..bbbbbbbnwwwwwwwwwwwwnbbBBBBBB.",
      "..bbbbbbbnwwwwwwwwwwwwnbBBBBBB..",
      "...bbbbbbbnwwwwwwwwwwnbbBBBBBB..",
      "....bbbbbbnnwwwwwwwwnnbBBBBBBB..",
      "....bbbbbbbnnwwwwwwnnbBBBBBBB...",
      ".....bbbbbbbbnnnnnnbBBBBBBBB....",
      "...........................n...n",
      "............................n.n.",
      ".............................n..",
      ".........o............o.........",
      "..........oo........oo..........",
      ".........o.....oo.....o.........",
      "..bbbbbbbbbbbggggggbbbbbbbbBBB..",
      "..bbbbbbbbbggwwwwwwggbbbbbBBBBB.",
      "..bbbbbbbbggwwwwwwwwggbbbBBBBBB.",
      "..bbbbbbbbgwwwwwwwwwwgbbbBBBBBB.",
      "..bbbbbbbgwwwwwwwwwwwwgbbBBBBBB.",
      "..bbbbbbbgwwwwwwwwwwwwgbBBBBBB..",
      "...bbbbbbbgwwwwwwwwwwgbbBBBBBB..",
      "....bbbbbbggwwwwwwwwggbBBBBBBB..",
      "....bbbbbbbggwwwwwwggbBBBBBBB...",
      ".....bbbbbbbbggggggbBBBBBBBB....",
      "wwwwww..........................",
      "wxxxxw..........................",
      "w.oo.w..........................",
      "..ww............................",
      "..BB.......o........o...........",
      "..BBB.....o.o......o.o..........",
      "...BB........o....o.............",
      ".........bbbbbbbbbbbb...........",
      ".......bbbbbbbbbbbbbbbb.........",
      ".............................www",
      "............................w.w.",
      ".............................w..",
      "..........................www...",
      "...........................w....",
      "..........wo......ow............",
      "...............oo...............",
      "...........bbbbbbbbbbbb.........",
      ".........bbbbbbbbbbbbbbbb.......",
      "............wo......ow..........",
      "..............................gg",
      ".............................gg.",
      "..........................g.gg..",
      "...........................gg...",
      "............................g...",
      ".............oooooo.............",
      ".............owwwwo.............",
      "...........................w.w.w",
      "............................www.",
      "...........................ww.ww",
      "..........o..........o..........",
      "..bbbbbbbbbbbxxxxxxbbbbbbbbBBB..",
      "..bbbbbbbbbxxwwwwwwxxbbbbbBBBBB.",
      "..bbbbbbbbxxwwwwwwwwxxbbbBBBBBB.",
      "..bbbbbbbbxwwwwwwwwwwxbbbBBBBBB.",
      "..bbbbbbbxwwwwwwwwwwwwxbbBBBBBB.",
      "..bbbbbbbxwwwwwwwwwwwwxbBBBBBB..",
      "...bbbbbbbxwwwwwwwwwwxbbBBBBBB..",
      "....bbbbbbxxwwwwwwwwxxbBBBBBBB..",
      "....bbbbbbbxxwwwwwwxxbBBBBBBB...",
      ".....bbbbbbbbxxxxxxbBBBBBBBB....",
      ".........o...o....o...o.........",
      ".........o...oooooo...o.........",
      ".........................www.www",
      ".........................w.w.w.w",
      ".........ooo......ooo...........",
      "........owwoo....oowwo..........",
      "..........oooo....oooo..........",
      "...............................w",
      "..............................Bw",
      "...........ooo......ooo.........",
      "..........owwoo....oowwo........",
      "...............nn...............",
      "wwBBB.......................BBBw",
      "..www...........................",
      ".w...w..........................",
      "w..x..w.........................",
      "..........ooo......ooo.......ww.",
      ".........owwoo....oowwo......ww.",
      ".........owwoo....oowwo......BB.",
      ".........owwwo....owwwo.....BBB.",
      "..........oooo....oooo......BB..",
      "...........................y...y",
      "...............................y",
      ".............................yy.",
      ".........oowwo....owwoo.........",
      "........owwwo....owwwo..........",
      "......ww......oooo.......ww.....",
      "..........owwwo....owwwo........",
      "ww.ww.ww........................",
      "ww..............................",
      "wwB.............................",
      "............................gggg",
      "...........................g....",
      "..........................g..gg.",
      "............................g..g",
      "..ww.......wo......ow...........",
      "..BB.......oo......oo...........",
      "..BBB......oo......oo...........",
      "..........owo.oooo.owo..........",
      "........................ww.ww.ww",
      "..............o.................",
      "...............ooo..............",
      "..........b.b.b.b.b.b...........",
      ".........b.b.b.b.b.b.b.b........",
      "........b.b.b.b.b.b.b.b.b.......",
      ".....b.b.b.b.b.b.b.b.b.b.b......",
      "....b.b.b.b.b.b.b.b.b.b.b.b.....",
      ".....b.b.b.b.b.b.b.b.b.b.b.b.B..",
      "....b.b.b.b.b.b.b.b.b.b.b.b.B...",
      "...b.b.b.b.b.xxxxxxb.b.b.b.B.B..",
      "..b.b.b.b.bxxwwwwwwxx.b.b.B.B.B.",
      "...b.b.b.bxxwwwwwwwwxx.b.B.B.B..",
      "..b.b.b.b.xwwwwwwwwwwxb.b.B.B.B.",
      "...b.b.b.xwwwwwwwwwwwwxb.B.B.B..",
      "..b.b.b.bxwwwwwwwwwwwwx.b.B.B.B.",
      "..b.b.b.bxwwwwwwwwwwwwx.B.B.B...",
      "...b.b.b.bxwwwwwwwwwwx.b.B.B.B..",
      "....b.b.b.xxwwwwwwwwxxb.B.B.B...",
      ".....b.b.b.xxwwwwwwxxb.B.B.B....",
      "......b.b.b.bxxxxxx.B.B.B.B.....",
      ".......b.b.b.B.B.B.B.B.B.B.B....",
      "........b.b.B.B.B.B.B.B.B.B.....",
      "...........B.B.B.B.B.B.B.B......",
      "..........B.B.B.B.B.B.B.........",
      ".........o...o.oo.o...o.........",
      "..w.............................",
      "............oo....oo............",
      "...b.b.b.b.b.nnnnnnb.b.b.b.B.B..",
      "..b.b.b.b.bnnwwwwwwnn.b.b.B.B.B.",
      "...b.b.b.bnnwwwwwwwwnn.b.B.B.B..",
      "..b.b.b.b.nwwwwwwwwwwnb.b.B.B.B.",
      "...b.b.b.nwwwwwwwwwwwwnb.B.B.B..",
      "..b.b.b.bnwwwwwwwwwwwwn.b.B.B.B.",
      "..b.b.b.bnwwwwwwwwwwwwn.B.B.B...",
      "...b.b.b.bnwwwwwwwwwwn.b.B.B.B..",
      "....b.b.b.nnwwwwwwwwnnb.B.B.B...",
      ".....b.b.b.nnwwwwwwnnb.B.B.B....",
      "......b.b.b.bnnnnnn.B.B.B.B.....",
      "..............onno..............",
      "............................wwww",
      "...........................w...w",
      "...........................w..ww",
      "...........y........y...........",
      "..........yyy......yyy..........",
      "www.www.........................",
      "w.w.w.w.........................",
      "...........................wwwww",
      "...........................wwowx",
      "..........oooo.o.o.ooo..........",
      "..............o.o.o.............",
      ".................o..............",
      "...........................w.ww.",
      "..........owoo.o.o.owo..........",
      ".........o.o.o....o.o.o.........",
      "..........ooo.o....ooo..........",
      "wwww............................",
      "wxxww...........................",
      "wxxxw...........................",
      "...........wo.......o...........",
      "...........oo......o.o..........",
      "...........oo...................",
      "...............pp...............",
      "..........................wwwww.",
      "..........................w...w.",
      ".........................wwwww.w",
      ".........................w...w.w",
      ".........................w...www",
      ".........................wwwww..",
      "..........ooo.oooo.ooo..........",
      ".yyy............................",
      "y...y...........................",
      "....y...........................",
      "..yy............................",
      "..y.............................",
      "..............................yy",
      ".........oo..........oo.......yy",
      "ggggg...........................",
      "...........y........y........ww.",
      "..........yyy......yyy.......BB.",
      "...........y........y.......BBB.",
      ".........BBBBBBBBBBBBBB.........",
      "..........dddddddddddd..........",
      "......ww.......nn........ww.....",
      "..ww..........gg.............ww.",
      "..ww...........g.............ww.",
      "..BBB......o........o.......BBB.",
      "...BB.....o.o......o.o......BB..",
      "...BB.........oooo..........BB..",
      "...BB..........nn...........BB..",
      "..ww.........................ww.",
      "..ww.......wo.......o...........",
      "..BB.......oo......o.o..........",
      "..BBB......oo...................",
      "...BB............o..............",
      "...BB.........ooo...............",
      "...............y................",
      ".............yyyyy..............",
      "..ww...........y.............ww.",
      "..BB.......y........y........BB.",
      "..BBB.....yyy......yyy......BBB.",
      "...BB......y........y.......BB..",
      "......bbbbbbbbbbbbbbbbbb........",
      "....bbbbbbbbbbbbbbbbbbbbbb......",
      "...bbbbbbbbbbbbbbbbbbbbbbbb.....",
      "...bbbbbbbbbbbbbbbbbbbbbbbb.B...",
      "..bbbbbbbbbbbbbbbbbbbbbbbbbBB...",
      ".bbbbbbbbbbbnnnnnnbbbbbbbbBBB...",
      ".bbbbbbbbbnnwwwwwwnnbbbbbBBBBB..",
      ".bbbbbbbbnnwwwwwwwwnnbbbBBBBBB..",
      ".bbbbbbbbnwwwwwwwwwwnbbbBBBBBB..",
      ".bbbbbbbnwwwwwwwwwwwwnbbBBBBBB..",
      ".bbbbbbbnwwwwwwwwwwwwnbBBBBBB...",
      "..bbbbbbbnwwwwwwwwwwnbbBBBBBB...",
      "...bbbbbbnnwwwwwwwwnnbBBBBBBB...",
      "...bbbbbbbnnwwwwwwnnbBBBBBBB....",
      "....bbbbbbbbnnnnnnbBBBBBBBB.....",
      "......bbbbbbBBBBBBBBBBBBBBB.....",
      ".......bbbbBBBBBBBBBBBBBBB......",
      ".........bBBBBBBBBBBBBBBB.......",
      "........o............o..........",
      ".........oo........oo...........",
      "..........o........o............",
      "........o....oooo....o..........",
      "wB...........................Bw.",
      "wBBB.......................BBBw.",
      "..BBB.....................BBB...",
      "........bbbbbbbbbbbbbbbbbb......",
      "......bbbbbbbbbbbbbbbbbbbbbb....",
      ".....bbbbbbbbbbbbbbbbbbbbbbbb...",
      ".....bbbbbbbbbbbbbbbbbbbbbbbb.B.",
      "....bbbbbbbbbbbbbbbbbbbbbbbbbBB.",
      "...bbbbbbbbbbbnnnnnnbbbbbbbbBBB.",
      "...bbbbbbbbbnnwwwwwwnnbbbbbBBBBB",
      "...bbbbbbbbnnwwwwwwwwnnbbbBBBBBB",
      "...bbbbbbbbnwwwwwwwwwwnbbbBBBBBB",
      "...bbbbbbbnwwwwwwwwwwwwnbbBBBBBB",
      "...bbbbbbbnwwwwwwwwwwwwnbBBBBBB.",
      "....bbbbbbbnwwwwwwwwwwnbbBBBBBB.",
      ".....bbbbbbnnwwwwwwwwnnbBBBBBBB.",
      ".....bbbbbbbnnwwwwwwnnbBBBBBBB..",
      "......bbbbbbbbnnnnnnbBBBBBBBB...",
      "........bbbbbbBBBBBBBBBBBBBBB...",
      ".........bbbbBBBBBBBBBBBBBBB....",
      "...........bBBBBBBBBBBBBBBB.....",
      "...........BBBBBBBBBBBBBB.......",
      "..........o............o........",
      "...........oo........oo.........",
      "............o........o..........",
      "..........o....oooo....o........",
      ".wwB...........................B",
      ".wwBBB.......................BBB",
      "....BBB.....................BBB.",
      ".........o....oooo....o.........",
      ".bbbbbbbbbbbyyyyyybbbbbbbbBBB...",
      ".bbbbbbbbbyywwwwwwyybbbbbBBBBB..",
      ".bbbbbbbbyywwwwwwwwyybbbBBBBBB..",
      ".bbbbbbbbywwwwwwwwwwybbbBBBBBB..",
      ".bbbbbbbywwwwwwwwwwwwybbBBBBBB..",
      ".bbbbbbbywwwwwwwwwwwwybBBBBBB...",
      "..bbbbbbbywwwwwwwwwwybbBBBBBB...",
      "...bbbbbbyywwwwwwwwyybBBBBBBB...",
      "...bbbbbbbyywwwwwwyybBBBBBBB....",
      "....bbbbbbbbyyyyyybBBBBBBBB.....",
      "...........oo....oo..........y..",
      "..........oo......oo............",
      ".............o..................",
      "...BB.....................BB....",
      "...BBB...................BBB....",
      "....BB...................BB.....",
      "....BBB.................BBB.....",
      ".....ww.................ww......",
      "...bbbbbbbbbbbyyyyyybbbbbbbbBBB.",
      "...bbbbbbbbbyywwwwwwyybbbbbBBBBB",
      "...bbbbbbbbyywwwwwwwwyybbbBBBBBB",
      "...bbbbbbbbywwwwwwwwwwybbbBBBBBB",
      "...bbbbbbbywwwwwwwwwwwwybbBBBBBB",
      "...bbbbbbbywwwwwwwwwwwwybBBBBBB.",
      "....bbbbbbbywwwwwwwwwwybbBBBBBB.",
      ".....bbbbbbyywwwwwwwwyybBBBBBBB.",
      ".....bbbbbbbyywwwwwwyybBBBBBBB..",
      "......bbbbbbbbyyyyyybBBBBBBBB...",
      ".............oo....oo........y..",
      "............oo......oo..........",
      "...............o................",
      "................ooo.............",
      ".....BB.....................BB..",
      ".....BBB...................BBB..",
      "......BB...................BB...",
      "......BBB.................BBB...",
      ".......ww.................ww....",
      "............oo....oo.........y..",
      "..ww.....owwoo....oowwo.........",
      "..BB.....owwoo....oowwo.........",
      "..BBB....owwwo....owwwo.........",
      "...BB.....ooo..oo..ooo..........",
      "...BB.........o..o..............",
      "..........ooo..oo..ooo......BB..",
      "..............o..o..........BB..",
      "...............oo...........BB..",
      "........o...o....o...o..........",
      "........o.o.o....o.o.o..........",
      ".........ooo.oooo.ooo...........",
      ".............onno...............",
      ".............oooo...............",
      "w.............................w.",
      "BBB.........................BBB.",
      ".BBB.......................BBB..",
      "..BB.......................BB...",
      "..........o...o....o...o........",
      "..........o.o.o....o.o.o........",
      "...........ooo.oooo.ooo.........",
      "...............onno.............",
      "...............oooo.............",
      "..BBB.........................BB",
      "...BBB.......................BBB",
      "....BB.......................BB.",
      "............bbbbbbbbbbbb........",
      "wwwwwww.........................",
      "wxwwwxw.........................",
      "wwxwxww.........................",
      "wwwxwww.........................",
      "............ooo......ooo........",
      "..........................wwwwww",
      "..........................wxxxxw",
      "..........................w.oo.w",
      "...........oo....oo.............",
      "..............oo................",
      ".............o..o...............",
      ".............oo....oo...........",
      "................oo..............",
      "...............o..o.............",
      ".........ooo..oo..ooo...........",
      ".BB.........................BB..",
      "ww...........................ww.",
      "...........ooo..oo..ooo.........",
      "...BB.........................BB",
      "..ww...........................w",
      "...BB........oooooo.............",
      "...BB..........pp...............",
      ".........w.......o....w.........",
      ".........w....ooo.....w.........",
      "........oo..........oo..........",
      "..........oo..........oo........",
      ".........oo..........oo.........",
      "...........................wwww.",
      "...........................wxxww",
      "...........................wxxxw",
      "......ww......o.o.o......ww.....",
      ".............o.o.o..............",
      "...........................ww...",
      "...........................www..",
      "...............nn...........BB..",
      "..........owo....o.owo..........",
      ".........o.o......o.o...........",
      "........o...o.oo.o...o..........",
      "...........o.o......o.o.........",
      "..........o...o.oo.o...o........",
      "w...............................",
      "www.............................",
      "........owowo....owowo..........",
      "..........owowo....owowo........",
      "......ww......o..o.......ww.....",
      "......ww.......oo........ww.....",
      "..gggg..........................",
      ".g..............................",
      "g..gg...........................",
      "..g..g..........................",
      "...........o..........o.........",
      ".........o..........o...........",
      "...www..........................",
      "....w...........................",
      "..w.w...........................",
      "...w............................",
      ".w..............................",
      ".........xxxxxxxxxxxx...........",
      ".......xxxxxxxxxxxxxxxx.........",
      "......xxxxxxxxxxxxxxxxxx........",
      "....xxxxxxxxxxxxxxxxxxxxxx......",
      "...xxxxxxxxxxxxxxxxxxxxxxxx.....",
      "...xxxxxxxxxxxxxxxxxxxxxxxx.z...",
      "..xxxxxxxxxxxxxxxxxxxxxxxxxzz...",
      ".xxxxxxxxxxxxxxxxxxxxxxxxxzzz...",
      ".xxxxxxxxxxxwwwwwwxxxxxxxzzzzz..",
      ".xxxxxxxxxxwwwwwwwwxxxxxzzzzzz..",
      ".xxxxxxxxxwwwwwwwwwwxxxxzzzzzz..",
      ".xxxxxxxxwwwwwwwwwwwwxxxzzzzzz..",
      ".xxxxxxxxwwwwwwwwwwwwxxzzzzzz...",
      "..xxxxxxxxwwwwwwwwwwxxxzzzzzz...",
      "...xxxxxxxxwwwwwwwwxxxzzzzzzz...",
      "...xxxxxxxxxwwwwwwxxxzzzzzzz....",
      "....xxxxxxxxxxxxxxxzzzzzzzz.....",
      "......xxxxxxzzzzzzzzzzzzzzz.....",
      ".......xxxxzzzzzzzzzzzzzzz......",
      ".........xzzzzzzzzzzzzzzz.......",
      ".........zzzzzzzzzzzzzz.........",
      "............................nnn.",
      "...........................nnnnn",
      "...........xxxxxxxxxxxx.........",
      ".........xxxxxxxxxxxxxxxx.......",
      "........xxxxxxxxxxxxxxxxxx......",
      "......xxxxxxxxxxxxxxxxxxxxxx....",
      ".....xxxxxxxxxxxxxxxxxxxxxxxx...",
      ".....xxxxxxxxxxxxxxxxxxxxxxxx.z.",
      "....xxxxxxxxxxxxxxxxxxxxxxxxxzz.",
      "...xxxxxxxxxxxxxxxxxxxxxxxxxzzz.",
      "...xxxxxxxxxxxwwwwwwxxxxxxxzzzzz",
      "...xxxxxxxxxxwwwwwwwwxxxxxzzzzzz",
      "...xxxxxxxxxwwwwwwwwwwxxxxzzzzzz",
      "...xxxxxxxxwwwwwwwwwwwwxxxzzzzzz",
      "...xxxxxxxxwwwwwwwwwwwwxxzzzzzz.",
      "....xxxxxxxxwwwwwwwwwwxxxzzzzzz.",
      ".....xxxxxxxxwwwwwwwwxxxzzzzzzz.",
      ".....xxxxxxxxxwwwwwwxxxzzzzzzz..",
      "......xxxxxxxxxxxxxxxzzzzzzzz...",
      "........xxxxxxzzzzzzzzzzzzzzz...",
      ".........xxxxzzzzzzzzzzzzzzz....",
      "...........xzzzzzzzzzzzzzzz.....",
      "...........zzzzzzzzzzzzzz.......",
      ".............................yyy",
      "............................yy..",
      "...........................yy...",
      "..........ooo......ooo.....y....",
      "...........................y....",
      ".........oowwo....owwoo......ww.",
      ".........oowwo....owwoo......BB.",
      "..........ooo.oooo.ooo......BB..",
      ".bbbbbbbbbbbvvvvvvbbbbbbbbBBB...",
      ".bbbbbbbbbvvwwwwwwvvbbbbbBBBBB..",
      ".bbbbbbbbvvwwwwwwwwvvbbbBBBBBB..",
      ".bbbbbbbbvwwwwwwwwwwvbbbBBBBBB..",
      ".bbbbbbbvwwwwwwwwwwwwvbbBBBBBB..",
      ".bbbbbbbvwwwwwwwwwwwwvbBBBBBB...",
      "..bbbbbbbvwwwwwwwwwwvbbBBBBBB...",
      "...bbbbbbvvwwwwwwwwvvbBBBBBBB...",
      "...bbbbbbbvvwwwwwwvvbBBBBBBB....",
      "....bbbbbbbbvvvvvvbBBBBBBBB.....",
      "...bbbbbbbbbbbvvvvvvbbbbbbbbBBB.",
      "...bbbbbbbbbvvwwwwwwvvbbbbbBBBBB",
      "...bbbbbbbbvvwwwwwwwwvvbbbBBBBBB",
      "...bbbbbbbbvwwwwwwwwwwvbbbBBBBBB",
      "...bbbbbbbvwwwwwwwwwwwwvbbBBBBBB",
      "...bbbbbbbvwwwwwwwwwwwwvbBBBBBB.",
      "....bbbbbbbvwwwwwwwwwwvbbBBBBBB.",
      ".....bbbbbbvvwwwwwwwwvvbBBBBBBB.",
      ".....bbbbbbbvvwwwwwwvvbBBBBBBB..",
      "......bbbbbbbbvvvvvvbBBBBBBBB...",
      "......ww......ooo........ww.....",
      ".wwww...........................",
      "w..ww...........................",
      "...BB..........nn...............",
      "..BBB.....ooo......ooo..........",
      "w.w.w...........................",
      "..ww........wo......ow..........",
      "..BB........oo......oo..........",
      "..BBB.......oo......oo..........",
      "...BB....w.....oo.....w.........",
      "...BB....w....o..o....w.........",
      "..ww......wo......ow............",
      ".wwwww..........................",
      "wwwww.w.........................",
      "w...w.w.........................",
      "w...www.........................",
      ".........w....oooo....w.........",
      ".........w............w.........",
      ".............wwwww..............",
      ".............w...w..............",
      "............wwwww.w.............",
      "..ww........w...w.w..........ww.",
      "..ww........w...www..........ww.",
      "..BB........wwwww............BB.",
      "...BB............o..........BB..",
      "...BB.........ooo...........BB..",
      "............w...w.w.............",
      "............w...www.............",
      "..ww........wwwww............ww.",
      "............oooooo..............",
      "............owwwwo..............",
      ".............................Bw.",
      "..........................BBB...",
      ".BB.............................",
      "BBB.............................",
      "..............oooooo............",
      "..............owwwwo............",
      "...............................B",
      "..............................BB",
      "....BBB.........................",
      "...BB.....owoooooooowo..........",
      "...BB........owwwwo.............",
      "yy..............................",
      "yy..........oo....oo............",
      "yy........oo........oo.......ww.",
      ".................o..........BB..",
      "..............ooo...........BB..",
      "..........oo........oo.......ww.",
      ".........owo..oo..owo...........",
      "...........owo..oo..owo.........",
      "..........owo..oo..owo..........",
      ".............................g..",
      "...........................ggggg",
      "..ww.......y........y...........",
      "..BB......yyy......yyy..........",
      "..BBB......y........y...........",
      "w.ww............................",
      ".........owwwo....owwwo......ww.",
      ".........owowo....owowo......BB.",
      ".........owowo....owowo.....BBB.",
      "..........oooooooooooo......BB..",
      ".............owwwwo.........BB.."
    ],
    "poses": {
      "p0": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [22, 23, 23, 24, 22, 0, 0, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p1": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p2": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p3": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 73, 74, 75, 76, 77, 78, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p4": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 0, 0, 0, 0, 90, 91, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p5": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [85, 86, 87, 88, 89, 0, 0, 0, 90, 91, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p6": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [94, 95, 96, 97, 96, 0, 0, 0, 0, 0, 58, 98, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p7": {"under": [0, 0, 0, 0, 0, 0, 0, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 114, 114, 114, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123], "over": [124, 125, 126, 125, 124, 0, 0, 58, 127, 128, 128, 129, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p8": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [143, 144, 145, 146, 144, 147, 0, 58, 148, 148, 127, 149, 150, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p9": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 52, 0, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p10": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 73, 154, 155, 156, 157, 158, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p11": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [169, 170, 171, 170, 169, 0, 0, 172, 173, 90, 173, 174, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p12": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 188, 188, 189, 190, 191, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p13": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [194, 147, 195, 196, 197, 198, 197, 0, 199, 50, 50, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p14": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [194, 147, 195, 196, 197, 198, 197, 0, 203, 50, 50, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p15": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 90, 91, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p16": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [211, 212, 213, 212, 211, 0, 0, 0, 214, 90, 58, 52, 0, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p17": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [213, 213, 213, 213, 213, 0, 0, 225, 91, 90, 91, 226, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p18": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 229, 230, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p19": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 234, 235, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p20": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [22, 22, 24, 22, 22, 0, 0, 0, 0, 90, 91, 52, 236, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p21": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [22, 22, 24, 22, 22, 0, 0, 0, 90, 91, 52, 236, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p22": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 241, 242, 243, 244, 245, 78, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p23": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [23, 246, 247, 248, 22, 0, 22, 58, 249, 249, 127, 129, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p24": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 52, 0, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p25": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 229, 250, 128, 128, 231, 251, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p26": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 234, 252, 128, 128, 231, 251, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p27": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [253, 253, 0, 0, 0, 0, 0, 0, 49, 50, 50, 51, 52, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p28": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 188, 260, 261, 262, 191, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p29": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [194, 147, 195, 196, 197, 198, 197, 0, 0, 0, 58, 263, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p30": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [264, 264, 0, 0, 0, 0, 0, 0, 214, 90, 58, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p31": {"under": [0, 0, 0, 0, 0, 0, 0, 267, 268, 269, 270, 271, 272, 273, 274, 275, 276, 277, 278, 279, 278, 279, 278, 280, 281, 282, 283, 284, 285, 286, 287, 288], "over": [124, 125, 126, 125, 124, 0, 0, 225, 91, 90, 91, 289, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p32": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [96, 94, 290, 94, 96, 0, 0, 0, 0, 0, 58, 52, 51, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p33": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 0, 49, 50, 50, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p34": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 291, 173, 0, 50, 50, 200, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p35": {"under": [0, 0, 0, 0, 0, 0, 0, 267, 268, 269, 270, 271, 272, 273, 292, 293, 294, 295, 296, 297, 296, 297, 296, 298, 299, 300, 301, 302, 285, 286, 287, 288], "over": [227, 228, 227, 0, 0, 0, 0, 225, 91, 90, 91, 226, 303, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p36": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 0, 307, 308, 307, 52, 236, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p37": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 229, 230, 148, 127, 149, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p38": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 234, 235, 148, 127, 149, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p39": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [212, 305, 311, 312, 311, 0, 0, 58, 249, 249, 127, 313, 314, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p40": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p41": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [264, 264, 0, 0, 0, 0, 0, 58, 127, 128, 128, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p42": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [264, 264, 0, 0, 0, 0, 58, 127, 128, 128, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p43": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [212, 211, 316, 305, 212, 0, 0, 0, 0, 0, 58, 317, 314, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p44": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 58, 225, 318, 172, 319, 266, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p45": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [320, 321, 322, 96, 322, 96, 0, 0, 323, 324, 325, 209, 326, 326, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p46": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [196, 212, 211, 196, 196, 0, 0, 58, 128, 128, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p47": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [327, 328, 329, 330, 331, 332, 0, 0, 49, 50, 50, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p48": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [327, 328, 329, 330, 331, 332, 0, 58, 249, 249, 127, 333, 102, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p49": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [334, 335, 336, 337, 338, 0, 338, 0, 49, 50, 50, 0, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p50": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 323, 324, 325, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p51": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [339, 339, 339, 339, 0, 339, 340, 241, 73, 75, 76, 78, 79, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p52": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 49, 50, 50, 52, 51, 52, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p53": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [311, 212, 196, 212, 311, 0, 0, 0, 214, 90, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p54": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [72, 72, 341, 72, 72, 0, 0, 73, 342, 343, 344, 77, 78, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p55": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 345, 346], "over": [238, 239, 240, 239, 238, 58, 148, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p56": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 58, 148, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p57": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 345, 346], "over": [68, 69, 70, 71, 72, 0, 0, 90, 91, 315, 150, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p58": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 0, 0, 90, 91, 315, 150, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p59": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [85, 86, 87, 348, 349, 55, 55, 350, 351, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p60": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 354, 354, 55, 55, 350, 351, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p61": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 90, 91, 209, 210, 52, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p62": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 209, 210, 52, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p63": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [143, 144, 145, 146, 144, 147, 188, 355, 356, 357, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 79, 36, 38, 39, 39, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p64": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [143, 144, 145, 146, 144, 147, 0, 188, 355, 356, 357, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p65": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 345, 346], "over": [360, 360, 361, 362, 362, 55, 363, 364, 365, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p66": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [360, 360, 361, 360, 360, 354, 354, 55, 363, 364, 365, 352, 353, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p67": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [212, 305, 311, 312, 311, 0, 0, 384, 385, 386, 385, 387, 0, 0, 0, 0, 0, 0, 388, 389, 390, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p68": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [212, 305, 311, 312, 311, 0, 0, 410, 411, 412, 411, 413, 0, 0, 0, 0, 0, 0, 414, 415, 416, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p69": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [212, 305, 311, 312, 311, 0, 0, 172, 173, 90, 173, 417, 0, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p70": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [23, 246, 247, 248, 22, 0, 428, 385, 0, 429, 429, 430, 150, 0, 0, 0, 0, 0, 0, 0, 431, 432, 433, 434, 435, 435, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p71": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [23, 246, 247, 248, 22, 0, 446, 411, 0, 447, 447, 448, 449, 0, 0, 0, 0, 0, 0, 0, 450, 451, 452, 453, 454, 454, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p72": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [23, 246, 247, 248, 22, 0, 455, 173, 0, 50, 50, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p73": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [212, 305, 311, 312, 311, 0, 0, 214, 90, 58, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p74": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [212, 305, 311, 312, 311, 0, 0, 0, 214, 90, 58, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p75": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [212, 211, 316, 305, 212, 0, 0, 0, 0, 58, 263, 51, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p76": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [212, 211, 316, 305, 212, 0, 0, 0, 0, 0, 58, 263, 51, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p77": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [169, 170, 171, 170, 169, 0, 25, 456, 457, 458, 459, 460, 31, 31, 31, 31, 32, 33, 33, 34, 35, 79, 36, 38, 39, 39, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p78": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [169, 170, 171, 170, 169, 0, 0, 25, 456, 457, 458, 459, 460, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p79": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21, 345, 346], "over": [196, 212, 211, 196, 196, 241, 242, 243, 244, 461, 462, 463, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p80": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [196, 212, 211, 196, 196, 0, 0, 241, 242, 243, 244, 461, 462, 463, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p81": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [124, 125, 126, 125, 124, 0, 0, 229, 464, 465, 384, 466, 467, 468, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p82": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [124, 125, 126, 125, 124, 0, 0, 234, 473, 474, 410, 475, 476, 477, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p83": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [124, 125, 126, 125, 124, 0, 0, 58, 225, 318, 172, 333, 303, 52, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p84": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 486, 235, 235, 252, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p85": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 229, 230, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p86": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 58, 148, 148, 127, 231, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p87": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [487, 488, 488, 487, 489, 487, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p88": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [487, 488, 488, 487, 489, 487, 0, 0, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p89": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [487, 488, 488, 487, 489, 487, 58, 249, 249, 127, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p90": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [487, 488, 488, 487, 489, 487, 0, 58, 249, 249, 127, 231, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p91": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [144, 151, 152, 153, 144, 0, 490, 385, 0, 429, 429, 491, 492, 0, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p92": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [144, 151, 152, 153, 144, 0, 493, 411, 0, 447, 447, 494, 495, 0, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p93": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 291, 173, 0, 50, 50, 200, 130, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p94": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [482, 483, 484, 485, 482, 0, 0, 229, 464, 465, 384, 496, 492, 491, 0, 0, 0, 0, 0, 0, 431, 390, 471, 497, 470, 498, 498, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p95": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [482, 483, 484, 485, 482, 0, 0, 234, 473, 474, 410, 499, 495, 494, 0, 0, 0, 0, 0, 0, 450, 416, 479, 500, 478, 501, 501, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p96": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 58, 225, 318, 172, 129, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p97": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 58, 127, 128, 128, 149, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p98": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p99": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [144, 151, 152, 153, 144, 188, 188, 189, 190, 502, 503, 503, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p100": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 188, 188, 189, 190, 502, 503, 503, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p101": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [256, 257, 258, 259, 208, 0, 0, 49, 50, 50, 504, 505, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p102": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 0, 49, 50, 50, 504, 505, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p103": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 345, 346], "over": [68, 69, 70, 71, 72, 0, 307, 308, 307, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p104": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 0, 307, 308, 307, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p105": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [204, 205, 206, 207, 208, 0, 506, 229, 0, 429, 429, 430, 150, 0, 0, 0, 0, 0, 388, 389, 390, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p106": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [204, 205, 206, 207, 208, 0, 507, 234, 0, 447, 447, 448, 449, 0, 0, 0, 0, 0, 414, 415, 416, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p107": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 508, 58, 0, 50, 50, 265, 266, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p108": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [509, 510, 511, 311, 511, 311, 0, 58, 127, 128, 128, 313, 512, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p109": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 513, 512, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p110": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [198, 514, 515, 514, 198, 0, 0, 73, 154, 155, 156, 78, 516, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p111": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [22, 22, 24, 22, 22, 58, 127, 128, 128, 333, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p112": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [22, 22, 24, 22, 22, 0, 0, 58, 127, 128, 128, 333, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p113": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 58, 517, 150, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p114": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [204, 205, 206, 207, 208, 0, 0, 0, 0, 0, 58, 517, 150, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p115": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [213, 213, 213, 213, 213, 0, 0, 464, 518, 386, 518, 519, 492, 0, 0, 0, 0, 0, 0, 0, 431, 390, 471, 497, 470, 498, 498, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p116": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [213, 213, 213, 213, 213, 0, 0, 473, 520, 412, 520, 521, 495, 0, 0, 0, 0, 0, 0, 0, 450, 416, 479, 500, 478, 501, 501, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p117": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [213, 213, 213, 213, 213, 0, 0, 225, 91, 90, 91, 289, 130, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p118": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 0, 323, 324, 325, 315, 150, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p119": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [522, 254, 523, 254, 522, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p120": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [522, 254, 523, 254, 522, 0, 0, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p121": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 58, 128, 128, 127, 333, 236, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p122": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [238, 239, 240, 239, 238, 0, 0, 0, 0, 58, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 31, 81, 83, 84, 84, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p123": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [238, 239, 240, 239, 238, 0, 0, 0, 0, 0, 58, 52, 236, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p124": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [334, 335, 336, 337, 338, 0, 338, 229, 250, 524, 524, 466, 467, 468, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p125": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [334, 335, 336, 337, 338, 0, 338, 234, 252, 525, 525, 475, 476, 477, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p126": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [334, 335, 336, 337, 338, 0, 338, 58, 127, 128, 128, 333, 303, 52, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p127": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [339, 339, 339, 339, 0, 339, 339, 49, 50, 50, 52, 0, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p128": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [339, 339, 339, 339, 0, 339, 339, 0, 49, 50, 50, 52, 0, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p129": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [185, 186, 186, 185, 187, 185, 0, 0, 323, 324, 325, 200, 526, 527, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p130": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 200, 526, 527, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p131": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [528, 529, 530, 531, 72, 0, 307, 308, 307, 52, 236, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p132": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [528, 529, 530, 531, 72, 0, 0, 0, 307, 308, 307, 52, 236, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p133": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [256, 257, 258, 259, 208, 0, 0, 0, 0, 58, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p134": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 0, 0, 0, 58, 265, 266, 0, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p135": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 0, 532, 412, 234, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p136": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 0, 533, 90, 58, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p137": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [144, 151, 152, 153, 144, 0, 0, 0, 214, 90, 58, 209, 210, 52, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p138": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [534, 535, 536, 537, 523, 538, 523, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p139": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [534, 535, 536, 537, 523, 538, 523, 0, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 99, 100, 101, 102, 102, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p140": {"under": [0, 0, 0, 0, 0, 0, 0, 539, 540, 541, 542, 543, 544, 545, 546, 547, 548, 549, 550, 550, 550, 550, 550, 551, 552, 553, 554, 555, 556, 557, 558, 559], "over": [560, 561, 561, 561, 560, 0, 0, 464, 518, 386, 518, 519, 492, 491, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p141": {"under": [0, 0, 0, 0, 0, 0, 0, 562, 563, 564, 565, 566, 567, 568, 569, 570, 571, 572, 573, 573, 573, 573, 573, 574, 575, 576, 577, 578, 579, 580, 581, 582], "over": [560, 561, 561, 561, 560, 0, 0, 473, 520, 412, 520, 521, 495, 494, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p142": {"under": [0, 0, 0, 0, 0, 0, 0, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 114, 114, 114, 114, 114, 115, 116, 117, 118, 119, 120, 121, 122, 123], "over": [560, 561, 561, 561, 560, 0, 0, 225, 91, 90, 91, 289, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p143": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [198, 514, 515, 514, 198, 188, 188, 189, 190, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p144": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [198, 514, 515, 514, 198, 0, 0, 188, 188, 189, 190, 358, 359, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p145": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21, 92], "over": [311, 212, 196, 212, 311, 0, 58, 148, 148, 127, 333, 51, 52, 232, 233, 38, 37, 36, 35, 34, 32, 31, 81, 83, 84, 84, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p146": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 59, 60, 61, 62, 42, 42, 42, 42, 42, 63, 64, 65, 66, 67, 18, 19, 20, 21], "over": [311, 212, 196, 212, 311, 0, 0, 58, 148, 148, 127, 333, 51, 52, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p147": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [528, 529, 530, 531, 72, 0, 291, 173, 0, 50, 50, 513, 314, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p148": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [256, 257, 258, 259, 208, 0, 0, 90, 91, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p149": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [256, 257, 258, 259, 208, 0, 0, 0, 0, 90, 91, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p150": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21, 92], "over": [309, 310, 309, 0, 0, 0, 225, 91, 90, 91, 226, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p151": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 225, 91, 90, 91, 226, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p152": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 345, 346], "over": [583, 248, 23, 584, 585, 586, 127, 128, 128, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p153": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [583, 248, 23, 584, 585, 587, 0, 58, 127, 128, 128, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p154": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 58, 127, 128, 128, 231, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p155": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 241, 588, 589, 244, 590, 516, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p156": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 591, 592, 593, 594, 595, 595, 595, 595, 595, 596, 597, 598, 599, 600, 381, 382, 383, 345], "over": [94, 95, 96, 97, 96, 0, 506, 229, 0, 429, 429, 491, 492, 491, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p157": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 601, 602, 603, 604, 605, 605, 605, 605, 605, 606, 607, 608, 609, 610, 406, 407, 408, 409], "over": [94, 95, 96, 97, 96, 0, 507, 234, 0, 447, 447, 494, 495, 494, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p158": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [94, 95, 96, 97, 96, 0, 508, 58, 0, 50, 50, 200, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p159": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 486, 235, 235, 252, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p160": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 229, 230, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p161": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [309, 310, 309, 0, 0, 0, 0, 58, 148, 148, 127, 333, 347, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p162": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [227, 228, 227, 0, 0, 0, 58, 127, 128, 128, 129, 130, 0, 254, 255, 83, 82, 81, 32, 34, 35, 79, 36, 38, 39, 39, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p163": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 58, 127, 128, 128, 129, 130, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p164": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [227, 228, 227, 0, 0, 0, 307, 308, 307, 209, 326, 326, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p165": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [227, 228, 227, 0, 0, 0, 0, 0, 307, 308, 307, 209, 326, 326, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p166": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [482, 483, 484, 485, 482, 0, 0, 307, 308, 307, 51, 52, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p167": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [482, 483, 484, 485, 482, 0, 0, 0, 307, 308, 307, 51, 52, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p168": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [198, 514, 515, 514, 198, 0, 307, 308, 307, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p169": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [198, 514, 515, 514, 198, 0, 0, 0, 307, 308, 307, 51, 52, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p170": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 345, 346], "over": [85, 86, 87, 88, 89, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p171": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 0, 0, 25, 26, 27, 28, 29, 30, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p172": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [560, 561, 561, 561, 560, 0, 0, 0, 0, 58, 263, 0, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p173": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [560, 561, 561, 561, 560, 0, 0, 0, 0, 0, 58, 263, 0, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p174": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [253, 253, 0, 0, 0, 0, 58, 127, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p175": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [253, 253, 0, 0, 0, 0, 0, 58, 127, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p176": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [487, 488, 488, 487, 489, 487, 0, 90, 91, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p177": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [487, 488, 488, 487, 489, 487, 0, 0, 0, 90, 91, 315, 150, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p178": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [509, 510, 511, 311, 511, 311, 0, 58, 127, 128, 128, 129, 130, 0, 254, 255, 83, 82, 81, 32, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p179": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [304, 305, 306, 305, 212, 0, 0, 58, 225, 318, 172, 333, 236, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p180": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 92], "over": [612, 95, 613, 95, 94, 0, 0, 0, 90, 91, 52, 51, 52, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p181": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [612, 95, 613, 95, 94, 0, 0, 0, 0, 90, 91, 52, 51, 52, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p182": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [509, 510, 511, 311, 511, 311, 0, 188, 355, 356, 357, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p183": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 188, 188, 82, 615, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p184": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 92], "over": [320, 321, 322, 96, 322, 96, 0, 0, 0, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p185": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [320, 321, 322, 96, 322, 96, 0, 0, 0, 0, 58, 51, 52, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p186": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 188, 617, 618, 619, 620, 621, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p187": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 188, 622, 261, 262, 620, 621, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p188": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 188, 260, 261, 262, 620, 621, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p189": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [623, 239, 624, 625, 626, 96, 0, 58, 128, 128, 127, 58, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p190": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 0, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p191": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21, 92], "over": [623, 239, 624, 625, 626, 96, 0, 49, 50, 50, 627, 628, 0, 0, 131, 132, 56, 54, 53, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p192": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [623, 239, 624, 625, 626, 96, 0, 0, 49, 50, 50, 627, 628, 0, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p193": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21, 345, 346], "over": [629, 630, 631, 632, 633, 634, 363, 364, 365, 635, 636, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p194": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 40, 41, 42, 42, 43, 43, 43, 43, 43, 44, 45, 46, 47, 48, 18, 19, 20, 21], "over": [629, 630, 631, 637, 638, 639, 354, 55, 363, 364, 365, 635, 636, 93, 93, 93, 53, 34, 34, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p195": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [143, 144, 145, 146, 144, 147, 506, 229, 0, 429, 429, 640, 641, 468, 147, 642, 36, 79, 35, 643, 431, 81, 83, 644, 645, 254, 254, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p196": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [143, 144, 145, 146, 144, 147, 507, 234, 0, 447, 447, 646, 647, 477, 0, 648, 649, 649, 38, 36, 450, 650, 32, 31, 81, 188, 188, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p197": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [143, 144, 145, 146, 144, 147, 508, 58, 0, 50, 50, 209, 210, 52, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p198": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [68, 69, 70, 71, 72, 188, 188, 82, 615, 651, 652, 30, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p199": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 188, 188, 82, 615, 651, 652, 30, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p200": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 92], "over": [653, 653, 653, 653, 0, 654, 655, 73, 75, 76, 656, 657, 79, 79, 79, 79, 35, 80, 80, 34, 32, 31, 81, 83, 84, 84, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p201": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [653, 653, 653, 653, 0, 653, 654, 658, 73, 75, 76, 656, 657, 79, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p202": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [68, 69, 70, 71, 72, 0, 0, 58, 127, 128, 128, 58, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p203": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 58, 0, 200, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p204": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [85, 86, 87, 88, 89, 0, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p205": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [85, 86, 87, 88, 89, 0, 0, 0, 307, 308, 307, 51, 52, 0, 0, 0, 0, 0, 132, 237, 53, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p206": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 371, 372, 373, 374, 375, 375, 375, 375, 375, 376, 377, 378, 379, 380, 381, 382, 383, 345], "over": [311, 212, 196, 212, 311, 0, 0, 0, 0, 0, 229, 659, 492, 491, 0, 469, 388, 470, 471, 472, 431, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p207": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 400, 400, 400, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409], "over": [311, 212, 196, 212, 311, 0, 0, 0, 0, 0, 234, 660, 495, 494, 0, 84, 414, 478, 479, 480, 450, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p208": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 159, 160, 161, 162, 163, 163, 163, 163, 163, 164, 165, 166, 167, 168, 18, 19, 20, 21], "over": [311, 212, 196, 212, 311, 0, 0, 0, 0, 0, 58, 661, 130, 200, 0, 131, 132, 56, 54, 93, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p209": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 366, 367, 368, 369, 370, 418, 419, 420, 421, 422, 422, 422, 422, 422, 423, 424, 425, 426, 427, 381, 382, 383, 345], "over": [334, 335, 336, 337, 338, 0, 338, 229, 250, 524, 524, 496, 492, 0, 147, 642, 36, 79, 35, 643, 431, 81, 83, 644, 645, 254, 254, 0, 0, 0, 0, 0], "disc": [7, 13]},
      "p210": {"under": [0, 0, 0, 0, 0, 0, 0, 201, 202, 391, 392, 393, 394, 395, 436, 437, 438, 439, 440, 440, 440, 440, 440, 441, 442, 443, 444, 445, 406, 407, 408, 409], "over": [334, 335, 336, 337, 338, 0, 338, 234, 252, 525, 525, 499, 495, 0, 0, 648, 649, 649, 38, 36, 450, 650, 32, 31, 81, 188, 188, 0, 0, 0, 0, 0], "disc": [9, 13]},
      "p211": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 12, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], "over": [334, 335, 336, 337, 338, 0, 338, 58, 127, 128, 128, 129, 130, 0, 232, 233, 38, 37, 36, 35, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p212": {"under": [0, 0, 0, 0, 0, 0, 0, 481, 202, 391, 392, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 486, 252, 525, 525, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p213": {"under": [0, 0, 0, 0, 0, 0, 0, 192, 193, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 229, 250, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p214": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 133, 134, 135, 136, 137, 137, 137, 137, 137, 138, 139, 140, 141, 142, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 58, 127, 128, 128, 149, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p215": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [72, 72, 341, 72, 72, 188, 664, 665, 666, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p216": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [72, 72, 341, 72, 72, 0, 0, 188, 664, 665, 666, 30, 614, 31, 31, 31, 31, 32, 33, 33, 34, 35, 36, 37, 38, 39, 39, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p217": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 92], "over": [662, 662, 663, 662, 662, 0, 0, 0, 0, 58, 263, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p218": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [662, 662, 663, 662, 662, 0, 0, 0, 0, 0, 58, 263, 0, 0, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p219": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [94, 616, 667, 95, 94, 0, 0, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 93, 54, 56, 57, 57, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p220": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [94, 616, 667, 95, 94, 0, 0, 0, 0, 0, 58, 200, 130, 200, 0, 0, 0, 0, 0, 0, 34, 53, 54, 55, 56, 57, 57, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p221": {"under": [0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21, 92], "over": [124, 125, 126, 125, 124, 0, 0, 0, 0, 58, 517, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 12]},
      "p222": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 215, 216, 217, 218, 219, 219, 219, 219, 219, 220, 221, 222, 223, 224, 18, 19, 20, 21], "over": [124, 125, 126, 125, 124, 0, 0, 0, 0, 0, 58, 517, 611, 102, 101, 100, 100, 100, 99, 34, 34, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 13]},
      "p223": {"under": [0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21, 345, 346], "over": [290, 94, 616, 290, 290, 241, 668, 669, 670, 671, 672, 78, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0, 0, 0], "disc": [8, 11]},
      "p224": {"under": [0, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7, 175, 176, 177, 178, 179, 179, 179, 179, 179, 180, 181, 182, 183, 184, 18, 19, 20, 21], "over": [290, 94, 616, 290, 290, 0, 0, 241, 668, 669, 670, 671, 672, 78, 79, 79, 79, 35, 80, 80, 34, 32, 81, 82, 83, 84, 84, 0, 0, 0, 0, 0], "disc": [8, 13]}
    },
    "looks": {
      "state_lifecycle_requested": {"kind": "state", "name": "Asked for", "loop": true, "still": 0, "steps": [["p0", 0, 200], ["p0", 30, 200], ["p0", 330, 200], ["p0", 15, 200], ["p0", 345, 200], ["p0", 0, 200], ["p0", 0, 200], ["p0", 0, 200]]},
      "state_lifecycle_open": {"kind": "state", "name": "Open", "loop": true, "still": 0, "steps": [["p1", 0, 2200], ["p2", 0, 140]]},
      "state_lifecycle_part_answered": {"kind": "state", "name": "Some answered", "loop": false, "still": 0, "steps": [["p3", 0, 1000]]},
      "state_lifecycle_all_answered": {"kind": "state", "name": "All answered", "loop": true, "still": 0, "steps": [["p4", 0, 700], ["p5", 0, 700]]},
      "state_lifecycle_closed": {"kind": "state", "name": "Finished", "loop": false, "still": 0, "steps": [["p6", 0, 1000]]},
      "state_lifecycle_withdrawn": {"kind": "state", "name": "Withdrawn", "loop": false, "still": 0, "steps": [["p7", 0, 1000]]},
      "state_lifecycle_replaced": {"kind": "state", "name": "Replaced", "loop": false, "still": 0, "steps": [["p8", 0, 1000]]},
      "state_send_idle": {"kind": "state", "name": "No send", "loop": false, "still": 0, "steps": [["p9", 90, 1000]]},
      "state_send_sending": {"kind": "state", "name": "Sending", "loop": true, "still": 0, "steps": [["p10", 0, 50], ["p10", 15, 50], ["p10", 30, 50], ["p10", 45, 50], ["p10", 60, 50], ["p10", 75, 50], ["p10", 90, 50], ["p10", 105, 50], ["p10", 120, 50], ["p10", 135, 50], ["p10", 150, 50], ["p10", 165, 50], ["p10", 180, 50], ["p10", 195, 50], ["p10", 210, 50], ["p10", 225, 50], ["p10", 240, 50], ["p10", 255, 50], ["p10", 270, 50], ["p10", 285, 50], ["p10", 300, 50], ["p10", 315, 50], ["p10", 330, 50], ["p10", 345, 50]]},
      "state_send_refused": {"kind": "state", "name": "Not sent", "loop": true, "still": 0, "steps": [["p11", 0, 80], ["p11", 15, 80], ["p11", 345, 80], ["p11", 15, 80], ["p11", 345, 80], ["p11", 0, 80]]},
      "state_send_saved_waiting": {"kind": "state", "name": "Saved, heard", "loop": true, "still": 0, "steps": [["p12", 0, 200], ["p12", 30, 200], ["p12", 330, 200], ["p12", 15, 200], ["p12", 345, 200], ["p12", 0, 200], ["p12", 0, 200], ["p12", 0, 200]]},
      "state_send_saved_unheard": {"kind": "state", "name": "Saved, unheard", "loop": true, "still": 0, "steps": [["p13", 0, 600], ["p14", 0, 600]]},
      "state_send_taken": {"kind": "state", "name": "Picked up", "loop": false, "still": 0, "steps": [["p15", 0, 1000]]},
      "state_send_working": {"kind": "state", "name": "Working", "loop": true, "still": 0, "steps": [["p16", 0, 50], ["p16", 15, 50], ["p16", 30, 50], ["p16", 45, 50], ["p16", 60, 50], ["p16", 75, 50], ["p16", 90, 50], ["p16", 105, 50], ["p16", 120, 50], ["p16", 135, 50], ["p16", 150, 50], ["p16", 165, 50], ["p16", 180, 50], ["p16", 195, 50], ["p16", 210, 50], ["p16", 225, 50], ["p16", 240, 50], ["p16", 255, 50], ["p16", 270, 50], ["p16", 285, 50], ["p16", 300, 50], ["p16", 315, 50], ["p16", 330, 50], ["p16", 345, 50]]},
      "state_send_stopped": {"kind": "state", "name": "Stopped", "loop": false, "still": 0, "steps": [["p17", 270, 1000]]},
      "state_send_handed_off": {"kind": "state", "name": "Waiting elsewhere", "loop": true, "still": 0, "steps": [["p18", 0, 600], ["p19", 0, 600]]},
      "state_send_done": {"kind": "state", "name": "Done", "loop": true, "still": 0, "steps": [["p20", 0, 700], ["p21", 0, 700]]},
      "state_send_touring": {"kind": "state", "name": "Touring", "loop": true, "still": 0, "steps": [["p22", 0, 450], ["p22", 45, 450], ["p22", 0, 450], ["p22", 315, 450]]},
      "state_send_stranded": {"kind": "state", "name": "Left unanswered", "loop": false, "still": 0, "steps": [["p23", 180, 1000]]},
      "state_answer_idle": {"kind": "state", "name": "No answer waits", "loop": false, "still": 0, "steps": [["p24", 0, 1000]]},
      "state_answer_saved_waiting": {"kind": "state", "name": "Answer saved", "loop": true, "still": 0, "steps": [["p25", 270, 600], ["p26", 270, 600]]},
      "state_answer_taken": {"kind": "state", "name": "Answer taken", "loop": true, "still": 0, "steps": [["p27", 0, 130], ["p27", 15, 130], ["p27", 30, 130], ["p27", 45, 130], ["p27", 60, 130], ["p27", 75, 130], ["p27", 90, 130], ["p27", 105, 130], ["p27", 120, 130], ["p27", 135, 130], ["p27", 150, 130], ["p27", 165, 130], ["p27", 180, 130], ["p27", 195, 130], ["p27", 210, 130], ["p27", 225, 130], ["p27", 240, 130], ["p27", 255, 130], ["p27", 270, 130], ["p27", 285, 130], ["p27", 300, 130], ["p27", 315, 130], ["p27", 330, 130], ["p27", 345, 130]]},
      "state_agent_listening": {"kind": "state", "name": "Listening", "loop": true, "still": 0, "steps": [["p28", 0, 200], ["p28", 30, 200], ["p28", 330, 200], ["p28", 15, 200], ["p28", 345, 200], ["p28", 0, 200], ["p28", 0, 200], ["p28", 0, 200]]},
      "state_agent_not_listening": {"kind": "state", "name": "Not listening", "loop": false, "still": 0, "steps": [["p29", 90, 1000]]},
      "state_agent_busy": {"kind": "state", "name": "Busy", "loop": true, "still": 0, "steps": [["p30", 0, 130], ["p30", 15, 130], ["p30", 30, 130], ["p30", 45, 130], ["p30", 60, 130], ["p30", 75, 130], ["p30", 90, 130], ["p30", 105, 130], ["p30", 120, 130], ["p30", 135, 130], ["p30", 150, 130], ["p30", 165, 130], ["p30", 180, 130], ["p30", 195, 130], ["p30", 210, 130], ["p30", 225, 130], ["p30", 240, 130], ["p30", 255, 130], ["p30", 270, 130], ["p30", 285, 130], ["p30", 300, 130], ["p30", 315, 130], ["p30", 330, 130], ["p30", 345, 130]]},
      "state_agent_session_gone": {"kind": "state", "name": "Session closed", "loop": false, "still": 0, "steps": [["p31", 0, 1000]]},
      "state_agent_ended": {"kind": "state", "name": "Wait ended", "loop": false, "still": 0, "steps": [["p32", 180, 1000]]},
      "state_connection_connected": {"kind": "state", "name": "Connected", "loop": false, "still": 0, "steps": [["p33", 45, 1000]]},
      "state_connection_reconnecting": {"kind": "state", "name": "Reconnecting", "loop": true, "still": 0, "steps": [["p34", 0, 80], ["p34", 15, 80], ["p34", 345, 80], ["p34", 15, 80], ["p34", 345, 80], ["p34", 0, 80]]},
      "state_connection_service_down": {"kind": "state", "name": "Service down", "loop": false, "still": 0, "steps": [["p35", 0, 1000]]},
      "state_connection_restarted": {"kind": "state", "name": "Restarted", "loop": true, "still": 0, "steps": [["p36", 0, 50], ["p36", 15, 50], ["p36", 30, 50], ["p36", 45, 50], ["p36", 60, 50], ["p36", 75, 50], ["p36", 90, 50], ["p36", 105, 50], ["p36", 120, 50], ["p36", 135, 50], ["p36", 150, 50], ["p36", 165, 50], ["p36", 180, 50], ["p36", 195, 50], ["p36", 210, 50], ["p36", 225, 50], ["p36", 240, 50], ["p36", 255, 50], ["p36", 270, 50], ["p36", 285, 50], ["p36", 300, 50], ["p36", 315, 50], ["p36", 330, 50], ["p36", 345, 50]]},
      "state_connection_other_port": {"kind": "state", "name": "Moved", "loop": true, "still": 0, "steps": [["p37", 0, 600], ["p38", 0, 600]]},
      "state_connection_wrong_project": {"kind": "state", "name": "Wrong project", "loop": false, "still": 0, "steps": [["p39", 0, 1000]]},
      "state_page_idle": {"kind": "state", "name": "Ready", "loop": false, "still": 0, "steps": [["p40", 30, 1000]]},
      "state_page_writing": {"kind": "state", "name": "Typing", "loop": true, "still": 0, "steps": [["p41", 0, 700], ["p42", 0, 700]]},
      "state_page_stale": {"kind": "state", "name": "Out of date", "loop": false, "still": 0, "steps": [["p43", 0, 1000]]},
      "state_page_reloading": {"kind": "state", "name": "Reloading", "loop": true, "still": 0, "steps": [["p44", 345, 50], ["p44", 330, 50], ["p44", 315, 50], ["p44", 300, 50], ["p44", 285, 50], ["p44", 270, 50], ["p44", 255, 50], ["p44", 240, 50], ["p44", 225, 50], ["p44", 210, 50], ["p44", 195, 50], ["p44", 180, 50], ["p44", 165, 50], ["p44", 150, 50], ["p44", 135, 50], ["p44", 120, 50], ["p44", 105, 50], ["p44", 90, 50], ["p44", 75, 50], ["p44", 60, 50], ["p44", 45, 50], ["p44", 30, 50], ["p44", 15, 50], ["p44", 0, 50]]},
      "state_page_rebuilt": {"kind": "state", "name": "Rebuilt", "loop": false, "still": 0, "steps": [["p45", 0, 1000]]},
      "state_page_offer_newer": {"kind": "state", "name": "Newer waits", "loop": true, "still": 0, "steps": [["p46", 0, 200], ["p46", 30, 200], ["p46", 330, 200], ["p46", 15, 200], ["p46", 345, 200], ["p46", 0, 200], ["p46", 0, 200], ["p46", 0, 200]]},
      "state_tab_owner": {"kind": "state", "name": "This tab", "loop": false, "still": 0, "steps": [["p47", 315, 1000]]},
      "state_tab_other_tab": {"kind": "state", "name": "Other tab", "loop": false, "still": 0, "steps": [["p48", 0, 1000]]},
      "state_verdict_unanswered": {"kind": "state", "name": "Not answered", "loop": false, "still": 0, "steps": [["p49", 225, 1000]]},
      "state_verdict_approved": {"kind": "state", "name": "Approved", "loop": false, "still": 0, "steps": [["p50", 0, 1000]]},
      "state_verdict_changes": {"kind": "state", "name": "Changes asked", "loop": false, "still": 0, "steps": [["p51", 0, 1000]]},
      "state_next_no_next": {"kind": "state", "name": "No next", "loop": false, "still": 0, "steps": [["p52", 180, 1000]]},
      "state_next_preparing": {"kind": "state", "name": "Preparing", "loop": true, "still": 0, "steps": [["p53", 0, 130], ["p53", 15, 130], ["p53", 30, 130], ["p53", 45, 130], ["p53", 60, 130], ["p53", 75, 130], ["p53", 90, 130], ["p53", 105, 130], ["p53", 120, 130], ["p53", 135, 130], ["p53", 150, 130], ["p53", 165, 130], ["p53", 180, 130], ["p53", 195, 130], ["p53", 210, 130], ["p53", 225, 130], ["p53", 240, 130], ["p53", 255, 130], ["p53", 270, 130], ["p53", 285, 130], ["p53", 300, 130], ["p53", 315, 130], ["p53", 330, 130], ["p53", 345, 130]]},
      "state_next_next_ready": {"kind": "state", "name": "Next ready", "loop": true, "still": 0, "steps": [["p54", 0, 200], ["p54", 30, 200], ["p54", 330, 200], ["p54", 15, 200], ["p54", 345, 200], ["p54", 0, 200], ["p54", 0, 200], ["p54", 0, 200]]},
      "event_lifecycle_page_claims": {"kind": "event", "name": "Claimed", "loop": false, "still": 2, "steps": [["p55", 0, 160], ["p56", 0, 200], ["p56", 0, 700]], "settle": "state_lifecycle_open"},
      "event_lifecycle_first_answer": {"kind": "event", "name": "One answered", "loop": false, "still": 2, "steps": [["p57", 0, 160], ["p58", 0, 200], ["p58", 0, 700]], "settle": "state_lifecycle_part_answered"},
      "event_lifecycle_only_answer": {"kind": "event", "name": "Answered", "loop": false, "still": 2, "steps": [["p59", 0, 160], ["p60", 0, 200], ["p60", 0, 700]], "settle": "state_lifecycle_all_answered"},
      "event_lifecycle_last_answer": {"kind": "event", "name": "Last answered", "loop": false, "still": 3, "steps": [["p61", 0, 200], ["p62", 0, 120], ["p61", 0, 200], ["p61", 0, 700]], "settle": "state_lifecycle_all_answered"},
      "event_lifecycle_answer_revised": {"kind": "event", "name": "Answer changed", "loop": false, "still": 1, "steps": [["p63", 0, 180], ["p64", 0, 700]], "settle": "state_lifecycle_all_answered"},
      "event_lifecycle_finish_pressed": {"kind": "event", "name": "Finish pressed", "loop": false, "still": 2, "steps": [["p65", 0, 160], ["p66", 0, 200], ["p66", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_lifecycle_finish_refused_working": {"kind": "event", "name": "Finish refused", "loop": false, "still": 4, "steps": [["p67", 0, 80], ["p68", 0, 80], ["p67", 0, 80], ["p68", 0, 80], ["p69", 0, 700]], "settle": "state_lifecycle_requested"},
      "event_lifecycle_finish_refused_open_questions": {"kind": "event", "name": "Finish asks first", "loop": false, "still": 4, "steps": [["p70", 0, 80], ["p71", 0, 80], ["p70", 0, 80], ["p71", 0, 80], ["p72", 0, 700]], "settle": "state_lifecycle_requested"},
      "event_lifecycle_close_command": {"kind": "event", "name": "Closed by Compass", "loop": false, "still": 1, "steps": [["p73", 0, 180], ["p74", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_lifecycle_time_closes": {"kind": "event", "name": "Closed by time", "loop": false, "still": 1, "steps": [["p75", 0, 180], ["p76", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_lifecycle_cancelled": {"kind": "event", "name": "Cancelled", "loop": false, "still": 1, "steps": [["p77", 0, 180], ["p78", 0, 700]], "settle": "state_lifecycle_withdrawn"},
      "event_lifecycle_newer_review": {"kind": "event", "name": "Newer review", "loop": false, "still": 2, "steps": [["p79", 0, 160], ["p80", 0, 200], ["p80", 0, 700]], "settle": "state_lifecycle_replaced"},
      "event_lifecycle_answer_refused_ended": {"kind": "event", "name": "Answer too late", "loop": false, "still": 4, "steps": [["p81", 0, 80], ["p82", 0, 80], ["p81", 0, 80], ["p82", 0, 80], ["p83", 0, 700]], "settle": "state_lifecycle_closed"},
      "event_send_send_pressed": {"kind": "event", "name": "Send pressed", "loop": false, "still": 2, "steps": [["p84", 0, 200], ["p85", 0, 200], ["p86", 0, 700]], "settle": "state_send_sending"},
      "event_send_save_with_listener": {"kind": "event", "name": "Saved with listener", "loop": false, "still": 2, "steps": [["p87", 0, 160], ["p88", 0, 200], ["p88", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_send_save_without_listener": {"kind": "event", "name": "Saved, no listener", "loop": false, "still": 1, "steps": [["p89", 0, 180], ["p90", 0, 700]], "settle": "state_send_saved_unheard"},
      "event_send_send_failed": {"kind": "event", "name": "Send failed", "loop": false, "still": 4, "steps": [["p91", 0, 80], ["p92", 0, 80], ["p91", 0, 80], ["p92", 0, 80], ["p93", 0, 700]], "settle": "state_send_refused"},
      "event_send_reload_during_send": {"kind": "event", "name": "Reload mid-send", "loop": false, "still": 4, "steps": [["p94", 0, 80], ["p95", 0, 80], ["p94", 0, 80], ["p95", 0, 80], ["p96", 0, 700]], "settle": "state_send_refused"},
      "event_send_repeat_send_kept_once": {"kind": "event", "name": "Kept once", "loop": false, "still": 3, "steps": [["p97", 0, 200], ["p98", 0, 120], ["p97", 0, 200], ["p97", 0, 700]], "settle": "state_send_refused"},
      "event_send_send_back_on": {"kind": "event", "name": "Send on again", "loop": false, "still": 2, "steps": [["p99", 0, 160], ["p100", 0, 200], ["p100", 0, 700]], "settle": "state_send_idle"},
      "event_send_listener_lost": {"kind": "event", "name": "Listener lost", "loop": false, "still": 1, "steps": [["p101", 0, 180], ["p102", 0, 700]], "settle": "state_send_saved_unheard"},
      "event_send_waiter_takes_send": {"kind": "event", "name": "Taken", "loop": false, "still": 2, "steps": [["p103", 0, 160], ["p104", 0, 200], ["p104", 0, 700]], "settle": "state_send_taken"},
      "event_send_second_waiter_refused": {"kind": "event", "name": "Second refused", "loop": false, "still": 4, "steps": [["p105", 0, 80], ["p106", 0, 80], ["p105", 0, 80], ["p106", 0, 80], ["p107", 0, 700]], "settle": "state_send_taken"},
      "event_send_delivery_repeated": {"kind": "event", "name": "Printed twice", "loop": false, "still": 3, "steps": [["p108", 0, 200], ["p109", 0, 120], ["p108", 0, 200], ["p108", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_send_agent_working": {"kind": "event", "name": "Started", "loop": false, "still": 12, "steps": [["p110", 0, 40], ["p110", 30, 40], ["p110", 60, 40], ["p110", 90, 40], ["p110", 120, 40], ["p110", 150, 40], ["p110", 180, 40], ["p110", 210, 40], ["p110", 240, 40], ["p110", 270, 40], ["p110", 300, 40], ["p110", 330, 40], ["p110", 0, 700]], "settle": "state_send_working"},
      "event_send_agent_done": {"kind": "event", "name": "Finished round", "loop": false, "still": 2, "steps": [["p111", 0, 160], ["p112", 0, 200], ["p112", 0, 700]], "settle": "state_send_done"},
      "event_send_stale_done_ignored": {"kind": "event", "name": "Old done ignored", "loop": false, "still": 1, "steps": [["p113", 0, 180], ["p114", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_send_agent_stopped": {"kind": "event", "name": "Compass stopped", "loop": false, "still": 4, "steps": [["p115", 0, 80], ["p116", 0, 80], ["p115", 0, 80], ["p116", 0, 80], ["p117", 0, 700]], "settle": "state_send_stopped"},
      "event_send_agent_hands_off": {"kind": "event", "name": "Passed on", "loop": false, "still": 4, "steps": [["p118", 0, 150], ["p118", 45, 150], ["p118", 315, 150], ["p118", 30, 150], ["p118", 0, 700]], "settle": "state_send_handed_off"},
      "event_send_agent_returns": {"kind": "event", "name": "Back", "loop": false, "still": 2, "steps": [["p119", 0, 160], ["p120", 0, 200], ["p120", 0, 700]], "settle": "state_send_working"},
      "event_send_tour_starts": {"kind": "event", "name": "Tour starts", "loop": false, "still": 4, "steps": [["p121", 0, 150], ["p121", 45, 150], ["p121", 315, 150], ["p121", 30, 150], ["p121", 0, 700]], "settle": "state_send_touring"},
      "event_send_tour_ends": {"kind": "event", "name": "Tour ends", "loop": false, "still": 1, "steps": [["p122", 0, 180], ["p123", 0, 700]], "settle": "state_send_done"},
      "event_send_send_stranded": {"kind": "event", "name": "Send stranded", "loop": false, "still": 4, "steps": [["p124", 0, 80], ["p125", 0, 80], ["p124", 0, 80], ["p125", 0, 80], ["p126", 0, 700]], "settle": "state_send_stranded"},
      "event_send_send_refused_nothing": {"kind": "event", "name": "Nothing to send", "loop": false, "still": 1, "steps": [["p127", 0, 180], ["p128", 0, 700]], "settle": "state_send_idle"},
      "event_send_reload_keeps_send": {"kind": "event", "name": "Reload kept it", "loop": false, "still": 3, "steps": [["p129", 0, 200], ["p130", 0, 120], ["p129", 0, 200], ["p129", 0, 700]], "settle": "state_send_saved_waiting"},
      "event_agent_wait_started": {"kind": "event", "name": "Wait started", "loop": false, "still": 2, "steps": [["p131", 0, 160], ["p132", 0, 200], ["p132", 0, 700]], "settle": "state_agent_listening"},
      "event_agent_wait_stopped": {"kind": "event", "name": "Wait stopped", "loop": false, "still": 1, "steps": [["p133", 0, 180], ["p134", 0, 700]], "settle": "state_agent_not_listening"},
      "event_agent_wait_hands_on": {"kind": "event", "name": "Handed on", "loop": false, "still": 2, "steps": [["p135", 0, 200], ["p136", 0, 200], ["p137", 0, 700]], "settle": "state_agent_busy"},
      "event_agent_turn_ends": {"kind": "event", "name": "Turn ended", "loop": false, "still": 1, "steps": [["p138", 0, 180], ["p139", 0, 700]], "settle": "state_agent_not_listening"},
      "event_agent_session_ends": {"kind": "event", "name": "Session ends", "loop": false, "still": 4, "steps": [["p140", 0, 80], ["p141", 0, 80], ["p140", 0, 80], ["p141", 0, 80], ["p142", 0, 700]], "settle": "state_agent_session_gone"},
      "event_agent_session_returns": {"kind": "event", "name": "Session back", "loop": false, "still": 2, "steps": [["p143", 0, 160], ["p144", 0, 200], ["p144", 0, 700]], "settle": "state_agent_not_listening"},
      "event_agent_wait_sees_end": {"kind": "event", "name": "Saw the end", "loop": false, "still": 1, "steps": [["p145", 0, 180], ["p146", 0, 700]], "settle": "state_agent_ended"},
      "event_connection_stream_lost": {"kind": "event", "name": "Link dropped", "loop": false, "still": 4, "steps": [["p147", 0, 70], ["p147", 15, 70], ["p147", 345, 70], ["p147", 15, 70], ["p147", 0, 700]], "settle": "state_connection_reconnecting"},
      "event_connection_stream_back": {"kind": "event", "name": "Link back", "loop": false, "still": 2, "steps": [["p148", 0, 160], ["p149", 0, 200], ["p149", 0, 700]], "settle": "state_connection_connected"},
      "event_connection_service_stops": {"kind": "event", "name": "Service stops", "loop": false, "still": 1, "steps": [["p150", 0, 180], ["p151", 0, 700]], "settle": "state_connection_service_down"},
      "event_connection_service_respawns": {"kind": "event", "name": "Respawned", "loop": false, "still": 2, "steps": [["p152", 0, 160], ["p153", 0, 200], ["p153", 0, 700]], "settle": "state_connection_restarted"},
      "event_connection_restart_catches_up": {"kind": "event", "name": "Caught up", "loop": false, "still": 12, "steps": [["p154", 0, 40], ["p154", 30, 40], ["p154", 60, 40], ["p154", 90, 40], ["p154", 120, 40], ["p154", 150, 40], ["p154", 180, 40], ["p154", 210, 40], ["p154", 240, 40], ["p154", 270, 40], ["p154", 300, 40], ["p154", 330, 40], ["p154", 0, 700]], "settle": "state_connection_connected"},
      "event_connection_service_moves": {"kind": "event", "name": "Service moves", "loop": false, "still": 4, "steps": [["p155", 0, 150], ["p155", 45, 150], ["p155", 315, 150], ["p155", 30, 150], ["p155", 0, 700]], "settle": "state_connection_other_port"},
      "event_connection_port_taken": {"kind": "event", "name": "Address taken", "loop": false, "still": 4, "steps": [["p156", 0, 80], ["p157", 0, 80], ["p156", 0, 80], ["p157", 0, 80], ["p158", 0, 700]], "settle": "state_connection_wrong_project"},
      "event_connection_page_follows": {"kind": "event", "name": "Page follows", "loop": false, "still": 2, "steps": [["p159", 0, 200], ["p160", 0, 200], ["p161", 0, 700]], "settle": "state_connection_connected"},
      "event_connection_port_freed": {"kind": "event", "name": "Address free", "loop": false, "still": 1, "steps": [["p162", 0, 180], ["p163", 0, 700]], "settle": "state_connection_reconnecting"},
      "event_connection_service_back": {"kind": "event", "name": "Service back", "loop": false, "still": 2, "steps": [["p164", 0, 160], ["p165", 0, 200], ["p165", 0, 700]], "settle": "state_connection_connected"},
      "event_answer_answer_written": {"kind": "event", "name": "Answer written", "loop": false, "still": 1, "steps": [["p166", 45, 180], ["p167", 45, 700]], "settle": "state_answer_saved_waiting"},
      "event_answer_waiter_takes_answer": {"kind": "event", "name": "Answer taken up", "loop": false, "still": 2, "steps": [["p168", 0, 160], ["p169", 0, 200], ["p169", 0, 700]], "settle": "state_answer_taken"},
      "event_answer_agent_done_with_answer": {"kind": "event", "name": "Answer done", "loop": false, "still": 2, "steps": [["p170", 0, 160], ["p171", 0, 200], ["p171", 0, 700]], "settle": "state_answer_idle"},
      "event_answer_answer_ends_with_review": {"kind": "event", "name": "Answer dropped", "loop": false, "still": 1, "steps": [["p172", 270, 180], ["p173", 270, 700]], "settle": "state_answer_idle"},
      "event_page_note_typed": {"kind": "event", "name": "Note typed", "loop": false, "still": 1, "steps": [["p174", 0, 180], ["p175", 0, 700]], "settle": "state_page_writing"},
      "event_page_note_saved": {"kind": "event", "name": "Note saved", "loop": false, "still": 2, "steps": [["p176", 0, 160], ["p177", 0, 200], ["p177", 0, 700]], "settle": "state_page_idle"},
      "event_page_page_file_changed": {"kind": "event", "name": "File changed", "loop": false, "still": 4, "steps": [["p178", 0, 70], ["p178", 15, 70], ["p178", 345, 70], ["p178", 15, 70], ["p178", 0, 700]], "settle": "state_page_stale"},
      "event_page_reload_when_quiet": {"kind": "event", "name": "Reload starts", "loop": false, "still": 12, "steps": [["p179", 0, 40], ["p179", 30, 40], ["p179", 60, 40], ["p179", 90, 40], ["p179", 120, 40], ["p179", 150, 40], ["p179", 180, 40], ["p179", 210, 40], ["p179", 240, 40], ["p179", 270, 40], ["p179", 300, 40], ["p179", 330, 40], ["p179", 0, 700]], "settle": "state_page_reloading"},
      "event_page_reload_finished": {"kind": "event", "name": "Reload done", "loop": false, "still": 1, "steps": [["p180", 0, 180], ["p181", 0, 700]], "settle": "state_page_idle"},
      "event_page_rebuilt_replays": {"kind": "event", "name": "Drafts back", "loop": false, "still": 3, "steps": [["p182", 0, 200], ["p183", 0, 120], ["p182", 0, 200], ["p182", 0, 700]], "settle": "state_page_rebuilt"},
      "event_page_replay_done": {"kind": "event", "name": "Replay done", "loop": false, "still": 1, "steps": [["p184", 0, 180], ["p185", 0, 700]], "settle": "state_page_idle"},
      "event_page_newer_with_unsaved": {"kind": "event", "name": "Newer, unsaved", "loop": false, "still": 2, "steps": [["p186", 0, 200], ["p187", 0, 200], ["p188", 0, 700]], "settle": "state_page_offer_newer"},
      "event_tab_second_tab_opens": {"kind": "event", "name": "Second tab", "loop": false, "still": 3, "steps": [["p189", 0, 200], ["p190", 0, 120], ["p189", 0, 200], ["p189", 0, 700]], "settle": "state_tab_owner"},
      "event_tab_tab_loses_review": {"kind": "event", "name": "Tab loses it", "loop": false, "still": 1, "steps": [["p191", 0, 180], ["p192", 0, 700]], "settle": "state_tab_other_tab"},
      "event_tab_use_this_tab": {"kind": "event", "name": "Use this tab", "loop": false, "still": 2, "steps": [["p193", 0, 160], ["p194", 0, 200], ["p194", 0, 700]], "settle": "state_tab_owner"},
      "event_verdict_rival_answer_refused": {"kind": "event", "name": "Rival refused", "loop": false, "still": 4, "steps": [["p195", 0, 80], ["p196", 0, 80], ["p195", 0, 80], ["p196", 0, 80], ["p197", 0, 700]], "settle": "state_verdict_unanswered"},
      "event_verdict_approve_pressed": {"kind": "event", "name": "Approve", "loop": false, "still": 2, "steps": [["p198", 0, 160], ["p199", 0, 200], ["p199", 0, 700]], "settle": "state_verdict_approved"},
      "event_verdict_changes_pressed": {"kind": "event", "name": "Needs changes", "loop": false, "still": 1, "steps": [["p200", 0, 180], ["p201", 0, 700]], "settle": "state_verdict_changes"},
      "event_verdict_same_answer_again": {"kind": "event", "name": "Same answer", "loop": false, "still": 3, "steps": [["p202", 0, 200], ["p203", 0, 120], ["p202", 0, 200], ["p202", 0, 700]], "settle": "state_verdict_approved"},
      "event_verdict_finish_approves": {"kind": "event", "name": "Left approved", "loop": false, "still": 2, "steps": [["p204", 0, 160], ["p205", 0, 200], ["p205", 0, 700]], "settle": "state_verdict_approved"},
      "event_verdict_answer_refused_working": {"kind": "event", "name": "Answer waits", "loop": false, "still": 4, "steps": [["p206", 0, 80], ["p207", 0, 80], ["p206", 0, 80], ["p207", 0, 80], ["p208", 0, 700]], "settle": "state_verdict_unanswered"},
      "event_verdict_approve_refused_open_questions": {"kind": "event", "name": "Approve asks first", "loop": false, "still": 4, "steps": [["p209", 0, 80], ["p210", 0, 80], ["p209", 0, 80], ["p210", 0, 80], ["p211", 0, 700]], "settle": "state_verdict_unanswered"},
      "event_next_changes_pending": {"kind": "event", "name": "Changes wait", "loop": false, "still": 2, "steps": [["p212", 0, 200], ["p213", 0, 200], ["p214", 0, 700]], "settle": "state_next_preparing"},
      "event_next_next_exists": {"kind": "event", "name": "Next exists", "loop": false, "still": 2, "steps": [["p215", 0, 160], ["p216", 0, 200], ["p216", 0, 700]], "settle": "state_next_next_ready"},
      "event_next_last_changes_approved": {"kind": "event", "name": "No next needed", "loop": false, "still": 1, "steps": [["p217", 0, 180], ["p218", 0, 700]], "settle": "state_next_no_next"},
      "event_next_time_drops_next": {"kind": "event", "name": "Next dropped", "loop": false, "still": 1, "steps": [["p219", 0, 180], ["p220", 0, 700]], "settle": "state_next_no_next"},
      "event_next_cancel_drops_next": {"kind": "event", "name": "Withdrawn, no next", "loop": false, "still": 1, "steps": [["p221", 0, 180], ["p222", 0, 700]], "settle": "state_next_no_next"},
      "event_next_next_opened": {"kind": "event", "name": "Opened next", "loop": false, "still": 2, "steps": [["p223", 0, 160], ["p224", 0, 200], ["p224", 0, 700]], "settle": "state_next_no_next"}
    },
    "rest": "state_agent_listening"
  };
  // ART end

  const CSS = [
    ".cn-character{position:fixed;right:12px;bottom:12px;width:max-content;max-width:calc(100vw - 24px);display:flex;flex-direction:column;align-items:flex-end;gap:6px;pointer-events:none;font:13px/1.4 var(--font-interface,system-ui,sans-serif)}",
    ".cn-character[data-side=left]{align-items:flex-start}",
    ".cn-character [hidden]{display:none !important}",
    ".cn-character-art{display:block;flex:none;width:64px;height:64px;pointer-events:auto}",
    ".cn-character-message{box-sizing:border-box;max-width:15rem;padding:6px 10px;color:var(--cn-fg,#f1f4f8);background:var(--cn-bg2,#1b212a);border:1px solid var(--cn-line,#46546a);border-radius:8px;box-shadow:0 4px 14px rgba(0,0,0,.35);cursor:pointer;pointer-events:auto;animation:cn-character-pop .25s ease-out}",
    ".cn-character-message:focus-visible{outline:2px solid var(--cn-accent,#82c4ff);outline-offset:2px}",
    "@keyframes cn-character-pop{from{transform:translateY(4px);opacity:0}to{transform:none;opacity:1}}",
    "@media (prefers-reduced-motion:reduce){.cn-character-message{animation:none}}",
  ].join("\n");

  const LOOKS = Object.freeze(Object.keys(ART.looks));
  const STATES = Object.freeze(LOOKS.filter((id) => ART.looks[id].kind === "state"));
  const EVENTS = Object.freeze(LOOKS.filter((id) => ART.looks[id].kind === "event"));
  const GRID = ART.grid;
  const PALETTE = ART.palette;

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function isFiniteNumber(value) {
    return typeof value === "number" && Number.isFinite(value);
  }

  function isRect(value) {
    return isObject(value) && [value.x, value.y, value.w, value.h].every(isFiniteNumber) && value.w > 0 && value.h > 0;
  }

  function shared(a, b) {
    const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    return w > 0 && h > 0 ? w * h : 0;
  }

  function place(spec) {
    const given = isObject(spec) ? spec : {};
    const size = isObject(given.size) ? given.size : {};
    const w = isFiniteNumber(size.w) && size.w > 0 ? size.w : 0;
    const h = isFiniteNumber(size.h) && size.h > 0 ? size.h : 0;
    const view = isObject(given.view) ? given.view : {};
    const vx = isFiniteNumber(view.x) ? view.x : 0;
    const vy = isFiniteNumber(view.y) ? view.y : 0;
    const vw = isFiniteNumber(view.w) && view.w > 0 ? view.w : w;
    const vh = isFiniteNumber(view.h) && view.h > 0 ? view.h : h;
    const avoid = (Array.isArray(given.avoid) ? given.avoid : []).filter(isRect);
    const lastX = Math.max(vx, vx + vw - w);
    const lastY = Math.max(vy, vy + vh - h);

    const along = (first, last, edges) => {
      const found = new Set([first, last]);
      for (const edge of edges) if (edge >= first && edge <= last) found.add(edge);
      return Array.from(found);
    };
    const xs = along(vx, lastX, avoid.flatMap((r) => [r.x + r.w, r.x - w]));
    const ys = along(vy, lastY, avoid.flatMap((r) => [r.y + r.h, r.y - h]));

    let best = null;
    for (const x of xs) {
      for (const y of ys) {
        const box = { x, y, w, h };
        const overlap = avoid.reduce((sum, r) => sum + shared(box, r), 0);
        const far = (lastX - x) * (lastX - x) + (lastY - y) * (lastY - y);
        if (!best || overlap < best.overlap || (overlap === best.overlap && far < best.far)) best = { x, y, overlap, far };
      }
    }
    return { x: best.x, y: best.y, w, h, overlap: best.overlap };
  }

  function runsOf(rows) {
    const found = [];
    rows.forEach((row, y) => {
      let x = 0;
      while (x < row.length) {
        const letter = row[x];
        if (letter === ".") {
          x += 1;
          continue;
        }
        let end = x;
        while (end + 1 < row.length && row[end + 1] === letter) end += 1;
        found.push({ letter, x, y, length: end - x + 1 });
        x = end + 1;
      }
    });
    return found;
  }

  const rowsOf = (indexes) => indexes.map((i) => ART.rows[i]);

  // The milliseconds an event's own steps take.
  function eventMs(id) {
    return ART.looks[id].steps.reduce((sum, step) => sum + step[2], 0);
  }

  function create(options) {
    if (!options || !options.doc || !options.root) throw new Error("create needs a doc and a root element");
    const doc = options.doc;
    const win = doc.defaultView || null;
    const clock = options.timer || {
      set: (fn, ms) => (win && win.setTimeout ? win.setTimeout(fn, ms) : setTimeout(fn, ms)),
      clear: (id) => (win && win.clearTimeout ? win.clearTimeout(id) : clearTimeout(id)),
    };
    const el = doc.createElement("div");
    el.className = "cn-character";
    const style = doc.createElement("style");
    style.hidden = true;
    style.textContent = CSS;
    const message = doc.createElement("div");
    message.className = "cn-character-message";
    message.setAttribute("role", "status");
    message.setAttribute("aria-live", "polite");
    message.setAttribute("tabindex", "0");
    message.setAttribute("title", "Click to close");
    message.hidden = true;
    let art = null;
    let look = null;
    let waiting = null;
    let reduced = null;
    let onReducedChange = null;

    function svg(tag, attributes) {
      const node = doc.createElementNS(SVG_NS, tag);
      for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, String(value));
      return node;
    }

    function pixels(parent, rows, at) {
      const [ox, oy] = at || [0, 0];
      const byLetter = new Map();
      for (const run of runsOf(rows)) {
        if (!byLetter.has(run.letter)) byLetter.set(run.letter, svg("g", { fill: PALETTE[run.letter] }));
        byLetter.get(run.letter).appendChild(svg("rect", { x: ox + run.x, y: oy + run.y, width: run.length, height: 1 }));
      }
      for (const group of byLetter.values()) parent.appendChild(group);
    }

    // A state's look moves for about this long after it is entered, then rests on its first
    // step, so a page nobody changes draws nothing.
    const LOOK_PLAY_MS = 6000;

    // The group that shows while `shownAt(step)` is true, with the animate that switches it on
    // and off at the step times; a group shown at every step is plain.
    function timed(group, steps, shownAt, once) {
      const values = steps.map((step) => (shownAt(step) ? 1 : 0));
      if (values.every((v) => v === 1)) return group;
      const total = steps.reduce((sum, step) => sum + step[2], 0);
      let at = 0;
      const times = steps.map((step) => {
        const start = at / total;
        at += step[2];
        return Number(start.toFixed(5));
      });
      group.setAttribute("opacity", String(values[0]));
      const attributes = {
        attributeName: "opacity",
        calcMode: "discrete",
        values: values.join(";"),
        keyTimes: times.join(";"),
        dur: `${total}ms`,
        repeatCount: once ? "1" : String(Math.max(1, Math.ceil(LOOK_PLAY_MS / total))),
      };
      if (once) attributes.fill = "freeze";
      group.appendChild(svg("animate", attributes));
      return group;
    }

    function figure(id) {
      const data = ART.looks[id];
      const once = data.kind === "event";
      const steps = data.steps;
      const picture = svg("svg", {
        class: "cn-character-art",
        viewBox: `0 0 ${GRID} ${GRID}`,
        "shape-rendering": "crispEdges",
        role: "img",
        "aria-label": `Compass character, ${data.name}`,
        focusable: "false",
        title: id,
      });
      const hover = svg("title");
      hover.textContent = id;
      picture.appendChild(hover);
      const body = svg("g", { stroke: "none" });
      const layer = (key) => {
        for (const poseId of new Set(steps.map((step) => step[0]))) {
          const group = svg("g", { "data-pose": poseId });
          pixels(group, rowsOf(ART.poses[poseId][key]));
          body.appendChild(timed(group, steps, (step) => step[0] === poseId, once));
        }
      };
      layer("under");
      const needle = svg("g", { "data-part": "needle", "data-heading": steps[0][1] });
      const seen = new Set();
      for (const [poseId, heading] of steps) {
        const disc = ART.poses[poseId].disc;
        const key = `${heading}@${disc[0]},${disc[1]}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const frame = svg("g", { "data-heading": heading });
        pixels(frame, ART.arrow[String(heading)], disc);
        needle.appendChild(timed(frame, steps, (step) => `${step[1]}@${ART.poses[step[0]].disc.join(",")}` === key, once));
      }
      body.appendChild(needle);
      layer("over");
      picture.appendChild(body);
      return { picture, total: eventMs(id) };
    }

    function holdStill(total, once) {
      if (!art || typeof art.pauseAnimations !== "function") return;
      if (reduced && reduced.matches) {
        if (typeof art.setCurrentTime === "function") art.setCurrentTime(once ? total / 1000 : 0);
        art.pauseAnimations();
      } else if (doc.hidden) art.pauseAnimations();
      else if (typeof art.unpauseAnimations === "function") art.unpauseAnimations();
    }

    // Holds or releases the running picture as the reader's motion setting or the tab's
    // visibility changes.
    function holdAgain() {
      const data = look ? ART.looks[look] : null;
      holdStill(data ? eventMs(look) : 0, !!data && data.kind === "event");
    }

    function draw(id) {
      const previous = art;
      look = id;
      const made = figure(id);
      art = made.picture;
      el.setAttribute("data-look", id);
      if (previous) {
        el.insertBefore(art, previous);
        el.removeChild(previous);
      } else {
        el.appendChild(art);
      }
      holdStill(made.total, ART.looks[id].kind === "event");
    }

    function changed() {
      if (typeof options.onChange === "function") options.onChange();
    }

    function dismiss() {
      if (message.hidden) return;
      message.hidden = true;
      changed();
    }

    function say(text) {
      message.textContent = String(text);
      message.hidden = false;
      changed();
    }

    function sayLook(id) {
      const line = typeof options.words === "function" ? options.words(id) : null;
      if (line) say(line);
    }

    function cancel() {
      if (waiting !== null) clock.clear(waiting);
      waiting = null;
    }

    function setState(id) {
      if (!STATES.includes(id)) return;
      cancel();
      if (id === look) return;
      draw(id);
      sayLook(id);
    }

    function playEvent(id, settleInto) {
      if (!EVENTS.includes(id)) return false;
      cancel();
      draw(id);
      sayLook(id);
      const settle = STATES.includes(settleInto) ? settleInto : ART.looks[id].settle;
      waiting = clock.set(() => {
        waiting = null;
        draw(settle);
      }, eventMs(id) + 100);
      return true;
    }

    message.addEventListener("click", dismiss);
    message.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " " || event.key === "Escape") {
        if (typeof event.preventDefault === "function") event.preventDefault();
        dismiss();
      }
    });

    el.appendChild(style);
    el.appendChild(message);
    if (win && typeof win.matchMedia === "function") {
      reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
      onReducedChange = holdAgain;
      if (typeof reduced.addEventListener === "function") reduced.addEventListener("change", onReducedChange);
    }
    if (typeof doc.addEventListener === "function") doc.addEventListener("visibilitychange", holdAgain);
    draw(STATES.includes(options.look) ? options.look : ART.rest);
    options.root.appendChild(el);
    sayLook(look);

    function dispose() {
      cancel();
      if (typeof doc.removeEventListener === "function") doc.removeEventListener("visibilitychange", holdAgain);
      if (reduced && onReducedChange && typeof reduced.removeEventListener === "function") reduced.removeEventListener("change", onReducedChange);
      el.remove();
    }

    return { el, setState, playEvent, say, dismiss, dispose };
  }

  return { create, place, STATES, EVENTS, LOOKS };
});
