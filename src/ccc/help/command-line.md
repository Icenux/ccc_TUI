# Command line

Everything ccc does can be reached from the TUI; a few things also work
from the shell — e.g. in scripts or over SSH. The commands live in the
checkout's virtualenv (`~/ccc/.venv/bin/`); add it to your `PATH` or call
them with the full path. Their output is in ccc's language. Shortcuts changed with `ccc keys`
reach the running ccc when it restarts (`systemctl --user restart
ccc-tui`); changed in Settings they work right away.

| Command | |
|---|---|
| `ccc` | open ccc |
| `ccc add <folder> "<prompt>"` | queue a prompt for that folder's conversation (it runs headless) |
| `ccc backup` | back up the database now |
| `ccc setup [--no-tui] [--api] [--no-start] [--no-systemd]` | register ccc for you: the `systemd --user` services (daemon, always-on window, with `--api` the [API](android-api.md)) and a menu entry; it checks for tmux, Claude Code and systemd first |
| `ccc setup --remove` | take the services and the menu entry away again (your conversations and settings stay) |
| `ccc statusline [--then COMMAND]` | Claude Code's [status line](#status-line): tells ccc how full a conversation's context is |
| `ccc archive-analytics` | write finished months into the [monthly analytics archive](analytics.md) now |
| `ccc config analytics-folder [PATH\|off]` | show / set / turn off the monthly archive folder |
| `ccc config continue-text ["…"]` | show / set the continue message sent after a usage limit |
| `ccc config usage-reserve [N\|off]` | show / set the [usage reserve](limits.md) |
| `ccc config language [auto\|en\|cs]` | show / set ccc's language (auto = the system's) |
| `ccc config telegram-token [TOKEN]` | show (masked) / set the Telegram bot token |
| `ccc config telegram-chat [ID]` | show / set the Telegram chat id |
| `ccc config telegram-test` | send a test message to Telegram |
| `ccc config discord-webhook [URL\|off]` | show (masked) / set / remove the Discord webhook |
| `ccc config discord-test` | send a test message to Discord |
| `ccc config tile-history [N\|off]` / `tile-resume-skip [LIST\|default]` | a shell tile after a restart: the screen kept / the programs never offered again ([Board](board.md)) |
| `ccc config agent-hint [on\|off]` / `agent-depth [N]` / `agent-per-hour [N]` | [agents driving ccc](agent-cli.md): tell conversations about it / how deep and how many conversations an hour agents may start |
| `ccc notifications [--follow] [--json]` | ccc's [notifications](notifications.md): the newest 20 (`-n N`), then every new one as it comes; `--sound` writes ccc's sound (WAV) to stdout |
| `ccc connect SERVER [-- SSH OPTIONS]` | on your computer: log in to the server and open ccc there, with ccc's [notification sound](notifications.md) on your computer |
| `ccc keys list` | every [keyboard shortcut](settings.md#keyboard-shortcuts): action id, key (`*` = changed), what it does |
| `ccc keys check KEY [ACTION]` | is the key free? (who has it, or why it can't be used); with an action id: free for that action — exit code 1 when it isn't |
| `ccc keys set ACTION KEY` | give the action a new key — refused (exit code 1) when it collides |
| `ccc keys reset [ACTION]` | back to the default key (one action, or all) |
| `ccc keys export FOLDER` | write the shortcuts to `FOLDER/ccc-keys.json` |
| `ccc keys import PATH` | use the shortcuts from a `ccc-keys.json` (or the folder with it) — nothing is imported when they collide |
| `ccc routine list` | every [routine](routines.md): id, on / off, conversation, schedule, next run |
| `ccc routine add CONVERSATION "PROMPT" --daily 18:00` | add a routine to a conversation (id or name); the schedule is one of `--every 30m` / `2h`, `--hourly`, `--daily [HH:MM]`, `--weekdays [HH:MM]`, `--on "monday 08:00"`, `--cron "0 22 * * *"`; `--fresh` = a new conversation every run, `--name` = its name |
| `ccc routine run ROUTINE` | run it now (id or name) |
| `ccc routine on ROUTINE` / `off ROUTINE` | turn it on / off |
| `ccc routine remove ROUTINE` | delete it |
| `ccc review start CONVERSATION ["what to check"]` | ask for a [review](review.md) (the daemon runs it when the conversation is idle); `--until-pass [--rounds N]` = send the findings back and review again; `--wait` = wait for the verdict, exit code 0 PASS (or nothing new), 3 FAIL, 4 PARTIAL, 1 error |
| `ccc review list [CONVERSATION]` | reviews, newest first: id, time, verdict, what was reviewed |
| `ccc review show REVIEW` | a review's report |
| `ccc review stop CONVERSATION` | stop its review (loop) |
| `ccc goal start CONVERSATION "GOAL"` | start a [goal loop](goal.md); `--check "pytest -q"` = run after each round, `--rounds N` = at most N rounds, `--wait` = wait until it ends, exit code 0 when the goal is met |
| `ccc goal list [CONVERSATION]` | goals, newest first: id, start, round, state |
| `ccc goal stop CONVERSATION` | stop its goal loop |
| `ccc hooks templates` | the [hook](hooks.md) templates and their steps |
| `ccc hooks start CONVERSATION TEMPLATE "TASK"` | run a hook; `--check "pytest -q"`, `--rounds N`, `--wait` = wait until it ends (exit code 0 when it passed) |
| `ccc hooks list [CONVERSATION]` / `show RUN` | runs, newest first / a run's steps and what each agent said |
| `ccc hooks approve CONVERSATION` / `reject CONVERSATION` | answer the step a run waits at (`--note "…"` for the next step) |
| `ccc hooks stop CONVERSATION` | stop its hook |
| `ccc hooks import FILE` / `export TEMPLATE FOLDER` / `delete TEMPLATE` | your own templates as JSON |
| `ccc workflow import FILE [--yes] [--replace]` / `export NAME FOLDER` / `delete NAME` | your [workflows](workflow.md) as JSON; the import shows everything one does and saves it only with `--yes` |
| `ccc workflow install URL[#REF] [--path FOLDER] [--yes] [--replace]` / `update NAME [--yes]` | [workflows from a git repository](workflow.md#sharing-workflows-git): shows everything first, installs them off, remembers where they came from; `update` shows the change as a diff |
| `ccc workflow list` / `show NAME` | workflows (on/off, triggers, next and last run) / everything one does, node by node |
| `ccc workflow run NAME [-i NAME=VALUE]…` | start one; `--wait` = wait until it ends (exit code 0 when it succeeded), `--now` = run it here instead of in the daemon |
| `ccc workflow runs [NAME]` / `log RUN` / `stop RUN` | runs, newest first / what each node got and gave back / stop a run |
| `ccc workflow new "WHAT IT DOES" [--yes]` / `change NAME "WHAT TO CHANGE" [--yes]` | Claude writes a workflow / changes one from your words; shown first, saved with `--yes` |
| `ccc workflow explain RUN [--node NODE] [--apply]` | Claude explains why a run failed; `--apply` saves the fix it proposes |
| `ccc workflow enable NAME` / `disable NAME` | turn its schedule and events on / off |
| `ccc workflow webhook NAME [--new]` | its webhook's address; `--new` (or the first time) makes a token, shown only then |
| `ccc workflow approve RUN` / `reject RUN` | answer the approval a run waits at (`--note "…"`, `--node NODE`) |
| `ccc workflow secrets list` / `set NAME` / `remove NAME` | secrets for `{{secrets.NAME}}` (the value is asked for or read from standard input; never shown) |
| `ccc conversation list` / `state` / `send` / `wait` / `read` / `new` | conversations from the shell, also for [agents](agent-cli.md): send a prompt and wait for the answer, start one |
| `ccc conversation account ID NAME [--wait]` | move a conversation to another Claude account, with its whole history (`default`: the one ccc was started with) — see [Usage limits](limits.md#moving-to-another-account); not for agents |
| `ccc conversation auto-switch ID on\|off\|default` / `ccc profile auto-switch [on\|off]` | may ccc move it (every conversation) to another account by itself at a usage limit; `default`: as Settings say |
| `ccc tile list` / `new` / `run` / `read` / `wait-output` / `wait` / `resume` / `dismiss` | a [board](board.md)'s tiles from the shell: run a command in a shell tile and wait for its output |
| `ccc integration install` / `uninstall` / `status claude [--account NAME\|--all]` | Claude Code's hooks that tell a [board](board.md#sharper-claude-codes-hooks-optional)'s shell tile exactly what Claude Code in it does (optional) |
| `ccc agent-guide` | the guide for an agent: [Agents driving ccc](agent-cli.md) |
| `ccc api serve [--port N]` | run the [API for the Android app](android-api.md) (normally run by `ccc-api.service`) |
| `ccc api token [--new]` | make the token the app signs in with (shown only then); `--new` = a new one, every device is signed out |
| `ccc api pair [--server URL] [--image [FILE]]` | show a QR code the app scans to sign in (good for 5 minutes, once); `--image` saves it as a picture instead, for when the terminal's drawing won't scan |
| `ccc api devices` / `ccc api revoke ID` | list the devices signed in (`--all`: also the signed-out ones, history) / sign one out |
| `ccc-daemon` | the daemon itself (normally run by `ccc.service`) |

## Status line

`ccc statusline` makes Claude Code tell ccc how full the context window of an
interactive conversation is — the real figure, not an estimate. The
[app](android-api.md) shows it on the conversation. The easiest way: *Settings → Accounts →
Connect status line* (per account). Or put it in `~/.claude/settings.json` yourself:

```json
"statusLine": {"type": "command", "command": "ccc statusline"}
```

Claude Code must find `ccc`: installed by `bin/install.sh` it isn't on your
`PATH`, so write its full path (`<ccc's folder>/.venv/bin/ccc statusline`, the
folder `bin/install.sh` ran from) — otherwise the status line stays silent and ccc
never learns the figure. The button in Settings writes the full path itself.

Already have a status line of your own? Hand it over, it gets the same input
and what it prints is what Claude Code shows:

```json
"statusLine": {"type": "command", "command": "ccc statusline --then '~/.claude/my-line.sh'"}
```

Only interactive Claude Code runs the status line (not `claude -p`), and the
figure is as fresh as Claude Code refreshes it.
