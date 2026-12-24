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
