# Settings & notifications

`Ctrl+P` opens Settings — everything you can change, in one window.
Change what you need, then `Ctrl+S` (*Save*). `Esc` (*Cancel*) throws the
changes away. Buttons like *Send test message*, *Turn off* or *Back up
now* act right away; the ones that throw something away for good (*Turn
off* with its token or webhook, deleting a preset, a preset prompt or a
hook template, signing a device out, *Forget*) ask first.

The tabs **Accounts**, **Presets** and **Connection and updates** save each
change **at once** — they have just *Close* and say so at the bottom
(*Changes on this tab are saved right away*). *Save* / *Cancel* show up
there only while another tab has changes not saved yet.

![Settings](../../../docs/screenshots/settings.png)

## Sections

The window has a tab for each kind of setting (`←` `→` or a click switch
between them); *Save* applies every tab that doesn't save at once:

| Tab | Sections |
|---|---|
| General | Appearance, External editor, Dashboard, Board: shell tiles after a restart, Agents driving ccc, Keyboard shortcuts |
| Accounts | Claude accounts |
| Queues | Queues |
| Notifications | In ccc, on the desktop and over SSH ([Notifications](notifications.md)), Telegram, Discord |
| Presets | Preset prompts, New-conversation presets, Hook templates |
| Data | Exports, Monthly analytics archive, Data |
| Connection and updates | Pair a new device, Devices, What the phone may do, Updates |

The Android app's *ccc settings* has the same kinds of tabs (plus
*Connection*, which opens the app's own sign-in and devices screen).

