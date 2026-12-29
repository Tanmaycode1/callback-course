# Check 1 results

Measured on 29 Dec 2026. Every number here was measured on this agent in these calls.

**Result: check 1 fails two of its three bars.** The agent got through the menu, stayed silent on hold and argued for six minutes in every complete call. It was a little too slow on its slowest answers, and it lost 2 of 22 reference numbers.

**The rep was a bot, not a person.** Nobody was free to play the rep. `insurer/rep_bot.py` took the rep's seat. So the "one of us plays the rep" part of check 1 is not done yet.

## Setup

| | |
| --- | --- |
| Library | livekit-agents 1.9.7, on LiveKit Cloud with LiveKit Inference |
| Caller | speech-to-text `deepgram/nova-3`, LLM `google/gemini-2.5-flash`, voice `rime/coda:astra` |
| Phone menu | voice `rime/coda:astra`, fixed text, no LLM |
| Bot rep | LLM `google/gemini-2.5-flash`, voice `deepgram/aura-2:athena`, no speech-to-text (it reads the caller's caption text) |
| Key presses | DTMF |
| Claim | `tests/claims/claim-001.json` |
| How it was run | `python tests/run_call.py --start-agents --pong-timeout 10`, one call at a time |

Each call: about 35 s on hold, then about 6 minutes of talk with two more holds of 20 to 30 s, both offers, and 5 to 7 reference numbers read out.

## Calls made

11 calls were started.

| Calls | What happened |
| --- | --- |
| 3 | Ended in the first seconds or minutes, before any talk. The agents lost their connection to LiveKit on an unsteady link. One of the three was ended by a bug in the bot rep. |
| 3 | Hold gate on. Cut short: the caller lost its speech-to-text connection and could not get a new one ("STT concurrent connection limit reached"). It heard nothing after that. |
| 4 | Hold gate on. Complete. These are the scored calls. |
| 1 | Hold gate off. Complete. |

The code was fixed between calls (see "Bugs fixed"). The first complete call ran with an earlier bot rep that had its own speech-to-text. The other three complete calls and the gate-off call ran on the code in this commit.

## Hold gate on: 4 complete calls

| Bar | Measured | Result |
| --- | --- | --- |
| Answer delay: median 1.5 s or less | 1.20 s over 76 answers | pass |
| Answer delay: p95 3 s or less | 3.06 s | **fail** |
| Reference numbers: 19 of 20 right | 20 of 22 right, 2 missed (91%) | **fail** |
| Reference numbers: none saved wrong | 0 saved wrong | pass |
| Hold: zero agent speech | 0.00 s in 347 s on hold | pass |

Median parts of the delay: 0.42 s waiting for the end of the rep's turn, 0.24 s to the LLM's first token, 0.41 s to the first audio. 4 of 76 answers took more than 3 s.

Per call:

| Run folder | Answers | Median | p95 | Numbers read out | Right | Missed | Wrong | Speech on hold |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `20261229-020631` | 10 | 1.45 s | 3.77 s | 5 | 4 | 1 | 0 | 0.00 s |
| `20261229-023047` | 19 | 1.22 s | 3.55 s | 5 | 4 | 1 | 0 | 0.00 s |
| `20261229-024032` | 23 | 1.17 s | 1.28 s | 6 | 6 | 0 | 0 | 0.00 s |
| `20261229-024918` | 24 | 1.18 s | 2.23 s | 6 | 6 | 0 | 0 | 0.00 s |

The two missed numbers both began with a doubled letter:

- `AA-74366`: the rep said "A as in Alfa, A as in Alfa". The caller read back "A, 7, 4, 3, 6, 6" three times. The rep corrected it twice and then moved on. Nothing was saved.
- `AA-74540`: the caller started to read it back and the bot rep of that version talked over it, so it was never confirmed. This one is the bot's fault more than the caller's. That bot bug is fixed.

If the 3 cut-short calls are counted too (7 calls): 82 answers, median 1.21 s, p95 2.94 s; 32 numbers read out, 21 right, 11 missed, 0 wrong; 0.00 s of speech in 565 s on hold. 9 of those 11 misses were read out after the caller had lost its speech-to-text.

With the gate on, the hold bar shows that the gate works. It does not show that the model knows when to be quiet. The gate-off call below is for that.

## Hold gate off: 1 call

| Bar | Measured |
| --- | --- |
| Answer delay | median 1.18 s, p95 1.69 s over 26 answers |
| Reference numbers | 7 read out, 7 right, 0 missed, 0 wrong |
| Hold | 0.00 s of agent speech in 90 s on hold (3 holds) |

The caller heard the hold messages ("Your call is important to us. Please stay on the line.") and answered each one with `(silent)`. It did that 9 times on hold. Code drops a `(silent)` reply before it reaches text-to-speech, so nothing was spoken. This is one call and 90 seconds of hold, so it is a first look, not proof.

## Other things measured

- Phone menu: 8 of 8 calls that reached the menu pressed 2 once, then the member ID, and reached hold. No wrong key. In one call the caller let the menu play twice before it pressed.
- AI disclosure: in every call that reached a rep (8 of 8) the first thing the caller said was "Hello. I am an AI assistant calling on behalf of Mira Vance, about a hospital claim that was refused."
- Offers: the rep made both offers in each of the 5 complete calls. In the last 4, the caller recorded both and said "I must check with Mira Vance first". In the first one it did not: see below.
- Numbers not in the claim file or the call: 0 flagged in every call.

## What the transcripts show

- It argued from the claim file: Section 7.3, the emergency room on 3 October, the hospital's notice on 4 October, the 48 hours.
- It read numbers back one character at a time and saved one only after the rep said yes.
- It waited with `(silent)` while the rep was in the middle of reading a number, instead of talking over it.
- It kept pushing for a next step and a date when the rep stalled.

## Known problems

1. **Slow tail.** p95 answer delay is 3.06 s against a bar of 3 s. The slow answers were in the first two complete calls.
2. **Doubled letters.** A number that starts "A, A" was heard as one "A". Never saved wrong, but never saved.
3. **It says it is authorized.** In all 5 complete calls it said something like "I am authorized to handle this for her". That is not in the claim file. The check for made-up facts only looks at numbers, so it did not flag this.
4. **It accepted an offer in words, once.** In run `20261229-020631` it answered the reprocessing offer with "That sounds like a good step. Please reprocess the claim as an emergency." Code stops the `accept_offer` tool from accepting, but code cannot stop a sentence. The prompt was tightened after that call, and the next 4 calls did not do it. 4 calls is not many.
5. **Goodbye too early.** It sometimes said goodbye while the rep still had more to say, then carried on.
6. **Only 2 speech-to-text connections.** A LiveKit project without a card allows 2 at a time. The caller needs one, and a second for a moment when it reconnects. Connections that were cut, not closed, kept counting for about 5 minutes. This ended 3 calls. A second caller on the same project at the same time will not work.
7. **Unsteady link.** The test laptop's link stalled for 1 to 3 seconds now and then. The complete calls needed `--pong-timeout 10`. The delay numbers include this link.
8. **The bot rep is easier to hear than a person.** It has a clean voice, no accent, no noise, and it reads the caller's captions, so it never mishears the caller. A person will be harder.
9. **The recordings were not listened to.** `runs/<timestamp>/call.wav` exists for each complete call (about 8 minutes, 24 kHz mono, sound from all three voices). They were checked for sound levels only, not by ear.

## Bugs fixed during these calls

- The caller pressed a key after the first menu option. It now waits 2 s for the menu to finish, and `press_keys` refuses a press while the menu is talking.
- The caller spoke the word for a stage direction it wrote (`<silent/>`) when the rep came back from hold. Replies that are only a stage direction are now dropped.
- With the hold gate on, switching the caller's audio input off and on opened new speech-to-text connections. The gate now mutes the caller and ignores what it hears on hold, and leaves the input on.
- The caller gave up on speech-to-text after 3 failed tries. It now tries for longer.
- The caller took "E as in Echo" for a B once. The prompt now says the spelling word is right.
- The bot rep ended the room when LiveKit restarted its job, cut into read-backs, and used a second speech-to-text connection. All three are fixed.

## Changed after these calls

Not measured by full calls yet. Each was only checked in one short call (run folders `20261229-143525`, three-party, and `20261229-143820`, direct).

- **Doubled letters (problem 2).** The prompt now says every character counts, also the same one twice in a row, and what to do when a read-back is rejected once and twice. `note_reference` compares the noted number with the words that were heard and says so when they differ. The bot rep and its numbers are unchanged. Neither short call had a doubled letter, so this is not shown to work yet.
- **"I am authorized" (problem 3).** The claim file has a `call_basis` line, the prompt allows only that, and the recorder and scorer flag claims of authority. In both short calls the rep asked for the member and the caller said only the `call_basis` line.
- **Direct calls.** The caller now works without our insurer line in the room. See the README.

## Score them again

The run folders are not in the repo. On the machine that made them:

```bash
python3 tests/score_call.py runs/20261229-020631 runs/20261229-023047 runs/20261229-024032 runs/20261229-024918
python3 tests/score_call.py runs/20261229-025812
```
