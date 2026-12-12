# Android app & API

ccc has an Android app (its own repository,
[ccc_android](https://github.com/Icenux/ccc_android) — how to install it and
check the download: its README). It talks
to ccc over a small HTTP API: the conversations and their messages,
sending a message, approving tool calls, starting a conversation, usage
limits — and a stream of changes, so the phone sees a new reply or an
approval right away.

Like the TUI, the API only reads and writes ccc's database; the daemon
does the work. It's reachable only from your
[Tailscale](https://tailscale.com) network, and every request needs a
token.

## Turning it on

1. Install its service: `ccc setup --api` (or `bin/install.sh --api` in a checkout; with the other options
   you use). The API then runs as `ccc-api.service` and listens on
   `127.0.0.1:8737` — on this computer only. While the unit is enabled the
   daemon keeps it running: should it be down (not started after a boot,
   killed), the daemon starts it again within half a minute. To turn the API
   off for good: `systemctl --user disable --now ccc-api.service`.
2. Put it on your tailnet with HTTPS: `tailscale serve --bg 8737`. It's
   then at `https://<computer>.<tailnet>.ts.net/api/v1/` — `tailscale
   serve status` prints the address. The proxy sits on this computer, so
   ccc takes the phone's own address for *Devices* from its
   `X-Forwarded-For` header (and only from a loopback connection).
3. `ccc api token` makes the token the app signs in with and prints it
   — **only this once**: ccc keeps just its fingerprint (SHA-256), so
   nobody can read it from the database. Lost it, or lost the phone?
   `ccc api token --new` makes a new one; every device signed in before
   is signed out at once, open connections too. Each device has a token
   of its own and can be signed out alone: `ccc api devices` lists
   them, `ccc api revoke ID` signs one out. Signing out never deletes the
   row: it stays as read-only history (`ccc api devices --all`) with when
   and how the device was signed out — in the app, on the computer, by a new token,
   or because it is gone: a device not seen for 30 days is taken for uninstalled
   (an uninstall cannot tell ccc) — and its token stops working. A dropped connection alone
   (a sleeping phone, a restart of the API) signs nothing out. When an app that is signed in connects with another token
   (a new QR code, or a typed one), it signs its old device out first, so
   the same phone doesn't pile up in the list. The list and the history
   are only on the computer: a device learns about no other device, and in
   the app it can sign out only itself. An app whose token was
   revoked notices on its next request (the open events stream ends too):
   it forgets the token, stops asking and shows the sign-in screen.
4. In the app enter the address (just `<computer>.<tailnet>.ts.net`
   will do) and the token — or skip steps 3 and 4 and **pair by QR code**:

   *Settings → Connection and updates → Pair a new device* (or `ccc api pair` in a
   shell) shows a QR code; in the app choose *Connect → Scan QR*. The
   code holds the API's address and a one-time pairing code, good for 5
   minutes and for one phone; the app trades it for a token of its own
   (`POST /pair`, which needs no token), so nothing is
   typed and the token never goes through the picture. The QR has a window of its own; once the
   phone has paired it closes and the Devices list highlights the new
   device. That list (right below, in the same tab) shows every signed-in phone (name, when it paired,
   last seen, address), refreshes by itself, and *Sign out* removes one.
   *History* switches to the devices signed out before (when, and how:
   in the app, on the computer, by a new token) — read only, nothing can
   be deleted from it.
   ccc finds the
   address in `tailscale serve status`; when it can't, give it with
   `ccc api pair --server https://<computer>.<tailnet>.ts.net`.
   *Settings → Connection and updates → Devices* lists the phones signed in
   and signs one out.

Without the service, `ccc api serve` runs it in the terminal
(`--port` for another port).

## In the app

Everything ccc's window does, made for the phone: the conversations,
the task queue, reviews, goals, hooks,
[workflows](workflow.md), routines, live sessions, analytics, settings — and an interactive
conversation's Claude Code, live, with keys for its menus.

**Notifications** (Connection → *Notify while the app is closed*): the
app keeps its connection to ccc open in the background and tells you
about an approval — answer it right in the notification —, an error, a
usage limit or a finished reply. No push server is involved; on Xiaomi
/ HyperOS allow the app to run in the background, or the system stops
it.

**Updates:** `GET /status` has `update` (the newer GitHub release: `version`, `installed`, `notes`, `can_apply`, why not; `installing`: the version being installed right now, `install_error`: why the last install did not make it, else null; `behind`, `remote_head` and `commits` are kept for older apps: 1, the version and the first lines of the notes); `GET /status` also has `restart_needed` (ccc was upgraded under its running processes) and `POST /restart` restarts ccc's services — only while no task runs (409 with the reason). `POST /update` updates ccc (move to the release, install, restart; 409 with the reason when it can't) — see [Settings](settings.md#updating-ccc). The app shows a banner with an *Update* button; the events stream says `update` when a new version appears.

## Updating the app

The app is updated by version, not through ccc, and from its own repository: a tag `X.Y.Z` (no `v`) in [ccc_android](https://github.com/Icenux/ccc_android) makes GitHub Actions build and test the app; the maintainer then signs it on their own computer and attaches `ccc_X.Y.Z.apk` (the file named after the version) to the release (the signing key never reaches GitHub). The app asks GitHub for that repository's newest release (when it comes to the foreground, at most every six hours; no token is sent), and when its version is lower it shows "A new version of the app is available: X" with a *Download and install* button. The download goes to Android's installer, which asks first — and the first time asks to allow installing from the app. A build made by hand has the version `0.0.0-dev` and never asks. The app and ccc are versioned separately; the API stays compatible, so an older app keeps working with a newer ccc.

**What the list shows** (Connection → *Conversation list*): the git state, the queued tasks and the folder, each on or off —
kept on the phone, so a small screen can show less.

## What a device may do

A paired device is the **admin**: it may do everything. A stolen phone or token
is therefore a way into the computer: sign the device out at once
(*Settings → Devices → Sign out*, or `ccc api revoke ID`), and see what it did
in `ccc api log`.

A device can be **restricted** instead — a helper who should work on one project
only, say. Choose it in *Settings → Connection and updates → Devices → Rights*,
or in the terminal:

```
ccc api rights 3 --add-folder ~/projekty/proj --create on
ccc api rights 3 --add-account work --remove-account ""
ccc api rights 3 --admin          # everything again
ccc api rights 3                  # show them
```

A restricted device:

- sees the conversations in **its folders** (new ones too) and those you give it
  by name (`--add-conversation ID`), nothing else: other conversations, their
  approvals, tasks and search hits answer `404` as if they were not there;
- starts conversations only when it **may** (`--create on`), only in its
  folders (and inside the allowed ones below), only under **its accounts**
  (`""` is the one ccc was started with), and never skipping the permission
  checks;
- reaches none of ccc's own things — settings, [workflows](workflow.md),
  routines, notes, analytics, live sessions, the agents,
  updating or restarting ccc: `403`;
- hears in the events stream only of its conversations.

Claude Code itself is not fenced in: a conversation still runs as you, in its
folder. What is fenced is what the device sees and does through ccc. The app
asks `GET /me` what it may and hides the rest.

## Folders and permission checks

A conversation is Claude Code running as you in a folder, so the computer —
not the phone — decides where and how freely the app may start one:

- **Folders:** `ccc api roots --add ~/projekty` allows a folder and everything
  inside it (`--remove` stops, no option lists). `~`, `/` and the folders
  above your home are refused: that would be the whole account. Until you set one, the app
  may use only the folders ccc already has conversations in — it cannot
  walk to `~` or `/` (a conversation once started in `~` opens nothing). The check follows symlinks. It covers starting a
  conversation, prompting a live session, `GET /sessions`, `GET /mcp-servers`, the agents (`/agents`) and
  the export and analytics folders set from the app (`POST /settings`: one set on the computer can be kept
  or cleared, a new one must be inside the allowed folders); a folder outside
  gets `403`.
- **Bypass permissions:** refused (`403`) from the app until
  `ccc api skip-permissions on` (`off` takes it back). Meanwhile the app's
  default is *Manual*: you approve in the app. The same switch lets the app
  start a [workflow](workflow.md) (its steps run commands and Claude without
  permission checks); following runs, approving a step and stopping a run
  need nothing.

Both are also in *Settings → Connection and updates → What the phone may do*.

## Log and alarms

If a token is ever misused you should be able to see it and hear of it.
The API logs everything that changes something, every refusal (`401` /
`403`) and every pairing — never the query, the body or typed keys, only
the path and the folder of a new conversation. Read it with
`ccc api log` (`-n` how many) or in *Devices → Activity*. The newest 5000 entries are kept.

Through your Telegram / Discord notifications ([Settings](settings.md))
ccc also tells you at once about what is out of the ordinary: a new
device paired, a wrong pairing code, a request with a wrong token, a
device asking for what is not allowed — each kind at most once in
5 minutes.

## Securing the connection

`ccc api doctor` (or *Security check* in Settings) checks the lot at once and says what to do: the API
listens on this computer only (the tailnet reaches it through
`tailscale serve`), nothing is on the public internet (`tailscale funnel`),
the database is private (mode 600 in a 700 folder — ccc sets it itself), no
device is still signed in after 30 days without a sign of it (the daemon signs
those out by itself, so one left means the daemon is not running), the
limits and whether alarms can reach you. It exits with 1 when something is
wrong. The `ccc-api` service also runs hardened (no new privileges, only
TCP and unix sockets, files private to you).

**Tailscale ACL** — by default every device on the tailnet reaches every
other. Tag the computer and the phone and let only the phone reach the
API's HTTPS port (Tailscale admin console → Access controls; tag the
devices there or with `tailscale up --advertise-tags=tag:ccc-server`):

```json
{
  "tagOwners": {
    "tag:ccc-server": ["autogroup:admin"],
    "tag:ccc-phone":  ["autogroup:admin"]
  },
  "acls": [
    {"action": "accept", "src": ["tag:ccc-phone"], "dst": ["tag:ccc-server:443"]}
  ]
}
```

Keep your other rules next to it (the example replaces the default
allow-all, so add what else you need). Also worth turning on: device
approval and a short key expiry for the phone, and *Tailnet Lock*.

## Endpoints

Every path starts with `/api/v1`; every request has the header
`Authorization: Bearer <token>`. Answers are JSON; an error is
`{"error": "…"}`. Texts ccc sends (errors, labels, settings choices) come
in the language of the `Accept-Language` header — the app sends the
app's own language (Settings → General, also in Connection; by default the phone's); English or Czech, any other language gets English. Without the
header (an older app) they follow ccc's own language, set in the TUI.
That language and the TUI's look are the computer's own: the app does
not show or change them (it has its own language setting, and its look is fixed); the
settings it shows are the ones that apply to both sides.

| | |
|---|---|
| `GET /health` | `{"ok": true}`, without a token: only that the API answers (ccc asks it before it shows a pairing QR) |
| `GET /status` | the daemon running?, how many conversations, running, waiting for approval |
| `GET /me` | the device asking (`device`: `id`, `name`) and what it may: `admin`, `folders`, `conversations`, `accounts`, `can_create` ([What a device may do](#what-a-device-may-do)) |
| `GET /conversations` | the list in the TUI's order, with groups, states (`status` is the queue's; `live_busy` is true while an interactive Claude Code works in its terminal, so the TUI and the app show it as running; `context`: how full its context window is — `percent`, `tokens`, `window` — as Claude Code's status line reports it via [`ccc statusline`](command-line.md#status-line), `null` until it did), queued messages and markers, and its git state (`git`: branch, added, removed, ahead, behind; `null` where Claude may not run commands) and its latest [goal loop](goal.md) (`goal`: id, status, status_label, phase_label, round, max_rounds, finished_at; while it runs and for a day after it ended, else `null`); `?archived=1` the archive |
| `GET /conversations/{id}` | one as in the list (without `git` and `goal`: those are the list's), with its `session_id`, `flags`, queued messages (`queued`; `sending` is true for the one ccc has taken and is waiting for Claude Code to be free) and approvals waiting |
| `GET /conversations/{id}/messages` | its transcript, each message with an `index`; `?after=N` only newer ones, `?before=N` older ones, `?limit=` how many (200, at most 1000). `images`: how many pictures the message holds (pasted in the terminal, a screenshot Claude read), `image_files`: the images sent with it from the app. A message of `kind` `compact` (no text) marks where Claude Code compacted the context; the summary it wrote then is not the person's message. A slash command the person ran is a message of `kind` `command` (`text` as typed: `/model opus`), what it printed one of `kind` `command_output` |
| `POST /conversations/{id}/messages` | `{"text": "…", "images": ["<base64>", …]}` queues a message, as the message box does, with up to 4 images (PNG, JPEG, GIF, WebP, 5 MB each; the text may then be empty). ccc keeps each in `~/.local/share/ccc/images/<conversation>/` and names it in the message by a line `[Image: /path]`; Claude Code reads it without asking, as ccc hands it that folder (`--add-dir`). The images go when the conversation is deleted |
| `GET /conversations/{id}/images/{name}` | an image sent in the conversation (a name from `image_files`) |
| `GET /conversations/{id}/messages/{index}/images/{n}` | the `n`-th picture of a message (`n` below its `images`) |
| `POST /conversations/{id}/retry` | retry / resume a blocked or paused conversation (`r`) |
| `POST /conversations/{id}/seen` | mark it read |
| `POST /conversations/{id}/rename` | `{"name": "…"}` — its new name in ccc (`F2`); answers with the conversation |
| `POST /conversations/{id}/archive` | `{"archived": true \| false}` — into the [Archive](archive.md) / back |
| `DELETE /conversations/{id}` | delete it from ccc (not while Claude works on it); Claude Code's transcript stays |
| `POST /conversations/{id}/group` | `{"name": "…"}` into an own group (made if new), `null` out of it |
| `GET /conversations/{id}/export` | `{"filename", "markdown"}` — the conversation as Markdown, secrets masked |
| `GET /conversations/{id}/files?q=` | files of its folder for an @-mention, best first |
| `GET /conversations/{id}/commands` | the slash commands a message of it can use, as its Claude Code names them in its folder (kept for an hour): `name`, `description`, `argument_hint` (what goes after it: `<model>`), `aliases`. A conversation typed into an interactive Claude Code has the terminal's own commands too (`/btw`). `from_claude` false: Claude Code couldn't be asked, only a few commands every version has |
| `POST /conversations` | start one: `{"path", "name", "options": [keys], "interactive", "remote_control", "auto_continue", "worktree", "session_id", "pr", "prompt", "account"}` — as in [Starting a conversation](new-conversation.md); options left out are the defaults; `account` is a name from `GET /accounts` (left out: the default one, `""`: the one ccc was started with) |
| `GET /conversations/{id}/tasks` | its [task queue](tasks.md) and its switches (`paused`, `auto_continue`, `switch_account`); `POST` adds `{"text", "when"}` — when is empty (as soon as possible), `HH:MM`, `YYYY-MM-DD HH:MM` or `reset` |
| `POST /tasks/{id}` | `{"text"}` / `{"when"}` of a task that hasn't started; `DELETE` removes it; `POST /tasks/{id}/move` `{"delta": -1 \| 1}` |
| `POST /conversations/{id}/switches` | `{"paused": bool}` start no further tasks, `{"auto_continue": bool}` after a usage limit, `{"switch_account": bool \| null}` may ccc move it to another account at a usage limit (`null`: as `switch_at_limit` of `GET /accounts` says) |
| `POST /conversations/{id}/account` | `{"account"}` (a name from `GET /accounts`, `""`: the one ccc was started with): move it there with its whole history ([Usage limits](limits.md#moving-to-another-account)); ccc does it as soon as Claude isn't working in it — until then the conversation's `switch_to` says where it goes; `409` while it works or when it can't (not signed in, not Claude Code, already there), `404` for an unknown account |
| `GET /conversations/{id}/subagents` | what its subagents did (#286), read from Claude Code's transcripts: `summary` (`total`, `running`, `errors`, `span_ms`, `tokens`) and `runs`, oldest first — `id`, `parent_id` (`""` = started by the conversation, else the subagent that started it), `kind`, `description`, `status` (`running` \| `done` \| `error` \| `stopped`), `started`, `ended`, `duration_ms`, `tokens`, `tool_count`, `model`, `depth`, `background`; a running one grows between polls |
| `GET /conversations/{id}/subagents/{agent_id}` | one run in detail: the same fields plus `prompt`, `result` and `steps` (`index`, `tool`, `arg`, `started`, `offset_ms` from the run's start, `duration_ms` or `null` while it runs, `error` — its first line — and `agent_id` when the step started another run) |
| `GET /conversations/{id}/overview` | the conversation at a glance: `now` (`state`, `state_label`, `pending`, `last_event`, `context`), `changes` (branch, `added`, `removed`, `ahead`, `behind`, `files` with `status` and lines; `null` where ccc may not run git), `usage` (`today`, `total`, 14 `days`, `models`) and `errors` (`current`, `count`, `recent` runs) |
| `GET /conversations/{id}/reviews` | its [reviews](review.md), newest first; `POST` asks for one `{"instructions", "until_pass", "rounds"}`; `POST …/reviews/stop`; `POST /reviews/{id}/apply` sends a FAIL / PARTIAL review's findings back as a task |
| `GET /conversations/{id}/goals` | its [goal loops](goal.md); `POST` starts one `{"goal", "check", "rounds"}`; `POST …/goals/stop` |
| `GET /workflow-templates` | the [hook](hooks.md) templates with their steps |
| `GET /conversations/{id}/workflows` | its hook runs, each with its steps and what every agent said; `POST` starts one `{"template", "task", "check", "rounds"}`; `POST …/workflows/answer` `{"approve", "note"}` at a gate; `POST …/workflows/stop` |
| `GET /routines` | every [routine](routines.md) and the schedule kinds; `POST` adds one `{"conversation_id", "name", "prompt", "kind", "value", "fresh"}`; `POST /routines/{id}` changes it, `DELETE` removes it; `POST …/enabled` `{"enabled"}`, `POST …/run` |
| `GET /live-sessions` | [Claude Code sessions](live-sessions.md) running on the computer (`kind`, `status`, `state` as Claude Code names them, plus `kind_label`, `status_label`, `state_label` in the request's language); `POST /live-sessions/{id}/prompt` `{"prompt"}` |
| `GET /analytics?year=&month=` | a month's tokens per day, model and conversation, the months there are ([Analytics](analytics.md)); `POST /analytics/archive` archives finished months now |
| `GET /settings` | ccc's [settings](settings.md) with the choices for each (secrets only as set / not set) and `switch_at_limit` (as `POST /accounts/switch-at-limit`); `POST` changes some of them; `POST /settings/telegram-test`, `telegram-off`, `discord-test`, `discord-off` |
| `POST /prompt-presets` | `{"presets": [{"name", "text", "send_now"}]}` — all of them, in order |
| `GET /conversations/{id}/terminal` | what an interactive conversation's Claude Code shows now — its screen with colours (ANSI) and cursor; `?history=N` adds the N lines that scrolled off above it as `history` (empty in Claude Code's fullscreen mode, which keeps its scrollback itself: use PageUp/PageDown) |
| `POST /conversations/{id}/terminal` | into its Claude Code: `{"paste", "submit", "now"}` text as one paste (Enter after it unless `submit` is false; with `now`, Claude Code's own "send now" — Ctrl+X Ctrl+S, `chat:sendNow` — instead: Claude looks at it at once rather than after its turn), `{"keys": […]}` keys (Enter, Escape, Tab, BTab, arrows, Home, End, PageUp, PageDown, BSpace, Space, C-c, C-d, C-l, C-o, C-r, C-t, C-u), `{"type": "y"}` a few characters |
| `GET /launch-options` | the options a conversation can be started with (keys and labels); each group's `color` (`#rrggbb`, `null` = none) is its title's colour in the New conversation window |
| `GET /accounts` | the Claude accounts a conversation can run under: `accounts` (`name` — `""` is the one ccc was started with —, `label`, `kind` `claude` \| `command`, `color` `#rrggbb` or `null`, `plan` and `tier` from its login, e.g. `max`, `default_claude_max_20x` — empty when unknown, `plan_name` — the plan as Claude Code names it, e.g. `Ultra` (empty when it names none), `statusline` — whether its Claude Code reports the context fill to ccc (`null`: unknown / not Claude Code)) and `default`, the one preselected; accounts are added on the computer |
| `POST /accounts/switch-at-limit` | `{"on": bool}`: may ccc move conversations to another account at a usage limit (Settings → Accounts); `GET /accounts` says it as `switch_at_limit` |
| `POST /accounts/statusline` | connect ccc's status line in an account's Claude Code: `{"account"}`; its conversations then report how full their context is; a status line of the user's own stays (handed over with `--then`) |
| `GET /allowed-folders` | `{folders, roots}`: where the app may start a conversation (those folders and everything inside them); `roots` false = none set, the folders are those ccc has conversations in |
| `GET /projects` | recently used folders |
| `GET /plugins` | `{installed, enabled}`: ids of installed Claude Code plugins and those on by default (tick them as `plugin:<id>` in `options`, together with `plugins_select`); `?account=` as for `GET /agents` |
| `GET /agents?path=` | the Claude Code [agents](agents.md) of a folder (its project's and the user's) without their prompts: `name`, `description`, `scope` (`project` / `user`), `tools` (`null` = every tool), `model`, `problem` (why Claude Code would skip the file, else empty), `overridden`, `file`. A folder outside the allowed ones gets `403`. `?account=` (a name from `GET /accounts`; left out or empty: the one ccc was started with) says whose own agents are meant — each Claude account has its own; an unknown one gets `404`. The agent requests below take it too (`POST`: `"account"` in the body) |
| `GET /agents/{scope}/{name}?path=` | one agent with its `prompt` and a `version`; `POST` on the same path changes it `{"path", "description", "tools", "model", "prompt", "version"}` (`409` when the file changed since that `version`; the name and the file's other fields stay), `DELETE` removes it (the file moves to ccc's own folder). An agent of a parent folder or behind a link that leads out of the folder is not changed (`403`) |
| `POST /agents` | creates `{"scope", "path", "name", "description", "tools", "model", "prompt"}`; `name` is lowercase letters, digits and hyphens, an existing file is never overwritten (`400`). Answers `201` with the agent, `version` and `new_folder` (Claude Code needs a restart to see the first agent of a new folder) |
| `GET /notes?q=` | ccc's own notes (Markdown files), the newest first, without text: `path`, `title`, `size`, `modified`, `version`; `q` keeps those with it in the path or the text |
| `GET /notes/item?path=` | one note with its `content` and `version`; `POST` on the same path changes it `{"path", "content", "version"}` (`409` when the note changed since that `version`), `DELETE` removes it (the file moves to ccc's own folder) |
| `POST /notes` | creates `{"path", "content"}`; `path` is folders and a name ending in `.md` (`ideas/api.md`), an existing note is never overwritten (`409`). Answers `201` with the note |
| `POST /notes/rename` | `{"path", "to"}` |
| `POST /notes/archive` | `{"path", "archived": true}` into the notes' archive (out of the list, kept in `archived-notes/`), `false` back; `GET /notes`, `GET` and `DELETE /notes/item` with `archived=1` work on the archived ones |
| `GET /agent-options` | the templates (key, title, description, tools, model, prompt — in the request's language) and the wizard's choices: `access` (what the agent may do → tools), `effort` (→ model), the allowed `models` |
| `POST /agents/prompt` | `{"description", "access", "claude"}` → `{"prompt", "by"}`: a short outline, or with `"claude": true` instructions written by Claude (one call without tools, one at a time: `429` when another is running, `502` with the reason when Claude could not) |
| `GET /mcp-servers?path=` | names of the MCP servers configured for a folder (tick them as `mcp:<name>` in `options`, together with `mcp_select`); `?account=` as for `GET /agents` |
| `GET /sessions?path=` | Claude Code sessions recorded in a folder, newest first (to resume one: `session_id` in `POST /conversations` with `session_resume`); `?account=` as for `GET /agents` |
| `GET /launch-presets` | the New conversation presets and the last choice (saved in the TUI's New conversation window); `POST /launch-presets/delete` `{"name"}` removes one |
| `GET /prompt-presets` | the preset prompts (Alt+1 … 9 in ccc) |
| `POST /pair` | `{"code", "name"}` — no token needed: trades a pairing code from the QR for a new device; answers `{"token", "device_id", "name", "version"}`, 401 when the code is wrong, used or run out |
| `GET /devices` | the caller's own device only (name, made, last seen, address, `current`: true); the other devices are listed and signed out on the computer. `DELETE /devices/{id}` signs the caller out at once (open connections too; the row stays as history); another device's id answers `404` |
| `GET /groups` | the grouping and your own groups; `POST /groups/rename` `{"old", "new"}`, `POST /groups/delete` `{"name"}` |
| `GET /search?q=` | search every conversation (archived too), newest first |
| `GET /waiting` | conversations that need you, most urgent first (Alt+N in ccc) |
| `GET /permissions` | every [approval](approvals.md) waiting |
| `POST /permissions/{id}` | `{"decision": "allow" \| "always" \| "deny"}` |
| `GET /usage?account=` | the [usage limits](limits.md) of an account (left out: the default one of new conversations, empty: the one ccc was started with; null when unknown), as Anthropic reports them: `account`, `plan` and `tier` (from its login, e.g. `max`, `default_claude_max_20x`), `plan_name` (as Claude Code names the plan, e.g. `Ultra`), `limits` (`kind`, `percent`, `resets_at`, `active` — whether it applies now —, `severity`, `model` for a single model's limit) and `credits` (usage credits carry it on past them); `five_hour`, `seven_day`, `per_model` as before |
| `GET /pipelines` | the [workflows](workflow.md): `name`, `title`, `description`, `steps` (the nodes in their order, one line), `triggers`, `enabled`, `next_run_at`, `inputs` (`name`, `default`, `description`) and `last_run`. Never a workflow's nodes, commands or secrets |
| `GET /pipelines/{name}/runs?limit=` | its runs, the newest first (20 unless `limit`): `id`, `status` and `status_label`, `finished`, `trigger`, `error`, times, `waiting_node` (the approval step it waits at, else null) |
| `POST /pipelines/{name}/run` | `{"inputs": {"name": "text"}}` starts it (inputs left out take their defaults; an unknown one is `400`); answers `201` with the run. Only with `ccc api skip-permissions on` (`can_run` in the list), else `403`: its steps run commands and Claude without permission checks |
| `GET /pipeline-runs/{id}` | a run as above with its `input` and `nodes`: `id`, `type` and `type_label`, `status` and `status_label` (`pending`: not started yet), `input`, `output`, `error` (masked, at most 4000 characters), `attempt` |
| `POST /pipeline-runs/{id}/stop` | stops it (`409` when it has ended) |
| `POST /pipeline-runs/{id}/answer` | `{"approve": true \| false, "note"}` the step it waits at (`409` when none waits — e.g. answered from another device) |
| `GET /events` | Server-Sent Events: `changed` with `{"conversations": [ids], "removed": [ids]}` whenever one changes; `"pipelines": true` when a workflow or one of its runs changed (`"update": true`: a new ccc version) |
