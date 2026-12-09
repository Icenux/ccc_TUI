# Agents driving ccc

An agent working in ccc can hand work to other conversations and use the
board's shells, all from its own shell: send another conversation a task and
wait for the answer, start a conversation for a reviewer, run the tests in a
shell tile and wait for the result. Two command groups do it:
`ccc conversation …` and `ccc tile …`. A script or you in a terminal can use
them the same way. `ccc agent-guide` prints this page for an agent.

ccc's conversations are told these commands exist: one short paragraph
added to Claude Code's system prompt. Turn it off in **Settings → General →
Agents driving ccc** or with `ccc config agent-hint off` (conversations
started from then on).

## Conversations

| Command | |
|---|---|
| `ccc conversation list [--folder F] [--all]` | id, state, name, permissions, folder, and who started it (`← parent`) |
| `ccc conversation state ID` | what it does: `working`, `blocked`, `limit`, `error`, `done`, `idle` |
| `ccc conversation send ID "PROMPT"` | into its task queue (prints the task's id) |
| `ccc conversation send ID "PROMPT" --now` | straight into its Claude Code when that is idle; otherwise into the queue, and it says why |
| `ccc conversation send ID "PROMPT" --wait [--timeout S]` | wait until it has answered, then print the answer |
| `ccc conversation wait ID --until idle\|done\|blocked\|any [--timeout S]` | wait for a state |
| `ccc conversation read ID [--turns N]` | its last answer as plain text (`--turns N`: the last N prompts and answers) |
| `ccc conversation new FOLDER [options]` | start a conversation; prints its id |

`ID` is the conversation's id or exact name. The states:

- `working`: Claude works, or a task waits to start.
- `blocked`: waits for a person (a tool's approval, a question).
- `limit`: paused at a usage limit.
- `error`: stopped on an error.
- `done`: finished, and nobody has looked at it yet.
- `idle`: nothing to do.

`wait --until idle` stops when it isn't working, `done` when it has
finished some work, `blocked` when it waits for a person, and `any` when it
stops working for whatever reason.

`new` takes the choices of the New conversation window:
`--name`, `--model opus|sonnet|haiku|fable`,
`--effort low|medium|high|xhigh|max`,
`--mode plan|manual|dont-ask|accept-edits|auto|bypass`, `--prompt "first task"`,
`--board B` (also put it on that board), `--worktree` (a git worktree of its own;
needs `bypass`) and `--headless` (`claude -p` instead of an interactive Claude Code).

## Tiles

| Command | |
|---|---|
| `ccc tile list [--board B]` | the tiles: id, board, number, shell or conversation, the agent in a shell and its state |
| `ccc tile new --board B --folder F` | a new shell tile; prints its id |
| `ccc tile run ID "COMMAND"` | type the command into the shell tile and press Enter; prints the line its output starts at |
| `ccc tile read ID [--lines N]` | the tile's last N lines (50) |
| `ccc tile wait-output ID --regex R [--after-line L] [--timeout S]` | wait until the tile's text matches; prints the matching line |
| `ccc tile wait ID --until idle\|done\|blocked\|any` | wait for the agent in the tile (a conversation tile: for its conversation) |
| `ccc tile resume ID` / `dismiss ID` | run again what ran in the shell before a restart / dismiss that offer (as `Alt+R` / `Alt+D`) |

`run` refuses (exit code 3) when a program already runs in the tile; with
`--force` it types into that program. Pass the line `run` gave to
`wait-output --after-line`, so output from before the command doesn't match.

## For scripts

Every command takes `--json`: one JSON object on one line, ids as numbers.
The exit code says how it went:

| Code | |
|---|---|
| `0` | done |
| `1` | a wrong argument (no such conversation, tile or board, a bad regular expression…) |
| `2` | timeout (`--timeout`) |
| `3` | the target can't do it now: it is blocked, in an error or at a limit while you waited for something else; something runs in the tile |
| `4` | not allowed (see below) |

## What an agent may do

ccc tells an agent from a person by the processes: when Claude Code runs
the command (its Bash tool), the command comes from an agent. Its
conversation is the one with that Claude Code's session. The environment
doesn't count: an agent could change it.

- A conversation an agent starts can't have **more permissions than the
  agent's own**. The order: plan < manual / don't ask < accept edits < auto <
  bypass. Without `--mode` it gets the agent's own.
- Agents start conversations only **2 deep** (a conversation an agent
  started may start one more, that one none) and **10 an hour** in all.
  Change it in Settings or with `ccc config agent-depth N` and
  `ccc config agent-per-hour N`.
- A conversation can't `wait` for itself (or `send --wait` to itself).
- What an agent does is recorded. A conversation's detail (Dashboard, Enter)
  shows who started it and the last calls of agents to it or from it.

A person (no Claude Code above the command) has no limits.

## Examples

A coordinator gives a reviewer a task and waits for its verdict:

```sh
id=$(ccc conversation new ~/projekty/web --name reviewer --mode plan --json | jq .conversation)
ccc conversation send "$id" "Review the last commit; answer PASS or FAIL and why." --wait --timeout 900
```

The tests in a shell tile next to it:

```sh
line=$(ccc tile run 7 "pytest -q" --json | jq .line)
ccc tile wait-output 7 --regex "passed|failed|error" --after-line "$line" --timeout 600
ccc tile read 7 --lines 30
```

Wait until another conversation finishes, then read what it says:

```sh
ccc conversation wait shop-api --until done --timeout 1800 && ccc conversation read shop-api
```
