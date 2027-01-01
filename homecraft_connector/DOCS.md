# Homecraft Connector

Připojí tento Home Assistant k Homecraftu **odchozím** spojením (WebSocket přes
Cloudflare). Home Assistant nepotřebuje veřejnou adresu, přesměrování portů ani VPN.

## Spárování

1. Spusť doplněk a otevři jeho panel **Homecraft** v postranním menu HA
   (nebo **Otevřít webové rozhraní** u doplňku).
2. V záložce **Homecraft a bezpečnost** rozbal **Pro technika**, do
   **Přístupový token Homecraftu** vlož token, který ti dal Homecraft, a dej **Uložit**.
3. Nespárovaný doplněk se Homecraftu sám ohlásí jako **žádost o spárování**
   a panel (záložka **Homecraft a bezpečnost**) ukáže velký ověřovací kód
   s odznakem **Čeká na schválení v Homecraftu**.
4. V Homecraftu porovnej **ověřovací kód** u žádosti (tvar `XXX-XXX`) s kódem
   v panelu (je i v **Logu** na řádku `Ověřovací kód: …`). Shodují-li se,
   žádost schval. Doplněk to během desítek sekund zkusí znovu a připojí se.

Ověřovací kód je jen otisk veřejného klíče doplňku, žádné tajemství.
Soukromý klíč zůstává v doplňku (`/data`).

**Záložní cesta** (Homecraft bez žádostí o spárování): párovací kód zkopíruj
tlačítkem **Kopírovat** v **Pro technika** (je i v **Logu** na řádku `Párovací kód: …`), v Homecraftu
otevři projekt → připojení HA → **Homecraft Connector**, vlož kód do
**Pairing code** a dej **Pair**. Pak v panelu dej **Připojit znovu**. Párovací
kód obsahuje jen identifikátor doplňku a jeho veřejný klíč.

## Ingress do doplňků

Homecraft nastavuje Node-RED, Grafanu, InfluxDB, go2rtc a Frigate přes jejich ingress.
Relaci ingressu vytvoří Home Assistant jen správci, proto doplněk potřebuje
**Token správce Home Assistantu**: v profilu správce → **Zabezpečení** →
**Dlouhodobé přístupové tokeny** → vytvořit, vložit do panelu (**Homecraft
a bezpečnost** → **Pro technika**) a **Uložit**.
Jde jen zadat a smazat, nikdy zobrazit, a doplněk ho používá jen na vytvoření
relace ingressu (`/ingress/session`); Homecraftu ho nikdy nepošle. Bez něj
funguje vše ostatní, jen požadavky do doplňků skončí chybou `no_ha_token`.
Doplněk se kvůli tomu připojuje na `ws://homeassistant:<port>`, port HA (`http:`
`server_port`, výchozí 8123) zjistí při startu od Supervisoru. Má-li Home
Assistant certifikát přímo v `http:` (`ssl_certificate`), ingress přes Connector
zatím nefunguje.

## Možnosti

| Volba | Výchozí | Význam |
|---|---|---|
| `server_url` | `wss://agent.homecraft.cz/api/agent/ws` | Adresa Homecraftu. Jen `wss://`, výjimka viz níže. |
| `paused` | `false` | `true` zapne pauzu při každém startu (vypnout ji pak jde jen v panelu do dalšího restartu). |

Přístupový token se do možností **nezadává** (byl by v nich čitelný).
Zadává se v panelu doplňku.

**Jen pro test v LAN:** `server_url` smí být `ws://` (nešifrované), jen když je
adresou privátní IP (`192.168.x.x`, `10.x.x.x`, `172.16–31.x.x`, IPv6 `fd…`
nebo `fe80::…`), např. `ws://192.168.1.20:8000/api/agent/ws` pro vývojový
Homecraft bez Cloudflare. Název hostitele ani `127.0.0.1` nejde. Doplněk při
startu varuje v logu: **přístupový token jde po síti nešifrovaně**.

## Panel

Panel je dostupný jen přes Home Assistant (ingress), nikde jinde neposlouchá.
Mluví k majiteli domu: v hlavičce je logo Homecraft, název domu (název
Home Assistantu, `location_name`; přejmenování se projeví do 10 minut)
a stav spojení. Šest záložek (odkazy `#home`, `#heating`, `#lights`, `#remote`,
`#devices`, `#security`; sedmá **Automatizace**, `#automations`, jen když Homecraft nějakou
nahlásí; staré odkazy `#overview` a `#features` vedou na **Domů**,
`#network` na **Zařízení v síti** a `#audit` na **Homecraft a bezpečnost**):

