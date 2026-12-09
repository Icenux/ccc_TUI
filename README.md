<p align="center"><img src="https://raw.githubusercontent.com/Icenux/ccc_TUI/main/src/ccc/icons/ccc-256.png" alt="ccc logo" width="128"></p>

# ccc

**A terminal home for your Claude Code work that keeps going without you.**
Start conversations in any project, queue up tasks, and let a background
daemon work through them — it waits out usage limits and carries on by
itself, asks you (in the TUI, on Telegram or Discord) when Claude needs approval,
commits each finished task, and lets you continue a conversation from your
phone via Remote Control.

![Conversations](docs/screenshots/conversations.png)

<table>
<tr>
<td><img src="docs/screenshots/new_conversation.png" alt="New conversation dialog"></td>
<td><img src="docs/screenshots/tasks.png" alt="Task queue editor"></td>
</tr>
<tr>
<td align="center">Start a conversation: directory + Claude Code options</td>
<td align="center">Task queue: reorder, schedule, pause</td>
</tr>
<tr>
<td><img src="docs/screenshots/approval.png" alt="Tool approval"></td>
<td><img src="docs/screenshots/dashboard.png" alt="Dashboard"></td>
</tr>
<tr>
<td align="center">Approve a tool call Claude is waiting on</td>
<td align="center">Dashboard: what is running, waiting, blocked</td>
</tr>
<tr>
<td><img src="docs/screenshots/settings.png" alt="Settings"></td>
<td><img src="docs/screenshots/analytics.png" alt="Analytics"></td>
</tr>
<tr>
<td align="center">Settings: language, Telegram, Discord, queues, presets, backup</td>
<td align="center">Analytics: account usage and token history</td>
</tr>
<tr>
<td><img src="docs/screenshots/sessions.png" alt="Live sessions"></td>
<td><img src="docs/screenshots/queue_detail.png" alt="Queue detail"></td>
</tr>
<tr>
<td align="center">Live sessions: every Claude Code session on the machine</td>
<td align="center">Queue detail: status, delivery and last error</td>
</tr>
<tr>
<td><img src="docs/screenshots/notes.png" alt="Notes"></td>
<td><img src="docs/screenshots/subagents.png" alt="Subagents"></td>
</tr>
<tr>
<td align="center">Notes: Markdown files, shared with the Android app</td>
<td align="center">Subagents: what each one did, when and with what result</td>
</tr>
<tr>
<td><img src="docs/screenshots/add_prompt.png" alt="Add prompt"></td>
<td><img src="docs/screenshots/help.png" alt="Help"></td>
</tr>
<tr>
<td align="center">Add a prompt to any project</td>
<td align="center"><code>?</code> opens the guide on the screen you're on</td>
</tr>
</table>

## What it does

- **Conversations** — pick a directory, tick Claude Code options (model,
  effort, permission mode, resume / continue / fork / from PR), then work
  with the real Claude Code right beside ccc's menu; it keeps running when
  you close ccc.
- **Task queue** — queue many prompts per conversation; they run one after
  another in the same session. Reorder, edit, schedule (`23:00`, a date, or
  "after the next usage reset"), pause.
- **Usage limits** — reads your real Claude usage; waits for the reset and
  continues by itself (or pauses for you), sends "continue" instead of
  repeating an interrupted prompt; optional reserve so automation never
  eats your whole limit.
- **Remote Control** — conversations can run as a live
  `claude --remote-control` session you can also drive from the Claude
  mobile app / claude.ai.
- **Approvals** — restricted conversations (*Accept edits*, *Plan
  only*) ask you in the TUI instead of silently failing.
- **Notifications** (`I`) — ccc keeps every one and shows it in its window, on the
  desktop with its own sound, and in the terminal you are logged in from over SSH.
- **Telegram / Discord** — notifications when a queue finishes, needs you, fails or
  hits a limit, a device is paired or signed out…; you choose which kinds each service gets.
- **Git** — each successful task is committed (in *Skip all permission
  checks* conversations), with a diff viewer.
- **Live sessions** — see every Claude Code session running on the machine
  and send a prompt into one of them once it's idle.
- **Notes** (`n`) — your own Markdown notes, plain `.md` files in ccc's
  folder: write them in your editor, search them, and read and edit them in
  the Android app too (a note changed on both sides is never overwritten).
- **Subagents** (`b` in a conversation) — what Claude's subagents did: a
  tree over a timeline, each run's prompt, steps, result, time and tokens.
- **Analytics** — the account's real 5-hour / weekly usage; tokens per
  calendar month by day, model and conversation, history kept for good —
  also as [monthly archive of Markdown notes for Obsidian](src/ccc/help/analytics.md) with
  a calendar and charts.
