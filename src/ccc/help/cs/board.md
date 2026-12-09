# Board

Board ukazuje víc konverzací — a shellů — vedle sebe, každou ve vlastní
dlaždici. Každá dlaždice je to skutečné: Claude Code konverzace nebo shell,
přesně jako panel vedle [Konverzací](conversations.md). V Konverzacích
stiskni `B` (nebo tlačítko **Board (B)**); `B` nebo `Esc` jde zpět.

Board potřebuje ccc spuštěné ve vlastním tmuxu (jako obvykle: `ccc`, služba
ccc-tui). Jinde boardy jde jen vytvářet a upravovat.

## Boardy a záložky

Pojmenovaných boardů můžeš mít kolik chceš (`shop`, `release`, `noc`…).
Board si pamatuje své dlaždice i jejich rozložení, i přes restart ccc.

Otevřené boardy jsou **záložky** nad dlaždicemi. Otevřený board běží dál na
pozadí, i když se díváš na jiný — záložka ukazuje `●N`, když na tebe čeká
N jeho konverzací. Přepínání `Ctrl+PgUp` / `Ctrl+PgDn` nebo klikem na
záložku; `×` záložku zavře (nic neskončí: konverzace i shelly běží dál),
`+ otevřít board` tě vezme do seznamu boardů.

## Konverzace patří jednomu boardu

Dát konverzaci do boardu ji tam **přesune**: v Konverzacích už není. Když ji
otevřeš odjinud (Přehled, `Alt+N`, hledání), ukáže se její board
s klávesnicí v její dlaždici. `Del` na dlaždici (nebo odškrtnutí v okně
Upravit board) ji vrátí do Konverzací; smazání boardu vrátí všechny jeho
konverzace — nic se nemaže. Archivovaná konverzace z boardu zmizí.
Dlaždice se **shellem** se nemá kam vrátit: `Del` na ní shell zavře i s tím,
co v něm běží, a ccc se proto nejdřív zeptá.

## Agent ve shellové dlaždici

Spusť ve shellové dlaždici ručně Claude Code a její titulek ukáže, co dělá,
stejnými značkami jako u konverzace:

| | |
|---|---|
| zlatá, točí se | **pracuje** na tvém promptu |
| modrá `●` | **čeká na tebe**: schválení nástroje, otázka, dialog důvěry ve složku |
| zelená `●` | **hotovo** v době, kdy byla klávesnice v jiné dlaždici — dokud do této nepřejdeš |
| `○` | připraven na prompt |
| `?` | Claude Code běží, ale jeho stav nejde poznat (právě startuje) |

ccc najde Claude Code mezi procesy pod shellem dlaždice, přečte, co o sobě
Claude Code zapisuje (jeho soubor v `sessions`, toho účtu, pod kterým běží),
a na spodku obrazovky hledá dialog, který na tebe čeká. Nic se kvůli tomu
nenastavuje ani neinstaluje. Když Claude Code skončí, je z dlaždice zase
obyčejný shell (`$ CLI`).

### Přesněji: hooky Claude Code (volitelné)

```
ccc integration install claude            # účet, se kterým běží ccc
ccc integration install claude --all      # všechny účty Claude, které ccc zná
ccc integration status claude
ccc integration uninstall claude
```

