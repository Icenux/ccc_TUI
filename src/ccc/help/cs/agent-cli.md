# Agenti řídí ccc

Agent, který pracuje v ccc, může předat práci jiným konverzacím a používat
shelly boardu, a to ze svého vlastního shellu: pošle jiné konverzaci úkol a
počká na odpověď, založí konverzaci pro recenzenta, spustí testy ve shellové
dlaždici a počká na výsledek. Slouží k tomu dvě skupiny příkazů:
`ccc conversation …` a `ccc tile …`. Stejně je může použít skript nebo ty v
terminálu. `ccc agent-guide` vypíše tuhle stránku pro agenta.

Konverzace ccc se o těchto příkazech dozví z jednoho krátkého odstavce
přidaného do systémového promptu Claude Code. Vypíná se v **Nastavení →
Obecné → Agenti řídí ccc** nebo přes `ccc config agent-hint off` (platí pro
konverzace spuštěné potom).

## Konverzace

| Příkaz | |
|---|---|
| `ccc conversation list [--folder F] [--all]` | id, stav, název, oprávnění, složka a kdo ji založil (`← rodič`) |
| `ccc conversation state ID` | co dělá: `working`, `blocked`, `limit`, `error`, `done`, `idle` |
| `ccc conversation send ID "PROMPT"` | do její fronty úkolů (vypíše id úkolu) |
| `ccc conversation send ID "PROMPT" --now` | rovnou do jejího Claude Code, když je nečinný; jinak do fronty a řekne proč |
| `ccc conversation send ID "PROMPT" --wait [--timeout S]` | počká, až odpoví, a odpověď vypíše |
| `ccc conversation wait ID --until idle\|done\|blocked\|any [--timeout S]` | počká na stav |
| `ccc conversation read ID [--turns N]` | její poslední odpověď jako čistý text (`--turns N`: posledních N promptů a odpovědí) |
| `ccc conversation new SLOŽKA [volby]` | založí konverzaci; vypíše její id |

`ID` je id konverzace nebo její přesný název. Stavy:

- `working`: Claude pracuje, nebo čeká úkol na spuštění.
- `blocked`: čeká na člověka (schválení nástroje, otázka).
- `limit`: stojí na limitu využití.
- `error`: zastavila se na chybě.
- `done`: dokončila práci a nikdo se na ni ještě nepodíval.
- `idle`: nemá co dělat.

`wait --until idle` skončí, když nepracuje, `done`, když dokončila nějakou
práci, `blocked`, když čeká na člověka, a `any`, když přestane pracovat
z jakéhokoli důvodu.

`new` má volby okna Nová konverzace:
`--name`, `--model opus|sonnet|haiku|fable`,
`--effort low|medium|high|xhigh|max`,
`--mode plan|manual|dont-ask|accept-edits|auto|bypass`, `--prompt "první úkol"`,
`--board B` (dá ji i na ten board), `--worktree` (vlastní git worktree;
potřebuje `bypass`) a `--headless` (`claude -p` místo interaktivního Claude Code).

## Dlaždice

| Příkaz | |
|---|---|
| `ccc tile list [--board B]` | dlaždice: id, board, číslo, shell nebo konverzace, agent ve shellu a jeho stav |
| `ccc tile new --board B --folder F` | nová shellová dlaždice; vypíše její id |
| `ccc tile run ID "PŘÍKAZ"` | napíše příkaz do shellové dlaždice a stiskne Enter; vypíše řádek, kde začíná jeho výstup |
| `ccc tile read ID [--lines N]` | posledních N řádků dlaždice (50) |
| `ccc tile wait-output ID --regex R [--after-line L] [--timeout S]` | počká, až text dlaždice odpovídá; vypíše odpovídající řádek |
| `ccc tile wait ID --until idle\|done\|blocked\|any` | počká na agenta v dlaždici (dlaždice konverzace: na její konverzaci) |
| `ccc tile resume ID` / `dismiss ID` | znovu spustí, co ve shellu běželo před restartem / nabídku zahodí (jako `Alt+R` / `Alt+D`) |

`run` odmítne (návratový kód 3), když v dlaždici už běží nějaký program;
s `--force` píše do toho programu. Řádek, který `run` vypsal, předej do
`wait-output --after-line`, aby neodpovídal výstup z doby před příkazem.

## Pro skripty

Každý příkaz umí `--json`: jeden JSON objekt na jednom řádku, id jako čísla.
Návratový kód říká, jak to dopadlo:

| Kód | |
|---|---|
| `0` | hotovo |
| `1` | špatný argument (taková konverzace, dlaždice nebo board neexistuje, špatný regulární výraz…) |
| `2` | vypršel čas (`--timeout`) |
| `3` | cíl to teď neumí: je zablokovaný, v chybě nebo na limitu, zatímco se čekalo na něco jiného; v dlaždici něco běží |
| `4` | zakázáno (viz níže) |

## Co agent smí

ccc pozná agenta od člověka podle procesů: když příkaz spustí Claude Code
(jeho nástroj Bash), přichází od agenta. Jeho konverzace je ta se sezením
toho Claude Code. Na prostředí nezáleží: agent by ho mohl změnit.

- Konverzace, kterou agent založí, nemůže mít **vyšší oprávnění než agent
  sám**. Pořadí: plan < manual / don't ask < accept edits < auto < bypass.
  Bez `--mode` dostane oprávnění agenta.
- Agenti zakládají konverzace jen **do hloubky 2** (konverzace založená
  agentem smí založit ještě jednu, ta už žádnou) a **nejvýš 10 za hodinu**
  dohromady. Změníš to v Nastavení nebo přes `ccc config agent-depth N`
  a `ccc config agent-per-hour N`.
- Konverzace nemůže `wait` sama na sebe (ani si `send --wait`).
- Co agent dělá, se zaznamenává. Detail konverzace (Dashboard, Enter)
  ukazuje, kdo ji založil, a poslední volání agentů na ni nebo z ní.

Člověk (nad příkazem není žádný Claude Code) žádná omezení nemá.

## Příklady

Koordinátor dá recenzentovi úkol a počká na jeho verdikt:

```sh
id=$(ccc conversation new ~/projekty/web --name reviewer --mode plan --json | jq .conversation)
ccc conversation send "$id" "Review the last commit; answer PASS or FAIL and why." --wait --timeout 900
```

Testy ve vedlejší shellové dlaždici:

```sh
line=$(ccc tile run 7 "pytest -q" --json | jq .line)
ccc tile wait-output 7 --regex "passed|failed|error" --after-line "$line" --timeout 600
ccc tile read 7 --lines 30
```

Počkat, až jiná konverzace skončí, a přečíst, co říká:

```sh
ccc conversation wait shop-api --until done --timeout 1800 && ccc conversation read shop-api
```
