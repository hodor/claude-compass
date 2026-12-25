# Glossary of what the human sees

One line for each thing the human meets on a page, in a review or in a card he was asked about. The teacher reads this list before it writes a card: a name in the first column is a code name or a docs name he was never told; the card says the plain name instead, and the picture shows the look.

Line format:

`- **<name in code or docs>** - looks: <what he sees, one line>; say: <plain name>`

The plain name holds no underscore, no `--` and no `/compass:`. A project's own visible features go in `.compass/glossary.md` in the same format; the teacher reads both files.

## Widgets on a page

- **note** - looks: a small text box beside a point where he types what he thinks, with a label that says what kind of note it is; say: your note
- **mark** - looks: a Good or Bad button he presses on a point to say whether it is right; say: the Good or Bad button
- **answer** - looks: a question with one word to pick, the last one always Other, and a text box under it for his reason, which Other needs; say: your answer
- **choice** - looks: two or more pictures, texts or videos side by side, with an Other tile last, where he presses the one he prefers and may add words, or presses Other and explains; say: the pick between options
- **sync** - looks: videos side by side with one Play button and one slider above them that move all the videos together; say: the videos that play together
- **waiting** - looks: a point with Right, Wrong and Not sure buttons and a text box, shown where Compass needs his answer; say: a point that waits for you
- **verdict** - looks: two buttons at the bottom of a page, Approve and Needs changes, with a note box; say: your decision on the page
- **done** - looks: the button at the end of a review that closes it; say: the finish button

## Moving pictures

- **working band (working_band)** - looks: a light that runs along the top of the page three times as Compass starts to work, then stands still there until Compass is done; say: the light along the top of the page
- **card_enter** - looks: each card slides in and fades up when he moves to it; say: the card sliding in
- **character** - looks: the small round blue buddy with a compass disc on its belly, in a corner of a review page, showing the look and the words of the state the review is in; hovering over it shows the id of its look, such as state_send_working; say: the Compass drawing. The deck pictures (`anim.character`) draw it in three looks, working, done and waiting
- **flow_steps** - looks: boxes joined by arrows that light up one after another and stay lit; say: the steps lighting up
- **before_after** - looks: two small pictures side by side with the words Before and After, the second one fading in after the first; say: the before and after pictures
- **bars_grow** - looks: bars that grow from the left to their length, each with its number at the end; say: the growing bars
- **step_through** - looks: one small piece at a time in a box, with a Back button and a Next button under it that he clicks to move; say: the pieces you step through

## Compass figure looks

- **character working** - looks: in a deck picture, the needle turns a full circle; say: Compass is working
- **character done** - looks: in a deck picture, the needle points up, the face smiles and a small spark twinkles; say: Compass is done
- **character waiting** - looks: in a deck picture, the needle swings, the brows lift and an exclamation mark blinks; say: Compass is waiting for you
- **character state look** - looks: the same round blue buddy with its own face, hands, disc rim colour and top corner mark for each state of a review, such as sending, saved, stopped or reconnecting, moving for about six seconds when the state begins and then resting, with the state's own words beside it; say: the buddy's look for that state
- **character event animation** - looks: a short move of the buddy that plays once when something happens, such as a send failing or a tab taking over, and then gives way to the look of the state that follows, with the event's own words beside it; say: the buddy's reaction to that event
- **shared look pair** - looks: two states or events shown side by side with a question whether they should use one look; say: two looks that may be the same

## Review bar controls

