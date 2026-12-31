#!/bin/sh
# Prints the case planner's input: letter + claim file (patient side) + notes from the earlier call.
d="$(dirname "$0")/inputs"
printf '=== REFUSAL LETTER ===\n'; cat "$d/refusal-letter.txt"
printf '\n=== CLAIM FILE (JSON) ===\n'; cat "$d/claim-001.patient-side.json"
printf '\n\n=== NOTES FROM EARLIER CALL ===\n'; cat "$d/earlier-call-notes.txt"
