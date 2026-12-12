# Aplikace pro Android a API

ccc má aplikaci pro Android (vlastní repozitář
[ccc_android](https://github.com/Icenux/ccc_android) — jak ji nainstalovat
a ověřit stažení: její README).
S ccc mluví přes malé HTTP API: konverzace a jejich zprávy, odeslání
zprávy, schvalování nástrojů, nová konverzace, limity využití — a proud
změn, takže telefon novou odpověď nebo žádost o schválení uvidí hned.

API stejně jako TUI jen čte a zapisuje databázi ccc; práci dělá daemon.
Je dostupné jen z tvé sítě [Tailscale](https://tailscale.com) a každý
požadavek potřebuje token.

## Zapnutí

1. Nainstaluj jeho službu: `ccc setup --api` (v checkoutu `bin/install.sh --api`; s ostatními volbami,
   které používáš). API pak běží jako `ccc-api.service` a poslouchá na
   `127.0.0.1:8737` — jen na tomto počítači. Dokud je služba zapnutá
   (enabled), daemon ji udržuje běžící: když spadne (nenastartovala po
   spuštění počítače, byla zabita), do půl minuty ji spustí znovu. API
   natrvalo vypneš: `systemctl --user disable --now ccc-api.service`.
2. Vystav ho do tailnetu s HTTPS: `tailscale serve --bg 8737`. Pak je na
   `https://<počítač>.<tailnet>.ts.net/api/v1/` — adresu vypíše
   `tailscale serve status`. Proxy běží na tomto počítači, proto ccc
   bere adresu telefonu pro *Zařízení* z její hlavičky `X-Forwarded-For`
   (a jen ze spojení z loopbacku).
3. `ccc api token` vytvoří token, kterým se aplikace přihlásí, a vypíše
   ho — **jen tentokrát**: ccc si drží jen jeho otisk (SHA-256), takže ho
   z databáze nikdo nepřečte. Je token pryč, nebo se ztratil telefon?
   `ccc api token --new` vytvoří nový; všechna dosavadní zařízení se
   odhlásí hned, i otevřená spojení. Každé zařízení má vlastní token a dá
   se odhlásit samo: `ccc api devices` je vypíše, `ccc api revoke ID`
   odhlásí jedno. Odhlášení řádek nemaže: zůstane jako historie jen ke
   čtení (`ccc api devices --all`) s údajem, kdy a jak bylo zařízení
   odhlášeno — v aplikaci, na počítači, novým tokenem, nebo proto, že zmizelo: zařízení neviděné 30 dní
   se bere za odinstalované (odinstalace serveru nic neřekne) — a jeho token
   přestane platit. Samotné přerušené spojení (uspaný telefon, restart API) nikoho neodhlásí. Připojí-li se přihlášená aplikace jiným tokenem (nový QR kód nebo
   ručně), nejdřív odhlásí své staré zařízení, aby se tentýž telefon
   v seznamu nehromadil. Seznam i historie jsou jen na počítači: zařízení
   se o žádném jiném nedozví a v aplikaci smí odhlásit jen samo sebe.
   Aplikace se zneplatněným tokenem to pozná při dalším
   požadavku (skončí i otevřený proud událostí): token zapomene,
   přestane se ptát a ukáže přihlašovací obrazovku.
4. V aplikaci zadej adresu (stačí `<počítač>.<tailnet>.ts.net`) a token
   — nebo kroky 3 a 4 přeskoč a **spáruj telefon QR kódem**:

   *Nastavení → Připojení a aktualizace → Spárovat nové zařízení* (nebo `ccc api pair`
   v terminálu) ukáže QR kód; v aplikaci zvol *Připojení → Skenovat QR*.
   Kód obsahuje adresu API a jednorázový párovací kód, platný 5 minut a
   pro jeden telefon; aplikace ho vymění za vlastní token (`POST /pair`,
   požadavek bez tokenu), takže se nic nepíše a token obrázkem
   neprochází. QR kód má vlastní okno; jakmile se telefon spáruje, samo se zavře
   a seznam Zařízení nové zařízení zvýrazní. Seznam (hned pod tím, na téže záložce) vypisuje všechny
   přihlášené telefony (název, kdy se spároval, naposledy vidět, adresa),
   samo se obnovuje a *Odhlásit* jeden odebere. *Historie* přepne na dřív odhlášená zařízení
   (kdy a jak: v aplikaci, na počítači, novým tokenem) — jen ke čtení,
   nic z ní nejde smazat. Adresu ccc najde v `tailscale serve status`; když ne,
   zadej ji: `ccc api pair --server https://<počítač>.<tailnet>.ts.net`.
   *Nastavení → Připojení a aktualizace → Zařízení* vypíše přihlášené
   telefony a jeden odhlásí.

Bez služby ho spustí v terminálu `ccc api serve` (`--port` pro jiný
port).

## V aplikaci

Všechno, co umí okno ccc, upravené pro telefon: konverzace, fronta
úkolů, recenze, cíle, hooky, [workflow](workflow.md), rutiny, živé
relace, analytika, nastavení — a Claude Code interaktivní konverzace
živě, s klávesami pro jeho nabídky.

**Oznámení** (Připojení → *Oznamovat, i když je aplikace zavřená*):
aplikace drží spojení s ccc otevřené i na pozadí a dá ti vědět
o schválení — odpovíš přímo v oznámení —, chybě, limitu využití nebo
hotové odpovědi. Žádný push server se nepoužívá; na Xiaomi / HyperOS
aplikaci povol běh na pozadí, jinak ji systém zastaví.

**Aktualizace:** `GET /status` má `update` (novější vydání na GitHubu: `version`, `installed`, `notes`, `can_apply`, proč ne; `installing`: verze, která se právě instaluje, `install_error`: proč se poslední instalace nepovedla, jinak null; `behind`, `remote_head` a `commits` zůstávají pro starší aplikace: 1, verze a první řádky poznámek); `GET /status` má také `restart_needed` (ccc bylo aktualizováno pod běžícími procesy) a `POST /restart` restartuje služby ccc — jen když neběží žádný úkol (jinak 409 s důvodem). `POST /update` aktualizuje ccc (přepnutí na vydání, instalace, restart; 409 s důvodem, když to nejde) — viz [Nastavení](settings.md#aktualizace-ccc). Aplikace ukáže banner s tlačítkem *Aktualizovat*; proud událostí hlásí `update`, když se objeví nová verze.

## Aktualizace aplikace

Aplikace se aktualizuje podle verze, ne přes ccc, a z vlastního repozitáře: tag `X.Y.Z` (bez `v`) v [ccc_android](https://github.com/Icenux/ccc_android) spustí GitHub Actions, které aplikaci sestaví a otestují; správce ji pak podepíše na svém počítači a k vydání přiloží `ccc_X.Y.Z.apk` (soubor pojmenovaný podle verze) (podpisový klíč se na GitHub nedostane). Aplikace se GitHubu ptá na nejnovější vydání toho repozitáře (když přijde do popředí, nejvýš jednou za šest hodin; žádný token se neposílá) a když má nižší verzi, ukáže „K dispozici je nová verze aplikace: X“ s tlačítkem *Stáhnout a nainstalovat*. Stažení jde do instalátoru Androidu, který se nejdřív zeptá — a poprvé také na povolení instalace z aplikace. Sestavení vytvořené ručně má verzi `0.0.0-dev` a nikdy se neptá. Aplikace a ccc mají každé svou verzi; API zůstává kompatibilní, takže starší aplikace funguje i s novějším ccc.

**Co seznam ukazuje** (Připojení → *Seznam konverzací*): stav gitu, úkoly ve frontě a složku, každé zapnuté nebo vypnuté — pamatuje
si to telefon, takže malá obrazovka může ukazovat méně.

## Co smí zařízení

Spárované zařízení je **admin**: smí všechno. Ukradený telefon nebo token je
proto cestou do počítače: zařízení hned odhlas (*Nastavení → Zařízení →
Odhlásit*, nebo `ccc api revoke ID`) a co dělalo, najdeš v `ccc api log`.

Zařízení může být místo toho **omezené** — třeba pomocník, který má pracovat jen
na jednom projektu. Nastavíš to v *Nastavení → Připojení a aktualizace →
Zařízení → Práva*, nebo v terminálu:

```
ccc api rights 3 --add-folder ~/projekty/proj --create on
ccc api rights 3 --add-account work --remove-account ""
ccc api rights 3 --admin          # zase všechno
ccc api rights 3                  # ukázat je
```

Omezené zařízení:

- vidí konverzace ve **svých složkách** (i nové) a ty, které mu dáš jmenovitě
  (`--add-conversation ID`), nic jiného: ostatní konverzace, jejich schvalování,
  úkoly a výsledky hledání odpoví `404`, jako by neexistovaly;
- zakládá konverzace, jen když **smí** (`--create on`), jen ve svých složkách (a
  uvnitř povolených níže), jen pod **svými účty** (`""` je účet, se kterým byl
  spuštěn ccc) a nikdy bez kontroly oprávnění;
- nedosáhne na nic z ccc samotného — nastavení, [workflow](workflow.md),
  rutiny, poznámky, analytiku, živé relace, agenty,
  aktualizaci ani restart ccc: `403`;
- v proudu událostí slyší jen o svých konverzacích.

Claude Code samotný ohraničený není: konverzace dál běží pod tvým účtem ve své
složce. Ohraničené je to, co zařízení přes ccc vidí a dělá. Aplikace se zeptá
`GET /me`, co smí, a zbytek skryje.

## Složky a kontroly oprávnění

Konverzace je Claude Code běžící jako ty v nějaké složce, proto o tom, kde
a jak volně ji smí appka založit, rozhoduje počítač — ne telefon:

- **Složky:** `ccc api roots --add ~/projekty` povolí složku a vše v ní
  (`--remove` zruší, bez volby vypíše). `~`, `/` a složky nad domovskou
  se odmítnou: to by byl celý účet. Dokud žádnou nenastavíš, smí appka
  jen složky, ve kterých už ccc konverzace má — nedojde do `~` ani `/` (konverzace kdysi založená v `~` nic dalšího neotevře).
  Kontrola sleduje symlinky. Týká se zakládání konverzace, promptu do živé relace, `GET /sessions`,
  `GET /mcp-servers`, agentů (`/agents`) a složek pro export a analytiku nastavených z appky
  (`POST /settings`: složku nastavenou na počítači lze ponechat nebo zrušit, nová musí ležet v povolených
  složkách); složka mimo dostane `403`.
- **Bypass permissions:** z appky se odmítne (`403`), dokud
  nespustíš `ccc api skip-permissions on` (`off` to vrátí). Do té doby je
  výchozí volba v appce *Manual*: schvaluješ v appce. Stejný přepínač
  dovolí appce spustit [workflow](workflow.md) (jeho kroky spouštějí příkazy
  a Clauda bez kontroly oprávnění); sledování běhů, schválení kroku
  a zastavení běhu nepotřebují nic.

Obojí je i v *Nastavení → Připojení a aktualizace → Co smí telefon*.

## Záznamy a poplachy

Kdyby se token někdy zneužil, musíš to vidět a dozvědět se o tom. API
zaznamenává všechno, co něco mění, každé odmítnutí (`401` / `403`)
a každé párování — nikdy dotaz, tělo požadavku ani napsané klávesy, jen
cestu a složku nové konverzace. Přečteš to přes `ccc api log` (`-n`
kolik) nebo v *Zařízení → Aktivita*. Uchovává se
posledních 5000 záznamů.

Přes oznámení do Telegramu / Discordu ([Nastavení](settings.md)) ti ccc
hned řekne i o neobvyklém: spárovalo se nové zařízení, špatný párovací
kód, požadavek se špatným tokenem, zařízení chce, co není povolené — každý druh nejvýš jednou za 5 minut.

## Zabezpečení spojení

`ccc api doctor` (nebo *Bezpečnostní kontrola* v Nastavení) zkontroluje všechno najednou a řekne, co udělat: API
poslouchá jen na tomto počítači (tailnet k němu vede přes
`tailscale serve`), nic není na veřejném internetu (`tailscale funnel`),
databáze je soukromá (práva 600 ve složce 700 — nastaví si je ccc samo),
žádné zařízení nezůstalo přihlášené po 30 dnech bez známky života (taková
odhlašuje démon sám, takže když nějaké zbylo, démon neběží), omezení a jestli se
k tobě dostanou poplachy. Při nálezu problému skončí s kódem 1. Služba
`ccc-api` také běží zpřísněná (žádné nové oprávnění, jen TCP a unixové
sokety, soubory soukromé jen pro tebe).

**Tailscale ACL** — ve výchozím stavu se všechna zařízení tailnetu vidí
navzájem. Označ počítač a telefon tagy a nech k HTTPS portu API jen telefon
(Tailscale admin konzole → Access controls; tagy nastav tam nebo přes
`tailscale up --advertise-tags=tag:ccc-server`):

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

Své ostatní pravidla nech vedle (příklad nahrazuje výchozí „povol
vše“, takže přidej, co ještě potřebuješ). Vyplatí se i schvalování zařízení
a krátká platnost klíče telefonu a *Tailnet Lock*.

## Endpointy

Každá cesta začíná `/api/v1`; každý požadavek má hlavičku
`Authorization: Bearer <token>`. Odpovědi jsou JSON; chyba je
`{"error": "…"}`. Texty, které ccc posílá (chyby, popisky, volby
nastavení), přicházejí v jazyce hlavičky `Accept-Language` — aplikace
posílá vlastní jazyk (Nastavení → Obecné, také v Připojení; ve výchozím stavu telefonu); česky nebo anglicky, jiný jazyk dostane
angličtinu. Bez hlavičky (starší aplikace) se řídí jazykem samotného
ccc, nastaveným v TUI.
Tento jazyk a vzhled TUI patří počítači: aplikace je neukazuje ani
nemění (má vlastní nastavení jazyka a vzhled má pevný); v nastavení ukazuje
jen to, co platí pro obě strany.

| | |
|---|---|
| `GET /health` | `{"ok": true}`, bez tokenu: jen že API odpovídá (ccc se ptá, než ukáže párovací QR) |
| `GET /status` | běží daemon?, kolik konverzací, kolik běží, kolik čeká na schválení |
| `GET /me` | zařízení, které se ptá (`device`: `id`, `name`), a co smí: `admin`, `folders`, `conversations`, `accounts`, `can_create` ([Co smí zařízení](#co-smí-zařízení)) |
| `GET /conversations` | seznam v pořadí jako v TUI, se skupinami, stavy (`status` je stav fronty; `live_busy` je true, dokud v terminálu pracuje interaktivní Claude Code, takže ho TUI i appka ukážou jako běžící; `context`: jak je zaplněné jeho kontextové okno — `percent`, `tokens`, `window` — podle stavového řádku Claude Code přes [`ccc statusline`](command-line.md#stavovy-radek), do té doby `null`), zprávami ve frontě a značkami, a stavem gitu (`git`: větev, přidané, odebrané, před, za; `null`, kde Claude nesmí spouštět příkazy) a její poslední [smyčkou k cíli](goal.md) (`goal`: id, status, status_label, phase_label, round, max_rounds, finished_at; za běhu a den po skončení, jinak `null`); `?archived=1` archiv |
| `GET /conversations/{id}` | jedna konverzace jako v seznamu (bez `git` a `goal`: ty má jen seznam), se `session_id`, `flags`, zprávami ve frontě (`queued`; `sending` je true u té, kterou ccc převzalo a čeká, až bude Claude Code volný) a čekajícími schváleními |
| `GET /conversations/{id}/messages` | její přepis, každá zpráva s `index`; `?after=N` jen novější, `?before=N` starší, `?limit=` kolik (200, nejvýš 1000). `images`: kolik obrázků zpráva obsahuje (vložený v terminálu, screenshot, který si Claude přečetl), `image_files`: obrázky poslané s ní z aplikace. Zpráva druhu (`kind`) `compact` (bez textu) značí místo, kde Claude Code zkompaktoval kontext; souhrn, který tehdy napsal, není zpráva od člověka. Slash příkaz, který člověk spustil, je zpráva druhu `command` (`text` jak byl napsán: `/model opus`), co vypsal, zpráva druhu `command_output` |
| `POST /conversations/{id}/messages` | `{"text": "…", "images": ["<base64>", …]}` zařadí zprávu do fronty, jako pole pro zprávu, až se 4 obrázky (PNG, JPEG, GIF, WebP, každý do 5 MB; text pak může být prázdný). ccc je uloží do `~/.local/share/ccc/images/<konverzace>/` a ve zprávě je jmenuje řádkem `[Image: /cesta]`; Claude Code si je přečte bez ptaní, protože mu ccc tu složku předá (`--add-dir`). Se smazáním konverzace obrázky zmizí |
| `GET /conversations/{id}/images/{name}` | obrázek poslaný v konverzaci (jméno z `image_files`) |
| `GET /conversations/{id}/messages/{index}/images/{n}` | `n`-tý obrázek zprávy (`n` menší než její `images`) |
| `POST /conversations/{id}/retry` | zopakovat / obnovit zablokovanou nebo pozastavenou konverzaci (`r`) |
| `POST /conversations/{id}/seen` | označit jako přečtenou |
| `POST /conversations/{id}/rename` | `{"name": "…"}` — její nové jméno v ccc (`F2`); odpoví konverzací |
| `POST /conversations/{id}/archive` | `{"archived": true \| false}` — do [Archivu](archive.md) / zpět |
| `DELETE /conversations/{id}` | smazat ji z ccc (ne, když na ní Claude pracuje); přepis Claude Code zůstane |
| `POST /conversations/{id}/group` | `{"name": "…"}` do vlastní skupiny (vznikne, je-li nová), `null` ze skupiny ven |
| `GET /conversations/{id}/export` | `{"filename", "markdown"}` — konverzace jako Markdown, tajné údaje zamaskované |
| `GET /conversations/{id}/files?q=` | soubory její složky pro @zmínku, nejlepší první |
| `GET /conversations/{id}/commands` | slash příkazy, které může použít její zpráva, jak je pojmenuje její Claude Code v její složce (pamatují se hodinu): `name`, `description`, `argument_hint` (co patří za příkaz: `<model>`), `aliases`. Konverzace psaná do interaktivního Claude Code má navíc příkazy terminálu (`/btw`). `from_claude` false: Claude Code se nedal zeptat, jen několik příkazů, které má každá verze |
| `POST /conversations` | založit konverzaci: `{"path", "name", "options": [klíče], "interactive", "remote_control", "auto_continue", "worktree", "session_id", "pr", "prompt", "account"}` — jako v [Zahájení konverzace](new-conversation.md); vynechané volby jsou výchozí; `account` je jméno z `GET /accounts` (vynechané: výchozí účet, `""`: účet, se kterým byl spuštěn ccc) |
| `GET /conversations/{id}/tasks` | její [fronta úkolů](tasks.md) a přepínače (`paused`, `auto_continue`, `switch_account`); `POST` přidá `{"text", "when"}` — when je prázdné (co nejdřív), `HH:MM`, `RRRR-MM-DD HH:MM` nebo `reset` |
| `POST /tasks/{id}` | `{"text"}` / `{"when"}` úkolu, který ještě nezačal; `DELETE` ho odebere; `POST /tasks/{id}/move` `{"delta": -1 \| 1}` |
| `POST /conversations/{id}/switches` | `{"paused": bool}` nespouštět další úkoly, `{"auto_continue": bool}` po limitu využití, `{"switch_account": bool \| null}` smí ji ccc při vyčerpání limitu přesunout na jiný účet (`null`: podle `switch_at_limit` z `GET /accounts`) |
| `POST /conversations/{id}/account` | `{"account"}` (jméno z `GET /accounts`, `""`: účet, se kterým byl spuštěn ccc): přesunout ji tam i s celou historií ([Limity využití](limits.md#přesun-na-jiný-účet)); ccc to udělá, jakmile v ní Claude nepracuje — do té doby říká `switch_to` konverzace, kam jde; `409` když pracuje nebo to nejde (nepřihlášený, není Claude Code, už tam je), `404` pro neznámý účet |
| `GET /conversations/{id}/subagents` | co dělali subagenti konverzace (#286), čteno z transkriptů Claude Code: `summary` (`total`, `running`, `errors`, `span_ms`, `tokens`) a `runs`, od nejstaršího — `id`, `parent_id` (`""` = vyvolala je konverzace, jinak subagent, který je spustil), `kind`, `description`, `status` (`running` \| `done` \| `error` \| `stopped`), `started`, `ended`, `duration_ms`, `tokens`, `tool_count`, `model`, `depth`, `background`; běžící mezi dotazy roste |
| `GET /conversations/{id}/subagents/{agent_id}` | jeden běh podrobně: stejná pole plus `prompt`, `result` a `steps` (`index`, `tool`, `arg`, `started`, `offset_ms` od startu běhu, `duration_ms` nebo `null`, dokud běží, `error` — první řádek — a `agent_id`, když krok spustil další běh) |
| `GET /conversations/{id}/overview` | konverzace na první pohled: `now` (`state`, `state_label`, `pending`, `last_event`, `context`), `changes` (větev, `added`, `removed`, `ahead`, `behind`, `files` se `status` a řádky; `null`, kde ccc nesmí spouštět git), `usage` (`today`, `total`, 14 `days`, `models`) a `errors` (`current`, `count`, `recent` běhy) |
| `GET /conversations/{id}/reviews` | její [recenze](review.md), nejnovější první; `POST` o jednu požádá `{"instructions", "until_pass", "rounds"}`; `POST …/reviews/stop`; `POST /reviews/{id}/apply` pošle nálezy recenze FAIL / PARTIAL zpět jako úkol |
| `GET /conversations/{id}/goals` | její [smyčky k cíli](goal.md); `POST` jednu spustí `{"goal", "check", "rounds"}`; `POST …/goals/stop` |
| `GET /workflow-templates` | šablony [hooků](hooks.md) s jejich kroky |
| `GET /conversations/{id}/workflows` | její běhy hooků, každý s kroky a tím, co řekl každý agent; `POST` jeden spustí `{"template", "task", "check", "rounds"}`; `POST …/workflows/answer` `{"approve", "note"}` u schvalovacího kroku; `POST …/workflows/stop` |
| `GET /routines` | všechny [rutiny](routines.md) a druhy plánu; `POST` přidá `{"conversation_id", "name", "prompt", "kind", "value", "fresh"}`; `POST /routines/{id}` ji změní, `DELETE` smaže; `POST …/enabled` `{"enabled"}`, `POST …/run` |
| `GET /live-sessions` | [relace Claude Code](live-sessions.md) běžící na počítači (`kind`, `status`, `state` tak, jak je pojmenoval Claude Code, a `kind_label`, `status_label`, `state_label` v jazyce požadavku); `POST /live-sessions/{id}/prompt` `{"prompt"}` |
| `GET /analytics?year=&month=` | tokeny měsíce po dnech, modelech a konverzacích, měsíce s daty ([Analytika](analytics.md)); `POST /analytics/archive` archivuje skončené měsíce hned |
| `GET /settings` | [nastavení](settings.md) ccc s možnostmi u každého (tajné údaje jen jako nastaveno / nenastaveno) a `switch_at_limit` (jako `POST /accounts/switch-at-limit`); `POST` některá změní; `POST /settings/telegram-test`, `telegram-off`, `discord-test`, `discord-off` |
| `POST /prompt-presets` | `{"presets": [{"name", "text", "send_now"}]}` — všechny, v pořadí |
| `GET /conversations/{id}/terminal` | co teď ukazuje Claude Code interaktivní konverzace — obrazovka s barvami (ANSI) a kurzorem; `?history=N` přidá jako `history` N řádků, které odjely nahoru (v celoobrazovkovém režimu Claude Code je prázdná, ten si historii drží sám: PageUp/PageDown) |
| `POST /conversations/{id}/terminal` | do jejího Claude Code: `{"paste", "submit", "now"}` text jako jedno vložení (potom Enter, pokud `submit` není false; s `now` místo Enteru „odeslat ihned“ Claude Code — Ctrl+X Ctrl+S, `chat:sendNow` — Claude se na to podívá hned, ne až po svém tahu), `{"keys": […]}` klávesy (Enter, Escape, Tab, BTab, šipky, Home, End, PageUp, PageDown, BSpace, Space, C-c, C-d, C-l, C-o, C-r, C-t, C-u), `{"type": "y"}` pár znaků |
| `GET /launch-options` | volby, se kterými jde konverzace založit (klíče a popisky); `color` skupiny (`#rrggbb`, `null` = žádná) je barva jejího nadpisu v okně Nová konverzace |
| `GET /accounts` | účty Claude, pod kterými může konverzace běžet: `accounts` (`name` — `""` je účet, se kterým byl spuštěn ccc —, `label`, `kind` `claude` \| `command`, `color` `#rrggbb` nebo `null`, `plan` a `tier` z přihlášení účtu, např. `max`, `default_claude_max_20x` — prázdné, když nejsou známé, `plan_name` — název plánu, jak ho uvádí Claude Code, např. `Ultra` (prázdný, když ho neuvádí), `statusline` — jestli jeho Claude Code hlásí ccc zaplnění kontextu (`null`: nevíme / není Claude Code)) a `default`, předvybraný účet; účty se přidávají na počítači |
| `POST /accounts/switch-at-limit` | `{"on": bool}`: smí ccc při vyčerpání limitu přesouvat konverzace na jiný účet (Nastavení → Účty); `GET /accounts` to vrací jako `switch_at_limit` |
| `POST /accounts/statusline` | připojit stavový řádek ccc v Claude Code účtu: `{"account"}`; jeho konverzace pak hlásí, jak plný mají kontext; vlastní stavový řádek uživatele zůstane (předá se přes `--then`) |
| `GET /allowed-folders` | `{folders, roots}`: kde smí aplikace založit konverzaci (tyto složky a vše v nich); `roots` false = žádné nejsou nastavené, jsou to složky, kde už ccc má konverzace |
| `GET /projects` | naposledy použité složky |
| `GET /plugins` | `{installed, enabled}`: id nainstalovaných pluginů Claude Code a těch zapnutých ve výchozím stavu (zaškrtnou se jako `plugin:<id>` v `options`, spolu s `plugins_select`); `?account=` jako u `GET /agents` |
| `GET /agents?path=` | [agenti](agents.md) Claude Code pro složku (z projektu i uživatelovi) bez promptů: `name`, `description`, `scope` (`project` / `user`), `tools` (`null` = všechny nástroje), `model`, `problem` (proč by Claude Code soubor přeskočil, jinak prázdné), `overridden`, `file`. Složka mimo povolené dostane `403`. `?account=` (jméno z `GET /accounts`; vynechané nebo prázdné: účet, se kterým byl spuštěn ccc) říká, čí vlastní agenti se myslí — každý účet Claude má své; neznámý účet dostane `404`. Berou ho i požadavky na agenty níže (`POST`: `"account"` v těle) |
| `GET /agents/{scope}/{name}?path=` | jeden agent s `prompt` a `version`; `POST` na stejné cestě ho změní `{"path", "description", "tools", "model", "prompt", "version"}` (`409`, když se soubor od té `version` změnil; jméno a ostatní pole souboru zůstanou), `DELETE` ho odstraní (soubor se přesune do složky ccc). Agent z nadřazené složky nebo za odkazem vedoucím ven ze složky se nemění (`403`) |
| `POST /agents` | vytvoří `{"scope", "path", "name", "description", "tools", "model", "prompt"}`; `name` jsou malá písmena, číslice a pomlčky, existující soubor se nikdy nepřepíše (`400`). Odpoví `201` s agentem, `version` a `new_folder` (Claude Code potřebuje restart, aby viděl prvního agenta v nové složce) |
| `GET /notes?q=` | vlastní poznámky ccc (soubory Markdown), nejnovější první, bez textu: `path`, `title`, `size`, `modified`, `version`; `q` nechá ty, které to mají v cestě nebo textu |
| `GET /notes/item?path=` | jedna poznámka s `content` a `version`; `POST` na stejné cestě ji změní `{"path", "content", "version"}` (`409`, když se od té `version` změnila), `DELETE` ji odstraní (soubor se přesune do vlastní složky ccc) |
| `POST /notes` | vytvoří `{"path", "content"}`; `path` jsou složky a název končící na `.md` (`napady/api.md`), existující poznámka se nikdy nepřepíše (`409`). Vrátí `201` s poznámkou |
| `POST /notes/rename` | `{"path", "to"}` |
| `POST /notes/archive` | `{"path", "archived": true}` do archivu poznámek (mimo seznam, uložené v `archived-notes/`), `false` zpět; `GET /notes`, `GET` a `DELETE /notes/item` s `archived=1` pracují s archivovanými |
| `GET /agent-options` | šablony (key, title, description, tools, model, prompt — v jazyce požadavku) a volby průvodce: `access` (co smí → nástroje), `effort` (→ model), povolené `models` |
| `POST /agents/prompt` | `{"description", "access", "claude"}` → `{"prompt", "by"}`: stručná osnova, nebo s `"claude": true` instrukce napsané Claudem (jedno volání bez nástrojů, vždy jen jedno: `429`, když už jiné běží, `502` s důvodem, když Claude nemohl) |
| `GET /mcp-servers?path=` | názvy MCP serverů nastavených pro složku (zaškrtnou se jako `mcp:<název>` v `options`, spolu s `mcp_select`); `?account=` jako u `GET /agents` |
| `GET /sessions?path=` | relace Claude Code ve složce, nejnovější první (k pokračování: `session_id` v `POST /conversations` se `session_resume`); `?account=` jako u `GET /agents` |
| `GET /launch-presets` | předvolby okna Nová konverzace a poslední volba (ukládají se v TUI v okně Nová konverzace); `POST /launch-presets/delete` `{"name"}` jednu smaže |
| `GET /prompt-presets` | přednastavené prompty (Alt+1 … 9 v ccc) |
| `POST /pair` | `{"code", "name"}` — bez tokenu: vymění párovací kód z QR za nové zařízení; vrátí `{"token", "device_id", "name", "version"}`, 401 při špatném, použitém nebo prošlém kódu |
| `GET /devices` | jen vlastní zařízení volajícího (jméno, vytvoření, naposledy vidět, adresa, `current`: true); ostatní zařízení se vypisují a odhlašují na počítači. `DELETE /devices/{id}` volajícího hned odhlásí (i otevřená spojení; řádek zůstane jako historie); id jiného zařízení odpoví `404` |
| `GET /groups` | seskupení a tvé vlastní skupiny; `POST /groups/rename` `{"old", "new"}`, `POST /groups/delete` `{"name"}` |
| `GET /search?q=` | hledání ve všech konverzacích (i archivovaných), nejnovější první |
| `GET /waiting` | konverzace, které tě potřebují, nejnaléhavější první (Alt+N v ccc) |
| `GET /permissions` | všechna čekající [schválení](approvals.md) |
| `POST /permissions/{id}` | `{"decision": "allow" \| "always" \| "deny"}` |
| `GET /usage?account=` | [limity využití](limits.md) účtu (vynechaný: výchozí účet nových konverzací, prázdný: účet, se kterým byl spuštěn ccc; null, když nejsou známé), jak je hlásí Anthropic: `account`, `plan` a `tier` (z přihlášení účtu, např. `max`, `default_claude_max_20x`), `plan_name` (název plánu podle Claude Code, např. `Ultra`), `limits` (`kind`, `percent`, `resets_at`, `active` — jestli teď platí —, `severity`, `model` u limitu jednoho modelu) a `credits` (kredity nesou účet dál za limity); `five_hour`, `seven_day`, `per_model` jako dosud |
| `GET /pipelines` | [workflow](workflow.md): `name`, `title`, `description`, `steps` (uzly v pořadí na jednom řádku), `triggers`, `enabled`, `next_run_at`, `inputs` (`name`, `default`, `description`) a `last_run`. Nikdy uzly, příkazy ani tajemství workflow |
| `GET /pipelines/{name}/runs?limit=` | jeho běhy, nejnovější první (20, pokud není `limit`): `id`, `status` a `status_label`, `finished`, `trigger`, `error`, časy, `waiting_node` (krok schválení, na kterém čeká, jinak null) |
| `POST /pipelines/{name}/run` | `{"inputs": {"název": "text"}}` ho spustí (vynechané vstupy mají výchozí hodnotu, neznámý je `400`); odpoví `201` s během. Jen s `ccc api skip-permissions on` (`can_run` v seznamu), jinak `403`: jeho kroky spouštějí příkazy a Clauda bez kontroly oprávnění |
| `GET /pipeline-runs/{id}` | běh jako výše se svými `input` a `nodes`: `id`, `type` a `type_label`, `status` a `status_label` (`pending`: ještě nezačal), `input`, `output`, `error` (zamaskované, nejvýš 4000 znaků), `attempt` |
| `POST /pipeline-runs/{id}/stop` | zastaví ho (`409`, když už skončil) |
| `POST /pipeline-runs/{id}/answer` | `{"approve": true \| false, "note"}` krok, na kterém čeká (`409`, když nic nečeká — třeba už odpovědělo jiné zařízení) |
| `GET /events` | Server-Sent Events: `changed` s `{"conversations": [id], "removed": [id]}`, kdykoli se nějaká změní; `"pipelines": true`, když se změnilo workflow nebo některý jeho běh (`"update": true`: nová verze ccc) |
