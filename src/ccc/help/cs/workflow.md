# Workflow

**Workflow** je tvoje malá automatizace: graf **uzlů**, který daemon ccc
spustí, když ho pustíš, nebo podle plánu. Není vázané na konverzaci ani
na Claude Code — uzel se může zeptat Clauda (nebo jiného agenta),
spustit příkaz v shellu, zavolat HTTP API, rozhodnout mezi dvěma
větvemi, zase je spojit nebo ti poslat upozornění. Něco jako lehké n8n
řízené AI.

(Řetězec agentů nad úkolem jedné konverzace — plán, stavba, recenze —
je něco jiného: [Hooks](hooks.md).)

Klávesa `W` otevře kartu **Workflow**; všechno z ní jde i z
[příkazové řádky](command-line.md): `ccc workflow …`.

## Karta Workflow

- Nahoře tvá **workflow**: jestli je zapnutý plán, spouštěče, další běh
  a jak dopadl poslední.
- Uprostřed vybrané workflow jako **graf**: rámeček za každý uzel, uzly,
  které běží paralelně, vedle sebe, u každého, na co čeká (`← a, b`). U
  běhu každý rámeček ukazuje, jak dopadl: ✓ hotovo, ▶ běží, ✗ selhal,
  – přeskočeno, ↺ převzato, ○ ještě ne.
- Dole jeho **běhy**. Enter tam přesune; Enter na běhu ukáže každý uzel:
  co dostal, co vrátil, nebo proč selhal. Tam **Znovu od tohoto uzlu**
  (`r`) spustí nový běh, který převezme, co vrátily uzly před ním, a ten
  uzel i všechno za ním spustí znovu — až opravíš, proč selhal. `x` běh
  zastaví.

