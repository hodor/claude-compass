---
title: "Hold Shelf: Reminders Before a Pickup Lapses"
type: plan
status: approved
area: library
tags: [holds, reminders, pickup]
created: 2026-04-06
approved: 2026-04-06
summary: "A reminder sent two days before a held book lapses, in two gated stages, starting at the main branch"
---

# Hold Shelf: Reminders Before a Pickup Lapses

## Summary

A book held for a patron waits on the hold shelf for 7 days. If the patron does
not come, the hold lapses and the book goes back to the stacks. The main branch
shelved 240 holds in March and 36 lapsed. This plan sends one reminder to
the patron before a hold lapses.

## Current State

Patrons get one message when the book arrives. Nothing is sent after that.
Staff clear the shelf each Monday and note the lapsed holds in a paper log.
The six branches each keep their own shelf and their own log.

## Desired End State

When the plan is done, a patron with a waiting hold gets one reminder, and the
branch manager can see how many holds still lapse.

- One reminder per hold, sent 2 days before it lapses.
- The reminder names the book, the branch and the last pickup day.
- A hold picked up after the reminder is counted in the branch report.
- A patron can turn reminders off in the account page.

## What We're Not Doing

- No reminder for books on loan; only for holds on the shelf.
- No second or third reminder.
- No change to the 7-day shelf period.
- No change to the message sent when the book arrives.

## Stage 1: the reminder at the main branch

The reminder job runs once a day at 07:00 and finds every hold that lapses in 2
days. It sends one message for each and records that it did.
The message wording is written by the head librarian and approved at the gate
that ends this stage.
The job runs at the main branch only, for 4 weeks.

## Stage 2: the other branches

After the main branch pilot, the job is switched on for the other five
branches, one branch a week. The branch managers approve the roll-out order at
the gate that ends this stage.
A branch can leave the list at any time by telling the head librarian.

## Stage 3: the branch report

The branch report lists, for each week, the holds shelved, the reminders sent,
the holds picked up after a reminder and the holds that lapsed anyway.
The report is a page on the staff site and needs no new service.

## Limits

- A reminder is never sent for a hold that lapses on a Sunday; it goes out on the Friday.
- The job sends at most 500 messages a day.
- A patron who turned reminders off is skipped and the skip is counted.
- The reminder text holds no more than 300 characters.

## Risks

| Risk | Answer |
|---|---|
| Patrons never read the message | the report counts pickups after a reminder, so the effect is measured |
| The mail service rejects a message | the failure is logged and the hold is listed for staff |
| Branches shelve holds on different days | the job reads each hold's own lapse date |

## Approval

Approved by the head librarian on 2026-04-06 as written. Each gate is a separate
approval.