- **Domů**: při odpojení banner **Homecraft teď nemůže do domu** (bez
  přístupového tokenu místo něj nápověda k jeho zadání, během žádosti
  o spárování k porovnání ověřovacího kódu); bez tokenu správce HA banner
  s odkazem **Doplnit** (otevře **Pro technika**); banner **Slabá baterie
  v hlavici … (N %)** s tlačítkem **Ukázat** (záložka Topení). Tři dlaždice:
  - **Topení**: počet okruhů, hlavic a oken, Topí / Netopí podle okruhů
    (`binary_sensor.heating_state_<okruh>`) a kolik hlavic právě topí, které
    okruhy topí a které jsou v útlumu, venkovní teplota (ze zdroje topení,
    `input_text.heating_outdoor_temperature_source`, jinak
    `weather.forecast_domov`; bez hodnoty se vynechá), slabé baterie
    a otevřená okna. Stav čte doplněk živě z Home Assistantu (jen čte, každých
    30 s). Hlavice a okna okruhů posílá Homecraft v souhrnu features
    (homecraftcz/homecraft#945); bez něj dlaždice ukáže jen „Topení nastavuje
    technik“. Slabá baterie = senzor baterie (`device_class: battery`) na
    stejném zařízení jako hlavice nebo okenní čidlo, pod hranicí
    `input_number.heating_low_battery_threshold` (bez ní 30 %);
  - **Vzdálený přístup**: zapnuto (stejně jako záložka Vzdálený přístup:
    nainstalovaný doplněk Tailscale; s jménem tailnetu), chyba doplňku, nebo
    vypnuto („Nastavuje technik“);
  - **Zařízení v síti**: počet, druhy a nová zařízení ze skenu.

  Dále seznam **Co máte od Homecraftu** (jen features, které si majitel
  nastaví sám: topení a vzdálený přístup, s verzí, stavem a **Nastavit**),
  karta **Váš technik** (kdo
  naposledy spustil Apply, poslední změna, operace za 24 h a odmítnuté, odkaz
  **Co Homecraft dělal**) a **Aktualizace**, jen když nějaká čeká.
- **Topení**: vlevo okruhy z Homecraftu (počet hlavic, topí / útlum) a odkaz
  **Otevřít kartu topení** (pohled okruhu v HA podle atributu `url`
  `binary_sensor.heating_state_<okruh>`, jinak `/lovelace`). Vybraný okruh má
  pět podzáložek (režim, rozvrhy, programy, pravidlo Počasí a připomenutí
  okna se nastavují na kartě topení v HA, ne v panelu):
  - **Hlavice**: název, místnost (z ID entity `climate.<místnost>_valve`),
    teplota, cíl, fáze (rychlý start, doběh, doběh čerpadla, zavřeno, jinak
    topí / drží teplotu) a baterie;
  - **Okna**: stav (zavřeno / otevřeno N min), které hlavice okno zavře,
    varování „Okno nezavírá žádnou hlavici“;
  - **Kotel**: jen čtení (relé kotle `switch.boiler_<okruh>`, doběh čerpadla;
    z Homecraftu zdroj tepla, výkon a blokace taktování, jen ty, které technik
    vyplnil, homecraftcz/homecraft#952);
  - **Doporučení**: **Analyzovat** pošle Homecraftu `heating.advise`
    (homecraftcz/homecraft#337). Homecraft projde posledních 14 dní historie
    okruhu, rozvrhy a profil kotle a vrátí krátké AI shrnutí a nálezy (co
    našel, u koho, co navrhuje a odhad úspory; „Analyzuji… (může to trvat až
    2 minuty)“, panel čeká nejvýš 150 s). Pravidla, která nešlo posoudit,
    jsou sbalená pod **Co se nedalo posoudit**. U nálezu se změnou rozvrhu
    panel ukáže tabulku (rozvrh, čas, staré → nové °C) a tlačítko **Použít**
    (dvakrát, „Opravdu změnit rozvrh?“): pošle `heating.advice_apply` jen
    s ID návrhu, celý návrh drží Homecraft (10 minut) a sám ho zapíše do
    rozvrhu v HA (`scheduler.edit`). Po použití panel spustí analýzu znovu.
    Když se rozvrh mezitím změnil nebo návrh vypršel, panel ukáže hlášku
    Homecraftu a **Analyzovat znovu**. Starší Homecraft: „Tahle verze
    Homecraftu doporučení neumí.“ Panel sám do HA nic nezapisuje a text od
    Homecraftu (i AI shrnutí) vkládá jen jako text, nikdy jako HTML. V auditu
    je `heating.advise` a `heating.advice_apply` (okruh) a k Homecraftu jde
    jméno uživatele HA z ingressu (jen do historie Homecraftu).
    Od 0.29.0 (homecraft-addon#63, homecraftcz/homecraft#984): u návrhů od AI
    štítek **Návrhy od AI**, u změny rozvrhu i posun času (`06:00–08:00 →
    06:30–08:00`), u změny, která topení přidá, **Náklad** („+x kWh týdně
    navíc“). Každý nález má **Nechci**: dialog s nepovinným důvodem (nejvýš
    200 znaků) pošle `heating.advice_decline` jen s ID nálezu. Odmítnutý
    nález zmizí (a s ním nálezy stejného pravidla u stejné hlavice), čísla
    ostatních `[n]` ve shrnutí zůstávají. Pod nálezy je **Co přinesly změny**:
    dny s použitými změnami, co se změnilo a výsledek (nebo kdy bude);
    bez sledování spotřeby v Homecraftu se sekce neukáže.
  - **Domácnost** (pro celý dům, ne okruh): dotazník, který posílá Homecraft
    (`household.get` `questions`, homecraftcz/homecraft#1025; teď kdo tu
    žije, styl topení a poznámky pro poradce). Panel otázky vykreslí podle
    typu (zaškrtávací políčka, jedna z možností, text), novou otázku ukáže bez
    nové verze doplňku. Pod dotazníkem u každé hlavice min a max °C,
    **Neměnit** a poznámka. **Uložit** pošle `household.save`; hodnoty kontroluje
    Homecraft, panel jen tvar a velikost (nejvýš 100 hlavic s nastavením,
    32 KiB). Poradce hodnoty u hlavic nikdy nepřekročí. **Odmítnuté návrhy**
    ukazují, co kdo odmítl a proč; **Zrušit** pošle `household.undecline`
    a poradce návrh může nabídnout znovu. Po uložení nebo zrušení Homecraft
    zahodí rozpracované analýzy, tlačítka u starých nálezů se vypnou.
    Starší Homecraft: „Tahle verze Homecraftu profil domácnosti neumí.“
    V auditu je `household.save`, `household.undecline` a
    `heating.advice_decline` (okruh) s jménem uživatele HA jako u Použít.

  **Názvy a okna přes Homecraft**: majitel přejmenuje okruh (tužka u názvu),
  hlavici (tužka v řádku hlavice; místnost jen čte) a okno, a u okna
  zaškrtne čipy **Zavře:**, které hlavice zavírá. Změny se sbírají v liště
  **Neuložené změny** (**Uložit** / **Zahodit**); **Uložit** je pošle do
  Homecraftu (`heating.save`, homecraftcz/homecraft#946) a ten okruh uloží
  a hned nasadí, bez technika („Nasazuji…“, pak „Uloženo a nasazeno“; nové
  názvy panel ukáže po dalším souhrnu od Homecraftu). Název se přepíše
  v celém HA. Homecraft uložení odmítne, když má technik v topení
  rozpracované změny nebo se HA od posledního nasazení změnil; hlášku
  Homecraftu panel ukáže, jak je, a nic se neuloží napůl. Offline nebo
  vypnuté spojení s Homecraftem: **Uložit** je zakázané s vysvětlením. Doplněk
  pustí jen `POST /api/heating/save` s názvy a hlavicemi okruhu, který
  Homecraft nahlásil (hlavice a okna toho okruhu, názvy do 100 znaků; název
  okruhu nesmí být prázdný, název hlavice nebo okna ano = vrátí se název
  z HA), žádnou jinou operaci; v auditu je `heating.save` (okruh, bez
  názvů). Panel posílá jen pole, na která majitel sáhl, takže nepřepíše
  novější změnu technika; po odmítnutí je drží dál.
  **Přidat a odebrat zařízení** (homecraftcz/homecraft#1011): pod hlavicemi
  **+ Přidat hlavici**, v editoru hlavice **Odebrat z okruhu** (zmizí i z oken
  a teploměrů), na záložce Okna **+ Přidat okno** (čidlo, název, které
  hlavice zavře) a **Odebrat**, pod hlavicemi **Teploměry místností**
  (teplota a vlhkost z `sensor.heating_rooms_<okruh>`, čipy hlavic,
  **+ Přidat teploměr**, **Odebrat**). Výběr nabízí jen zařízení, která už
  jsou v HA (`GET /api/heating/candidates`, jen čtení stavů): hlavice
  žádného okruhu, okenní a dveřní čidla a teploměry, které okruh nemá. Okenní
  čidlo, které se nejmenuje `binary_sensor.<místnost>_window_sensor`, vybrat
  nejde (topení by ho nepoznalo, přejmenuje technik). Ukládá se stejně
  (`heating.save`); Homecraft si před uložením načte inventář HA a výběr
  znovu ověří (zařízení v HA, správný druh, ne hlavice jiného okruhu).
  Když se spojení po
  odeslání přeruší nebo Homecraft do 5 minut neodpoví, panel napíše
  „Spojení se přerušilo, nevíme, jestli se změna uložila – zkontrolujte za
  chvíli.“
  **Co dělá technik**: hlavice, okna a čidla, místnosti, kotel
  a rozvrhy (rozvrhy, programy a teploty mění majitel na kartě topení v HA).
  Stav se čte živě z HA, když je záložka otevřená (každých 30 s).
- **Automatizace** (homecraftcz/homecraft#1164): pravidla, u kterých technik
  dovolil majiteli měnit zařízení (seznamy označené v knihovně `owner: edit`,
  např. světla, vypínače a pohybová čidla automatizací světel). Co ukázat,
  posílá Homecraft v souhrnu features (`rules`: pravidlo, seznamy s čipy
  zařízení, nastavení pravidla jako text). Křížek u čipu odebere zařízení
  a **+ Přidat** nabídne zařízení z HA, která vybere Homecraft
  (`POST /api/features/candidates` → `feature.candidates`; u zařízení, které
  už je v jiném pravidle, je jeho název). Nastavení pravidla je jen
  k přečtení, mění ho technik. **Uložit** pošle změny po pravidlech do
  Homecraftu (`POST /api/features/save` → `feature.save`, nejvýš 50 změn,
  jen nahlášené pravidlo a seznam); ten je ověří (zařízení v HA, zapnuté,
  správný druh, povinný seznam nezůstane prázdný), uloží a nasadí jen tuto
  feature, a když má technik rozpracované změny, odmítne. Hlášku Homecraftu
  panel ukáže, jak je. V auditu je `feature.save` (feature/pravidlo, bez
  zařízení).
- **Světla a relé** (#94): Shelly žárovky a relé, jejichž nastavení drží
  Homecraft (profily zařízení, homecraftcz/homecraft#1239). Při prvním
  otevření záložky panel načte profily a zařízení (`GET /api/lights` →
  `devices.get`) a hned je zkontroluje (`POST /api/lights/check` →
  `devices.check`; Homecraft čte zařízení přes `shelly.read`). Pilulky
  ukážou, kolik je v pořádku, změněno v zařízení, offline, s heslem nebo
  s chybou; odznak v navigaci je počet změněných. Vlevo žárovky a relé,
  vpravo detail: při změně **Vrátit** zapíše hodnotu Homecraftu do zařízení
  (`POST /api/lights/sync` → `devices.sync`, 1–100 ID) a **Ponechat** uloží
  hodnotu ze zařízení do profilu nebo do vlastních hodnot zařízení (podle
  přepínače **Úprava platí pro**). Pole, která vyžaduje pravidlo světla, jsou
  zamčená. Karta **Profily** upraví profil na místě a přidá nový. Neuložené
  změny ukáže spodní pruh; **Uložit a nahrát** pošle celé profily
  (`POST /api/lights/save` → `devices.save`, nejvýš 64 KiB) a Homecraft je
  uloží a zapíše do dotčených zařízení hned, bez Planu. Homecraft čeká na
  zařízení až 30 s, panel tedy 90 s. V auditu je `devices.*` s cílem
  „Světla a relé“.
- **Vzdálený přístup** (Tailscale): návod, jak přidat další telefon nebo
  počítač. Zapnutý je, když je v HA nainstalovaný doplněk Tailscale (kdokoli
  ho nainstaloval). Údaje bere z doplňku: stav, verzi a volby ze Supervisoru,
  název zařízení a tailnet (MagicDNS doménu `…ts.net`) z jeho vlastního
  webového rozhraní (`tailscale web --readonly`, `GET /api/data`) přes ingress
  HA. Na ingress potřebuje token správce HA (Pro technika); bez něj, nebo
  když doplněk neodpoví, vezme tailnet, který nahlásil Homecraft. Údaje
  z doplňku si pamatuje 10 minut.
  - **Zapnuto**: adresa domu `https://<název HA v Tailscale>.<tailnet>`
    s **Kopírovat adresu** (když HA kopírování nedovolí, panel adresu označí
    k Ctrl+C). Tailnet musí končit na `.ts.net`, jinak adresa ani QR kód
    nejsou. Když doplněk Tailscale nemá zapnuté HTTPS (`share_homeassistant`,
    u starších verzí `proxy`), panel místo adresy a QR kódu napíše „HTTPS
    adresa není zapnutá, technik zapne proxy v doplňku Tailscale“.
    **Aktuální nastavení**, každý řádek jen se známou hodnotou:
    tailnet (z doplňku Tailscale, jinak z Homecraftu; nadpis karty říká
    odkud), název HA v Tailscale (z doplňku Tailscale, jinak volba
    `hostname` doplňku, jinak název hostitele HA, upravený jako v Tailscale:
    malá písmena, `_` a mezery jako `-`, ostatní znaky pryč; když nic
    nezbude, `homeassistant`), verze a stav doplňku (ze Supervisoru), HTTPS
    certifikát (doplněk na pozadí ověří TLS spojení na adresu domu, nejvýš
    3 s: „Platí do …“ zeleně, méně než 14 dní do konce žlutě; certifikát,
    který neprojde ověřením, „Certifikát neplatí – dejte vědět technikovi“;
    když se spojit nejde, řádek se skryje; platný výsledek si pamatuje hodinu,
    ostatní 5 minut), **Kamery zvenku**
    (jen s feature go2rtc: rychlé přes WebRTC, když má doplněk Tailscale
    vypnutý userspace networking) a **Přístup i k zařízením doma** (vypnuto,
    nebo rozsah sítě). **Zkontrolovat** načte stav znovu a certifikát ověří
    hned, bez paměti. Návod **Přidat
    další zařízení** pro iPhone/iPad, Android, Windows a Mac: instalace
    Tailscale, přihlášení stejným účtem, vypnutí expirace klíče (odkaz do
    admin konzole Tailscale), adresa do aplikace Home Assistant s QR kódem
    (telefony) nebo do prohlížeče (počítače) a automatické připojení (VPN
    On Demand, Trvalá VPN, spuštění po přihlášení). Pozvání člena rodiny
    s vlastním účtem je ve sbalené sekci.
  - **Vypnuto** (doplněk Tailscale není): vysvětlení (co potřebujete, co se
    nainstaluje, jak dlouho) a věta, že vzdálený přístup nastaví technik.
    Panel o nic nežádá.

  Panel nic nezapíná a nastavení Tailscale nemění (to dělá technik
  v Homecraftu). Doplněk nevolá Tailscale API a nemá žádné klíče Tailscale,
  proto nevidí expiraci klíče ani seznam zařízení v tailnetu. QR kód kreslí
  doplněk sám (`GET /api/remote/qr.svg`, knihovna `segno`), nic se nenačítá
  zvenku.
- **Zařízení v síti**: seznam síťových zařízení, viz níže.
- **Homecraft a bezpečnost**: spárování (jen během žádosti o spárování),
  **Co Homecraft dělal**, **Spojení s Homecraftem** (stav, online od,
  ověřovací kód, přepínač spojení, **Posílat chybová hlášení bez osobních
  údajů**) a sbalená sekce
  **Pro technika** (přístupový token, token správce HA, server s **Připojit
  znovu**, párovací kód, verze doplňku). Chybí-li přístupový token nebo token
  správce HA, sekce **Pro technika** se po otevření panelu rozbalí sama.

Na šířce telefonu zůstanou v záložkách jen ikony (u otevřené i název)
a dlaždice jdou pod sebe. Panel má světlý i tmavý vzhled podle systému.

- **Spojení** (**Pro technika** → **Server**): adresa Homecraftu, čas posledního
  spojení, poslední chyba a tlačítko **Připojit znovu** (zkusí to hned, bez čekání;
  otevřené spojení ukončí a naváže znovu).
- **Spojení s Homecraftem** (přepínač v **Homecraft a bezpečnost**): vypnuté =
  doplněk odmítne každý požadavek z Homecraftu chybou `paused` (Plan i Apply
  v Homecraftu skončí chybou) a hned zavře všechna otevřená sezení Homecraftu
  do Home Assistantu. Samotné spojení zůstává navázané, takže zapnutí platí
  hned. Nastavení přežije restart doplňku (`POST /api/pause`).
- **Spárování**: během žádosti o spárování velký ověřovací kód s odznakem
  **Čeká na schválení v Homecraftu**; ověřovací kód je vždy i v **Spojení
  s Homecraftem**. Párovací kód s tlačítkem **Kopírovat** (záložní cesta) je
  v **Pro technika**.
- **Přístupový token Homecraftu**: jde jen zadat, změnit a smazat. Po uložení
  panel ukazuje jen „Token nastaven ✓“; token není vidět v panelu, v nastavení
  doplňku ani v jeho YAML a nepíše se do logu. Uložení i smazání tokenu
  ukončí současné spojení s Homecraftem (nové použije nový token).

  Při výměně tokenu (rotace) pošle Homecraft doplňku nový token sám, po už
  ověřeném spojení (operace `access_token.set`, i během pauzy: týká se jen
  spojení s Homecraftem, ne Home Assistantu). Doplněk ho nejdřív jen odloží
  (panel: „Nový token od Homecraftu čeká na ověření“). Znovu se připojí, až
  doběhnou rozběhnuté požadavky a otevřená sezení, nejpozději ale za 15 minut.
  Každé připojení pak zkusí nejdřív čekající token. Když ho Cloudflare pustí,
  platí (panel: „aktualizován <datum> Homecraftem“, audit
  `access_token.commit`). Když ho odmítne, doplněk se v tomtéž pokusu připojí
  s původním tokenem a čekající zkusí znovu při dalším připojení; odmítnutí
  zapíše do logu a auditu jen jednou. Čekající token nahradí jen další token
  od Homecraftu nebo uložení či smazání tokenu v panelu. Homecraft vidí jen
  otisk tokenu (prvních 16 znaků SHA-256), nikdy token. Nemůže nastavit nic
  jiného než token (adresu serveru ani možnosti ne). Spojení s Homecraftem
  neukládá cookies, takže cookie od Cloudflare Access nikdy nenahradí token.
- **Aktualizace** (na **Domů**, jen když nějaká čeká): karty Homecraftu, které Homecraft v HA
  spravuje a má k nim novější verzi (položka, typ, nainstalovaná a dostupná
  verze). Seznam posílá Homecraft po připojení a při každé změně (operace
  `updates.set`, i během pauzy: týká se jen panelu, ne Home Assistantu).
  Doplněk ho drží jen v paměti a po odpojení ho zahodí. **Aktualizovat** pošle
  Homecraftu zprávu `update.run` (audit `update.run`). Kartu pak nainstaluje
  Homecraft stejně jako Apply (podepsaný soubor přes `file.write`, zdroj
  Lovelace s `?v=`), ve verzi, kterou určí sám; doplněk nic nestahuje. Stav
  řádku: **Probíhá…**, **Hotovo** (zůstane do příští aktualizace seznamu z Homecraftu) nebo chyba
  s tlačítkem **Aktualizovat znovu**. Položku, kterou Homecraft nenabízí, nebo
  druhé kliknutí do 5 s Homecraft nenainstaluje a jen pošle aktuální seznam.
  Při vypnutém spojení s Homecraftem jsou tlačítka zakázaná a nic se nepošle.
- **Co máte od Homecraftu** (na **Domů**): features od Homecraftu, které si
  majitel nastaví sám v panelu (podle `id`: topení, vzdálený přístup; ostatní
  se nezobrazí, nastavuje je technik). Řádek feature: název, instance, verze (a dostupná
  novější), čas posledního Apply, stav **běží** / **aktualizace čeká na
  technika** / **chyba doplňku** (s hláškou),
  soubory (`packages/hfb_*.yaml`) a síťová zařízení, která používá (ta jsou
  i jako odznak u zařízení v záložce **Zařízení v síti**). Odkaz **Otevřít projekt
  v Homecraftu** pošle Homecraft (jen `http`/`https`). Souhrn posílá Homecraft
  po každém Apply a po připojení (operace `features.report`, i během pauzy:
  týká se jen panelu, ne Home Assistantu; v auditu **Features (počet)**).
  Doplněk ho uloží do `/data/features.json` (nejvýš 100 features, delší texty
  odmítne) a panel ho čte při každém načtení.
- **Zařízení v síti**: seznam síťových zařízení domácnosti (název, typ, adresa, jméno
  v síti `*.local`, MAC, webové rozhraní a streamy, poznámka). Řádek ukazuje
  název, typ, IP a jméno v síti, odznak feature, která zařízení používá, ikonu
  pro otevření webového rozhraní a tlačítko pro úpravu; prvních 6 řádků,
  zbytek pod **Zobrazit dalších N**. Filtry s počty: Vše, Nová, Brány Shelly,
  Kamery, NAS a Ostatní. **Přidat** otevře formulář. Zařízení přidané
  ze skenu je **nové** (odznak „nové“), dokud ho někdo nepotvrdí: nad
  seznamem je banner „V síti jsou N nová zařízení – …“ s tlačítky
  **Prohlédnout** (ukáže jen nová) a **Vše v pořádku** (potvrdí všechna;
  potvrzení se uloží jako `seen` a přežije restart). Zařízení z dřívějších
  verzí bez `seen` se berou jako potvrzená, kromě těch ze skenu.
  **Načíst z HA** nabídne zařízení z registru
  HA a z jeho objevování v síti (DHCP, zeroconf, SSDP); už uložená (stejná IP
  nebo MAC) jsou označená a nepřidají se znovu. **Najít v síti** (doporučený sken) projde
  podsíť domácnosti (z Supervisoru `/network/info`; jen soukromá IPv4 nejvýš
  /22) podle profilů Shelly (`/shelly`, jméno `<id>.local`), Kamery (RTSP 554,
  ONVIF 80/8000), NAS (Synology 5000/5001, SMB 445) a Ostatní web (80/443,
  ve výchozím stavu vypnuto). Nejvýš 64 spojení najednou s timeoutem 500 ms,
  /24 trvá do půl minuty. Spouští ho jen člověk z panelu, nikdy Homecraft;
  posílá jen anonymní dotazy do domácí sítě. U už uloženého zařízení jen
  doplní chybějící jméno v síti. Hesla se nezadávají: URL jen `http`, `https`,
  `rtsp` a `rtsps`, bez `jméno:heslo@`. Seznam je v `/data/network_devices.json`
  (přežije restart). Homecraft ho smí jen přečíst (operace
  `network_devices.get`, v auditu **Síť (feature …)**), změnit ho nesmí;
  jen jednou do něj přenese svá dřívější zařízení (`network_devices.import`).
  Počet zařízení je i na dlaždici na **Domů**.
- **Posílat chybová hlášení bez osobních údajů** (v **Homecraft a
  bezpečnost**, ve výchozím stavu vypnuto): přepínač je souhlas zákazníka.
  Hlášení slouží k vylepšování Homecraftu a technikovi k opravě chyb v domě
  (zůstávají přiřazená k domu). Před odesláním je doplněk anonymizuje
  (`errors.anonymize`) podle bílých listin: ID entity zařízení nahradí
  druhem (`climate.*`; automatizace a skripty Homecraftu z logu HA
  zůstanou), oblast vynechá, ze zprávy pošle jen typ chyby (např.
  `TimeoutError`, jinak nic) a ve stopě nechá jen čísla, ano/ne, časy, druhy
  entit a kódy u klíčů `step`, `phase`, `reason`, `action`, `mode`, `rule`,
  `kind`, `result`, `code`; jiný text je `…`. Stejná chyba různých zařízení
  se tím sloučí do jednoho hlášení. Dokud je vypnutý,
  doplněk v Home Assistantu žádné události neodebírá. Zapnutý odebírá
  `homecraft_error` (chyby z Node-RED) a `system_log_event` úrovně `ERROR`
  a `CRITICAL`, ale jen z automatizací a skriptů Homecraftu: logger
  `homeassistant.components.automation.<entita>` nebo `…script.<klíč>`. Rozhoduje
  ID z konfigurace (u automatizace atribut `id` její entity, u skriptu klíč),
  ne ID entity: musí být v `packages/hfb_*.yaml` se značkou `# ha-builder:`
  (feature a verze z balíčku), nebo začínat `hfb_`. Vlastní automatizace
  a skripty zákazníka se neposílají nikdy (ani když jejich entita má ID, které
  by jinak dostala automatizace Homecraftu), traceback (`exception`) také ne, jen první
  řádek zprávy. HA vyvolá `system_log_event` jen s `system_log: fire_event: true`
  a načte ho jen při startu. Se zapnutým souhlasem ho doplněk zapíše jako vlastní
  balíček `packages/homecraft_system_log.yaml` (HA ho sloučí s případným vlastním
  `system_log:` bez `fire_event`) a po vypnutí souhlasu ho smaže; cizí soubor
  stejného jména nemění nikdy. Soubor se nezapíše, když `configuration.yaml` má
  vlastní `system_log:` s `fire_event` (zapnutý stačí, jinak panel napíše, co
  doplnit), když je `system_log:` načtený přes `!include`, když konfigurace
  nenačítá `packages/` (`packages: !include_dir_named packages`, doplní ho Apply
  Homecraftu), nebo když `check_config` hlásí konflikt s jiným nastavením
  `system_log` (soubor se hned smaže, panel ukáže text z HA). Jiná chyba
  v konfiguraci HA soubor nechá a panel ukáže text z HA (HA by restart
  odmítl). Změna platí až po restartu Home Assistantu: panel ukáže
  **Restartovat Home Assistant**, HA se sám nerestartuje nikdy a tlačítko ho
  restartuje jen po čisté `check_config`. Po restartu z panelu, při startu
  doplňku (pozná i restart HA provedený jinak) a tlačítkem **Zkontrolovat
  znovu** doplněk ověří, že události chodí: zapíše do logu HA jeden řádek
  úrovně ERROR loggeru `homecraft.connector` („test of error reports (not an
  error)“) a počká na jeho `system_log_event` (Homecraftu se nikdy neposílá).
  **Zkontrolovat znovu** po opravě vlastní konfigurace soubor zapíše, jakmile
  to konfigurace dovolí. Recorder
  ukládá `system_log_event` do historie jako každou jinou událost, tedy každé
  varování a chybu HA po dobu `purge_keep_days`; doplněk nastavení recorderu
  nemění, kdo to nechce, doplní `recorder: exclude: event_types:
  [system_log_event]` (odběr doplňku to neovlivní). Posílají se jen pole
  z pevného seznamu v kódu doplňku (feature, verze, druh, kód, zdroj, uzel,
  druh entity, okruh, typ chyby, stopa rozhodnutí nejvýš 50
  plochých záznamů a 12 kB), ostatní se zahodí. Stejná chyba odejde hned
  a pak nejvýš jednou za 10 minut jako jedno hlášení s počtem výskytů.
  Homecraftu jde zprávou `errors.report` po stávajícím spojení (nejvýš 20
  hlášení v jedné zprávě). Bez spojení s Homecraftem nebo při pauze doplněk
  události neodebírá a čekající hlášení zahodí, nic se neukládá na disk ani
  do logu. Nastavení přežije restart.
- **Co Homecraft dělal** (audit): posledních 200 operací po 20 na stránku
  (**Novější** / **Starší**; `GET /api/audit?offset=&limit=&refused=1`), filtr
  **Vše** / **Odmítnuté** s počty. Řádek: čas, operace česky (např. „Ovládal zařízení
  climate.set_temperature“, „Zapsal soubor“), pod ní cíl a výsledek
  **provedeno** / **odmítnuto doplňkem** / **spojení vypnuto** / chyba (trvání
  v nápovědě výsledku).
  Cíl je typ příkazu WebSocketu, metoda a cesta HTTP nebo cesta souboru,
  u odeslané zprávy s chybovými hlášeními (`errors.report`) jen počet hlášení a jejich kódy,
  nikdy obsah souborů, těla požadavků, stopa, zpráva ani tokeny. Soubor `/data/audit.jsonl`
  drží posledních 1000 záznamů.

Změny v panelu (token, pauza, chybová hlášení, připojení, síťová zařízení) přijme doplněk jen s tajnou hodnotou,
kterou při každém startu vloží do stránky panelu. Cizí stránka ji nezná.
Skript ze stejného původu (cokoli, co běží v Home Assistantu) si ale stránku
panelu načíst a hodnotu přečíst může.

## Co smí Homecraft dělat

Doplněk provede jen operace z pevného seznamu v jeho kódu (ne z možností ani ze
serveru): příkazy WebSocketu, které features potřebují (registry, pomocníci,
dashboardy, `reload` služby, `scheduler.edit`, doplňky Node-RED, go2rtc,
InfluxDB, Grafana, Frigate a Mosquitto), několik REST adres (kontrola konfigurace, config flow
integrací, které zakládá Apply: InfluxDB, SQL, Speedtest, Ping, Holiday,
System Monitor, Scheduler, Browser Mod a Frigate; Ping jen na `1.1.1.1` nebo na zařízení
uložené v záložce **Zařízení v síti**) a soubory jen v `packages/`,
`custom_templates/` a `themes/` (`configuration.yaml` jen ke čtení). Cokoli
jiného odmítne s chybou `not_allowed`.

`scheduler.edit` z **Doporučení** (záložka Topení) mění jen teploty
v rozvrhech okruhu; to hlídá Homecraft. Kontrola doplňku je pro něj stejná
jako pro jiné `scheduler.edit`: přepínač rozvrhu `switch.*` a v akcích jen
`climate.set_temperature` na entitách `climate.*`.

Seznam uživatelů HA a položek sidebaru smí Homecraft jen přečíst
(`config/auth/list`, `get_panels`), aby mohl nastavit rozvržení podle
uživatele. Na uživatelích nic nemění: zakládání, úpravy a mazání uživatelů
doplněk odmítne.

Výchozí dashboard a sidebar uživatelů nastavuje Homecraft přes integraci
User Layout (`user_layout.set`, `user_layout.get`). Doplněk pustí jen ID
uživatele HA, výchozí panel a pořadí a skryté položky sidebaru (názvy panelů
`[a-z0-9_-]`, nejvýš 100 v seznamu); prázdný výchozí panel vrátí systémové
výchozí. Oprávnění uživatelů tím Homecraft nemění, jiné služby integrace
doplněk odmítne.

Seznam síťových zařízení ze záložky **Zařízení v síti** smí Homecraft jen přečíst
(`network_devices.get`): adresy, URL, MAC a poznámky, žádná hesla. Požadavek
nese název feature, která adresu potřebuje; ten se zapíše do auditu.
Jedinou výjimkou je jednorázový přesun dřívějšího seznamu z Homecraftu
(`network_devices.import`, v auditu **Síť (import z Homecraftu)**): doplněk
přidá jen nová zařízení (shoda podle IP nebo MAC) a uloženým doplní prázdná
pole, nic nepřepíše ani nesmaže. Nová zařízení z importu mají zdroj
**Z Homecraftu**; integraci Ping na ně Homecraft nezaloží, dokud je uživatel
v panelu neuloží.

Hlavice Shelly BLU TRV okruhu topení (`trv.sync`, `trv.check`, `trv.status`,
v auditu **Hlavice <okruh>**): doplněk najde brány BLU a jejich hlavice
v `sensor.heating_gateways_<okruh>` knihovny topení a mluví jen s lokálním
RPC těch bran (`http://` na soukromou IPv4, ne síť Supervisoru, bez hesla).
`trv.sync` hlavicím aktualizuje firmware (`BluTrv.UpdateFirmware`, jen na
verzi, kterou nabídne brána) a nastaví jim nastavení okruhu, které pošle
Homecraft: jen pole Interface (`ui`: zámek, otočení displeje, jas, jednotky)
a Behavior (`TRV.SetConfig`: příznaky, minimální otevření ventilu, kompenzace,
výchozí boost a override, rozsah cílové teploty), každé v rozsahu podle Shelly
API. Nastavení pak zpětně přečte a porovná. `trv.check` hlavice jen přečte
a vrátí, co se liší (chtěná a skutečná hodnota) a kde je nový firmware.
`trv.sync` s `valves` (seznam `climate.…`, např. hlavice nově přidané po
Apply topení) nastaví jen tyto hlavice; ostatní hlavice okruhu ani brány bez
nich nedostanou žádný příkaz. Senzor bran se překresluje jednou za minutu,
proto úloha na pozadí nejdéle 3 minuty čeká, než v něm uvedené hlavice budou
(chybějící senzor nebo nedostupný HA se v té době bere jako „ještě ne“).
Hlavice, která se neobjeví, má v `trv.status` vlastní řádek `failed` s chybou.
Úloha běží na pozadí, průběh vrací `trv.status`; vypnutí spojení s Homecraftem
rozběhnutou úlohu nezastaví, jen nedovolí novou.

Nastavení Shelly zařízení (`shelly.read`, `shelly.write`, v auditu **Zařízení
Shelly**; úspěšné čtení se do auditu nezapisuje): profily zařízení
v Homecraftu. Homecraft pošle seznam Wi-Fi zařízení Shelly (žárovky, relé)
s adresou, doplněk je sám nehledá. Mluví jen s lokálním RPC (`http://` na
soukromou IPv4, ne síť Supervisoru, nejvýš 100 zařízení, každé volání
nejvýš 10 s a jedno zařízení celkem nejvýš 20 s, pak je `offline`), zařízení s heslem
vrátí chybu `auth_required`. Čte model, firmware, revizi konfigurace
(`cfg_rev`) a jen tato pole komponent s id 0: `switch:0` stav po zapnutí
napájení a režim vstupu, `input:0` tovární reset vypínačem, `cct:0`
a `light:0` délku přechodu, stav po zapnutí napájení, minimální jas při
přepnutí a zapnutí nočního režimu. `shelly.write` zapíše jen tato pole,
každé v rozsahu podle Shelly API (`<Komponenta>.SetConfig`), a vrátí stav po
zápisu a zda zařízení chce restart. Neplatný požadavek se odmítne celý dřív,
než doplněk kamkoli zavolá; nedostupné zařízení (`offline`) nebo chyba
jednoho zařízení ostatní neruší.

Integrace z Marketplace / HACS: doplněk smí přečíst seznam repozitářů
(`marketplace/repositories/list`, `hacs/repositories/list`) a nechat
Marketplace nebo HACS stáhnout jen Scheduler component, Browser Mod, Frigate a
User Layout v připnuté verzi (tag vydání: v3.3.9, v3.4.2, v5.15.7, v0.1.0). Repozitáře i tagy jsou pevně
v kódu doplňku, kód stahuje Marketplace / HACS z GitHubu, server Homecraftu
žádný kód nedoručuje. Doplněk nekontroluje, zda už je integrace nainstalovaná
(instalaci posílá backend jen u chybějící).

- Na HA 2026.11+ jde instalace přes Marketplace (Nastavení › Marketplace,
  nástupce HACS). Marketplace před první instalací vyžaduje přijetí úvodního
  upozornění; Homecraft ho přijme (`marketplace/warning/accept`) za systémového
  uživatele doplňku, a to jen když v Planu zaškrtnete instalaci integrace
  (vidíte ji v Homecraftu). Nová integrace s config flow se načte bez restartu
  Home Assistantu. Nahradit vestavěnou integraci HA
  (`confirm_replace_built_in`) doplněk nikdy nesmí.
- Se samostatným HACS je po stažení potřeba restartovat Home Assistant (dělá
  uživatel).

Přidat jiný repozitář do Marketplace / HACS ani integraci odinstalovat doplněk
nesmí.

Vlastní karty Homecraftu: doplněk smí zapsat a smazat soubory
`www/homecraft/<id>.js` (první zápis založí i chybějící `www/`), vytvořit a
změnit zdroje Lovelace jen s adresou `/local/homecraft/<id>.js?v=<verze>` (typ
`module`; změnit jen zdroj, který už na kartu Homecraftu ukazuje) a smazat
kterýkoli zdroj Lovelace (převzetí karty z HACS nebo ruční kopie). Smí ověřit,
že HA kartu servíruje (`HEAD /local/homecraft/<id>.js?v=<verze>`, bez
přihlášení, jiná adresa pod `/local/` ani `GET` ne), a přečíst `lovelace/info`
(zda jsou zdroje Lovelace v režimu YAML, kam kartu přidat nejde). Oznámení v
Home Assistantu smí vytvořit a zrušit jen s ID `homecraft_…`. Nic jiného ve
`www/` ani ve zdrojích Lovelace nesmí.

Jediná změna `configuration.yaml`: když v něm chybí načítání balíčků, doplněk sám
přidá do bloku `homeassistant:` řádek `packages: !include_dir_named packages`
(Homecraft posílá jen příkaz, žádný obsah), nechá konfiguraci zkontrolovat
Home Assistantem a když neprojde, vrátí soubor do původního stavu. Pokud
`homeassistant:` není obyčejný blok (`!include`, `{...}`) nebo už má vlastní
`packages:`, nezmění nic.

Tailscale (feature Tailscale): doplněk smí přečíst info doplňku Tailscale
(`a0d7b954_tailscale`), nainstalovat, spustit a restartovat ho a změnit jeho
volby, ale jen `advertise_routes` (jen soukromé IPv4 sítě uvnitř 10.0.0.0/8,
172.16.0.0/12 a 192.168.0.0/16) a `share_homeassistant` (`serve` nebo
`disabled`, nikdy `funnel`). Před zápisem voleb si doplněk přečte aktuální
volby ze Supervisoru; liší-li se cokoli jiného (nebo čtení selže), zápis
odmítne s `refused_content`. Ke čtení navíc příkaz WebSocketu `network` (síťové
adaptéry HA) a `GET /host/info` Supervisoru (název stroje).

Frigate (nahrávání u karty kamer): doplněk smí přečíst seznam repozitářů
doplňků (`GET /store/repositories`) a přidat jediný,
`https://github.com/blakeblackshear/frigate-hass-addons`. Doplňky Frigate
(`ccab4aaf_frigate`) a Mosquitto (`core_mosquitto`) smí nainstalovat
a spustit. U Frigate smí jen odebrat mapování portu WebRTC `8555/tcp`
a `8555/udp` (ten má go2rtc): Homecraft pošle celou mapu portů, doplněk ji
porovná s aktuální ze Supervisoru a cokoli jiného (jiný port, chybějící nebo
nový port, volby doplňku) odmítne s `refused_content`. Přes ingress Frigate
smí jen `GET /api/version`, `GET /api/config/raw`, `POST /api/config/save`
a `POST /api/restart`. Config flow integrace Frigate jen s adresou
`http://ccab4aaf-frigate:5000` (a `validate_ssl`), bez jména a hesla.
Config flow integrace ONVIF (kamery, homecraftcz/homecraft#1140) jen ručně
(`auto: false`) a se jménem streamu go2rtc: adresu kamery, uživatele a heslo
doplní doplněk z RTSP zdroje streamu v `go2rtc.yaml`. Homecraft adresu nevolí
a údaje nevidí: odpovědi flow ONVIF dostane bez formuláře (`data_schema`).
Config flow kterékoli integrace smí Homecraft jen založit (`{"handler"}`),
nikdy přenastavit nebo znovu ověřit existující záznam (`entry_id`, `source`).
Info doplňku (`/addons/<slug>/info`) dostane Homecraft bez voleb doplňku
(`options`, např. přihlašovací údaje Mosquitto); volby vidí jen u Tailscale,
jejichž část mění.

## Bezpečnost

**Kam** (allowlist, viz výše) a **co**: doplněk před zápisem zkontroluje obsah
a odmítne s chybou `refused_content` vše, co by spouštělo příkazy nebo posílalo
data ven (se záznamem v auditu panelu). Seznamy jsou pevně v kódu
a nastavení je nerozšíří. Je to denylist: díru zužuje, nezavírá (viz limity).

Integrace z Marketplace / HACS mají v kódu doplňku připnutou verzi (tag vydání): nová
verze integrace = nová verze doplňku.

- **Soubory v `packages/`** se rozparsují jako YAML. Odmítne se:
  - klíč `shell_command`, `command_line`, `python_script`, `pyscript`,
    `rest_command`, `rest`, `scrape`, `panel_custom`, `panel_iframe`, `http`,
    `frontend`, `lovelace`, `ffmpeg`, `logger`, i s příponou
    (`shell_command 2:`); výjimka je jen `http:` přesně s obsahem
    `use_x_forwarded_for: true` a `trusted_proxies: [127.0.0.1]` (proxy
    doplňku Tailscale), jakékoli jiné `http:` se odmítne. Pozor:
    `trusted_proxies: [127.0.0.1]` znamená, že HA věří hlavičce
    `X-Forwarded-For` od každého procesu v síti hostitele HA (doplňky
    s `host_network`), nejen od Tailscale; vlastník to pro proxy Tailscale
    přijal;
  - `influxdb:` s čímkoli kromě `include`, `exclude` a `ignore_attributes`
    (kam data jdou, nastavuje config flow integrace);
  - `homeassistant:` s `auth_providers`, `packages`, `allowlist_external_dirs`,
    `allowlist_external_urls`, `media_dirs` nebo `customize_glob`
    (`customize` je v pořádku);
  - položka s `platform: command_line|shell_command|rest|scrape`;
  - akce (`action`/`service`/`perform_action`) v doménách `shell_command`,
    `rest_command`, `python_script`, `pyscript`, `hassio`, `downloader`,
    `backup`, služby `update.install`, `homeassistant.stop|restart`,
    `recorder.purge*` a `recorder.disable`, i akce, kterou může šablona na
    zakázanou změnit;
  - jakýkoli tag HA (`!include*`, `!secret`, `!env_var`, `!input`): načetly by
    obsah, který kontrolou neprošel. Knihovna žádný nepoužívá. Neplatný YAML.
  `recorder:` povolený zůstává, knihovna ho potřebuje (`purge_keep_days`).
- **`themes/`**: kód nespouští (CSS proměnné), ale loader HA v nich tagy
  vyhodnocuje, proto se odmítnou stejné tagy. `custom_templates/` jsou soubory
  Jinja, ne YAML. Soubor `secrets.yaml` nelze zapsat nikam.
- **`www/homecraft/`**: JavaScript karet Homecraftu běží v prohlížeči každého
  uživatele HA, proto ho doplněk zapíše jen s platným podpisem Ed25519 klíčem
  Homecraftu, jinak `refused_content`. Veřejné klíče jsou pevně v kódu
  doplňku; podepisuje release workflow repozitáře karty, server Homecraftu
  soukromý klíč nemá. Podpis se kontroluje i u cesty, která na kartu vede přes
  symlink (např. z `packages/`). Soubory ve `www/` jsou
  přes `/local/` dostupné bez přihlášení: kdo zná adresu, stáhne JS karty i bez
  účtu v HA (i když budou repozitáře karet soukromé).
- **Automatizace a skripty přes REST** projdou stejnou kontrolou, ale proti
  živé konfiguraci stejného id: odmítne se jen zakázaná akce, kterou tam
  uživatel ještě nemá (přejmenování entity v jeho automatizaci projde).
- **Dashboardy** (`lovelace/config/save`): akce karet (`tap_action`,
  `hold_action`…) se zakázanými službami, které v živém dashboardu ještě
  nejsou. Vlastní karty uživatele Homecraft nikdy neblokují.
- **Node-RED** (`POST /flows` posílá všechny flow): kontrolují se nové a změněné
  uzly a vše, kam vedou (dráty, instance subflow i jejich vnitřek). Smí být jen
  typu, který používá knihovna Homecraftu, uzel `exec` nikdy. `api-call-service`
  jen ve verzi 7, se `blockInputOverrides` a službou pevně v uzlu (ne ze
  zprávy), na kterou se nevztahuje denylist. `function` bez modulů (`libs`).
  Záložky a subflow uživatele i všechny jejich uzly musí přijít přesně jako
  v živém Node-RED (nic změněného, smazaného ani přidaného dovnitř).
  Instalace modulů (`POST /nodes`) povolená není.
- **go2rtc** (`POST /api/config` přepisuje celý soubor): Homecraft smí změnit jen
  klíč `webrtc`, a to jen ve tvaru, jaký zapisuje knihovna (`listen`,
  `candidates`, `ice_servers[].urls`). Ostatní klíče (`api`, `streams` i
  s `exec:`, `echo:`, `expr:`…) musí zůstat přesně jak jsou: nesmí se změnit,
  smazat ani vynulovat. Nová proměnná `${…}` (go2rtc ji doplní z prostředí)
  se odmítne.
- **Frigate** (`POST /api/config/save` přepisuje celý config): doplněk si
  nejdřív přečte aktuální (`GET /api/config/raw`). Homecraft smí změnit jen
  `mqtt`, a to jen na `enabled: false`, nebo (od 0.33.0, #73) přesně na
  Mosquitto se zástupnými údaji Frigate `{enabled: true, host: core-mosquitto,
  port: 1883, user: "{FRIGATE_MQTT_USER}", password: "{FRIGATE_MQTT_PASSWORD}"}`
  (jméno a heslo doplní Frigate ze svého `secrets.yaml`, přes doplněk nejdou),
  a v `cameras` přidat, změnit nebo
  odebrat kamery. U kamery spravuje jen tyto listy (od 0.30.0, #67):
  `enabled`, `ffmpeg.inputs` (1–2 vstupy, každý jen restream z go2rtc
  `rtsp://172.30.32.1:8554/<stream>`, bez jména a hesla, bez `exec:`; role
  `record` / `detect`, každá nejvýš jednou, `detect` vždy), `detect.enabled`,
  `detect.width` 1–3840, `detect.height` 1–2160, `detect.fps` 1–30,
  `objects.track` (1–20 štítků `[a-z][a-z0-9_ ]{0,39}`, např. `traffic light`),
  `record.enabled`,
  `record.continuous.days` a `record.motion.days` 0–90,
  `record.alerts.retain.days` a `record.detections.retain.days` 1–90.
  Změněný list musí projít kontrolou, žádný list nesmí zmizet. Vstupy kamery,
  jejíž živé vstupy kontrolou neprojdou (vlastní URL nebo heslo uživatele, nebo
  žádné), Homecraft nepřepíše: zápis se odmítne. Vše ostatní
  v kameře (zóny, masky, `motion`, `ffmpeg.hwaccel_args`…) musí zůstat přesně
  jak je; nová kamera má jen spravované listy a `ffmpeg.inputs`. Ostatní klíče
  (`detectors`, `go2rtc`…) musí zůstat přesně jak jsou.
- **Config go2rtc a Frigate jde do Homecraftu jen v tom, co Homecraft spravuje**
  (allowlist), nikdy celý: komentáře, klíče uživatele, zdroje streamů ani hesla
  z domu neodejdou. `GET /api/config` go2rtc vrátí nový YAML jen s `webrtc`;
  `GET /api/streams` jen jména streamů (bez zdrojů a URL kamer);
  `GET /api/config/raw` Frigate jen `mqtt` a u každé kamery jen její spravované
  listy, které existují (kamera bez nich jako `{}`). Hodnotu, která má tvar
  z knihovny (`webrtc`, `mqtt` jedné ze dvou povolených hodnot, list kamery, který projde
  kontrolou), pošle, jak je; jinou (MQTT broker uživatele, vstup s heslem
  nebo cizí adresou) nahradí značkou `__hfb_redacted__`, jen ten list. Config,
  který nejde přečíst, se nepošle vůbec.
  Zápis (`POST /api/config`, `POST /api/config/save`) vezme z těla Homecraftu
  jen tyto klíče (jiný klíč, kotvu, alias nebo tag odmítne) a v aktuálním
  souboru vymění jen jejich řádky; zbytek souboru (komentáře, klíče a hesla
  uživatele) zůstane bajt po bajtu. Výsledek musí dát přesně aktuální data se
  změnami Homecraftu, jinak se nezapíše; soubor, jehož řádky nejde bezpečně
  rozdělit (např. flow mapa na cestě k měněnému listu, vložení, které by se
  stalo součástí block scalaru, block scalar v měněném listu, duplicitní klíč,
  kotva nebo merge klíč na cestě), se odmítne. Jméno kamery musí být text
  (`1:` by se při čtení změnilo na `'1':`), jinak se čtení i zápis odmítne. U existující
  kamery vymění jen řádky změněných listů; chybějící list (a mapy na cestě
  k němu) vloží na konec bloku rodiče s odsazením sourozenců. List, který tělo
  vynechá, zůstane; null na cestě k listu se v těle odmítne. Značka jako celá
  hodnota listu ponechá hodnotu uživatele; značka jinde (v seznamu, ve jménu
  kamery, mimo list) nebo tam, kde hodnota uživatele není nebo kontrolou
  projde, se odmítne. Kameru, kterou Homecraft z těla vynechá, doplněk smaže
  celou, jen když má vstupy z restreamu go2rtc, nic mimo spravované listy
  a všechny projdou kontrolou. Má-li vstupy z restreamu a k tomu ladění
  uživatele (zóny, masky, `motion`, `genai`…, nebo hodnotu listu mimo
  kontrolu, např. `detect.fps: 60`), dostane `enabled: false` a zbytek zůstane. Kameru s vlastním
  vstupem uživatele nechá beze změny. Výsledek pak projde kontrolami výše.

**Co doplněk o sobě posílá** (v úvodní zprávě `hello`, aby šla žádost
o spárování poznat): veřejný klíč, název Home Assistantu (`location_name`,
nejvýš 64 znaků) a dva otisky, vždy jen prvních 16 hex znaků SHA-256, nikdy
hodnota sama: `machine_fp` z ID hostitele HA OS (`machine_id` ze Supervisoru
`/info`) a `ha_fp` z ID instalace Home Assistantu (`.storage/core.uuid`). ID
instalace není v žádném API, proto ho jednou při startu přečte spouštěcí
skript `run.sh` (mimo podprofil agenta) a předá agentovi v proměnné
prostředí; agent sám `.storage/` nečte. Hodnoty ani otisky nejdou do logu ani
do panelu. Co nejde zjistit, doplněk vynechá. Název HA a `machine_fp` (HA nebo
Supervisor ještě neběží) zkusí znovu při dalším připojení, dokud doplněk
není spárovaný; `ha_fp` se znovu nečte, načte ho až restart doplňku.

**AppArmor** (druhá vrstva pod allowlistem): vlastní profil `apparmor.txt`
omezuje agenta i v případě chyby v allowlistu nebo v kódu doplňku. Agent běží
ve vlastním podprofilu a jádro HA OS mu dovolí jen:

- Python a jeho knihovny, kód doplňku (`/app`) jen ke čtení;
- `/data` (identita, token, stav, audit, `options.json`);
- `configuration.yaml` ke čtení i zápisu (zapisuje ho jen doplnění načítání
  balíčků, viz výše) a `packages/`, `custom_templates/`, `themes/` ke čtení
  i zápisu;
- `www/homecraft/` ke čtení i zápisu a `www/` samotný jen kvůli jeho založení;
- síť (Homecraft, Supervisor, Home Assistant) a certifikáty a DNS v `/etc`.

Odepřeno je vše ostatní, hlavně spuštění shellu nebo jiného programu, zápis do
`custom_components/` a jinam do `/homeassistant`, čtení i zápis `secrets.yaml`
a `.storage/` (explicitní odepření platí i v režimu `complain`). To platí pro
proces agenta (podprofil `connector`). Nadřazený profil pro spouštěcí skripty
S6 a `run.sh` je podle příkladu v dokumentaci Home Assistantu zatím široký
(`file,`), zúžení řeší #561; `run.sh` z `.storage/` čte jen `core.uuid`. Do vyladění na živém HA OS je profil v režimu
`complain` (porušení jen zapisuje do logu).

*Pro vývoj:* každá nová funkce, která sahá na nové cesty nebo spouští nový
program, musí ve stejném PR upravit `apparmor.txt` a ověřit ho na HA OS
(`journalctl _TRANSPORT=audit` bez `DENIED`/`ALLOWED` pro tento profil).

**Známé limity** (uzavře až úroveň 3, podepsané balíčky):

- Uzel Node-RED `function` spouští JavaScript; jeho `vm` není hranice.
  Kontrola se týká typů uzlů, ne jejich kódu.
- Uzel `http request` (hlídání bran Shelly ve feature Topení) posílá požadavky
  na adresu ze zprávy.
- Nové uzly mohou na flow uživatele působit nepřímo: přes uzly `catch`
  a `status`, vyvolané události a změny stavů entit.
- JavaScript v šablonách vlastních karet dashboardu (`[[[ ]]]` v button-card,
  HTML karty) se nekontroluje.
- Šablony Jinja v YAML se nekontrolují (běží v sandboxu HA).
- Podpis karty kryje jen obsah, ne název a verzi: kompromitovaný Homecraft
  může nasadit jen podepsanou kartu Homecraftu, ale i starší verzi nebo jinou
  kartu pod jiným názvem. Ochrana platí od verze 0.11.0 (starší verze doplňku
  zapíše jakýkoli JavaScript, aktualizujte).
- Integrace z Marketplace / HACS jsou připnuté jen tagem vydání, ne obsahem:
  kdyby autor tag v repozitáři přesunul, Marketplace / HACS stáhne nový obsah.
- Služba Browser Mod `browser_mod.javascript` (JavaScript v prohlížečích
  registrovaných v Browser Mod) se od verze 0.26.0 odmítne v automatizacích,
  skriptech, balíčcích, dashboardech i v Node-RED. Topení ji používalo jen ve
  vzhledu Mushroom, ten od heating 1.21.0-beta.1 není.

**Rotace klíče**: doplněk přijímá víc klíčů pro podpis karet. Nový klíč přijde
s novou verzí doplňku, starý se odebere v některé další (při úniku hned).
Aktualizujte doplněk, když to oznámení vydání uvádí.

## Log při startu (self-check)

Doplněk při startu ověří, k čemu má přístup, a do logu zapíše `OK` / `FAIL` /
`unsupported` pro: WebSocket Home Assistantu a jeho příkazy, API Supervisoru a
dosah na Home Assistant. Nic nemění.

## Odpojení

- Na chvíli: vypni **Spojení s Homecraftem** v panelu (Homecraft a bezpečnost).
- Úplně: zruš spárování v Homecraftu, nebo doplněk odinstaluj (smaže se
  i jeho identita, token a audit v `/data`).

Dokud žádost čeká na schválení, zkouší to doplněk po 10 s a pak každých 30 s,
po 15 minutách každou minutu (žádost v Homecraftu tak nevyprší a schválení
se projeví do minuty). Bez spárování
(Homecraft spojení odmítne) se doplněk připojuje čím dál řidčeji (1, 5, 15,
60 minut, dál jednou za hodinu), dokud ho znovu nespáruješ nebo neodinstaluješ.