`+` vytvoří workflow a `e` ho upraví ve formuláři: název, titulek, plán
(cron), události, jestli jde spustit ručně, kolik běhů smí jet najednou a vstupy
(`název=výchozí` na řádek); vlevo uzly (`+` přidá uzel typu vybraného
pod tlačítky, `↑` `↓` posouvají, `✕` maže), vpravo vybraný uzel — id,
typ, na co čeká a pole jeho typu. Uložení zkontroluje celé workflow a
řekne, co je špatně. `E` ho místo toho upraví jako JSON v editoru. `r`
ho spustí (zeptá se na vstupy), mezerník vypne a zapne plán a události, `i`
importuje soubor (nejdřív ukáže všechno, co dělá), `f` nainstaluje
workflow z repozitáře git a `F` vybrané z něj aktualizuje
([Sdílení workflow](#sdílení-workflow-git)), `o` ho exportuje, Del ho smaže.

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
- **triggers** (spouštěče): `manual` (`ccc workflow run`), `schedule`
  se vzorem cronu (minuta hodina den měsíc den-v-týdnu, jako u
  [rutin](routines.md); zmeškaný čas se spustí jednou, až daemon zase
  běží) a události — viz *Události* níže.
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
| `approval` | zeptá se tě (`text`, pošle ho i na Telegram / Discord) a čeká: **Schválit** (`p`) nebo **Zamítnout** (`d`) v běhu, nebo `ccc workflow approve / reject BĚH [--note …]`. Zamítnutý uzel selže | `approved`, `note` |
| `conversation` | vloží `prompt` do [fronty úkolů](tasks.md) konverzace `conversation` (název nebo id) a počká na odpověď | `status`, `text`, `conversation` |
| `workflow` | spustí jiné workflow `workflow` se vstupy `inputs` (`{"nazev": "hodnota"}`) a počká na něj; nejvýš 5 do hloubky | `run`, `status`, `outputs` |
| `wait` | počká `seconds` sekund, nebo `until` do času (`HH:MM`) | `waited` |
| `forge` | akce na GitHubu nebo serveru Forgejo / Gitea (`platform`, `server`, `repo`): `comment` (`number`, `body`), `create_issue` (`title`, `body`, `labels`), `close_issue` (`number`), `add_labels` (`number`, `labels`: `a, b`), `create_pr` (`title`, `body`, `head`, `base`); `token_secret` je název tajemství s tokenem | `status`, `json`, `url` |
| `file` | `read`, `write`, `append` (`content`) nebo `list` složky (`action`, `path`) | `content`, `size` / `path`, `bytes` / `files` |
| `loop` | spustí `node` (uzel bez id a after) pro každou položku `items` (`{{issues.json}}`: seznam), `concurrency` najednou; uvnitř `{{item}}` a `{{index}}` | `results`, `count` |
| `set` | sestaví objekt z `values` (`{"title": "{{issue.json.title}}"}`); hodnota, která je jen `{{x}}`, ponechá seznamy a objekty, jak jsou | názvy z `values` |

Za uzlem `if` dá `"after": ["kontrola.true"]` (nebo `kontrola.false`)
uzel na jednu větev: nezvolená větev se **přeskočí**, a s ní všechno, co
na ni čeká — kromě `merge`, který pokračuje s tím, co proběhlo.

Každý uzel může mít `timeout` (sekundy; výchozí AI 3600, shell 600,
HTTP 60), `retries` (0–5) s `retry_delay` (sekundy, výchozí 10) a
`continue_on_error`: jeho chyba se stane výstupem (`{"error": "…"}`) a
běh pokračuje. Jinak uzel, který selže, ukončí běh jako **neprošlý** a
dostaneš upozornění.

## S Claudem

`A` v kartě Workflow (nebo `ccc workflow new "…"`) požádá Clauda, aby
**napsal workflow podle tvých slov**: co ho spouští, co volá, co ti
řekne. Když je vybrané workflow, může ho místo toho **změnit**, jak
řekneš (`ccc workflow change NÁZEV "…"`). Claude zná formát, názvy tvých
tajemství (nikdy hodnoty) a tvé agenty; co napíše, se zkontroluje jako
každé workflow — špatné se jednou vrátí Claudovi s chybou — a ukáže se
ti, změna jako řádky, které přidává a ubírá. Nic se neuloží, dokud
nestiskneš Uložit (nebo nezadáš `--yes`).

Když běh **selže**, `a` v běhu (nebo `ccc workflow explain BĚH`) se
Clauda zeptá proč: dostane uzel, co dostal, jeho chybu a co vrátily uzly
před ním. Když workflow jde opravit jeho změnou, Claude navrhne i
opravené workflow; **Použít opravu** (`--apply`) ho uloží — pak spusť
běh znovu od toho uzlu.

Claude tady jen čte: když píše nebo vysvětluje, nic nespouští ani
nemění.

## Události

Kromě ručně a podle plánu se workflow může spustit samo, když se něco
stane — jen když je **zapnuté** (mezerník, `ccc workflow enable`). Co
běh spustilo, je v jeho uzlech `{{event.…}}`. V editoru se události
píšou jako jeden spouštěč JSON na řádek:

| spouštěč | spustí běh | `{{event.…}}` |
|---|---|---|
| `{"type": "webhook"}` | při POST na [API](android-api.md) ccc `/api/v1/hooks/NÁZEV` s vlastním tokenem workflow (hlavička `X-CCC-Token` nebo `?token=`). `u` v kartě (`ccc workflow webhook NÁZEV --new`) vytvoří token a ukáže adresu; pole JSON pojmenovaná jako vstupy je vyplní | `body`, `headers`, `query` |
| `{"type": "github", "repo": "owner/name", "what": "issues"}` | za každou novou issue (nebo `"pulls"`) repozitáře na GitHubu; `"token_secret": "NAZEV"` pro soukromý; kontroluje se každých `every` minut (5) | `item` |
| `{"type": "forgejo", "server": "https://…", "repo": "owner/name", "what": "pulls"}` | totéž na serveru Forgejo / Gitea | `item` |
| `{"type": "poll", "url": "https://…", "items": "data", "key": "id"}` | za každou novou položku seznamu JSON na adrese (`items`: kde je seznam v odpovědi; `key`: čím se položky liší; `headers` s `{{secrets.NAZEV}}`) | `item` |
| `{"type": "file", "path": "~/slozka"}` | když se změní soubor nebo cokoli ve složce; kontroluje se každých `every` sekund (60) | `path`, `changed` |
| `{"type": "conversation", "conversation": "shop", "on": "done"}` | když skončí úkol konverzace (prázdné: jakékoli) — `done`, `error` nebo `any` | `conversation`, `status`, `prompt`, `text` |
| `{"type": "workflow", "workflow": "build", "on": "failed"}` | když skončí běh jiného workflow — `succeeded`, `failed` nebo `any` | `workflow`, `run`, `status`, `error` |

První pohled na zdroj si jen zapamatuje, co tam je: issues, soubory
nebo úkoly z dřívějška běhy nespustí.

### Události ccc

`{"type": "ccc", "on": "worktree.created"}` spustí běh, když něco udělá
samo ccc — `on` je jedna událost, jejich seznam nebo skupina
(`"conversation.*"`, `"*"`). `conversation`, `folder` a `board` ji zúží:
`{"type": "ccc", "on": "task.failed", "conversation": "shop"}` (název nebo
id), `"folder": "~/projekty"` (ta složka a všechno v ní).

| `on` | kdy | `{{event.…}}` |
|---|---|---|
| `conversation.created` | vznikla konverzace (TUI, `ccc conversation new`, API) | `conversation_id`, `conversation`, `folder`, `mode`, `account`, `parent_id` |
| `conversation.archived` / `conversation.deleted` | archivovaná / smazaná | `conversation_id`, `conversation`, `folder` |
| `approval.waiting` | konverzace čeká, až [schválíš](approvals.md) nástroj | `conversation_id`, `conversation`, `folder`, `request_id`, `tool`, `input` |
| `limit.hit` | konverzace se zastavila na [limitu](limits.md) | `conversation_id`, `conversation`, `folder`, `window` (`5h` / `week`), `reset_at`, `waits` (`auto` / `you`) |
| `limit.reset` | po resetu pokračuje sama | `conversation_id`, `conversation`, `folder` |
| `account.switched` | přesunula se na jiný [účet](limits.md#přesun-na-jiný-účet) | `conversation_id`, `conversation`, `folder`, `from`, `to` (`""` = výchozí účet), `reason` (`manual` / `limit`) |
| `task.failed` | úkol skončil chybou | `conversation_id`, `conversation`, `folder`, `item_id`, `prompt`, `error` |
| `worktree.created` | ccc založilo konverzaci vlastní git worktree | `path`, `branch`, `repo`, `conversation_id`, `conversation` |
| `worktree.removed` | složka toho worktree zmizela (`git worktree remove`) | totéž |
| `tile.state` | agent ve shellové dlaždici [boardu](board.md) změnil stav: `working`, `blocked`, `idle`, `unknown` nebo `none` (žádný agent) | `tile`, `board_id`, `board`, `folder`, `state`, `previous`, `agent` |
| `notification` | ccc vytvořilo [notifikaci](notifications.md) | `id`, `category`, `text` |
| `ccc.started` / `ccc.updated` | daemon ccc nastartoval / běží nová verze | `version` (`previous`) |

Každá událost má navíc `on` (svůj název) a `at`. Typická je **příprava**
nového worktree:

```json
{"name": "bootstrap", "triggers": [{"type": "ccc", "on": "worktree.created"}],
 "nodes": [{"id": "deps", "type": "shell", "folder": "{{event.path}}",
            "command": "cp {{event.repo | quote}}/.env . && npm ci"}]}
```

Události daemon uvidí do několika sekund, ať vzniknou kdekoli. Událost,
která přišla z běhu workflow, to samé workflow znovu nespustí (ani žádné
hlouběji než 5 v takovém řetězu — i přes `ccc conversation …` v jeho uzlu
Shell), a jedno workflow spustí z událostí ccc nejvýš 20 běhů za minutu.
Události starší než 10 minut (z doby, kdy bylo workflow vypnuté) nespustí
nic.

## Sdílení workflow (git)

Repozitář workflow je README a workflow jako soubory JSON v obvyklém
formátu (co zapíše `ccc workflow export`) — v jeho hlavní složce nebo ve
`workflows/`:

```
README.md
workflows/bootstrap.ccc-workflow.json
workflows/notify-approvals.ccc-workflow.json
```

```
ccc workflow install https://git.example.ts.net/nekdo/proj           # nejdřív všechno ukáže
ccc workflow install https://git.example.ts.net/nekdo/proj#v1 --yes  # větev, tag nebo commit
ccc workflow install file:///home/user/projekty/flows --path ci --yes
ccc workflow update bootstrap        # změna jako diff; --yes ji převezme
ccc workflow list                    # ukáže, odkud které je
```

Repozitář se naklonuje do mezipaměti ccc. Než se cokoli uloží, uvidíš,
co každé workflow dělá: spouštěče, každý příkaz, adresu a prompt, a
**tajemství**, která potřebuje (s poznámkou *nenastaveno*, když je
nemáš). Nainstalovaná workflow jsou **vypnutá** — nic nespustí, dokud je
nezapneš (mezerník, `ccc workflow enable`); nová instalace téhož
repozitáře nechá zapnuté, co jsi zapnul. Tajemství nikdy nejsou součástí
workflow: nastav je přes `ccc workflow secrets set NÁZEV`. Tvoje workflow
stejného názvu se nahradí jen s `--replace`. ccc si pamatuje, odkud
které je (adresa, ref, soubor a commit): `update` ho stáhne znovu a ukáže,
co se změnilo; jestli je zapnuté, zůstane. V kartě Workflow: `f`
(Instalovat z gitu…) a `F` (aktualizace); graf ukazuje, odkud workflow
pochází.

## Tajemství

API klíče a tokeny do souboru workflow nepatří. Ulož je přes
`ccc workflow secrets set NAZEV` (zeptá se na hodnotu, nebo ji přečte ze
standardního vstupu) a používej jako `{{secrets.NAZEV}}`. Jsou v
`~/.local/share/ccc/secrets.json`, čitelné jen pro tebe, už se nikdy
neukážou (`secrets list` ukáže názvy; také v *Nastavení → Předvolby →
Tajemství pro workflow*) a v tom, co běh ukládá, i v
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

**Z telefonu:** [aplikace pro Android](android-api.md) ukáže workflow
a jejich běhy, spustí workflow (zeptá se na vstupy), schválí nebo zamítne
krok, na kterém běh čeká, a zastaví běh. Workflow nemění: úpravy, plán,
import a spuštění znovu od uzlu zůstávají na počítači. Workflow spouští
příkazy a Clauda bez kontroly oprávnění, proto ho telefon smí spustit,
jen když to povolíš na počítači: `ccc api skip-permissions on` (stejně
jako konverzace s „Bypass permissions“, viz [aplikace pro Android](android-api.md)).
