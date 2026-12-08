# Workflow

**Workflow** je tvoje malá automatizace: graf **uzlů**, který daemon ccc
spustí, když ho pustíš, nebo podle plánu. Není vázané na konverzaci ani
na Claude Code — uzel se může zeptat Clauda (nebo jiného agenta),
spustit příkaz v shellu, zavolat HTTP API, rozhodnout mezi dvěma
větvemi, zase je spojit nebo ti poslat upozornění. Něco jako lehké n8n
řízené AI.

(Řetězec agentů nad úkolem jedné konverzace — plán, stavba, recenze —
je něco jiného: [Hooks](hooks.md).)

Zatím se workflow ovládají z [příkazové řádky](command-line.md):
`ccc workflow …`. Karta Workflow, sestavení workflow z popisu a další
spouštěče přijdou (#222).

## Workflow

Workflow je soubor JSON:

```json
{
  "name": "prehled",
  "title": "Ranní přehled",
  "inputs": {"repo": {"default": "nekdo/proj"}},
  "triggers": [{"type": "manual"}, {"type": "schedule", "cron": "0 7 * * 1-5"}],
  "nodes": [
    {"id": "issues", "type": "http",
     "url": "https://api.github.com/repos/{{input.repo}}/issues?state=open",
     "headers": {"Authorization": "Bearer {{secrets.GITHUB_TOKEN}}"}},
    {"id": "shrnuti", "type": "ai", "after": ["issues"], "model": "sonnet",
     "prompt": "Shrň tyhle otevřené issues do pěti odrážek:\n{{issues.body}}"},
    {"id": "posli", "type": "notify", "after": ["shrnuti"], "text": "{{shrnuti.text}}"}
  ]
}
```

- **nodes** (uzly) se spustí, až skončí to, na co čekají (**after**);
  uzly, kterým už nic nebrání, běží **paralelně**. Uzel bez `after`
  začne hned.
- Každý uzel vrátí objekt JSON; pozdější uzel ho použije jako
  `{{uzel.pole}}`, hlouběji `{{issues.json.0.title}}`. Vstupy běhu jsou
  `{{input.nazev}}`, tvá tajemství `{{secrets.NAZEV}}`, běh `{{run.id}}`.
  `| quote` hodnotu ošetří pro shell (`{{shrnuti.text | quote}}`),
  `| json` ji zapíše jako JSON. Uzel smí použít jen uzly, na které
  (i nepřímo) čeká — jinak to import řekne.
- **triggers** (spouštěče): `manual` (`ccc workflow run`) a `schedule`
  se vzorem cronu (minuta hodina den měsíc den-v-týdnu, jako u
  [rutin](routines.md)). Zmeškaný čas se spustí jednou, až daemon zase
  běží.
- **concurrency** (1–10, výchozí 1): kolik běhů workflow smí jet
  najednou; ostatní čekají ve frontě.

## Uzly

| type | dělá | vrátí |
|---|---|---|
| `ai` | zeptá se Claude Code (`prompt`, volitelně `model`, `folder`) — nebo agenta [command profilu](agents.md) (`agent`). **Plná oprávnění**: smí měnit soubory a spouštět příkazy ve své složce (výchozí: domovská). `"json": true` = odpověď musí být JSON | `text`, `json` |
| `shell` | spustí `command` přes `/bin/sh` ve `folder`, s dalšími `env`. Nenulový návratový kód uzel shodí, pokud není `allow_failure` | `stdout`, `stderr`, `exit_code` |
| `http` | `method` (GET, POST, PUT, PATCH, DELETE, HEAD), `url`, `headers`, `body` (text, nebo JSON poslaný jako JSON). Stav 400 a víc ho shodí, pokud není `allow_failure` | `status`, `headers`, `body`, `json` |
| `if` | porovná `value` operací `op` s `arg`: `equals`, `not_equals`, `contains`, `not_contains`, `matches` (regex), `gt`, `lt`, `gte`, `lte`, `empty`, `not_empty`, `true` | `result`, `value` |
| `merge` | počká na své uzly a pokračuje s těmi, které proběhly | `inputs` |
| `notify` | pošle `text` na Telegram / Discord ([Nastavení](settings.md)) | `sent` |

Za uzlem `if` dá `"after": ["kontrola.true"]` (nebo `kontrola.false`)
uzel na jednu větev: nezvolená větev se **přeskočí**, a s ní všechno, co
na ni čeká — kromě `merge`, který pokračuje s tím, co proběhlo.

Každý uzel může mít `timeout` (sekundy; výchozí AI 3600, shell 600,
HTTP 60), `retries` (0–5) s `retry_delay` (sekundy, výchozí 10) a
`continue_on_error`: jeho chyba se stane výstupem (`{"error": "…"}`) a
běh pokračuje. Jinak uzel, který selže, ukončí běh jako **neprošlý** a
dostaneš upozornění.

## Tajemství

API klíče a tokeny do souboru workflow nepatří. Ulož je přes
`ccc workflow secrets set NAZEV` (zeptá se na hodnotu, nebo ji přečte ze
standardního vstupu) a používej jako `{{secrets.NAZEV}}`. Jsou v
`~/.local/share/ccc/secrets.json`, čitelné jen pro tebe, už se nikdy
neukážou (`secrets list` ukáže názvy) a v tom, co běh ukládá, i v
upozorněních jsou zamaskované.

## Spuštění a sledování

```
ccc workflow import prehled.ccc-workflow.json        # ukáže všechno, co dělá
ccc workflow import prehled.ccc-workflow.json --yes  # …a uloží ho
ccc workflow run prehled -i repo=nekdo/jiny          # spustí ho daemon
ccc workflow run prehled --now                       # spustí ho tady a hned
ccc workflow runs                                    # běhy od nejnovějšího
ccc workflow log 12                                  # co který uzel dostal a vrátil
```

Import před uložením ukáže každý příkaz, adresu a prompt workflow: cizí
workflow běží na tvém stroji s tvými oprávněními, tak si ho přečti.
`disable` / `enable` vypne a zapne jeho plán, `stop BĚH` zastaví běh
(běžící uzel ukončí), `export NÁZEV SLOŽKA` zapíše
`NÁZEV.ccc-workflow.json`. Když se daemon ccc zastaví uprostřed běhu,
běh skončí jako neprošlý.
