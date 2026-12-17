# Cache layout study

## Question
Which cache layout reads faster for the nightly import?

## Findings
The flat layout read 400 files in 12 seconds. [guess: the disk was idle]
The nested layout read the same files in 31 seconds. [guess]

## Ideas
Try a packed archive layout.

## Sources
The benchmark log of the nightly import.
