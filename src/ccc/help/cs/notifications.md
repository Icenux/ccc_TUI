# Notifikace

ccc si uchová každou notifikaci, kterou posílá — fronta skončila nebo se
zastavila na chybě, nástroj čeká na vaše schválení, limit využití, hotová
revize, nová verze — i když nemáte nastavený Telegram ani Discord.
Klávesou `I` je uvidíte: nejnovější nahoře, vybraná celá pod seznamem. Co
přišlo od posledního pohledu, má značku `●`; otevřením pohledu se označí
jako přečtené.

## Kde je uvidíte

- **V okně ccc** — vlastní okénko notifikace v pravém horním rohu, ať
  jste v ccc kdekoli. I přes SSH: ccc ho kreslí na své obrazovce. Po
  chvíli se samo zavře; kliknutím na něj otevřete tento pohled.
- **Na ploše** počítače, na kterém ccc běží — systémová notifikace
  (`notify-send`) s vlastním zvukem ccc. Ukazuje ji démon, takže přijde i
  se zavřeným oknem ccc. Bez plochy (na serveru) se nic nestane.
- **V terminálu, ze kterého jste přihlášeni přes SSH** — ccc požádá ten
  terminál o notifikaci na ploše (OSC 777) a terminál ji ukáže na *vašem*
  počítači. Umí to foot, kitty, WezTerm, Ghostty, Konsole i iTerm2; tmux
  ccc ji předá dál. Jen když je ccc v tom terminálu otevřené a jen přes
  SSH — terminál na stejném počítači dostane místo toho notifikaci na
  ploše výše.
- **Zvuk ccc na vašem počítači přes SSH** — spojením SSH, jakmile je
  nastavené (níže). Přehrává ho démon, takže zazní, kdykoli jste
  přihlášeni, i se zavřeným oknem ccc.

Každé z nich jde vypnout: `e` v pohledu Notifikace, nebo Nastavení
(`Ctrl+P`) → Notifikace → *Co a kde…*. Ve stejném okně vyberete, které
druhy zpráv ccc uchová (stejné druhy jako pro Telegram / Discord, každý
s vlastní volbou), přehrajete zvuk a pošlete zkušební notifikaci.

## Klávesy

| Klávesa | |
|---|---|
| `↑` `↓` | pohyb; vybraná notifikace je celá vidět pod seznamem |
| `Delete` | smazat notifikaci |
| `x` | smazat všechny notifikace (nejdřív se zeptá) |
| `e` | co ccc uchová a kde to ukáže |
| `Esc` | zpět |

ccc uchová nejnovějších 500.

## Zvuk

Teplý syntezátorový akord, který se otevře, a nad ním dvě vysoká
cinknutí — 1,5 sekundy, vlastní zvuk ccc: vytvořený v LMMS jen z jeho
syntezátorů, bez předvoleb a vzorků (`assets/sounds/notify.mmp` ve
zdrojích). [Aplikace pro Android](android-api.md) přehrává u svých
notifikací stejný zvuk.

### Na vašem počítači přes SSH

Terminál vlastní zvuk zahrát neumí, proto ho přenese ssh: váš počítač
po dobu přihlášení půjčí serveru svůj zvukový server (PipeWire nebo
PulseAudio) a ccc na něm zahraje svůj zvuk. Jednou, na **vašem
počítači**, v `~/.ssh/config`:

```
Host server
    RemoteForward /tmp/ccc-sound-%r-%l.sock /run/user/%i/pulse/native
```

`server` je název serveru, na kterém ccc běží; zbytek doplní ssh (`%r`
váš uživatel na serveru, `%l` název vašeho počítače, `%i` vaše ID
uživatele). Přihlaste se znovu — každá notifikace pak zahraje zvuk ccc na
vašem počítači. Dostane ho každý počítač, který je zrovna přihlášený.

- **Váš počítač:** Linux s PipeWire (`pipewire-pulse`, běžný případ) nebo
  PulseAudio — musí existovat `/run/user/<id>/pulse/native`.
- **Server:** `paplay` (v `libpulse` / `pulseaudio-utils`).
- Po skončení spojení může na serveru zůstat soubor socketu; ccc ho samo
  smaže, takže další přihlášení funguje. Rychlejší a čistší je
  `StreamLocalBindUnlink yes` v `/etc/ssh/sshd_config` serveru.
- Vyzkoušíte tlačítkem *Přehrát zvuk* v Nastavení → Notifikace → *Co a
  kde…*; vypnete tamtéž volbou *Zvuk přes SSH*.

## Na jiném počítači, bez otevřeného ccc

Notifikace v terminálu potřebuje ccc otevřené v tom terminálu. Chcete-li
mít každou notifikaci na svém počítači pořád, nechte ho je sledovat přes
SSH — nic z ccc tam nemusí být nainstalované, jen `jq` a `notify-send`:

```sh
#!/bin/sh
# ~/.local/bin/ccc-remote-notify — notifikace ccc ze „server“ na této ploše
server=server
sound="$HOME/.local/share/ccc-notify.wav"
[ -s "$sound" ] || ssh "$server" ccc notifications --sound > "$sound"
ssh "$server" ccc notifications --follow --json -n 0 | while IFS= read -r line; do
    notify-send --app-name=ccc -- "$(printf '%s' "$line" | jq -r .title)" "$(printf '%s' "$line" | jq -r .text)"
    pw-play "$sound" 2>/dev/null || paplay "$sound" 2>/dev/null
done
```

a nechte ho tam běžet jako službu `systemd --user`
(`~/.config/systemd/user/ccc-remote-notify.service`, pak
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

Přihlášení přes SSH musí fungovat bez hesla (klíčem).

## Na příkazové řádce

```sh
ccc notifications              # nejnovějších 20
ccc notifications -n 100       # nejnovějších 100
ccc notifications --follow     # … pak každou novou, jak přijde
ccc notifications --json       # jeden objekt JSON na řádek: id, at, category, title, text
ccc notifications --read       # označit všechny jako přečtené
ccc notifications --sound > ccc-notify.wav   # zvuk ccc
```