- **Preset prompts** — prompts you use often, on `Alt+1` … `Alt+9` in any
  conversation: each one is either sent right away or put into the message
  box for you to finish.
- **Settings** (`Ctrl+P`) — language, Telegram, Discord, continue text, usage
  reserve, preset prompts, launch presets and database backup in one
  window.
- **Routines** (`o`) — prompts queued on a schedule (every N minutes, daily,
  on weekdays, weekly, cron), into their conversation or a new one every
  run; the daemon runs them with ccc closed too, catches up a missed run once.
- **Reviews** (`v`) — a fresh-context reviewer checks what a conversation
  changed and says PASS / FAIL / PARTIAL; once, or until it passes (the
  findings go back as a task); `ccc review --wait` for CI.
- **Goal loop** (`G`) — say once what done looks like; the conversation
  works in rounds (task → your check command → fresh review) until the
  reviewer says it's met, switching to stronger models when it stalls.
- **Hooks** (`w`) — a chain of agents on one task: planner, your
  approval, the build, a check, reviewers in parallel and an arbiter, with
  bounded rounds back to the build; your own templates as JSON.
- **Workflow** (`ccc workflow`) — your own automations: a graph of nodes
  (Claude or another agent, shell, HTTP, if / merge, notify, approval,
  a conversation's task, another workflow, wait) that the daemon runs on
  demand, on a schedule or on an event (webhook, new issue or PR, a changed
  file, an ended task or run, or something ccc itself did: a new worktree,
  an approval that waits, a usage limit, a failed task, a shell tile's agent
  …), in parallel where it can, with retries, timeouts and secrets kept
  apart; a graph and editor in the Workflow tab (`W`), and Claude writes,
  changes and fixes workflows from your words. Shared workflows install
  from a git repository (`ccc workflow install URL`: shown first,
  installed off, updated with a diff).
- **Board** (`B` in Conversations) — several conversations and shells side
  by side, each the real Claude Code / shell in its own tile; named boards
  as tabs that keep running in the background, five layouts and a layout
  mode (`Alt+B`) to resize and swap tiles; Claude Code started by hand in a
  shell tile shows in its title whether it works, needs you or is done
  (sharper with Claude Code's hooks: `ccc integration install claude`);
  after a restart a shell tile offers to run again what ran in it (Claude
  Code via `--resume`, or the last command), and can show its old screen.
  With the mouse: drag a border between tiles, `Alt` + drag a tile onto
  another to swap them, the right button on a tile's title for its menu.
- **Agents driving ccc** (`ccc conversation`, `ccc tile`) — an agent (or a
  script) sends another conversation a task and waits for its answer,
  starts a conversation for a reviewer, runs the tests in a shell tile and
  waits for their output; `--json` and exit codes for scripts. A
  conversation an agent starts never has more permissions than the agent,
  and how deep and how many an hour is limited.
- **Your own keyboard shortcuts** — every key can be changed (Settings or
  `ccc keys`), each new one is checked for collisions with ccc, Claude
  Code and the terminal first; export / import them as `ccc-keys.json`.
- **The mouse as well as the keys** — the right button on any list gives a
  menu of what can be done there with each item's key (your own keys
  included), a double click opens, a click on a key in a hint presses it.
- Search across conversations, Markdown export, archive/delete, daily
  database backups, and a built-in guide: `?` on any screen.

## Requirements

- Linux with `systemd --user` (for the always-on daemon; without it you can
  still run `ccc-daemon` yourself)
- Python **3.12+**
- [Claude Code](https://code.claude.com/docs) CLI
  (`claude`), installed and logged in (`claude` once, then `/login`) —
  ccc uses your normal Claude subscription login, no API key
- `tmux` (the always-on TUI and Remote Control conversations use it)
- `git` (optional — for auto-commit)

## Installation

One line, on any Linux with `systemd --user`:

```bash
curl -fsSL https://icenux.github.io/icenux/ccc/install.sh | sh
```

It looks at your system and installs ccc the way that fits it: the Icenux APT repository on Debian 13+ / Ubuntu
24.04+, the Icenux pacman repository on Arch, the Icenux RPM repository on Fedora and openSUSE, and
`uv tool install ccc-tui` from PyPI anywhere else (with `--uv` everywhere), then turns on ccc's services. It
first says what it will do and asks before each step that needs `sudo` (`--yes` doesn't ask, `--dry-run` only
shows it). The script is [packaging/install.sh](packaging/install.sh); every release lists its SHA-256 in the
signed `SHA256SUMS`, and the Icenux pages publish it only when it matches. The ways it uses, by hand:

### From PyPI (any distribution)

ccc is on PyPI as `ccc-tui` (the commands are still `ccc` and `ccc-daemon`). Install it as a tool
with [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/), then let it register itself:

```bash
uv tool install ccc-tui        # or: pipx install ccc-tui
ccc setup                      # systemd --user services, a menu entry; checks for tmux and Claude Code
```

`ccc setup` writes `ccc.service` (the daemon) and `ccc-tui.service` (the TUI, kept alive in its own tmux
session) into `~/.config/systemd/user`, enables and starts them and adds a "ccc" entry with the logo to
your application menu; `--api` adds the [API for the Android app](src/ccc/help/android-api.md),
`--no-tui`, `--no-start` and `--no-systemd` leave parts out. ccc updates itself the same way it was
installed (`uv tool install` / `pipx install` of the new version, from its Update window). To remove it:
`ccc setup --remove`, then `uv tool uninstall ccc-tui` (or `pipx uninstall ccc-tui`).

### As a system package (Debian / Ubuntu)

Add the [Icenux](https://github.com/Icenux/icenux) repository — the shared APT repository of
my applications — and install ccc from it:

```bash
sudo curl -fsSL https://icenux.github.io/icenux/icenux.asc -o /usr/share/keyrings/icenux.asc
echo 'deb [signed-by=/usr/share/keyrings/icenux.asc] https://icenux.github.io/icenux/apt ./' \
  | sudo tee /etc/apt/sources.list.d/icenux.list
sudo apt update && sudo apt install ccc
systemctl --user enable --now ccc ccc-tui   # as your user, once
loginctl enable-linger "$USER"              # keep them running after you log out
```

(Or install `ccc_all.deb` from the [latest release](https://github.com/Icenux/ccc_TUI/releases/latest)
with `sudo apt install ./ccc_all.deb` — the package adds the Icenux repository itself.)

The package puts ccc in `/usr/lib/ccc` (`ccc` and `ccc-daemon` in `/usr/bin`) and ships the
`systemd --user` units and the application-menu entry. Later versions arrive with
`sudo apt update && sudo apt upgrade`; ccc restarts onto the new version by itself. It works with the
system's Python 3.12 or newer (Ubuntu 24.04+, Debian 13+): the package builds its virtualenv at install time and
downloads the Python dependencies from PyPI, so `apt install` needs network access, and it rebuilds the virtualenv
itself after a Python upgrade. It needs `tmux`; your data in `~/.local/share/ccc/` is not touched. To remove it:
`sudo apt remove ccc`.

### As a system package (Fedora / openSUSE)

The RPM comes from the same Icenux repository. Save this as `/etc/yum.repos.d/icenux.repo`
(openSUSE: `/etc/zypp/repos.d/icenux.repo`):

```ini
[icenux]
name=Icenux
baseurl=https://icenux.github.io/icenux/rpm
type=rpm-md
enabled=1
gpgcheck=1
repo_gpgcheck=1
gpgkey=https://icenux.github.io/icenux/icenux.asc https://raw.githubusercontent.com/Icenux/ccc_TUI/main/packaging/signing-key.asc
```

then:

```bash
sudo dnf install ccc                        # openSUSE: sudo zypper install ccc
systemctl --user enable --now ccc ccc-tui   # as your user, once
```

(Or install `ccc-X.Y.Z-1.noarch.rpm` from the [latest release](https://github.com/Icenux/ccc_TUI/releases/latest)
with `sudo dnf install ./ccc-*.noarch.rpm`: the package adds the Icenux repository itself.)
The package carries ccc and all its Python libraries, so installing it needs nothing from PyPI. It builds
its virtualenv for the system's `python3` (3.12 or newer), and builds it again after a Python upgrade. Later versions
arrive with `sudo dnf upgrade` / `sudo zypper update`. To remove it: `sudo dnf remove ccc`.

### Arch Linux

From the Icenux pacman repository (add it to `/etc/pacman.conf` as the
[Icenux README](https://github.com/Icenux/icenux) says) with `sudo pacman -S ccc`, or from the AUR without
it: `ccc-tui` (e.g. `yay -S ccc-tui`). Both build their virtualenv on the machine, against the system's
`python-textual` and `python-pyte`, and again after a Python upgrade (a pacman hook).
Then, as your user, once: `systemctl --user enable --now ccc ccc-tui`.

### From a git checkout (for development)

```bash
git clone https://github.com/Icenux/ccc_TUI.git ~/ccc
cd ~/ccc
bin/install.sh
```

`bin/install.sh` creates a virtualenv in the checkout, installs ccc into
it and runs `ccc setup`: it writes two `systemd --user` units for this
location — `ccc.service` (the daemon that runs your tasks) and
`ccc-tui.service` (the TUI, kept alive in its own tmux session) — and
enables and starts them, and adds a "ccc" entry with the logo to your
application menu. It first checks for what ccc needs (tmux, Claude Code,
systemd --user) and says how to install what's missing. Options:
`--no-tui` (daemon only), `--api` (also the [API for the Android
app](src/ccc/help/android-api.md)), `--no-start`, `--no-systemd` (just the
virtualenv and the menu entry). `ccc setup` does the same for a ccc installed
any other way (in a virtualenv of your own); started without the services,
`ccc` offers it once.

So the services keep running after you log out or close SSH, enable
lingering once:

```bash
loginctl enable-linger "$USER"
```

Check that everything runs:

```bash
systemctl --user status ccc ccc-tui
journalctl --user -u ccc -f        # daemon log
```

## First steps

1. **Open ccc:** `ccc` in any terminal, local or over SSH. There's only
   ever one ccc — every terminal shows the same screen; `Ctrl+Q` closes it
   there and it keeps running. The sidebar warns only if the daemon is *not running*.
2. **Start a conversation:** press `N`, choose a project folder, tick the
   options you want, *Start*. Claude Code opens beside ccc's menu.
3. **Queue more work:** press `t` and add tasks — they run one after
   another, also while ccc is closed.

Press `?` on any screen for the guide.

## Help

The guide inside ccc (`?`) is also here on GitHub, with screenshots
([česky](src/ccc/help/cs/README.md) — ccc speaks Czech too: Settings →
Language):

- [Getting started](src/ccc/help/getting-started.md)
- [Dashboard](src/ccc/help/dashboard.md)
- [Conversations](src/ccc/help/conversations.md)
- [Board](src/ccc/help/board.md) — several conversations and shells side by side
- [Starting a conversation](src/ccc/help/new-conversation.md)
- [Task queue](src/ccc/help/tasks.md)
- [Notes](src/ccc/help/notes.md)
- [Routines](src/ccc/help/routines.md)
- [Agents](src/ccc/help/agents.md)
- [Reviews](src/ccc/help/review.md)
- [Goal loop](src/ccc/help/goal.md)
- [Hooks](src/ccc/help/hooks.md)
- [Workflow](src/ccc/help/workflow.md)
- [Archive](src/ccc/help/archive.md)
- [Usage limits & blocked queues](src/ccc/help/limits.md)
- [Approving tool calls](src/ccc/help/approvals.md)
- [Remote control (phone)](src/ccc/help/remote-control.md)
- [Android app & API](src/ccc/help/android-api.md) — the app itself: [ccc_android](https://github.com/Icenux/ccc_android)
- [Live sessions](src/ccc/help/live-sessions.md)
- [Analytics](src/ccc/help/analytics.md)
- [Settings & notifications](src/ccc/help/settings.md)
- [Notifications in ccc, on the desktop and over SSH](src/ccc/help/notifications.md)
- [Git: auto-commit](src/ccc/help/git.md)
- [Command line](src/ccc/help/command-line.md)
- [Agents driving ccc](src/ccc/help/agent-cli.md)
- [Troubleshooting & how it works](src/ccc/help/troubleshooting.md)
- [Mouse](src/ccc/help/mouse.md)
- [Keyboard shortcuts](src/ccc/help/keys.md)

## Updating

The system package updates with `sudo apt update && sudo apt upgrade` (the RPM: `sudo dnf upgrade` /
`sudo zypper update`). From PyPI:
`uv tool upgrade ccc-tui` (or `pipx upgrade ccc-tui`), then `systemctl --user restart ccc ccc-tui`. A checkout:

```bash
cd ~/ccc && git pull && bin/install.sh
```

Or from ccc itself: it looks for a newer release on GitHub (tag `X.Y.Z` with
`ccc.tar.gz`), shows its notes (`U`) and updates on a yes — see
[Settings & notifications](src/ccc/help/settings.md#updating-ccc).

Your data (`~/.local/share/ccc/`: history, settings, backups) is kept.

## Uninstalling

The system package: `systemctl --user disable --now ccc ccc-tui`, then `sudo apt remove ccc`.
A checkout:

```bash
~/ccc/.venv/bin/ccc setup --remove   # the services and the menu entry
rm -rf ~/ccc                    # the checkout
rm -rf ~/.local/share/ccc       # history, settings, backups (optional)
```

## Tests

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest -q
```

The guide lives in `src/ccc/help/` (one Markdown file per topic). After
changing the list of topics or a key, `.venv/bin/python -m ccc.help`
rewrites its generated pages (`README.md`, `keys.md`); a test checks
they're current.

README screenshots are rendered from made-up demo data, never from real
conversations.
