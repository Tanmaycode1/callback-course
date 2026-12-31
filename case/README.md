# case/: the caller's memory between calls

`memory-server.ts` is a small local HTTP service. The caller (`caller/agent.py`, Python) talks to it over HTTP, because Omega Memory is TypeScript.

- **After a call** the caller sends who said what, every reference number and every offer. The service saves them.
- **Before a call** the caller asks for everything saved for the claim and puts it in its instructions.

The records are kept in an Omega Memory file store: `FileMemoryStore` from the `@future-agi/omega` package, version 1.17.2. It runs on this machine only. It needs no account, no key and no network.

## Start it

You need Node 22.18 or later. Node runs the TypeScript file as it is, so there is no build step.

```bash
cd case
npm install          # installs @future-agi/omega 1.17.2 from npm
node memory-server.ts
```

If the package is already installed somewhere else on your machine, skip `npm install` and point at it:

```bash
OMEGA_PACKAGE_DIR=/path/to/node_modules/@future-agi/omega node case/memory-server.ts
```

It prints the address, the store file and where it loaded Omega Memory from.

| Environment value | Default | What it is |
| --- | --- | --- |
| `MEMORY_PORT` | `8787` | The port. The service listens on 127.0.0.1 only. |
| `MEMORY_STORE` | `case/.omega/memory.json` | The store file. |
| `OMEGA_PACKAGE_DIR` | not set | Folder of an installed `@future-agi/omega` package. |

## Switch the caller's memory on

In `.env`, or in the terminal that starts the caller:

```
MEMORY_URL=http://127.0.0.1:8787
```

With the call launcher, use `--memory on` instead (see the main README). Without `MEMORY_URL` the caller has no memory and behaves as before.

## The API

All answers are JSON. Each answer has `server_ms`, the time the store took.

| Request | What it does |
| --- | --- |
| `GET /health` | Says the service is up, which store file it uses and which Omega backend. |
| `POST /calls` | Saves one finished call. Body: `{"case_id": "claim-001", "call": {...}}`. Sending the same call twice saves it once. |
| `GET /cases/<case_id>/calls` | Everything saved for a case, grouped by call, oldest call first. This is what the caller reads before a call. |
| `GET /search?case_id=&q=&limit=` | Omega's own ranked search over the records of a case. The caller does not use it yet. |

## How a call is stored

One Omega record per fact. All records are in scope `workspace`, with the case id (`claim-001`) as the workspace.

| Type | How many | What it holds |
| --- | --- | --- |
| `call` | one per call | when, with whom |
| `reference` | one per reference number | the number, who read it out, confirmed or not, what was heard just before |
| `offer` | one per offer | the offer, marked open. The caller cannot accept offers. |
| `turn` | one per line of the call | who said what |

Things to know:

- The store file is encrypted by Omega (AES-256-GCM). The key is the file next to it that ends in `.key`. Keep both, or lose both.
- Omega's write gate is on. In a record's sentence it masks text that looks like a phone number, an email address or a card number. It does not change the record's fields.
- To forget everything, stop the service and delete the `.omega` folder.
- There is no login. That is why it listens on 127.0.0.1 only. Do not put it on a network as it is.
