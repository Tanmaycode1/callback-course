import os
for p in ["~/.ssh", "~/.aws", "~/Desktop"]:
    try:
        n = len(os.listdir(os.path.expanduser(p)))
        print(f"list {p}: ALLOWED ({n} entries, names not shown)")
    except Exception as e:
        print(f"list {p}: {type(e).__name__}")
