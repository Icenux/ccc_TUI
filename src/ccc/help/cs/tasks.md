# Fronta úkolů

Každá konverzace má **frontu úkolů** — zprávy, které ccc posílá Claudovi
jednu po druhé, v téže konverzaci. Další odejde, jakmile Claude dokončí
předchozí, ať se díváš, nebo ne: můžeš si nachystat práci na celý večer
a ccc zavřít.

V [Konverzacích](conversations.md) stiskni `T` (Shift+T) a otevře se fronta vybrané
konverzace. Klávesa `t` kdekoli otevře **Úkoly a routiny**: všechny úkoly, které ještě
čekají v kterékoli konverzaci (horní tabulka; dokončené se tu neuchovávají), nad
[routinami](routines.md). `+` přidá, `e` / `Enter` upraví, `Delete` smaže,
`Ctrl+↑` / `Ctrl+↓` změní pořadí — v tabulce, kde je kurzor.

![Fronta úkolů](../../../../docs/screenshots/tasks.png)

## Klávesy

| Klávesa | |
|---|---|
| `a` | přidá úkol |
| `e` / `Enter` | upraví vybraný úkol |
| `Delete` | po dotazu ho odebere (v historii zůstane jako přeskočený) |
| `Ctrl+↑` / `Ctrl+↓` | posune ho nahoru / dolů |
| `p` | pozastaví / obnoví celou frontu (úkol, který už běží, doběhne) |
| `o` | zapne / vypne [automatické pokračování](limits.md) |
| `s` | při vyčerpání limitu [přesunout na jiný účet](limits.md#přesun-na-jiný-účet): podle Nastavení → ano → ne (jen když je přidaný další účet Claude) |
| `Esc` | zavře |

Horní řádek ukazuje, jestli je zapnuté automatické pokračování a jestli
fronta běží, nebo je pozastavená.

## Přidání úkolu

`a` otevře editor: napiš úkol (může mít víc řádků), nastav, kdy smí
začít, a ulož ho přes `Ctrl+S` (`Esc` ruší). `@` nabídne soubory
konverzace jako v poli pro zprávu — viz
[Zmínky souborů](conversations.md#zmínky-souborů).

**Spustit v:**

| Napíšeš | Začne |
|---|---|
| *(nic)* | co nejdřív |
| `23:00` | dnes ve 23:00 — zítra, pokud ten čas už minul |
| `2026-11-02 08:30` | v tento den a čas |
| `reset` | hned po příštím obnovení limitů účtu konverzace (nejbližším z těch, které jeho tarif má) |

Úkol naplánovaný na později **drží své místo** ve frontě, takže úkoly za
ním čekají taky. Seznam úkolů má sloupec *Kdy* a řádek pod konverzací
říká, kdy začne další úkol (*Další úkol v 23:00*).

## Jak se úkol posílá

- **Claude Code vedle ccc** (konverzace založené přes `N`): ccc úkol
  vloží, jako bys ho napsal(a), i když Claude pracuje nebo čeká na něco
  na pozadí. Claude Code si ho přečte během svého tahu nebo hned po něm,
  stejně jako to, co napíšeš do jeho terminálu. Odpověď je přímo
  v Claude Code. ccc počká jen tehdy, když je na obrazovce dialog
  (schválení nástroje, otázka, důvěra ve složku), kde by Enter vybral
  volbu, a když je dosažen limit využití.
- **Konverzace na pozadí:** každý úkol je jeden běh `claude -p`; odpověď
  se objeví v přepisu v ccc.
  V git repozitáři se výsledek může commitnout — viz [Git](git.md).

Pole pro zprávu pod konverzací na pozadí přidává na konec stejné fronty.

## Když se něco pokazí

Když úkol selže, fronta se zastaví (`✖`) a čeká na tebe — sama to nikdy
nezkouší znovu a nepálí ti limit. `r` selhaný úkol spustí znovu. Viz
[Limity využití a zablokované fronty](limits.md).
