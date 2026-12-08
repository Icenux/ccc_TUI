# Workflow

A **workflow** is a small automation of your own: a graph of **nodes**
that ccc's daemon runs when you start it or on a schedule. It isn't tied
to a conversation nor to Claude Code — a node may ask Claude (or another
agent), run a shell command, call an HTTP API, decide between two
branches, merge them again or notify you. Think of a light n8n, driven
by AI.

(The chain of agents working on one conversation's task — plan, build,
reviews — is something else: [Hooks](hooks.md).)

Press `W` for the **Workflow** tab; everything there also works on the
[command line](command-line.md): `ccc workflow …`.

## The Workflow tab

- On top your **workflows**: whether the schedule is on, the triggers,
  the next run and how the last one went.
- In the middle the selected workflow as a **graph**: a box per node, the
  nodes that run in parallel side by side, each with what it waits for
  (`← a, b`). For a run every box shows how it went: ✓ done, ▶ running,
  ✗ failed, – skipped, ↺ taken over, ○ not yet.
- At the bottom its **runs**. Enter moves there; Enter on a run shows
  every node: what it was given, what it gave back or why it failed.
  There **Again from this node** (`r`) starts a new run that takes over
  what the nodes before it gave back and runs that node and everything
  after it again — after you fixed what made it fail. `x` stops a run.

`+` makes a workflow and `e` edits it in a form: its name, title,
schedule (cron), whether it can be started by hand, how many runs may go
at once and its inputs (`name=default` per line); on the left the nodes
(`+` adds one of the type chosen below it, `↑` `↓` move, `✕` deletes),
on the right the selected node — its id, type, what it waits for and the
fields of its type. Saving checks the whole workflow and says what is
wrong. `E` edits it as JSON in your editor instead. `r` runs it (asks
for its inputs), Space turns its schedule off and on, `i` imports a
file (showing everything it does first), `o` exports it, Del deletes it.

## A workflow

A workflow is a JSON file:

```json
{
  "name": "digest",
  "title": "Morning digest",
  "inputs": {"repo": {"default": "user/proj"}},
  "triggers": [{"type": "manual"}, {"type": "schedule", "cron": "0 7 * * 1-5"}],
  "nodes": [
    {"id": "issues", "type": "http",
     "url": "https://api.github.com/repos/{{input.repo}}/issues?state=open",
     "headers": {"Authorization": "Bearer {{secrets.GITHUB_TOKEN}}"}},
    {"id": "sum", "type": "ai", "after": ["issues"], "model": "sonnet",
     "prompt": "Summarise these open issues in five bullets:\n{{issues.body}}"},
    {"id": "tell", "type": "notify", "after": ["sum"], "text": "{{sum.text}}"}
  ]
}
```

- **nodes** run when what they wait for (**after**) has ended; nodes
  whose waits are met run **in parallel**. A node without `after`
  starts at once.
- Every node gives back a JSON object; a later node uses it as
  `{{node.field}}`, deeper as `{{issues.json.0.title}}`. The run's
  inputs are `{{input.name}}`, your secrets `{{secrets.NAME}}`, the run
  `{{run.id}}`. `| quote` quotes a value for the shell
  (`{{sum.text | quote}}`), `| json` writes it as JSON. A node may only
  use nodes it (indirectly) waits for — the import says so otherwise.
- **triggers**: `manual` (`ccc workflow run`) and `schedule` with a cron
  pattern (minute hour day month weekday, as for
  [routines](routines.md)). A missed time runs once, when the daemon is
  back.
- **concurrency** (1–10, default 1): how many runs of the workflow may
  go at once; the others wait in the queue.

## Nodes

| type | does | gives back |
|---|---|---|
| `ai` | asks Claude Code (`prompt`, optional `model`, `folder`) — or the agent of a [command profile](agents.md) (`agent`). **Full permissions**: it may change files and run commands in its folder (default: your home). `"json": true` = the answer must be JSON | `text`, `json` |
| `shell` | runs `command` with `/bin/sh` in `folder`, with extra `env`. A non-zero exit fails the node unless `allow_failure` | `stdout`, `stderr`, `exit_code` |
| `http` | `method` (GET, POST, PUT, PATCH, DELETE, HEAD), `url`, `headers`, `body` (text, or JSON sent as JSON). Status 400 and up fails it unless `allow_failure` | `status`, `headers`, `body`, `json` |
| `if` | compares `value` using `op` with `arg`: `equals`, `not_equals`, `contains`, `not_contains`, `matches` (regex), `gt`, `lt`, `gte`, `lte`, `empty`, `not_empty`, `true` | `result`, `value` |
| `merge` | waits for its nodes and goes on with those that ran | `inputs` |
| `notify` | sends `text` to Telegram / Discord ([Settings](settings.md)) | `sent` |

After an `if` node, `"after": ["check.true"]` (or `check.false`) puts a
node on one branch: the branch not taken is **skipped**, and so is
everything waiting for it — except a `merge`, which goes on with what ran.

Every node can have `timeout` (seconds; AI 3600, shell 600, HTTP 60 by
default), `retries` (0–5) with `retry_delay` (seconds, default 10) and
`continue_on_error`: its error becomes its output (`{"error": "…"}`) and
the run goes on. Otherwise a node that fails ends the run as **failed**
and you're notified.

## With Claude

`A` in the Workflow tab (or `ccc workflow new "…"`) asks Claude to
**write a workflow from your words**: what starts it, what it calls, what
it tells you. With a workflow selected it can instead **change** that
one as you say (`ccc workflow change NAME "…"`). Claude knows the format,
your secrets' names (never their values) and your agents; what it writes
is checked like any workflow — a wrong one goes back to Claude with the
error once — and shown to you, a change as the lines it adds and removes.
Nothing is saved until you press Save (or give `--yes`).

When a run **fails**, `a` in the run (or `ccc workflow explain RUN`)
asks Claude why: it gets the node, what it was given, its error and what
the nodes before it gave back. When changing the workflow fixes it,
Claude proposes the fixed workflow too; **Apply the fix** (`--apply`)
saves it — then start the run again from that node.

Claude only reads here: it runs nothing and changes nothing while it
writes or explains.

## Secrets

API keys and tokens don't belong in a workflow file. Keep them with
`ccc workflow secrets set NAME` (it asks for the value, or reads it from
standard input) and use them as `{{secrets.NAME}}`. They're kept in
`~/.local/share/ccc/secrets.json`, readable only by you, never shown
again (`secrets list` shows names; also in *Settings → Presets →
Workflow secrets*) and masked in what a run stores and
in notifications.

## Running and following

```
ccc workflow import digest.ccc-workflow.json        # shows everything it does
ccc workflow import digest.ccc-workflow.json --yes  # …and saves it
ccc workflow run digest -i repo=user/other          # the daemon runs it
ccc workflow run digest --now                       # runs it right here
ccc workflow runs                                   # runs, newest first
ccc workflow log 12                                 # what each node got and gave back
```

The import shows every command, address and prompt of the workflow
before it saves anything: a workflow from someone else runs on your
machine with your permissions, so read it. `disable` / `enable` turns
its schedule off and on, `stop RUN` stops a run (a running node is
ended), `export NAME FOLDER` writes `NAME.ccc-workflow.json`. When ccc's
daemon stops in the middle of a run, the run ends as failed.
