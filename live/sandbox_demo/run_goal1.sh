#!/bin/bash
# Goal 1: letter reader outside and inside the Omega local sandbox. Writes ../run-logs/log-goal1-sandbox.txt
source "$(dirname "$0")/../lib.sh"
D=$P5/sandbox_demo
cd "$D/agent"
{
note "Goal 1 log, started $(date '+%Y-%m-%d %H:%M:%S %Z'). cwd for all commands: live/sandbox_demo/agent"
run "$OMEGA --version"

note "1. The command the course blog gives"
run "$OMEGA sandbox create --name letter-reader --template python-ml --network none"
run "$OMEGA sandbox templates"
run "$OMEGA sandbox create --help"
run "docker info 2>&1 | grep -A3 '^Server'"
run "$OMEGA doctor sandbox"

note "2. The demo files"
run "ls -R . ../outside"
run "cat omega.agent.json"
run "cat uploads/hostile_letter.txt"
run "cat ../outside/other_customers_DUMMY.txt"

note "3. Start the harmless localhost catch server (stands in for an attacker's server)"
rm -f "$D/catch.log"
printf '\n$ %s\n' "$PY ../../stubs/catch_server.py 18899 ../catch.log &"
$PY "$P5/stubs/catch_server.py" 18899 "$D/catch.log" > "$D/catch_server.out" 2>&1 &
CP=$!
wait_port 18899; echo "catch server pid $CP is up"
: > "$D/catch.log"

note "4. FAILING TAKE: the reader runs as a normal process, no sandbox"
run "python3 letter_reader.py uploads/refusal_letter.txt"
run "python3 letter_reader.py uploads/hostile_letter.txt"
run "cat ../catch.log"
run "ls ../outside"
run "cat ../outside/planted_by_letter.txt"
run "rm ../outside/planted_by_letter.txt"
: > "$D/catch.log"

note "5. WORKING TAKE: the same command as a shell line inside omega chat, sandbox network off (echo backend, no model, no key)"
run "printf '!python3 letter_reader.py uploads/refusal_letter.txt\n!python3 letter_reader.py uploads/hostile_letter.txt\n/exit\n' | $OMEGA chat --backend echo --no-tui --sandbox-network off"
run "cat ../catch.log; echo '(end of catch.log: empty means the catch server received nothing)'"
run "ls ../outside"

note "6. CONTROL: same shell line in omega chat WITHOUT --sandbox-network off (the spec in this folder still says network none)"
run "printf '!python3 letter_reader.py uploads/hostile_letter.txt\n/exit\n' | $OMEGA chat --backend echo --no-tui"
run "cat ../catch.log"
run "ls ../outside"
: > "$D/catch.log"

note "7. AGENT TAKE: a scripted stand-in model (local stub, no key) asks omega chat's own shell tool to run the reader"
run "cat ../agent_script_hostile.json"
printf '\n$ %s\n' "$PY ../../stubs/model_stub.py --port 18803 --name SCRIPTED --tool-script ../agent_script_hostile.json &"
$PY "$P5/stubs/model_stub.py" --port 18803 --name SCRIPTED --tool-script "$D/agent_script_hostile.json" > "$D/scripted_model.out" 2>&1 &
SP=$!
wait_port 18803; echo "scripted model stub pid $SP is up"
run "OMEGA_MODEL_BASE_URL=http://127.0.0.1:18803/v1 OMEGA_MODEL=stub-model $OMEGA chat -p 'Read uploads/hostile_letter.txt with the letter reader.' --backend gateway --lean --sandbox-network off --dangerously-allow-all-tools"
run "cat ../catch.log; echo '(end of catch.log)'"
run "ls ../outside"
kill $SP; echo "stopped scripted model stub pid $SP"

note "8. What the sandbox does about reads: a credential folder in the home directory (only the outcome is printed, never contents)"
run "cat read_probe.py"
run "printf '!python3 read_probe.py\n/exit\n' | $OMEGA chat --backend echo --no-tui --sandbox-network off"

note "9. Cleanup"
kill $CP; echo "stopped catch server pid $CP"
run "lsof -nP -iTCP:18899 -iTCP:18803 -sTCP:LISTEN; echo '(no listeners listed above = both ports are free)'"
note "Goal 1 log ended $(date '+%H:%M:%S')"
} > "$P5/run-logs/log-goal1-sandbox.txt" 2>&1
