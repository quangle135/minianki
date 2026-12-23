# Reader ↔ bridge protocol

Plain HTTPS; every request but `/healthz` carries `Authorization: Bearer <token>` (made
on the server with the bridge's `token` command). Answers are text: one `key<TAB>value` per
line, or, for plan steps, the step lines below. An error answer is any status other
than 200 with a line `error<TAB><message for the reader's screen>` (`message<TAB>...` from
`/api/job`).

## 1. Start a sync: `POST /api/sync`

Headers:

| header | value |
|---|---|
| `X-Minianki-Version` | the firmware version (`<CrossPoint>-minianki<x.y.z>-<commit>`) |
| `X-Minianki-Time` | the reader's clock, UTC seconds (the bridge refuses a clock 5 minutes off, as Anki does) |
| `X-Minianki-Plan` | the id of the last plan the reader was given (empty: none) |
| `X-Minianki-Done` | how many of that plan's steps it finished |

Body: parts, each `<name>\t<size>\n` followed by `<size>` bytes, with no separator:

- `listing`: one line per file and folder anywhere under `/anki`: `<path from /anki>\t<d|f>\t<size>`
  (no part: the reader has no `/anki`). The bridge does not send an image the reader already has.
- `export.json`, `sending.json`, `state.json`, `reviews.log`: those files of `/anki`, when they exist

The reader keeps `X-Minianki-Plan`/`Done` in `/.crosspoint/anki-bridge-progress`
(outside `/anki`, which plans clean), updated as it goes, so that a sync cut by a power loss
is reported on the next one.

Answer: `job\t<id>`.

## 2. Wait: `GET /api/job/<id>`

`state\trunning` and `step\t<what the bridge is doing>`, until `state\tdone` with
`plan\t<plan id>`, `count\t<number of steps>` and `summary\t<one line>`, or
`state\terror` with `message\t<why>` (nothing changes on the reader: show it).
Poll every 2 s, for 20 minutes at most; a sync with AnkiWeb, merging and converting takes from seconds to a
few minutes (the first one longer: it downloads the collection and its images).

## 3. Carry out the plan, in order

`GET /api/plan/<plan>/steps?from=<n>&count=<k>` gives steps n..n+k-1 (k ≤ 50). Paths
are absolute on the SD card. Steps:

| line | do |
|---|---|
| `P\t<path>\t<size>` | `GET /api/plan/<plan>/file/<step number>` (exactly `<size>` bytes) and write it to `<path>`, making its folders; write to `<path>.part` and rename over the old file |
| `D\t<path>` | delete the file (missing is fine) |
| `M\t<path>` | make the folder (existing is fine) |
| `R\t<path>` | delete the folder with everything in it (missing is fine) |
| `K\t<folder>\t<n>` | `GET /api/plan/<plan>/file/<step number>` (n names, one per line); in `<folder>`, delete every file and folder whose name is not listed (missing folder is fine) |

The step number is its position in the whole plan (from 0). After each step (or every few), write the number of finished steps to the progress
file. Reporting fewer steps than were done is safe (the bridge sends those again);
reporting more is not. When all are done: `POST /api/plan/<plan>/done` with the body
`<count>`.

The order (the add-on's Wi-Fi order) keeps the reader usable whatever prefix it has
finished: new images first; then `sending.json` is written and `export.json` deleted
(the reader shows "Transfer not finished: sync again" and does not study); then
fonts, cards and state; old files go; the new `export.json` comes last. A plan that was
cut short is never resumed: the next sync reports how far it got, and the bridge
sends the rest in a new plan.

`410` on any plan request: the plan was replaced (another sync started): sync again.

## Other

- `GET /api/ping`: `ok\t1`, `ankiweb\t<1 if signed in>`, `decks\t<number set>`. To check a
  token by hand; the reader does not use it.
- `GET /healthz`: `ok` (no token).
