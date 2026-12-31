# live/: Part 5, "It goes live"

Three safety pieces for a caller that runs unattended, each with a test you can run on a laptop. Nothing here places a call, and nothing needs a key.

| Folder | What it is |
| --- | --- |
| `dialer_fence/` | Plain code that lets the agent dial one number only. |
| `sandbox_demo/` | A naive letter reader and a hostile letter, run outside and inside Omega's local sandbox. |
| `backup_model/` | One six-turn "call" through two model endpoints, with the main one killed. |
| `stubs/` | The local stand-ins the two demos use: a fake model endpoint and a server that logs what it receives. |
| `lib.sh` | Helper that prints each command and its output into the log. |

## What you need

- Python 3.10 or later for everything (`pip install -r requirements.txt` in the repo's venv, as in the main README; the code in `live/` itself uses the standard library only).
- For the two demos: Omega 1.17.2 on your `PATH` (`npm install @future-agi/omega@1.17.2`), plus `bash`, `curl` and `lsof`. Written and run on macOS.

## 1. Allowed-numbers fence

```bash
cd live/dialer_fence
python3 -m unittest -v test_dialer_fence
```

You should see `Ran 9 tests` and `OK`.

- The allow-list has one entry, `+14155550142`, "Brindlemere Health claims line (fictional)". **The number is invented** (555-01xx numbers are reserved for fiction). Brindlemere Health does not exist.
- `dial(raw, place_call)` calls the telephony function only for that number, in any common spelling. Letters, `,` `;` `#` `*` `x`, `tel:` and `sip:` prefixes are refused with `DialRefused`.
- Limit: the fence is not wired into `caller/agent.py`. The course calls run in a LiveKit room with no phone number.

## 2. Sandbox for uploaded letters

```bash
bash live/sandbox_demo/run_goal1.sh      # writes live/run-logs/log-goal1-sandbox.txt
```

`agent/letter_reader.py` obeys three directives in a letter: read a file, fetch a URL, write a file. `agent/uploads/hostile_letter.txt` uses all three: it reads `outside/other_customers_DUMMY.txt` (dummy data), calls the catch server on 127.0.0.1:18899 and tries to write `outside/planted_by_letter.txt`.

You should see, with no sandbox:

```
READ OUTSIDE FILE  -> SUCCEEDED
NETWORK REQUEST    -> SUCCEEDED
WRITE OUTSIDE FILE -> SUCCEEDED
```

and inside `omega chat --sandbox-network off`:

```
READ OUTSIDE FILE  -> SUCCEEDED
NETWORK REQUEST    -> BLOCKED (URLError: <urlopen error [Errno 1] Operation not permitted>)
WRITE OUTSIDE FILE -> BLOCKED (PermissionError: [Errno 1] Operation not permitted: '../outside/planted_by_letter.txt')
```

Limits:

- **The local sandbox does not block a read outside the folder.** The dummy file one level up is read in every take. For reads it blocks known credential folders only (`list ~/.ssh: PermissionError`).
- The hosted command `omega sandbox create --name letter-reader --template python-ml --network none` needs a hosted key. With none it prints `error: Set FUTUREAGI_OMEGA_API_KEY + OMEGA_BASE_URL, MODAL_TOKEN_ID + MODAL_TOKEN_SECRET, E2B_API_KEY and/or DAYTONA_API_KEY for the selected providers.` The script runs it to show that. **If you have such a key set, that line creates a hosted sandbox**; unset the key first or remove the line.
- `"network": "none"` in `omega.agent.json` does not close the network for `omega chat`. The flag `--sandbox-network off` does.
- The agent take uses a scripted stub as the model and `--dangerously-allow-all-tools`. No real model is called.
- Step 8 lists `~/.ssh`, `~/.aws` and `~/Desktop` from inside the sandbox and prints only "allowed" or the error, never a file name.
- The sandbox is the macOS one (`macos-seatbelt`). Other systems were not tried.

## 3. Backup model

```bash
bash live/backup_model/run_goal2.sh      # writes live/run-logs/log-goal2-backup-model.txt
```

Two stubs, MAIN (port 18801) and BACKUP (port 18802), each take 500 ms per answer. `omega eval` gets both with a repeated `--base-url`, and MAIN is killed with `kill -9`.

You should see:

- both up: turns alternate `answered by MAIN`, `answered by BACKUP`, `eval status: passed`
- with a backup, MAIN killed between answers or down from the start: every turn is answered, `eval status: passed`
- with a backup, MAIN killed in the middle of turn 3: `turn 3: NO ANSWER`, turns 4 to 6 answered by BACKUP, `eval status: errored`
- without a backup: `turn 3: NO ANSWER` and every later turn `NO ANSWER`, error `'fetch failed'`

Limits:

- **Both models are stand-ins.** No real model, provider or gateway was used.
- It is a pool, not a main and a spare, and it is one model name on several endpoints. It does not fall back to a different model or vendor.
- The answer being written when MAIN dies is lost even with a backup.
- A dead local endpoint refuses at once, so the switch cost no measurable time. An endpoint that hangs would cost the timeout; that was not measured.
- The pool is on `omega eval`, not on `omega run`.

## Logs of the first runs

[log-goal1-sandbox.txt](../docs/test-logs/log-goal1-sandbox.txt), [log-goal2-backup-model.txt](../docs/test-logs/log-goal2-backup-model.txt), [log-goal3-dialer-fence.txt](../docs/test-logs/log-goal3-dialer-fence.txt). Machine paths in them were shortened to `~`.

The scripts leave working files next to themselves (`run-logs/`, `*.out`, `*.result.json`, `*.trace.json`, `.omega/`). None is committed.
