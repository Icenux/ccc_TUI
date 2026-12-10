# Příkazová řádka

Všechno, co ccc umí, je dostupné z TUI; pár věcí jde i z shellu — třeba
ve skriptech nebo přes SSH. Příkazy jsou ve virtualenvu checkoutu
(`~/ccc/.venv/bin/`); přidej si ho do `PATH`, nebo je volej celou cestou.
Výpisy příkazů jsou v jazyce ccc. Zkratky změněné přes `ccc keys` se do
běžícího ccc dostanou po jeho restartu (`systemctl --user restart
ccc-tui`); změněné v Nastavení platí hned.

| Příkaz | |
|---|---|
| `ccc` | otevře ccc |
| `ccc add <složka> "<prompt>"` | zařadí prompt do konverzace té složky (běží na pozadí) |
| `ccc backup` | hned zazálohuje databázi |
| `ccc setup [--no-tui] [--api] [--no-start] [--no-systemd]` | zaregistruje ccc pro tebe: služby `systemd --user` (daemon, stále běžící okno, s `--api` i [API](android-api.md)) a položku v menu; nejdřív zkontroluje tmux, Claude Code a systemd |
| `ccc setup --remove` | služby a položku v menu zase odebere (konverzace a nastavení zůstanou) |
| `ccc statusline [--then PŘÍKAZ]` | [stavový řádek](#stavovy-radek) Claude Code: řekne ccc, jak je zaplněný kontext konverzace |
| `ccc archive-analytics` | hned zapíše skončené měsíce do [měsíčního archivu analytiky](analytics.md) |
| `ccc config analytics-folder [CESTA\|off]` | ukáže / nastaví / vypne složku měsíčního archivu |
| `ccc config continue-text ["…"]` | ukáže / nastaví zprávu pro pokračování posílanou po limitu využití |
| `ccc config usage-reserve [N\|off]` | ukáže / nastaví [rezervu využití](limits.md) |
| `ccc config language [auto\|en\|cs]` | ukáže / nastaví jazyk ccc (auto = podle systému) |
| `ccc config telegram-token [TOKEN]` | ukáže (zamaskovaný) / nastaví token Telegram bota |
| `ccc config telegram-chat [ID]` | ukáže / nastaví ID Telegram chatu |
| `ccc config telegram-test` | pošle testovací zprávu na Telegram |
| `ccc config discord-webhook [URL\|off]` | ukáže (zamaskovaný) / nastaví / odebere webhook Discordu |
| `ccc config discord-test` | pošle testovací zprávu na Discord |
| `ccc config tile-history [N\|off]` / `tile-resume-skip [SEZNAM\|default]` | shellová dlaždice po restartu: uchovaná obrazovka / programy, které se znovu nenabízejí ([Board](board.md)) |
| `ccc config agent-hint [on\|off]` / `agent-depth [N]` / `agent-per-hour [N]` | [agenti řídí ccc](agent-cli.md): říct o tom konverzacím / do jaké hloubky a kolik konverzací za hodinu smějí agenti založit |
| `ccc notifications [--follow] [--json]` | [notifikace](notifications.md) ccc: nejnovějších 20 (`-n N`), pak každá nová, jak přijde; `--sound` zapíše zvuk ccc (WAV) na standardní výstup |
| `ccc connect SERVER [-- VOLBY SSH]` | na vašem počítači: přihlásí se na server a otevře tam ccc, se [zvukem notifikací](notifications.md) ccc na vašem počítači |
| `ccc keys list` | všechny [klávesové zkratky](settings.md#klávesové-zkratky): id akce, klávesa (`*` = změněná), co dělá |
| `ccc keys check KLÁVESA [AKCE]` | je klávesa volná? (kdo ji má, nebo proč nejde použít); s id akce: volná pro tu akci — při kolizi návratový kód 1 |
| `ccc keys set AKCE KLÁVESA` | dá akci novou klávesu — při kolizi odmítne (návratový kód 1) |
| `ccc keys reset [AKCE]` | zpět na výchozí klávesu (jedna akce, nebo všechny) |
| `ccc keys export SLOŽKA` | zapíše zkratky do `SLOŽKA/ccc-keys.json` |
| `ccc keys import CESTA` | použije zkratky ze souboru `ccc-keys.json` (nebo ze složky s ním) — při kolizi nenaimportuje nic |
| `ccc routine list` | všechny [routiny](routines.md): id, zapnuto / vypnuto, konverzace, plán, další běh |
| `ccc routine add KONVERZACE "PROMPT" --daily 18:00` | přidá konverzaci (id nebo název) routinu; plán je jedno z `--every 30m` / `2h`, `--hourly`, `--daily [HH:MM]`, `--weekdays [HH:MM]`, `--on "po 08:00"`, `--cron "0 22 * * *"`; `--fresh` = při každém běhu nová konverzace, `--name` = název |
| `ccc routine run ROUTINA` | spustí ji hned (id nebo název) |
| `ccc routine on ROUTINA` / `off ROUTINA` | zapne / vypne ji |
| `ccc routine remove ROUTINA` | smaže ji |
| `ccc review start KONVERZACE ["co zkontrolovat"]` | požádá o [recenzi](review.md) (daemon ji spustí, až konverzace nic nedělá); `--until-pass [--rounds N]` = poslat nálezy zpět a recenzovat znovu; `--wait` = počkat na verdikt, návratový kód 0 PASS (nebo nic nového), 3 FAIL, 4 PARTIAL, 1 chyba |
| `ccc review list [KONVERZACE]` | recenze od nejnovější: id, čas, verdikt, co se recenzovalo |
| `ccc review show RECENZE` | zpráva recenze |
| `ccc review stop KONVERZACE` | zastaví její recenzi (smyčku) |
| `ccc goal start KONVERZACE "CÍL"` | spustí [smyčku k cíli](goal.md); `--check "pytest -q"` = spustit po každém kole, `--rounds N` = nejvýš N kol, `--wait` = počkat do konce, návratový kód 0, když je cíl splněný |
| `ccc goal list [KONVERZACE]` | cíle od nejnovějšího: id, začátek, kolo, stav |
| `ccc goal stop KONVERZACE` | zastaví její smyčku k cíli |
| `ccc hooks templates` | šablony [hooků](hooks.md) a jejich kroky |
| `ccc hooks start KONVERZACE ŠABLONA "ÚKOL"` | spustí hook; `--check "pytest -q"`, `--rounds N`, `--wait` = počkat do konce (návratový kód 0, když prošlo) |
| `ccc hooks list [KONVERZACE]` / `show BĚH` | běhy od nejnovějšího / kroky běhu a co který agent řekl |
| `ccc hooks approve KONVERZACE` / `reject KONVERZACE` | odpoví na krok, na kterém běh čeká (`--note "…"` pro další krok) |
| `ccc hooks stop KONVERZACE` | zastaví její hook |
| `ccc hooks import SOUBOR` / `export ŠABLONA SLOŽKA` / `delete ŠABLONA` | vlastní šablony jako JSON |
| `ccc workflow import SOUBOR [--yes] [--replace]` / `export NÁZEV SLOŽKA` / `delete NÁZEV` | tvá [workflow](workflow.md) jako JSON; import ukáže všechno, co dělá, a uloží ho až s `--yes` |
| `ccc workflow install URL[#REF] [--path SLOŽKA] [--yes] [--replace]` / `update NÁZEV [--yes]` | [workflow z repozitáře git](workflow.md#sdílení-workflow-git): nejdřív všechno ukáže, nainstaluje je vypnutá, pamatuje si, odkud jsou; `update` ukáže změnu jako diff |
| `ccc workflow list` / `show NÁZEV` | workflow (zapnuto/vypnuto, spouštěče, další a poslední běh) / všechno, co jedno dělá, uzel po uzlu |
| `ccc workflow run NÁZEV [-i NÁZEV=HODNOTA]…` | spustí ho; `--wait` = počkat do konce (návratový kód 0, když prošlo), `--now` = spustit tady místo v daemonu |
| `ccc workflow runs [NÁZEV]` / `log BĚH` / `stop BĚH` | běhy od nejnovějšího / co který uzel dostal a vrátil / zastavit běh |
| `ccc workflow new "CO DĚLÁ" [--yes]` / `change NÁZEV "CO ZMĚNIT" [--yes]` | Claude napíše workflow / změní ho podle tvých slov; nejdřív ho ukáže, s `--yes` uloží |
| `ccc workflow explain BĚH [--node UZEL] [--apply]` | Claude vysvětlí, proč běh selhal; `--apply` uloží opravu, kterou navrhne |
| `ccc workflow enable NÁZEV` / `disable NÁZEV` | zapne / vypne jeho plán a události |
| `ccc workflow webhook NÁZEV [--new]` | adresa jeho webhooku; `--new` (nebo napoprvé) vytvoří token, ukáže se jen tehdy |
| `ccc workflow approve BĚH` / `reject BĚH` | odpoví na schválení, na kterém běh čeká (`--note "…"`, `--node UZEL`) |
| `ccc workflow secrets list` / `set NÁZEV` / `remove NÁZEV` | tajemství pro `{{secrets.NAZEV}}` (na hodnotu se zeptá nebo ji přečte ze standardního vstupu; nikdy se neukáže) |
| `ccc conversation list` / `state` / `send` / `wait` / `read` / `new` | konverzace z shellu, i pro [agenty](agent-cli.md): poslat prompt a počkat na odpověď, založit konverzaci |
| `ccc conversation account ID NÁZEV [--wait]` | přesunout konverzaci na jiný účet Claude i s celou historií (`default`: účet, se kterým bylo ccc spuštěno) — viz [Limity využití](limits.md#přesun-na-jiný-účet); ne pro agenty |
| `ccc conversation auto-switch ID on\|off\|default` / `ccc profile auto-switch [on\|off]` | smí ccc konverzaci (všechny konverzace) při vyčerpání limitu samo přesunout na jiný účet; `default`: podle Nastavení |
| `ccc tile list` / `new` / `run` / `read` / `wait-output` / `wait` / `resume` / `dismiss` | dlaždice [boardu](board.md) z shellu: spustit příkaz ve shellové dlaždici a počkat na jeho výstup |
| `ccc integration install` / `uninstall` / `status claude [--account NÁZEV\|--all]` | hooky Claude Code, které shellové dlaždici [boardu](board.md#přesněji-hooky-claude-code-volitelné) přesně řeknou, co v ní Claude Code dělá (volitelné) |
| `ccc agent-guide` | návod pro agenta: [Agenti řídí ccc](agent-cli.md) |
| `ccc api serve [--port N]` | spustí [API pro aplikaci pro Android](android-api.md) (normálně ho spouští `ccc-api.service`) |
| `ccc api token [--new]` | vytvoří token, kterým se aplikace přihlásí (ukáže se jen tehdy); `--new` = nový, všechna zařízení se odhlásí |
| `ccc api pair [--server URL] [--image [SOUBOR]]` | ukáže QR kód, kterým se aplikace přihlásí (platí 5 minut, jednou); `--image` ho uloží jako obrázek, když se kód z terminálu nečte |
| `ccc api devices` / `ccc api revoke ID` | vypíše přihlášená zařízení (`--all`: i odhlášená, historie) / jedno odhlásí |
| `ccc-daemon` | samotný daemon (normálně ho spouští `ccc.service`) |

## Stavový řádek

`ccc statusline` způsobí, že Claude Code řekne ccc, jak je zaplněné kontextové
okno interaktivní konverzace — skutečná hodnota, ne odhad. [Appka](android-api.md)
ji ukáže u konverzace. Nejjednodušeji: *Nastavení → Účty → Napojit stavový řádek*
(pro každý účet zvlášť). Nebo ho dej do `~/.claude/settings.json` sám:

```json
"statusLine": {"type": "command", "command": "ccc statusline"}
```

Claude Code musí `ccc` najít: po instalaci přes `bin/install.sh` není v
`PATH`, takže napiš plnou cestu (`<složka ccc>/.venv/bin/ccc statusline`,
složka, ze které běžel `bin/install.sh`) — jinak stavový řádek mlčí a ccc se hodnotu nikdy
nedozví. Tlačítko v Nastavení plnou cestu zapíše samo.

Máš už vlastní stavový řádek? Předej ho dál, dostane stejný vstup a Claude Code
ukáže to, co vypíše:

```json
"statusLine": {"type": "command", "command": "ccc statusline --then '~/.claude/muj-radek.sh'"}
```

Stavový řádek spouští jen interaktivní Claude Code (ne `claude -p`) a hodnota je
tak čerstvá, jak často ji Claude Code obnovuje.
