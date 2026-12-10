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
schedule (cron), events, whether it can be started by hand, how many runs may go
at once and its inputs (`name=default` per line); on the left the nodes
(`+` adds one of the type chosen below it, `↑` `↓` move, `✕` deletes),
on the right the selected node — its id, type, what it waits for and the
fields of its type. Saving checks the whole workflow and says what is
wrong. `E` edits it as JSON in your editor instead. `r` runs it (asks
for its inputs), Space turns its schedule and events off and on, `i` imports a
file (showing everything it does first), `f` installs workflows from a git
repository and `F` updates the selected one from it ([Sharing workflows](#sharing-workflows-git)),
`o` exports it, Del deletes it.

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
- **triggers**: `manual` (`ccc workflow run`), `schedule` with a cron
  pattern (minute hour day month weekday, as for
  [routines](routines.md); a missed time runs once, when the daemon is
  back) and events — see *Events* below.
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
| `approval` | asks you (`text`, sent to Telegram / Discord too) and waits: **Approve** (`p`) or **Reject** (`d`) in the run, or `ccc workflow approve / reject RUN [--note …]`. Rejected, the node fails | `approved`, `note` |
| `conversation` | puts `prompt` into the [task queue](tasks.md) of `conversation` (its name or id) and waits for its answer | `status`, `text`, `conversation` |
| `workflow` | runs another `workflow` with `inputs` (`{"name": "value"}`) and waits for it; at most 5 deep | `run`, `status`, `outputs` |
| `wait` | waits `seconds`, or `until` a time (`HH:MM`) | `waited` |
| `forge` | an action on GitHub or a Forgejo / Gitea server (`platform`, `server`, `repo`): `comment` (`number`, `body`), `create_issue` (`title`, `body`, `labels`), `close_issue` (`number`), `add_labels` (`number`, `labels`: `a, b`), `create_pr` (`title`, `body`, `head`, `base`); `token_secret` names the secret with the token | `status`, `json`, `url` |
| `file` | `read`, `write`, `append` (`content`) or `list` a folder (`action`, `path`) | `content`, `size` / `path`, `bytes` / `files` |
| `loop` | runs `node` (a node without id and after) for every item of `items` (`{{issues.json}}`: a list), `concurrency` at once; inside it `{{item}}` and `{{index}}` | `results`, `count` |
| `set` | builds an object from `values` (`{"title": "{{issue.json.title}}"}`); a value that is only `{{x}}` keeps lists and objects as they are | the names in `values` |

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

## Events

Besides by hand and on a schedule a workflow can start on its own when
something happens — only while it's **on** (Space, `ccc workflow
enable`). What started a run is `{{event.…}}` in its nodes. In the editor
events are written one JSON trigger per line:

| trigger | starts a run | `{{event.…}}` |
|---|---|---|
| `{"type": "webhook"}` | on a POST to ccc's [API](android-api.md) `/api/v1/hooks/NAME` with the workflow's own token (header `X-CCC-Token` or `?token=`). `u` in the tab (`ccc workflow webhook NAME --new`) makes the token and shows the address; JSON fields named like inputs fill them | `body`, `headers`, `query` |
| `{"type": "github", "repo": "owner/name", "what": "issues"}` | per new issue (or `"pulls"`) of a GitHub repository; `"token_secret": "NAME"` for a private one; checked every `every` minutes (5) | `item` |
| `{"type": "forgejo", "server": "https://…", "repo": "owner/name", "what": "pulls"}` | the same on a Forgejo / Gitea server | `item` |
| `{"type": "poll", "url": "https://…", "items": "data", "key": "id"}` | per new item of a JSON list at the address (`items`: where the list is in the answer; `key`: what tells items apart; `headers` with `{{secrets.NAME}}`) | `item` |
| `{"type": "file", "path": "~/folder"}` | when a file or anything in a folder changes; checked every `every` seconds (60) | `path`, `changed` |
| `{"type": "conversation", "conversation": "shop", "on": "done"}` | when a task of the conversation (empty: of any) ends — `done`, `error` or `any` | `conversation`, `status`, `prompt`, `text` |
| `{"type": "workflow", "workflow": "build", "on": "failed"}` | when a run of another workflow ends — `succeeded`, `failed` or `any` | `workflow`, `run`, `status`, `error` |

The first look at a source only remembers what is there: issues, files
or tasks from before don't start runs.

### Events of ccc

`{"type": "ccc", "on": "worktree.created"}` starts a run when ccc itself
does something — `on` is one event, a list of them or a group
(`"conversation.*"`, `"*"`). `conversation`, `folder` and `board` narrow
it down: `{"type": "ccc", "on": "task.failed", "conversation": "shop"}`
(its name or id), `"folder": "~/projekty"` (that folder and everything
in it).

| `on` | when | `{{event.…}}` |
|---|---|---|
| `conversation.created` | a conversation was made (TUI, `ccc conversation new`, the API) | `conversation_id`, `conversation`, `folder`, `mode`, `account`, `parent_id` |
| `conversation.archived` / `conversation.deleted` | archived / deleted | `conversation_id`, `conversation`, `folder` |
| `approval.waiting` | a conversation waits for you to [approve](approvals.md) a tool | `conversation_id`, `conversation`, `folder`, `request_id`, `tool`, `input` |
| `limit.hit` | a conversation stopped at a usage [limit](limits.md) | `conversation_id`, `conversation`, `folder`, `window` (`5h` / `week`), `reset_at`, `waits` (`auto` / `you`) |
| `limit.reset` | it goes on by itself after the reset | `conversation_id`, `conversation`, `folder` |
| `account.switched` | it moved to another [account](limits.md#moving-to-another-account) | `conversation_id`, `conversation`, `folder`, `from`, `to` (`""` = the default account), `reason` (`manual` / `limit`) |
| `task.failed` | a task ended with an error | `conversation_id`, `conversation`, `folder`, `item_id`, `prompt`, `error` |
| `worktree.created` | ccc made a conversation's own git worktree | `path`, `branch`, `repo`, `conversation_id`, `conversation` |
| `worktree.removed` | that worktree's folder is gone (`git worktree remove`) | the same |
| `tile.state` | the agent in a [board](board.md)'s shell tile changed its state: `working`, `blocked`, `idle`, `unknown` or `none` (no agent) | `tile`, `board_id`, `board`, `folder`, `state`, `previous`, `agent` |
| `notification` | ccc made a [notification](notifications.md) | `id`, `category`, `text` |
| `ccc.started` / `ccc.updated` | ccc's daemon started / runs a new version | `version` (`previous`) |

Every event also has `on` (its name) and `at`. A typical one is a
**bootstrap** of a new worktree:

```json
{"name": "bootstrap", "triggers": [{"type": "ccc", "on": "worktree.created"}],
 "nodes": [{"id": "deps", "type": "shell", "folder": "{{event.path}}",
            "command": "cp {{event.repo | quote}}/.env . && npm ci"}]}
```

Events are seen by the daemon within a few seconds, wherever they
happen. An event that comes from a workflow's own run never starts that
workflow again (nor any workflow deeper than 5 in such a chain — also
through `ccc conversation …` in its Shell node), and one workflow starts
at most 20 runs a minute from ccc's events. Events older than 10 minutes
(while the workflow was off) start nothing.

## Sharing workflows (git)

A repository of workflows is a README and the workflows as JSON files in
their usual format (what `ccc workflow export` writes) — in its top
folder or in `workflows/`:

```
README.md
workflows/bootstrap.ccc-workflow.json
workflows/notify-approvals.ccc-workflow.json
```

```
ccc workflow install https://git.example.ts.net/nekdo/proj           # shows everything first
ccc workflow install https://git.example.ts.net/nekdo/proj#v1 --yes  # a branch, tag or commit
ccc workflow install file:///home/user/projekty/flows --path ci --yes
ccc workflow update bootstrap        # the change as a diff; --yes takes it
ccc workflow list                    # shows where each one came from
```

The repository is cloned into ccc's cache. Before anything is saved you
see what each workflow does: its triggers, every command, address and
prompt, and the **secrets** it needs (marked *not set* when you don't
have them). Installed workflows are **off** — they start nothing until
you turn them on (Space, `ccc workflow enable`); installing the same
repository again leaves on what you turned on. Secrets are never part of
a workflow: set them with `ccc workflow secrets set NAME`. A workflow of
yours with the same name is replaced only with `--replace`. ccc keeps
where each came from (address, ref, file and commit): `update` fetches it
again and shows what changed; whether it is on stays as it was. In the
Workflow tab: `f` (Install from git…) and `F` (update); the graph shows
where a workflow came from.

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

**From the phone:** the [Android app](android-api.md) lists the workflows
and their runs, starts one (asking for its inputs), approves or rejects
the step a run waits at and stops a run. It doesn't change a workflow:
editing, the schedule, import and running again from a node stay on the
computer. A workflow runs commands and Claude without permission
checks, so the phone may start one only when you allow that on the
computer: `ccc api skip-permissions on` (as for conversations started
with "Bypass permissions", see [Android app](android-api.md)).
