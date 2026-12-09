# Myš

V ccc jde všechno z klávesnice; myš dělá totéž tam, kde je po ruce
rychleji. Vyber si podle chvíle.

## Na obrazovkách ccc

| Kde | Klik | Dvojklik | Pravé tlačítko |
|---|---|---|---|
| řádek seznamu (konverzace, úlohy, poznámky, workflow, …) | vybere ho | otevře ho (jako `Enter`) | vybere ho, pak menu |
| menu vlevo | otevře pohled | | |
| lišta kláves dole | stiskne klávesu | | |
| klávesa v řádku nápovědy pod dialogem nebo panelem (`y / Enter ano`) | stiskne klávesu | | |
| tlačítka, záložky, zaškrtávátka | jako všude | | |

**Menu pravého tlačítka** ukáže, co se dá na daném místě dělat – stejné
klávesy, jaké ukazuje lišta kláves, potom ostatní klávesy obrazovky, každou
s její klávesou vpravo, takže menu klávesy i učí. Klávesa, kterou jsi
změnil v Nastavení → Klávesové zkratky (nebo `ccc keys`), se ukáže tak,
jak jsi ji nastavil. Vybírá se klikem, nebo `↑` `↓` a `Enter`, nebo
klávesou položky; `Esc` nebo klik vedle menu zavře.

Pravé tlačítko uvnitř terminálu, který ccc ukazuje (Claude Code vedle ccc),
patří tomu programu, ne ccc.

## Na boardu

| Myš | |
|---|---|
| tažení hranice mezi dvěma dlaždicemi | změní jejich velikost; board si ji pamatuje i po změně velikosti okna |
| `Alt` + tažení z jedné dlaždice na druhou | prohodí je (jako `Ctrl`+šipky v režimu rozložení) |
| klik na titulek dlaždice | klávesnice do té dlaždice |
| pravé tlačítko na titulku nebo hranici dlaždice | menu dlaždice |
| tažení uvnitř dlaždice | vybírá text, jako dosud |
| pravé tlačítko uvnitř dlaždice | dostane ho program v ní (Claude Code, shell) |

**Menu dlaždice**: nový shell vedle dlaždice nebo pod ní (v její složce),
dlaždice přes celé okno (`z`, znovu: zpět), prohodit ji s jinou (režim
rozložení), spustit znovu, co běželo před restartem (když to dlaždice
nabízí), sundat ji z boardu a pět rozložení boardu.

V seznamu boardů a dlaždic v ccc dává pravé tlačítko menu toho seznamu
(upravit board, sundat dlaždici, zavřít záložku, rozložení).

Mimo board tmux ccc hranice nepřesouvá a vlastní menu tmuxu neukazuje:
okno si ccc rozkládá samo.

Myš na boardu potřebuje tmux 3.0 nebo novější (vyzkoušeno s 3.2, 3.4 a 3.8).
