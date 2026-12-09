# Notifications

ccc keeps every notification it sends — a queue finished or stopped on an
error, a tool waits for your approval, a usage limit, a finished review,
a new version — also when no Telegram or Discord is set up. Press `I` to
see them: the newest on top, the selected one in full below it. What came
since you last looked is marked `●`; opening the view marks it read.

## Where you see them

- **In ccc's window** — ccc's own notification window in the top right
  corner, wherever you are in ccc. Over SSH too: ccc draws it on its own
  screen. It closes by itself after a while; a click on it opens this
  view.
- **On the desktop** of the computer ccc runs on — a system notification
  (`notify-send`) with ccc's own sound. The daemon shows it, so it comes
  with ccc's window closed too. Without a desktop (a server) nothing
  happens.
- **In the terminal you are logged in from over SSH** — ccc asks that
  terminal for a desktop notification (OSC 777), and the terminal shows it
  on *your* computer. foot, kitty, WezTerm, Ghostty, Konsole and iTerm2 do;
  ccc's tmux hands it on. Only while ccc is open in that terminal, and only
  when it is over SSH — a terminal on the same computer gets the desktop
  notification above instead.
- **ccc's sound on your computer over SSH** — through the SSH connection,
  once it is set up (below). The daemon plays it, so it comes while you
  are logged in, with ccc's window closed too.

Each of them can be switched off: `e` in the Notifications view, or
Settings (`Ctrl+P`) → Notifications → *What and where…*. The same window
chooses which kinds of message ccc keeps (the same kinds as for Telegram /
Discord, each with its own choice), plays the sound and sends a test
notification.

## Keys

| Key | |
|---|---|
| `↑` `↓` | move; the selected notification is shown in full below |
| `Delete` | delete the notification |
| `x` | delete every notification (asks first) |
| `e` | what ccc keeps and where it shows it |
| `Esc` | back |

ccc keeps the newest 500.

## The sound

A warm synth chord that opens up, with two high pings on top — 1.5
seconds, ccc's own: made in LMMS from its synthesizers alone, no preset
and no sample (`assets/sounds/notify.mmp` in the source). The
[Android app](android-api.md) plays the same sound for its notifications.

### On your computer over SSH

A terminal can't play a sound of its own, so ssh brings it: your
computer lends its sound server (PipeWire or PulseAudio) to the server
for as long as you are logged in, and ccc plays its sound there. Once, on
**your computer**, in `~/.ssh/config`:

```
Host server
    RemoteForward /tmp/ccc-sound-%r-%l.sock /run/user/%i/pulse/native
```

`server` is how you call the server ccc runs on; ssh fills in the rest
(`%r` your user on the server, `%l` your computer's name, `%i` your user
id). Log in again — every notification then plays ccc's sound on your
computer. Several computers logged in at once each get it.

- **Your computer:** Linux with PipeWire (`pipewire-pulse`, the usual
  case) or PulseAudio — `/run/user/<id>/pulse/native` must exist.
- **The server:** `paplay` (in `libpulse` / `pulseaudio-utils`).
- When a connection ends, its socket file can stay behind on the server;
  ccc removes it itself, so the next login works. Faster and cleaner is
  `StreamLocalBindUnlink yes` in the server's `/etc/ssh/sshd_config`.
- Test it with *Play the sound* in Settings → Notifications → *What and
  where…*; switch it off there with *Sound over SSH*.

## On another computer, without ccc open

The terminal notification needs ccc open in that terminal. To get every
notification on your own computer all the time, let it follow them over
SSH — nothing of ccc needs to be installed there, only `jq` and
`notify-send`:

```sh
#!/bin/sh
# ~/.local/bin/ccc-remote-notify — ccc's notifications from "server" on this desktop
server=server
sound="$HOME/.local/share/ccc-notify.wav"
[ -s "$sound" ] || ssh "$server" ccc notifications --sound > "$sound"
ssh "$server" ccc notifications --follow --json -n 0 | while IFS= read -r line; do
    notify-send --app-name=ccc -- "$(printf '%s' "$line" | jq -r .title)" "$(printf '%s' "$line" | jq -r .text)"
    pw-play "$sound" 2>/dev/null || paplay "$sound" 2>/dev/null
done
```

and keep it running as a `systemd --user` service there
(`~/.config/systemd/user/ccc-remote-notify.service`, then
`systemctl --user enable --now ccc-remote-notify`):

```ini
[Unit]
Description=ccc notifications from the server

[Service]
ExecStart=%h/.local/bin/ccc-remote-notify
Restart=always
RestartSec=30

[Install]
WantedBy=default.target
```

The SSH login must work without a password (a key).

## On the command line

```sh
ccc notifications              # the newest 20
ccc notifications -n 100       # the newest 100
ccc notifications --follow     # … then every new one as it comes
ccc notifications --json       # one JSON object per line: id, at, category, title, text
ccc notifications --read       # mark them all read
ccc notifications --sound > ccc-notify.wav   # ccc's sound
```
