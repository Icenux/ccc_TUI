# Limity využití a zablokované fronty

Tvé předplatné Clauda má limity využití. Které — **5hodinové** okno,
**týdenní**, limit jednoho modelu — záleží na tarifu (Pro, Max, …)
a Anthropic je může měnit. ccc si žádné nedomýšlí: čte limity, které
Anthropic pro účet hlásí — které existují, které teď platí, jak jsou plné,
kdy se obnoví a jestli účet za nimi nesou dál kredity — a plánuje podle nich,
takže práce ve frontě nikdy neselže jen proto, že došel limit. Čísla jsou
stejná jako v [Analytice](analytics.md).

Každý [účet](settings.md) má své limity: konverzace čeká jen na limity
účtu, pod kterým běží, nikdy na limity jiného.

## Když dojde limit

- Než ccc pošle úkol, zkontroluje využití. Dokud je okno vyčerpané,
  úkol ani nezačne; čeká na obnovení toho okna.
- Pokud Claude narazí na limit uprostřed úkolu, ccc počká na obnovení
  a pak pokračuje. Pokud už úkol ke Claudovi dorazil, ccc místo
  opakování celého úkolu pošle krátkou zprávu *pokračuj* (text je
  v [Nastavení](settings.md)).
- Čekání přežije restart: čas obnovení se ukládá.

Co se stane po obnovení, záleží na přepínači **automatické pokračování**
konverzace (výchozí zapnuto; nastavíš ho při
[zahájení konverzace](new-conversation.md) nebo klávesou `o`
ve [frontě úkolů](tasks.md)):

| Automatické pokračování | Stav | Po obnovení |
|---|---|---|
| zapnuto | `čeká na opakování` `‖` | pokračuje sama |
| vypnuto | `pauza na limitu` `‖` | čeká na tebe: stiskni `r` (nebo pošli zprávu) |

## Přesun na jiný účet

Máš-li na počítači víc [účtů Claude](settings.md), konverzace nemusí
čekat: může pokračovat pod jiným účtem i s celou historií.

- **Ručně:** `A` v [Konverzacích](conversations.md), na
  [Přehledu](dashboard.md) nebo v detailu konverzace. Okno vypíše tvé
  ostatní účty Claude s tím, jak plné mají limity, nahoře ten
  s největší rezervou. Vybereš `Enter`.
- **Samo při limitu:** v [Nastavení](settings.md) → Účty zaškrtni
  *Při vyčerpání limitu přesunout konverzaci na jiný účet, který má
  volno*. Konverzace si to může nastavit jinak: *podle Nastavení / ano /
  ne* při [zahájení](new-conversation.md) nebo `s` v její
  [frontě úkolů](tasks.md). Při vyčerpání limitu (nebo nad tvou rezervou)
  ji pak ccc přesune na nejméně využitý přihlášený účet Claude a ona tam
  pokračuje. Když žádný účet volno nemá, čeká jako výše.

Co přesun udělá:

- ccc zkopíruje session konverzace (přepis, výsledky nástrojů,
  subagenty a body, na které se vrací `/rewind`) do složky nového účtu
  a pokračuje v ní tam přes `--resume`. Starý účet si svou kopii nechá,
  nic se nemaže.
- Claude Code interaktivní konverzace se spustí znovu pod novým účtem.
  Když v ní Claude zrovna pracuje, přesun počká, až doběhne.
- Konverzace, která čekala na limit starého účtu, pokračuje hned.
- První zpráva na novém účtu znovu načte celou konverzaci (nic z ní tam
  ještě není v mezipaměti), takže dlouhá konverzace nový účet zpočátku
  stojí víc.
- MCP servery, pluginy a agenti jsou ty nového účtu (každý účet má své).
- Konverzace zůstane pod novým účtem; po obnovení limitu starého účtu ji
  ccc nevrací.

Přesouvají se jen konverzace Claude Code: agent / API, který není
Claude Code, má vlastní historii. Každý přesun ohlásí
[notifikace](notifications.md) a workflow na něj může reagovat
(`account.switched`, viz [Workflow](workflow.md)). Z příkazové řádky:
`ccc conversation account`, `ccc conversation auto-switch`
a `ccc profile auto-switch` ([příkazová řádka](command-line.md)).

## Rezerva využití

Chceš si část limitu nechat pro sebe? Nastav **rezervu využití**
v [Nastavení](settings.md) (Vypnuto, nebo 50–95 %). S rezervou 80 %
úkoly z fronty nezačnou, dokud je 5hodinové nebo týdenní okno na 80 %
a víc; pokračují po obnovení toho okna. Úkol, který už běží, doběhne.
Analytika ukazuje aktuální nastavení.

## Zablokovaná chybou

Fronta se zastaví — `✖` a stav `zablokovaná chybou` — když úkol selže
ze skutečného důvodu: Claude Code skončil chybou, selhal nástroj, zmizela
relace Claude Code té konverzace. ccc takový úkol sám nikdy nezkouší
znovu, takže se nemůže zacyklit a pálit ti limit.

Jak se to dozvíš:

- `✖` před konverzací v Konverzacích a na Přehledu a červený počet
  *zablokované* v souhrnu Přehledu;
- řádek pod konverzací: *✖ Zablokováno: (chyba) — stiskni r pro nový
  pokus*;
- červené tlačítko **Znovu spustit frontu (r)** vlevo v Konverzacích
  a v detailu fronty;
- zpráva na Telegram / Discord, pokud je máš nastavené
  ([Nastavení](settings.md)).

Co dělat: podívej se na chybu (Konverzace, nebo poslední chyba v detailu
fronty — `Enter` na Přehledu), odstraň příčinu a stiskni `r`.
**`r` znovu spustí úkol, který selhal**, ještě před zbytkem fronty.

Pokud chceš selhaný úkol radši zahodit: pozastav frontu (`T`, `p`),
stiskni `r`, smaž úkol ve frontě (`Delete`) a frontu obnov (`p`).