| Section | |
|---|---|
| Appearance | language — *Auto* follows the system (`LANG`), saving another one restarts ccc's window |
| External editor | the editor `Ctrl+E` opens a text box's text in — see below |
| Telegram notifications | see below |
| Discord notifications | see below |
| Queues | the *continue* text sent after a usage limit, and the usage reserve — see [Usage limits](limits.md); the [reviewer's](review.md) model; *Groups in the list* — by project, or only your own groups (see [Conversations](conversations.md#groups)) |
| Preset prompts | your prompts on `Alt+1` … `Alt+9` — see below |
| New-conversation presets | delete presets saved in the [New conversation](new-conversation.md) window |
| Keyboard shortcuts | change any key, export / import them — see below |
| Board: shell tiles after a restart | programs a shell tile never offers again, and whether its screen is kept — see [Board](board.md) |
| Agents driving ccc | whether conversations are told about `ccc conversation` / `ccc tile`, how deep and how many conversations an hour agents may start — see [Agents driving ccc](agent-cli.md) |
| Claude accounts | the accounts conversations run under: add one (a `~/.claude-NAME` folder found on this computer, or a new one), *Sign in* (Claude Code's sign-in; ccc steps aside until it's done), the default for new conversations, a colour, *Forget* (asks first: an account's folder with its login and history is left alone, an agent / API loses its command, its settings and the API key kept for it); *Connect status line* sets up [`ccc statusline`](command-line.md#status-line) in the account's `settings.json` (a status line of your own stays, handed over with `--then`); *Add agent / API…* adds another agent run by a command line; *At a usage limit, move the conversation to another account with room left* ([Usage limits](limits.md#moving-to-another-account)) — all at once, without Save |
| Hook templates | [hook](hooks.md) templates: *Export* one to a folder, *Import…* one from a file (everything it would do is shown first, saved only when you confirm), *Delete* one of yours |
| Exports | the folder for exported conversations (`e`) and screenshots (`Alt+S`); optionally send each export to Telegram / Discord |
| Monthly analytics archive | see [Analytics](analytics.md) |
| Updates | look for new versions of ccc, on or off — see below |
| Pair a new device | a QR code for the Android app — see [Android app & API](android-api.md) |
| Devices | the list of phones signed in to the Android app's API, right in the tab: the *Rights* of each (admin, or restricted to its folders, conversations and accounts), sign one out (or *Sign out all*), history, activity — see [Android app & API](android-api.md#what-a-device-may-do) |
| What the phone may do | the folders the app may start conversations in, whether it may skip permission checks (asks first), and *Security check* (`ccc api doctor`) — see [Android app & API](android-api.md#folders-and-permission-checks) |
| Data | where the database and its daily backups are, *Back up now* |

The same values can be set from the shell, see
[Command line](command-line.md).

## Preset prompts

Prompts you type again and again — "go on", "run the tests and fix what
fails", "review this file: " — saved once, used in any conversation with
`Alt+1` … `Alt+9`.

- **Set up:** *Preset prompts* → *Add* / *Edit*: a **name** (shown in the
  bar), the **prompt** and **the “sent to the conversation” checkbox**. *Up* /
  *Down* set the order — the first is `Alt+1`. Up to 9. Saved at once.
- **Use:** press the key or click the preset in the bar.
  - `⏎` presets are **sent** at once.
  - `✎` presets are **put into the message box** (or Claude's input) for
    you to finish, e.g. add a file name.
- Some terminals send `Alt+digit` as a character (`§`, `£`, `•`…), which is
  also a letter of some keyboards. Where a character is typed — the
  [filter of the list](conversations.md) and Claude Code shown
  [in ccc's own frame](troubleshooting.md) — that character is typed and
  no preset is sent; in the list and in the message box it is the preset.

![Preset prompt editor](../../../docs/screenshots/prompt_preset.png)

## External editor

Long prompts are easier to write in a real editor. `Ctrl+E` in any text
box — the message box in Conversations, the task, routine, goal, review,
hooks and ask windows — opens its text in the editor chosen here.
ccc steps aside until you close the editor (also in tmux and over SSH);
what you saved comes back into the box — it isn't sent, you can still
change it. Closing without saving changes nothing.

*Editor* offers only editors installed on this machine (`nano`, `micro`,
`vim`, `nvim`, `emacs -nw`, `hx`, `kak`…), graphical ones (`code --wait`,
`gedit --wait`…) only when there's a display. *Auto* uses `$VISUAL` /
`$EDITOR`, else the first one found. The text goes through a file only
you can read in ccc's folder, deleted right after. `Ctrl+E` can be
changed like any key.

## Keyboard shortcuts

Every key in ccc can be changed: *Keyboard shortcuts* → *Edit
shortcuts…* opens a window listing every action with its key (changed
ones in yellow).

- **Change:** pick an action, then *Press the key* and press its new key
  (any key — Esc, Ctrl+P too), or type its name (`Ctrl+O`, `Alt+S`, `F5`,
  `+`) and *Set*. *Default* puts one back, *All defaults* all of them.
- **Checked first:** a key that collides is refused, and the window says
  why — it's never saved. A collision is:
  - another action on the same key where both work at once (e.g. two
    views, or a view and a key that works everywhere),
  - a key the terminal can't tell apart (Ctrl+I is Tab, Ctrl+M is Enter,
    Ctrl+H is Backspace), Ctrl+C, Ctrl+B (Claude Code's key) or
    Ctrl+Shift+C / V (copy / paste),
  - a key the lists and text fields need (arrows, Enter, Tab, Space,
    editing keys like Ctrl+A / E / K / U / W),
  - for keys that also work from the Claude Code pane (switch, close
    Claude, presets, Settings, screenshot, close ccc): one of Claude
    Code's keys (Ctrl+T, Ctrl+O, Ctrl+R, Alt+P, …), or a key without
    Ctrl / Alt (F-keys are fine) — it couldn't be typed into Claude
    Code any more.
- **Save** (`Ctrl+S`) and the new keys work right away — the menu, the
  buttons and `?` show them. This window saves on its own, independently
  of Settings' Save.
- **Export / Import:** type a folder (the export folder is prefilled) —
  *Export* writes `ccc-keys.json` there, *Import* reads it (or the file
  you name) and is checked the same way: one collision and nothing is
  imported. Copy the file to another machine to take your keys along.

The same from the shell: `ccc keys` (see [Command line](command-line.md)).
The other pages of this guide name the default keys.

## Telegram notifications

ccc messages you when a conversation **finished its queue**, **stopped on
an error**, **needs you** (paused at a limit, a tool approval waiting) or
**hit a usage limit** and later **continues**.

1. In Telegram, create a bot with [@BotFather](https://t.me/BotFather)
   (`/newbot`) and copy its token.
2. Send your bot any message, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy
   the number after `"chat":{"id":`.
3. Fill in both in Settings, press *Send test message*, then *Save*.

## Discord notifications

The same messages can go to a Discord channel — instead of Telegram or
as well.

1. In Discord: the channel's settings → *Integrations* → *Webhooks* →
   *New Webhook* → *Copy Webhook URL*.
2. Paste it in Settings, press *Send test message*, then *Save*.

Keep the URL private: anyone who has it can post to the channel.
Tokens and webhooks are stored in ccc's database, shown masked and never
logged.

## Which messages each service gets

Under each service in Settings (and in the app: *Settings → Notifications*)
*Choose messages…* opens a window with a tick for every kind of message.
Telegram and Discord have **their own choice**, so one can get everything
and the other only what needs you. Saved with *Save* in the app, at once
(`Ctrl+S`) in the terminal.

| Kind | What it tells | Default |
|---|---|---|
| Queue | a queue finished, or stopped on an error | on |
| Usage limits | waiting for the limit to reset, and continuing | on |
| Needs you | a tool to approve, a hook gate, an answer to a question | on |
| Results | a hook, a goal or a review ended | on |
| Updates | a new ccc version is available; an update that failed to install | on |
| Conversation started | a conversation starts working after 10+ quiet minutes | off |
| Routines | a routine started, or was skipped | off |
| Devices | a new device paired or signed out | on |
| Security | a wrong pairing code or token, a forbidden request | on |
| Health | a failed backup, a new warning in `ccc api doctor` | off |
| Daily summary | after 8:00, what ran in the last 24 hours | off |

A kind that was never set keeps its default, so nothing changes until you
tick or untick something.

## Secrets are masked

Whatever leaves ccc — every Telegram / Discord message and every exported
conversation (`e`) — has secrets replaced by `[redacted]` first: API keys
and tokens with a known shape (`sk-ant-…`, `ghp_…`, `AKIA…`, Slack, Stripe,
JWTs, private-key blocks…), passwords in URLs, `Bearer …` headers, and
values named like a secret (`DB_PASSWORD=…`, `"client_secret": …`). The
recognisable prefix stays, so `ANTHROPIC_API_KEY=sk-ant-[redacted]` still
tells you what was there. It's a safety net, not a guarantee: a secret with
no known shape and no telling name gets through. Screenshots (`Alt+S`) are
pictures of the screen and are not masked.

## Backups

The daemon backs up ccc's database every day and keeps the last 14
(`~/.local/share/ccc/backups/`). To restore one, see
[Troubleshooting](troubleshooting.md).

## Updating ccc

A new version is a **release on GitHub**, by the same rules as the Android
app: its tag is a version `X.Y.Z` (a leading `v` is fine), it is not a draft
or prerelease, and it has `ccc.tar.gz` attached (the release build makes it
from the tag, [see below](#releasing)). Versions are compared as numbers. A ccc
whose version isn't a number (a build made by hand, `0.0.0-dev`) uses the
newest tag its checkout contains; with none, it never asks.

Every 24 hours the daemon looks (one request to GitHub, no token, nothing is
changed) and, when there is a newer release, tells you:

- in ccc: a yellow line *⬆ Update* under the title, on every screen — `U`
  (or a click on it) opens the **Update** window with the release notes;
- on the phone: a banner in the Android app's list, with the same button
  ([Android app & API](android-api.md));
- in Telegram and Discord, once for each new version.

When ccc is updated another way (`pacman -Syu`, `apt upgrade`, `git pull`),
the offer is gone as soon as the new version runs, and the daemon looks again
right after its restart instead of waiting for the rest of the day.

*Update now* moves ccc to that release and restarts it (an interactive
conversation's Claude Code keeps running; ccc and the API are back in a
moment). It asks first and never runs by itself. How it moves depends on how
ccc is installed:

- **a git checkout** (`bin/install.sh`, the usual way): it fetches the
  release's tag and fast-forwards the checkout to it — not to whatever is
  newest on `main` — then runs `bin/install.sh` with the options ccc was
  installed with. It refuses — and says why — when the checkout is not on
  `main`, has uncommitted or unpushed changes, the release isn't a
  fast-forward of it, or a task is running;
- **the system package** (`.deb`, the Arch package or the RPM): the package manager
  updates it — `sudo apt update && sudo apt upgrade`, `sudo pacman -Syu`, `sudo dnf upgrade` / `sudo zypper update`.
  ccc only tells you there is a newer release; *Update now* explains this and
  changes nothing. The package manager restarts nothing, so ccc does it
  itself: within a minute of the upgrade the daemon and the API restart onto
  the new code (the daemon once no task runs), and the TUI as soon as you
  have left it alone for a minute with no window open and no text typed and
  not sent. The conversations keep running. Until then **↻ restart needed —
  click** under *daemon running* says the old code still runs; a click
  restarts the daemon and the API at once, and the TUI starts again on the new
  code in the same window (the phone has the same line and button; there the
  TUI follows within a minute and a half).
  The first upgrade *to* 0.2.3 or newer still needs one restart by hand:
  `systemctl --user restart ccc ccc-api` and, in ccc's tmux,
  `pkill -xf "/usr/lib/ccc/venv/bin/python -m ccc.cli tui"` (it is back a
  second later);
- **a tool from PyPI** (`uv tool install ccc-tui`, `pipx install ccc-tui`):
  the same tool installs the release's version from PyPI
  (`uv tool install --force ccc-tui==X.Y.Z`, or the same with `pipx`), then
  the services restart;
- **a package installed with pip** into a virtualenv of your own: it downloads the release's `ccc.tar.gz` and
  `pip install`s it into the environment ccc runs from. The download must
  match the checksum the release gives for it (`ccc.tar.gz.sha256`, else
  `SHA256SUMS`) — a file that doesn't match, or a release without a
  checksum, is not installed.

The install's output is in `~/.local/share/ccc/update.log`. ccc counts the
update as done only when the install has ended well: one that failed (or
never finished) is said in the Update window (which shows the outcome by
itself while it is open) and on the phone, told once to Telegram / Discord
(the *Updates* notifications), and the update stays there to be run again. The Android app is
updated separately, from the releases of its own repository
([Android app & API](android-api.md#updating-the-app)).

*Settings → Updates → Look for updates* turns the looking (and these
messages) off; the window shows what failed when GitHub can't be reached.

### Releasing

`ccc-android-release.sh 0.2.0` (or just pushing the tag
`0.2.0`, no `v`) runs `.github/workflows/release.yml`: it creates the release
(or keeps one made by hand), runs the tests, stamps the tag into
`ccc.__version__` and attaches `ccc.tar.gz`. An artifact already on a release is
never replaced.

The same run builds and tests the system package (`ccc_all.deb`, for the
Icenux APT repository) but does not attach it: the signing key stays on the
maintainer's machine (`~/.config/ccc-release/`, outside the repository). When the
run is green, `ccc-deb-sign-upload.sh 0.2.0` downloads the
package, signs `SHA256SUMS` and attaches `ccc_all.deb`, `SHA256SUMS` and
`SHA256SUMS.asc` to the release; Icenux takes the package from there.