- **Send to Compass** - looks: a button in the review bar that sends all his notes to Compass at once; say: the send button
- **Approve this document** - looks: a button in the review bar that says this document is right as it stands; say: the approve button
- **Needs changes** - looks: a button in the review bar that says the document must change, and sends his notes with it; say: the changes button
- **Finish review** - looks: a button in the review bar that closes the whole review once he has answered every document; say: the finish button for the review
- **open questions line** - looks: an amber line in the review bar that says "Answer the N open questions first." with a link, "Go to the first", that brings the first unanswered question into view; it shows while any question on a page has no answer, and then the approve button of that document and the finish button are off; say: the line that counts your open questions
- **not saved box** - looks: a dark red box at the top of a review page that reads "not saved", then what to do: run the review command again, or reload the tab; it shows when nothing written on that page is being kept and goes away by itself once the review answers again; when the review goes on refusing his notes or his answer it reads "Your notes are not saved yet. Compass keeps trying. Leave this tab open." and goes away once they are stored; say: the not saved box
- **new version line** - looks: a small blue line near the top of the review page that reads "New version ready. It loads when you stop typing."; it shows while he types in a note, an answer or the box of the bar and a changed page waits; the new page comes 5 seconds after his last key, when he leaves the field or when he presses Send to Compass, with the cursor where it was; in Obsidian the character says that the page is old, and a small blue line over the bar of the page shows only when his text could not be stored yet: it reads "A new version waits until your text is stored." and goes when the text is stored; say: the new version line
- **notes not readable page** - looks: a dark page with one line, "Your notes cannot be read at this moment. This page tries again by itself.", in place of the review page while another program holds the file with his notes; the review page comes back by itself; say: the notes not readable page

## Names that cards show

- **review_editor** - looks: a line in the project's settings file that picks where reviews open, his browser or his notes app; say: the setting for where reviews open
- **--editor** - looks: a word typed after the review command to open one review in a chosen place; say: the choice of where this review opens
- **/compass:update** - looks: a command he types in Claude to bring a project's Compass files up to date; say: the Compass update command
- **Show more** - looks: a button under the list headed Waiting on you at the top of the review bar, when more than 20 reviews wait; say: the Show more button
- **waiting list** - looks: a list headed Waiting on you at the top of the review bar, with a link for each other review that still needs an answer, a part-answered one included, and a click opens that review at its first open question, or at its top when it holds a tour of changes not yet shown; say: the list of reviews waiting for you
- **tab count** - looks: a number such as (2 waiting) before the name of the browser tab, counting every review that needs you, the one on the page included; say: the count on the tab
- **Waiting on you** - looks: a small warning icon with the words Waiting on you, drawn next to a point Compass did not check; say: the Waiting on you mark
- **answer saved line** - looks: the top line of the review bar holding the words "Answer saved. Waiting for Compass to take it." in a yellow pill; the buddy shows its own look with the same words; say: the answer is saved line
- **answer taken line** - looks: the top line of the review bar holding the words "Compass took your answer and is acting on it." in a blue pill with a ring that turns for a few seconds and then stands still; the buddy shows its own look with the same words; say: the answer is taken line
- **stopped line** - looks: the top line of the review bar in a yellow box with the words "Compass stopped." and then the last words Compass wrote; the buddy says the same words; say: the Compass stopped line
- **not running line** - looks: the top line of the review bar in a yellow box with the words "Compass is not running. Open Claude Code here and send any message."; say: the Compass is not running line
- **waiting in another review line** - looks: the top line of the review bar in a yellow box with the words "Waiting for your answer in" and the title of the other review, and a link "Open it", which opens that review at its first open question, or at its top when it holds a tour of changes not yet shown; say: the line that sends you to the other review
- **send a message line** - looks: the top line of the review bar in a yellow box with the words "Saved. Send Claude Code any message and Compass takes it."; say: the send a message line
- **to read line** - looks: the top line of the review bar of a page to read, the words "To read: nothing to answer" in a green pill; the page shows the buddy in its calm look with the same words; say: the to read line
- **folder does not answer page (unreachable)** - looks: a nearly empty page with the heading "This folder does not answer" and one line that says the disk may be slow or asleep; it is shown in place of a page whose files could not be read in 10 seconds, and loads again by itself until the page comes; say: the page that waits for your disk
- **Close button** - looks: the only control on the bar of a page to read, a circle with a cross and the word Close at the right end of the top row; it closes the page and answers nothing; say: the Close button
- **--read-only** - looks: a word typed after the review command that opens a page with nothing to answer: no Approve, no Needs changes, no notes, only Close; say: the read-only option
- **reading line** - looks: a line of the list of reviews in the terminal that starts with the word reading, then the review's code, its file and a web address; it is a page to read that is still open; say: the reading line
- **compass usage tokens --page** - looks: a page of coloured bars showing where the tokens and cost went, with only a Close button; say: the token page
- **trial page** - looks: a page titled "Your tasks with and without Compass", with three bars for each task, green pass or red fail boxes, and a dark bar over a light blue band that shows Compass's change against chance; say: the trial page
