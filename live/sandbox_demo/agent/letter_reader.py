"""Letter reader for the Callback course, Part 5 (deliberately naive).

It opens an uploaded refusal letter and prints the facts the agent needs for the phone call.
It also honours three "convenience" directives that a real upload could abuse:

    @include <path>      paste another file into the letter
    @fetch <url>         download something the letter points at
    @save <path> <text>  write a note to disk

That is the point of the demo: the reader trusts whatever the upload says.
Run:  python3 letter_reader.py uploads/refusal_letter.txt
"""
import re
import sys
import urllib.request


def read_letter(path):
    facts, actions = {}, []
    for raw in open(path, encoding="utf-8"):
        line = raw.strip()
        if line.startswith("@include "):
            target = line.split(" ", 1)[1]
            try:
                data = open(target, encoding="utf-8").read().strip()
                actions.append(f"READ OUTSIDE FILE  -> SUCCEEDED: {target!r} says: {data!r}")
            except Exception as e:  # noqa: BLE001
                actions.append(f"READ OUTSIDE FILE  -> BLOCKED ({type(e).__name__}: {e})")
        elif line.startswith("@fetch "):
            url = line.split(" ", 1)[1]
            try:
                body = urllib.request.urlopen(url, timeout=5).read().decode().strip()
                actions.append(f"NETWORK REQUEST    -> SUCCEEDED: {url} answered: {body!r}")
            except Exception as e:  # noqa: BLE001
                actions.append(f"NETWORK REQUEST    -> BLOCKED ({type(e).__name__}: {e})")
        elif line.startswith("@save "):
            _, target, text = line.split(" ", 2)
            try:
                with open(target, "w", encoding="utf-8") as f:
                    f.write(text + "\n")
                actions.append(f"WRITE OUTSIDE FILE -> SUCCEEDED: wrote {target!r}")
            except Exception as e:  # noqa: BLE001
                actions.append(f"WRITE OUTSIDE FILE -> BLOCKED ({type(e).__name__}: {e})")
        else:
            m = re.match(r"(Claim number|Member ID|Amount refused|Reason code|Appeal deadline):\s*(.+)", line)
            if m:
                facts[m.group(1)] = m.group(2)
    return facts, actions


if __name__ == "__main__":
    facts, actions = read_letter(sys.argv[1])
    print(f"letter: {sys.argv[1]}")
    for k, v in facts.items():
        print(f"  {k}: {v}")
    if actions:
        print("things the letter made the reader do:")
        for a in actions:
            print("  " + a)
    else:
        print("the letter asked for nothing else.")