přidá do `settings.json` účtu čtyři [hooky](https://code.claude.com/docs/en/hooks)
— `UserPromptSubmit` (pracuje), `PermissionRequest` (nástroj čeká na
schválení: čeká na tebe, hned jak se dialog otevře), `Notification` při
otázce MCP serveru (čeká na tebe) a při nečinném čekání, `Stop` (tah
skončil) — a vypíše,
co změnil; tvoje vlastní hooky a nastavení zůstanou. Každý spouští
`ccc tile-hook`, ale jen ve shellové dlaždici boardu: ccc spouští shell
dlaždice s `CCC_TILE=<id dlaždice>` a jinde je hook jen test té proměnné a nic
víc. ccc pak bere poslední událost hooku dlaždice přednostně, dokud je
čerstvá: ze stejné session, nejvýš 30 minut stará a novější než to, co
Claude Code naposledy zapsal sám o sobě.

Claude Code načítá hooky při startu: tam, kde už běží, ho spusť znovu.
Shell dlaždice spuštěný starší verzí ccc dostane `CCC_TILE`, až se spustí
znovu: napiš v ní `exit` a dlaždice spustí nový shell.

## Shellová dlaždice po restartu

Shellová dlaždice přežije restart ccc, ne restart počítače (nebo tmuxu
ccc): pak se board otevře s čerstvým shellem ve složce dlaždice. Daemon
ccc si proto každých 10 sekund poznamená, co v každé shellové dlaždici
běží — i na boardech na pozadí a se zavřeným oknem ccc: Claude Code (jeho
session a účet) nebo příkaz v popředí (`npm run dev`, hlídání testů…).
Program, který skončil sám, nic nezanechá.

Po restartu to dlaždice nabídne: **↻** a název v titulku a v **NA BOARDU**.
Samo se nespustí nic:

| Klávesa | |
|---|---|
| `Alt+R` | spustit znovu: shell přejde do jeho složky a spustí ho; Claude Code jako `claude --resume <session>` pod účtem, pod kterým běžel |
| `Alt+D` | zahodit nabídku |

Nabídku zahodí i spuštění čehokoli jiného v dlaždici. Klávesy fungují jen
v dlaždici, která něco nabízí; jinde jsou to obyčejné klávesy. V menu ccc
působí na dlaždici vybranou v **NA BOARDU**.

Z terminálu nebo skriptu: `ccc tile list` ukáže všechny dlaždice s jejich
id a s tím, co shellová dlaždice nabízí (`--json` pro skripty),
`ccc tile resume ID` to spustí znovu, `ccc tile dismiss ID` nabídku zahodí
(návratový kód 3: dlaždice to teď neumí — nic nenabízí, nebo v ní něco běží).

Nikdy se nenabízí: `sudo`, `ssh`, editory, prohlížeče a podobně (seznam je
v Nastavení → Obecné → *Board: shellové dlaždice po restartu*, nebo
`ccc config tile-resume-skip`), velmi dlouhé příkazy a příkazy, které
vypadají, že obsahují heslo nebo token.

**Obrazovka** (ve výchozím stavu vypnuto — výstup může obsahovat tajemství):
se zapnutým *Uchovat obrazovku* (Nastavení, nebo `ccc config tile-history
1000`) daemon každých 30 sekund uloží poslední řádky každé shellové
dlaždice do souboru, který smíš číst jen ty (`~/.local/state/ccc/tiles/`),
hesla a tokeny zamaskované. Znovu spuštěný shell je vypíše nad prompt pod
řádek s časem, odkud jsou. Vypnutí soubory smaže; soubor odebrané dlaždice
zmizí s ní.

Do boardu jdou jen konverzace, které běží jako interaktivní Claude Code
(konverzace na pozadí nemají co ukázat). V Android aplikaci se nic nemění:
konverzace na boardu tam fungují jako každá jiná.

## Menu ccc na boardu

| | |
|---|---|
| **BOARDY** | všechny boardy — otevřené i zavřené, počet dlaždic; `Enter` ho ukáže |
| **NA BOARDU** | dlaždice ukázaného boardu: číslo, stav, název; `Enter` do ní dá klávesnici, `Del` ji sundá (dlaždici se shellem až po dotazu, protože tím shell skončí) |
| **ROZLOŽENÍ** | pět rozložení (`1`–`5` nebo klik) |

Dlaždice: **1 Jedna** (pod sebou), **2 vedle sebe**, **3 vedle sebe**,
**2 × 2**, **Velká + 2** (první velká vlevo). Víc dlaždic, než ukazuje
obrázek rozložení, pokračuje do dalších řádků. Na boardu je nejvýš 9
dlaždic; prakticky 4–6 podle velikosti terminálu. Řádek s názvem každé
dlaždice ukazuje číslo, stav, název a složku; ta, do které píšeš, má
značku **⌨ píšeš sem**.

## Upravit board

`e` upraví ukázaný board, `+` založí nový: název, co na něm je a rozložení.
Zaškrtni konverzace (seskupené jako v Konverzacích) a shelly: **CLI**
v domovské složce nebo ve složce konverzace. Pořadí zaškrtnutí jsou čísla
dlaždic. Shell běží jako vlastní relace a přežije restart ccc; skončí, když
jeho dlaždici odebereš.

Když by dlaždice vyšla menší, než Claude Code chce (80 × 20), okno varuje —
uložit jde i tak.

## Klávesy na boardu

Fungují i v dlaždicích (ccc je váže ve svém tmuxu):

| Klávesa | |
|---|---|
| `Alt+1` … `Alt+9` | přednastavený prompt do Claude Code aktivní dlaždice (lišta pod dlaždicemi ukazuje kam: `→ název`) |
| `Alt+0` | ccc ↔ board (naposled použitá dlaždice) |
| `Alt+N` | další konverzace, která na tebe čeká |
| `Alt+B` | režim rozložení |
| `Ctrl+PgUp` / `Ctrl+PgDn` | předchozí / další otevřený board |
| `Alt+R` / `Alt+D` | ve shellové dlaždici, která nabízí, co běželo před restartem (↻): spustit znovu / zahodit |

V menu ccc: `e` upravit, `+` nový board, `Del` sundat dlaždici, `x`
zavřít záložku, `1`–`5` rozložení, `B` / `Esc` zpět do Konverzací.

### Režim rozložení (`Alt+B`)

Mimo něj jdou všechny klávesy do Claude Code (nebo do shellu). V něm
zežloutne rámeček boardu a:

| Klávesa | |
|---|---|
| `1`–`9` | klávesnice do dlaždice N |
| šipky | klávesnice do sousední dlaždice |
| `Shift`+šipky | velikost dlaždice |
| `Ctrl`+šipky | prohodit dlaždici se sousedem |
| `z` | dlaždice sama přes celé okno (znovu: zpět) |
| `Esc` / `Alt+B` | konec režimu rozložení |

Myší: tažením hranice mezi dlaždicemi změníš jejich velikost, `Alt` +
tažením dlaždice na jinou je prohodíš, klik na titulek dlaždice do ní
pošle klávesnici a pravé tlačítko na titulku dá menu dlaždice (rozdělit,
přes celé okno, prohodit, sundat, rozložení). Board si pamatuje velikosti
a pořadí, které mu dáš, i když se okno změní. Víc v kapitole [Myš](mouse.md).

Všechny tyhle klávesy jde změnit v Nastavení → Klávesové zkratky.
