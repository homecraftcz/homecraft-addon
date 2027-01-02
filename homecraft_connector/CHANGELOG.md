# Changelog

## 0.41.0

- new: Homecraft smí vytvářet, upravovat a mazat podlaží v HA (Pojmenování:
  byty, homecraftcz/homecraft M90).

## 0.40.0

- new: Záložka **Světla a relé**: majitel zkontroluje Shelly žárovky a relé,
  vrátí změnu v zařízení jedním tlačítkem nebo ji ponechá, upraví profily
  a uloží je rovnou do zařízení; vše přes Homecraft (`devices.get`,
  `devices.check`, `devices.save`, `devices.sync`, homecraftcz/homecraft#1239).

## 0.39.0

- new: Čtení a zápis nastavení Shelly zařízení (žárovky, relé) pro profily
  zařízení v Homecraftu (homecraftcz/homecraft M85, homecraftcz/homecraft#1229).

## 0.38.0

- new: Homecraft smí nastavit uživatelům HA výchozí dashboard a sidebar přes
  integraci User Layout (`user_layout.set`, `user_layout.get`) a nainstalovat ji
  z Marketplace / HACS v připnuté verzi v0.1.0 (homecraftcz/homecraft#1188).

## 0.37.0

- new: Homecraft smí přečíst seznam uživatelů HA a položek sidebaru (jen
  čtení) pro rozvržení podle uživatele (homecraftcz/homecraft#1188).

## 0.36.0

- new: Záložka **Automatizace**: majitel přidá nebo odebere zařízení
  (světla, vypínače, pohybová čidla) v pravidlech, kde to technik dovolil;
  nabídku zařízení a ověření dělá Homecraft (`feature.candidates`,
  `feature.save`, homecraftcz/homecraft#1164). Nastavení pravidla je jen
  k přečtení.

## 0.35.2

- improved: **Co máte od Homecraftu** na Domů ukazuje jen features, které si
  majitel nastaví sám (topení, vzdálený přístup); ostatní nastavuje technik
  v Homecraftu.

## 0.35.1

- fix: Integrace ONVIF na HA 2026.12 skončila chybou 400: HA z formuláře
  odebral název kamery. Doplněk ho pošle jen tehdy, když ho formulář má.
- improved: Homecraft smí přejmenovat záznam integrace (titulek), aby
  kameru ONVIF poznal podle jména streamu.

## 0.35.0

- new: Config flow integrace ONVIF pro kamery (homecraftcz/homecraft#1140).
  Homecraft pošle jen jméno streamu go2rtc (a port), adresu kamery,
  uživatele a heslo doplní doplněk z RTSP zdroje streamu v `go2rtc.yaml`.
  Homecraft adresu nevolí, takže heslo nejde poslat jinam, a údaje nevidí:
  odpovědi flow ONVIF dostane bez formuláře. Opakované založení stejné
  kamery v HA přepíše uložené údaje aktuálními z go2rtc.

## 0.34.0

- improved: Topení čte názvy entit, helperů a fází hlavic ze souhrnu, který
  posílá Homecraft (homecraftcz/homecraft#1076). Doplněk už nepotřebuje znát
  názvy z knihovny topení. Se starším Homecraftem použije dosavadní názvy.
- improved: Uložení topení z panelu kontroluje v doplňku jen tvar požadavku.
  Co do okruhu patří, kontroluje Homecraft a jeho hlášku panel ukáže
  (homecraftcz/homecraft-addon#76).
- fix: Bez nastaveného zdroje venkovní teploty se výchozí zdroj, který není
  `weather.*`, čte ze stavu entity, jako v topení.

## 0.33.0

- new: Frigate `mqtt` smí být i Mosquitto (homecraftcz/homecraft#1070):
  přesně `{enabled: true, host: core-mosquitto, port: 1883,
  user: "{FRIGATE_MQTT_USER}", password: "{FRIGATE_MQTT_PASSWORD}"}`.
  Jméno a heslo jsou jen zástupné znaky, které Frigate doplní ze svého
  `secrets.yaml`; přes doplněk nikdy nejdou. Zápis s jiným hostem, portem,
  uživatelem nebo heslem se odmítne, `GET /api/config/raw` tuto hodnotu
  pošle, jak je, jinou dál jako `__hfb_redacted__`.
- improved: **Co Homecraft dělal** ukazuje 20 posledních operací a další po
  stránkách (**Novější** / **Starší**). Panel už nestahuje celý audit při každém
  obnovení (`GET /api/audit?offset=&limit=&refused=1`).
- improved: **Pozastavit Homecraft** se jmenuje **Spojení s Homecraftem**
  (zapnuto / vypnuto) a je jen v **Homecraft a bezpečnost**, ne i na **Domů**.
  Chování je stejné: vypnuté spojení odmítne každý požadavek Homecraftu.
- improved: **Domácnost** je dotazník, který posílá Homecraft
  (homecraftcz/homecraft#1025): panel vykreslí otázky, jak přijdou, takže
  nová otázka nepotřebuje novou verzi doplňku.
- improved: Topení bez podzáložky **Kdy topit** a bez připomenutí otevřeného
  okna: pravidlo Počasí, časy a připomenutí se nastavují na kartě topení
  v HA. Panel už helpery okruhu nemění (`/api/heating/helper` zrušeno).
- improved: **Posílat chyby technikovi** se jmenuje **Posílat chybová
  hlášení bez osobních údajů**. Doplněk před odesláním hlášení anonymizuje
  podle bílých listin: místo zařízení jen jeho druh (`climate.*`), bez
  oblasti, ze zprávy jen typ chyby, ve stopě rozhodnutí jen čísla, časy
  a kódy. Hlášení dál
  patří k domu, aby je technik mohl dohledat.
- improved: **Vzdálený přístup** je návod, jak přidat další telefon nebo
  počítač. Zapnutý je, kdykoli je v HA doplněk Tailscale, a údaje bere z něj:
  název zařízení a tailnet z jeho webového rozhraní přes ingress (s tokenem
  správce HA), jinak z Homecraftu. Tlačítko **Požádat technika o zapnutí**
  je pryč (`/api/remote/request` zrušeno): jen zapsalo pruh u projektu
  v Homecraftu a technikovi nic nepřišlo.
- fix: Plamen v kroužku okruhu, který topí, je uprostřed (CSS třída stránky
  Topení měnila zarovnání kroužku).

## 0.32.0

- new: `trv.sync` umí nastavit jen vybrané hlavice (`valves`), např. nově
  přidané po Apply topení (homecraftcz/homecraft M65); ostatní hlavice okruhu
  ani jejich brány nedostanou žádný příkaz. Na hlavice počká, než je senzor
  bran okruhu ukáže (překresluje se jednou za minutu), nejdéle 3 minuty;
  hlavice, která se neobjeví, skončí v `trv.status` jako chyba. Bez `valves`
  a `trv.check` beze změny.

## 0.31.0

- new: Topení v panelu umí přidat a odebrat hlavice, okenní čidla a
  teploměry místností (homecraftcz/homecraft#1011). Vybírá se ze zařízení,
  která už jsou v Home Assistantu (spárovaná např. přes bránu Shelly BLU);
  Homecraft je po **Uložit** ověří, uloží a nasadí jako dosud názvy. Okenní
  čidlo musí mít ID `binary_sensor.<místnost>_window_sensor`, jiné panel
  nenabídne (přejmenuje technik).
- new: Teploměry místností (topení 1.21.0-beta.3) jsou pod hlavicemi
  s teplotou, vlhkostí a hlavicemi, které podle nich regulují.

## 0.30.0

- improved: Kamera ve Frigate se spravuje po listech (#67, homecraftcz/homecraft
  M64): Homecraft čte a mění jen `enabled`, vstupy (`ffmpeg.inputs`), základ
  detekce (`detect.enabled`, `width`, `height`, `fps`), sledované objekty
  (`objects.track`, i štítky jako `traffic light`) a retenci záznamů. Zóny,
  masky, citlivost pohybu a jiné ladění z UI Frigate zůstanou při každém
  zápisu bajt po bajtu; do Homecraftu z kamery neodejdou.
- improved: Kamera, kterou Homecraft vynechá: s restreamem z go2rtc a jen se
  spravovanými listy, které projdou kontrolou, se smaže, s restreamem
  a laděním uživatele (zóny, masky, vlastní hodnota listu…) dostane
  `enabled: false` a zbytek zůstane, s vlastním vstupem
  uživatele zůstane beze změny. Vlastní vstupy kamery uživatele (jeho URL,
  heslo) Homecraft nikdy nepřepíše, zápis se odmítne. Kamera, jejíž jméno
  není text (`1:`), se nečte ani nezapisuje.
- new: Nepřetržité nahrávání (`record.continuous.days`, 0–90) a oddělený vstup
  pro detekci (substream): kamera smí mít dva vstupy, každá role (`record`,
  `detect`) nejvýš jednou a `detect` vždy.
- improved: `record.motion.days` smí být 0.

## 0.29.0

- new: **Topení › Domácnost** v panelu (#63, homecraftcz/homecraft#984):
  majitel vyplní, kdo v domě žije, styl topení, poznámky pro poradce a u
  hlavic min a max teplotu, **Neměnit** a poznámku (`household.get`,
  `household.save`). Vidí odmítnuté návrhy a může odmítnutí zrušit
  (`household.undecline`). Hodnoty kontroluje Homecraft, panel jen tvar
  a velikost.
- new: **Doporučení** ukazuje štítek **Návrhy od AI**, posun časů v rozvrhu
  (`06:00–08:00 → 06:30–08:00`), náklad změny, která topení přidá,
  a sekci **Co přinesly změny**. U každého nálezu je **Nechci** s nepovinným
  důvodem (`heating.advice_decline`): nález zmizí, čísla ostatních ve
  shrnutí zůstanou.

## 0.28.0

- new: Frigate u karty kamer (homecraftcz/homecraft#968): Homecraft smí přidat
  repozitář doplňků Frigate (jen `blakeblackshear/frigate-hass-addons`),
  nainstalovat a spustit Frigate a Mosquitto, u Frigate odebrat mapování
  portu 8555 (ostatní porty musí zůstat), přes ingress číst a ukládat config
  Frigate a Frigate restartovat, nainstalovat integraci Frigate v5.15.7
  a projít její config flow jen s adresou `http://ccab4aaf-frigate:5000`.
  Uložení configu Frigate smí změnit jen `mqtt` (na `enabled: false`)
  a kamery; nová nebo změněná kamera bere jen restream z go2rtc
  (`rtsp://172.30.32.1:8554/<stream>`), bez hesla a `exec:`, a smí mít jen
  klíče, které zapisuje knihovna. Vše ostatní kolem Frigate se odmítne.
- improved: Config flow integrací jde z Homecraftu jen založit, ne
  přenastavit existující záznam (`entry_id`, `source`). Info doplňků
  posílá Connector Homecraftu bez voleb doplňku (`options`), kromě Tailscale.
- improved: Config go2rtc a Frigate jde do Homecraftu jen v tom, co Homecraft
  spravuje (go2rtc `webrtc`, Frigate `mqtt` a kamery; kamera uživatele jen
  jménem) a seznam streamů go2rtc jen se jmény: hesla kamer, MQTT, API klíče
  ani komentáře z domu neodejdou. Zápis Connector složí z aktuálního souboru
  a klíčů Homecraftu; kameru uživatele nikdy nesmaže (#64).

## 0.27.0

- **Topení › Doporučení** v panelu (homecraftcz/homecraft-addon#58): majitel
  dá u okruhu **Analyzovat** a Homecraft (`heating.advise`,
  homecraftcz/homecraft#337) projde posledních 14 dní topení, rozvrhy
  a nastavení kotle. Panel ukáže krátké AI shrnutí, nálezy s návrhem a odhadem
  úspory a sbalená pravidla, která nešlo posoudit. U nálezu se změnou
  rozvrhu je tabulka (rozvrh, čas, staré → nové °C) a **Použít**: Homecraft
  návrh zapíše do rozvrhu (`heating.advice_apply`) a panel spustí analýzu
  znovu. Když se rozvrh mezitím změnil nebo návrh vypršel, panel to řekne
  a nabídne **Analyzovat znovu**. Panel sám do HA nic nezapisuje, text od
  Homecraftu vkládá jen jako text. V auditu je `heating.advise`
  a `heating.advice_apply`.

## 0.26.0

- Hlavice Shelly BLU TRV okruhu topení jde sjednotit z Homecraftu: operace
  `trv.sync` (`instance`, `update`, `config` s `trv` = Behavior a `ui` =
  Interface) nejdřív aktualizuje firmware hlavic, pak jim nastaví nastavení
  okruhu a zpětně ho ověří. Běží na pozadí, průběh a výsledek každé hlavice
  vrací `trv.status`. `trv.check` hlavice jen přečte a nic nemění: řekne,
  jestli je nový firmware, a u každého pole, které nesedí, ukáže chtěnou i
  skutečnou hodnotu (třeba po ruční změně přes web brány; s prázdným
  profilem jen zkontroluje firmware); srovná je zase
  `trv.sync`. Brány a hlavice bere z `sensor.heating_gateways_<okruh>`,
  volá jen lokální RPC brány na privátní IPv4.
- Služba Browser Mod `browser_mod.javascript` spouští libovolný JavaScript ve
  všech prohlížečích registrovaných v Browser Mod, i v prohlížeči admina.
  Doplněk ji teď odmítne (`refused_content`) v automatizacích, skriptech,
  balíčcích, dashboardech (i jako `fire-dom-event` a se šablonou v názvu
  služby) a v Node-RED (#24). Ostatní služby Browser Mod projdou. Vlastní
  obsah uživatele, který už v HA je, Homecraft dál neblokuje. Topení ji
  používalo jen ve vzhledu Mushroom, ten heating 1.21.0-beta.1 zrušil.
  Starší verze topení se vzhledem Mushroom nový okruh nezapíše,
  aktualizujte topení.
- Nový vzhled panelu pro majitele domu ve stylu Homecraft (světlý i tmavý,
  použitelný i na telefonu, homecraftcz/homecraft-addon#45). V hlavičce je
  název domu (název Home Assistantu) a stav spojení.
- Pět záložek: **Domů**, **Topení**, **Vzdálený přístup**, **Zařízení v síti**
  a **Homecraft a bezpečnost**. Staré odkazy (`#overview`, `#features`, `#network`, `#audit`)
  vedou na nové záložky.
- **Domů**: dlaždice, banner při odpojení, **Co máte od Homecraftu** (dřív
  záložka Features), pauza a aktualizace karet, když nějaká čeká.
- **Homecraft a bezpečnost**: spárování, **Co Homecraft dělal** (audit česky,
  filtr Vše / Odmítnuté), spojení, pauza a **Posílat chyby technikovi**. Tokeny,
  server, párovací kód a verze doplňku jsou ve sbalené sekci **Pro technika**.
- Funkce panelu se nemění.
- **Zařízení v síti** podle nového designu (homecraftcz/homecraft-addon#46):
  řádky s typem, IP, jménem v síti a odznakem feature, která zařízení používá;
  filtry Vše / Nová / Brány Shelly / Kamery / NAS / Ostatní s počty; tlačítka
  **Najít v síti** a **Přidat**; po 6 řádcích **Zobrazit dalších N**.
- Nová zařízení ze skenu ukazuje banner „V síti jsou N nová zařízení – …“
  s tlačítky **Prohlédnout** a **Vše v pořádku**. Zůstane, dokud je někdo
  nepotvrdí, i po restartu doplňku. Seznam zařízení si to pamatuje v poli
  `seen`; starší seznam se načte beze změny (potvrzená jsou všechna kromě
  zařízení ze skenu). Počet na dlaždici **Domů** počítá jen nepotvrzená.
- **Domů** podle nového designu (homecraftcz/homecraft-addon#47): dlaždice
  **Topení** (okruhy, hlavice, okna, kolik hlavic topí, venkovní teplota,
  slabé baterie; živě z Home Assistantu, jen čtení), **Vzdálený přístup**
  a **Zařízení v síti**; banner se slabou baterií hlavice nebo okenního čidla;
  u topení a vzdáleného přístupu v **Co máte od Homecraftu** odkaz **Nastavit**;
  karta **Váš technik** (poslední změna, operace za 24 h). Dlaždice Spojení,
  Co Homecraft dělal a Zabezpečení z Domů odpadly (stav spojení je v hlavičce
  a v banneru, audit v kartě technika).
- **Topení** podle nového designu (homecraftcz/homecraft-addon#48): vlevo
  okruhy (počet hlavic, topí / útlum) a odkaz **Otevřít kartu topení**
  (dashboard okruhu v HA, jinak `/lovelace`); vpravo podzáložky **Hlavice**
  (teplota, cíl, fáze, baterie, místnost), **Okna** (stav, jak dlouho je
  otevřené, které hlavice zavře, varování u okna bez hlavice), **Kdy topit**
  a **Kotel** (jen čtení: relé a doběh čerpadla). Stav se čte živě z HA.
- **Topení › Kotel** ukáže i zdroj tepla, výkon a blokaci taktování
  z profilu okruhu v Homecraftu (`boiler` v okruhu `features.report`,
  homecraftcz/homecraft#952). Jen pro čtení a jen hodnoty, které technik
  vyplnil; starší Homecraft je neposílá a záložka vypadá jako dřív.
- Majitel v Topení sám nastaví **Připomenout otevřené okno po N min**
  a pravidlo režimu **Počasí** (venkovní teplota s prahem, nebo čas od–do);
  ukládá se do helperů v HA (Enter, opuštění pole, u čísel i chvíli po
  poslední změně) a panel potvrdí „Uloženo“. Nový `POST /api/heating/helper`
  smí měnit jen těchto pět helperů okruhů, které Homecraft nahlásil,
  s kontrolou rozsahu a kroku, a jen když helper v HA existuje; každá změna
  je v auditu jako `panel.helper` (okruh a klíč, bez hodnoty).
- Majitel v **Topení** přejmenuje okruh, hlavice a okna a čipy **Zavře:**
  určí, které hlavice okno zavře (homecraftcz/homecraft-addon#49). Změny
  ukáže lišta **Neuložené změny** s **Uložit** / **Zahodit**; uložení jde přes
  Homecraft (`heating.save`, homecraftcz/homecraft#946), který okruh uloží
  a nasadí bez technika („Nasazuji…“ → „Uloženo a nasazeno“, jinak česká
  hláška Homecraftu). Offline nebo při pauze je **Uložit** zakázané. Nový
  `POST /api/heating/save` pustí jen názvy a hlavice nahlášeného okruhu;
  v auditu jako `heating.save`.
- Doplněk umí poslat Homecraftu vlastní požadavek a počkat na odpověď
  (`{op, rid}` → `{op: "reply", rid, ok, …}`, homecraftcz/homecraft#944;
  při pauze nebo bez spojení se nepošle; odpojení po odeslání nebo vypršení
  limitu – u uložení topení 5 minut – znamená „nevíme, jestli se to stalo“).
- **Vzdálený přístup** podle designu v3 (homecraftcz/homecraft-addon#50).
  Se zapnutým Tailscale (feature v projektu a nainstalovaný doplněk Tailscale)
  adresa domu `https://<název HA>.<tailnet>` s **Kopírovat adresu**,
  **Aktuální nastavení** (tailnet, název HA v Tailscale, verze a stav doplňku,
  HTTPS certifikát „Platí do …“ (ověřuje se na pozadí; brzy končící žlutě,
  neplatný s upozorněním), kamery zvenku přes WebRTC, přístup
  k zařízením doma) s **Zkontrolovat** a návod **Přidat další zařízení** pro
  iPhone/iPad, Android, Windows a Mac s QR kódem adresy. Bez Tailscale
  vysvětlení a **Požádat technika o zapnutí** (`remote_access.request`,
  homecraftcz/homecraft#947), potom „Žádost odeslána <datum>“. Žádné volání
  Tailscale API, žádné klíče Tailscale. Nové `GET /api/remote`,
  `GET /api/remote/qr.svg` a `POST /api/remote/request` (audit
  `remote_access.request`); nová závislost `segno` (čistý Python) pro QR.
- Souhrn features od Homecraftu (`features.report`) si pamatuje i nová pole
  z homecraftcz/homecraft#945 a #947 (`id`, `assignment`, okruhy topení,
  nastavení Tailscale, `last_change`, `technician`,
  `remote_access_requested_at`). Neznámá pole už nezahazuje, jen je zkrátí;
  nový Homecraft tak starší doplněk nerozbije.

## 0.25.0

- Integraci Ping smí Homecraft (feature Domácí síť, homecraftcz/homecraft#938)
  založit i na adresu v domácí síti, ale jen na tu, kterou uživatel sám uložil
  v záložce **Síť** (IP/adresa nebo jméno `.local`). Jinou adresu v LAN doplněk
  dál odmítne; Homecraft si ji vybrat nesmí. Mimo LAN dál jen `1.1.1.1`.
- Zařízení, která do záložky **Síť** přenese Homecraft (`network_devices.import`),
  mají zdroj **Z Homecraftu** a ping na ně nejde, dokud je uživatel v panelu
  neuloží (pak jsou **Ručně**). Zařízení importovaná dřív zůstávají **Ručně**.

## 0.24.0

- Se souhlasem **Posílat chybová hlášení Homecraftu** doplněk zapíše
  `packages/homecraft_system_log.yaml` se `system_log: fire_event: true`, aby
  chyby automatizací a skriptů Homecraftu z logu HA opravdu dorazily
  (homecraftcz/homecraft#906); po vypnutí souhlasu soubor smaže. Souhlas
  zapnutý už v 0.23.0 soubor doplní při startu doplňku.
- Změna platí po restartu Home Assistantu: v dlaždici **Chybová hlášení** je
  tlačítko **Restartovat Home Assistant** (jen po čisté kontrole konfigurace)
  a **Zkontrolovat znovu**; doplněk po restartu (i provedeném jinak, při
  startu doplňku) ověří, že události chodí. HA se sám nerestartuje nikdy.
  Chyba v konfiguraci HA, která se `system_log` netýká, soubor nemaže.
- Vlastní `system_log:` s `fire_event`, `!include` nebo konfigurace bez
  `packages/`: doplněk nic nezapíše a panel ukáže, co doplnit. Konflikt
  nahlášený v kontrole konfigurace HA soubor hned smaže.
- Recorder ukládá `system_log_event` do historie; vyloučit je jde
  `recorder: exclude: event_types: [system_log_event]` (popsáno v dokumentaci).

## 0.23.0

- Přepínač **Posílat chybová hlášení Homecraftu** na Přehledu (ve výchozím
  stavu vypnutý): se souhlasem doplněk posílá Homecraftu chyby automatizací
  a skriptů Homecraftu (`system_log_event` úrovně ERROR a CRITICAL) a chyby
  z Node-RED (`homecraft_error`), aby šlo zjistit příčinu a automatizaci
  opravit. Jen povolená pole z pevného seznamu v doplňku, stejná chyba nejvýš
  jednou za 10 minut s počtem výskytů. Vlastní automatizace zákazníka se
  neposílají nikdy: rozhoduje ID z konfigurace, ne ID entity. Bez spojení
  nebo při pauze se hlášení zahodí. V auditu jeden záznam `errors.report`
  na odeslanou zprávu, jen s počtem a kódy.

## 0.22.0

- Nová záložka **Features**: co Homecraft nainstaloval do Home Assistantu,
  jen pro čtení. Každá feature má dlaždici s verzí (a dostupnou novější),
  instancemi, časem posledního Apply, stavem (**Běží**, **Aktualizace**,
  **Chyba doplňku**), soubory (`packages/hfb_*.yaml`) a síťovými zařízeními,
  která používá. Odkaz **Otevřít projekt v Homecraftu** vede do projektu.
- Souhrn posílá Homecraft po každém Apply a po připojení novou operací
  `features.report` (i během pauzy: týká se jen panelu, ne Home Assistantu);
  doplněk ho uloží do `/data/features.json` a panel ho čte při každém
  načtení, takže se změna ukáže bez restartu. V auditu **Features (počet)**.
- Přehled má dlaždici **Features** (počet a počet dostupných aktualizací),
  sloupec **Používá** v záložce **Síť** ukazuje features podle souhrnu.

## 0.21.0

- Jednorázový přesun síťových zařízení z Homecraftu: nová operace
  `network_devices.import` sloučí seznam z Homecraftu do záložky **Síť**.
  Shoda podle IP adresy nebo MAC: uložené zařízení vyhrává, doplní se jen
  jeho prázdná pole. Nová zařízení mají zdroj **manual**, neplatná se
  zahodí. Opakovaný import nic nezmění. V auditu **Síť (import z Homecraftu)**.

## 0.20.0

- Homecraft čte seznam síťových zařízení ze záložky **Síť** novou operací
  `network_devices.get` (jen čtení). Feature, která adresu potřebuje, se
  posílá s požadavkem a v auditu je vidět jako **Síť (feature …)**. Homecraft
  seznam nemůže změnit; spravuje se jen v panelu doplňku.
- Odpověď nese i slug doplňku, aby Homecraft mohl odkázat na tento panel
  („Spravovat v Home Assistantu“).

## 0.19.0

- Záložka **Síť** má tlačítko **Doporučený sken**: doplněk sám proskenuje
  domácí síť podle zaškrtnutých profilů – **Shelly** (port 80, `GET /shelly`:
  model, generace, MAC, FW; jméno v síti `<id>.local`), **Kamery** (RTSP 554
  `OPTIONS`, ONVIF `GetDeviceInformation` na 80/8000 bez přihlášení, jinak
  „Kamera, výrobce neznámý“), **NAS** (Synology 5000/5001, SMB 445) a
  **Ostatní web** (80/443, ve výchozím stavu vypnuto). Výsledky jsou v dialogu
  se zaškrtávátky jako u **Načíst z HA**; přidaná mají zdroj **Nové · jen sken**.
- Podsíť bere z Supervisoru (`/network/info`, IPv4 rozhraní hostitele); jen
  soukromé rozsahy (10/8, 172.16/12, 192.168/16) nejvýš /22, jinak sken
  odmítne. Nejvýš 64 spojení najednou, každé 500 ms; doplněk zůstává v síti
  hassio (bez `host_network`).
- Už uložená zařízení (shoda IP, MAC nebo jména `.local`) se znovu nepřidají;
  sken jim jen doplní chybějící jméno v síti (**Doplněno .local**).
- Sken spouští jen člověk z panelu (`POST /api/network-devices/scan` s tajnou
  hodnotou panelu), Homecraft na něj operaci nemá. Nic se neposílá ven,
  hesla se nezadávají.

## 0.18.0

- Záložka **Síť** má tlačítko **Načíst z HA**: doplněk přečte registr
  zařízení HA (`configuration_url`, MAC z `connections`) a objevování v síti
  (`dhcp`/`zeroconf`/`ssdp` `*/subscribe_discovery`) a nabídne kandidáty v
  dialogu se zaškrtávátky, stejně jako dnes Homecraft. Už uložená zařízení
  (shoda IP nebo MAC) jsou označená **Už v seznamu** a znovu se nepřidají;
  přidaná mají zdroj **Z HA**. Jen čtení, nový endpoint panelu
  `GET /api/network-devices/ha`; URL s přihlašovacími údaji se vynechají.

## 0.17.0

- Panel má záložku **Síť**: seznam síťových zařízení domácnosti (název, typ,
  adresa, jméno v síti `*.local`, MAC, webové rozhraní, poznámka, zdroj) s
  filtry podle typu, přidáním, úpravou a smazáním. Seznam zůstává v doplňku
  (`/data/network_devices.json`, přežije restart), API panelu
  `GET/PUT /api/network-devices`. Validace stejná jako v Homecraftu (délky,
  URL jen http/https/rtsp/rtsps) a navíc odmítne URL s přihlašovacími údaji
  (`jméno:heslo@`). Sloupec **Používá** zatím prázdný (vyplní záložka Features).
- Dlaždice **Síťová zařízení** na Přehledu: počet podle typu a počet nových ze
  skenu (zatím 0, sken přijde později).

## 0.16.0

- Homecraft smí obsluhovat doplněk Tailscale (feature Tailscale, vzdálený
  přístup k HA bez veřejné adresy): přečíst jeho info, nainstalovat, spustit
  a restartovat ho a změnit jeho volby. Změnit smí jen `advertise_routes`
  (jen soukromé IPv4 sítě: 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16) a
  `share_homeassistant` (`serve` / `disabled`, nikdy `funnel`); doplněk to
  před každým zápisem porovná s aktuálními volbami ze Supervisoru a cokoli
  jiného (nebo nepovedené čtení) odmítne.
- Balíček s `http:` projde jen s přesným obsahem `use_x_forwarded_for: true`
  a `trusted_proxies: [127.0.0.1]`, aby HA věřil proxy doplňku Tailscale na
  localhostu. Jakékoli jiné `http:` zůstává zakázané.
- Ke čtení nově příkaz WebSocketu `network` (podsíť z adaptérů HA pro
  `advertise_routes`) a `GET /host/info` Supervisoru (název stroje v tailnetu).

## 0.15.0

- Panel má na Přehledu sekci **Aktualizace**: zastaralé karty Homecraftu, které
  Homecraft v HA spravuje, s tlačítkem **Aktualizovat**. Kartu nainstaluje
  Homecraft (podepsaný soubor jako při Apply), bez Plan/Apply v Homecraftu.
  Seznam posílá Homecraft (`updates.set`), doplněk ho drží jen v paměti.
  Tlačítko pošle Homecraftu `update.run` (audit `update.run`); doplněk sám nic
  nestahuje ani nezapisuje. Pozastavený nebo odpojený doplněk nic nepošle.

## 0.14.0

- Integrace Scheduler component a Browser Mod jdou na HA 2026.11+ nainstalovat
  přes Marketplace (vestavěný nástupce HACS): doplněk pouští
  `marketplace/repositories/list`, `marketplace/warning/accept` a
  `marketplace/repository/install` jen pro připnuté repozitáře a verze jako
  u HACS, nikdy s náhradou vestavěné integrace. Nová integrace se načte bez
  restartu Home Assistantu.

## 0.13.0

- Homecraft může nechat HACS stáhnout Scheduler component (v3.3.9) a Browser
  Mod (v3.4.2) v připnutých verzích (tag vydání) a založit jejich integraci.
  Repozitáře i tagy jsou pevně v kódu doplňku, kód stahuje HACS z GitHubu.
- Apply nově zakládá i integraci System Monitor (observability).

## 0.12.4

- Start doplňku už v HA nevytváří notifikaci o nepovedeném přihlášení.
  Kontrola při startu ověřovala dosažitelnost HA požadavkem bez tokenu
  (HTTP 401), teď používá `/manifest.json`, který přihlášení nevyžaduje.

## 0.12.3

- Ingress a kontrola karet fungují i s HA na jiném portu než 8123 (`http:`
  `server_port`, např. 80): port HA zjistí doplněk při startu od Supervisoru.
  Dřív plán hlásil `ha_unreachable ClientConnectorError`.

## 0.12.2

- Instalace doplňku přes Použít může trvat až 15 minut (dřív Connector
  utnul volání Supervisoru po 10 minutách a Použít selhalo s `TimeoutError`).

## 0.12.1

- Repozitář i obrazy doplňku jsou v organizaci `homecraftcz`
  (`ghcr.io/homecraftcz/homecraft-connector-*`). Stávající instalace s URL
  `eMalinos/homecraft-addon` fungují dál přes přesměrování, nic neměň.

## 0.12.0

- Homecraft si po instalaci karty ověří, že ji HA servíruje (jen `HEAD` na
  `/local/homecraft/<id>.js?v=…`), a zjistí, zda jsou zdroje Lovelace v režimu
  YAML (`lovelace/info`).

## 0.11.0

- Karty Homecraftu (`www/homecraft/<id>.js`) doplněk zapíše jen s platným
  podpisem Homecraftu; kompromitovaný server Homecraftu tak do HA nepodstrčí
  vlastní JavaScript.

## 0.10.0

- Homecraft smí přes Použít nainstalovat a aktualizovat své karty (soubory
  `www/homecraft/<id>.js`, zdroje Lovelace `/local/homecraft/…`) a posílat
  oznámení o nových verzích karet (jen s ID `homecraft_…`). Nic jiného ve
  `www/` ani ve zdrojích Lovelace nesmí; smazat smí kterýkoli zdroj Lovelace
  (převzetí karty z HACS).
- Zápis souboru nad 9 MiB se odmítne (`too_large`), stejně jako čtení.

## 0.9.0

- Když v `configuration.yaml` chybí načítání balíčků, doplní ho Použít přes
  doplněk: doplněk sám přidá do bloku `homeassistant:` řádek
  `packages: !include_dir_named packages`, nechá Home Assistant zkontrolovat
  konfiguraci a při chybě vrátí původní soubor. Homecraft do
  `configuration.yaml` nic jiného zapsat nemůže (žádný volný zápis), soubor
  zůstává pro Homecraft jen ke čtení.

## 0.8.1

- Homecraft smí přes Použít založit i integrace z knihovny: **Speedtest.net**,
  **Ping**, **Holiday** a **SQL** (velikost databáze recorderu). Kroky průvodce
  smí poslat jen pole a hodnoty, které knihovna používá: SQL jen s dotazem na
  velikost databáze recorderu (bez `db_url`), Ping jen na `1.1.1.1`.
- U nové integrace smí Homecraft vypnout automatické dotazování
  (`pref_disable_polling`), jinak nic na záznamu integrace nemění.

## 0.8.0

- Panel má záložky **Přehled · Zabezpečení · Audit**. Přehled ukazuje dlaždice
  se stavem spojení, tokenů a počtem operací za 24 h (s počtem odmítnutých);
  přepínač pozastavení je přímo na dlaždici. Spojení, spárování a tokeny jsou
  v záložce Zabezpečení, tabulka operací v záložce Audit.
- Na telefonu jsou dlaždice ve dvou sloupcích a záložky se dají posouvat.

## 0.7.0

- Spárování bez kopírování kódu: nespárovaný doplněk se Homecraftu sám ohlásí
  jako žádost o spárování a panel nahoře ukáže krátký **ověřovací kód**
  (`XXX-XXX`, i v logu). Operátor ho v Homecraftu porovná a žádost schválí.
  Dlouhý párovací kód zůstává jako záložní cesta.
- Úvodní zpráva navíc nese veřejný klíč, název Home Assistantu a otisky
  hostitele a instalace HA (jen 16 znaků SHA-256, nikdy hodnota sama).
- Na „čeká na schválení“ (kód 4403) panel ukáže odznak a doplněk to zkouší
  znovu po 10 s, pak každých 30 s a po 15 minutách každou minutu.
- Nový spouštěcí skript `run.sh` jednou při startu přečte ID instalace HA
  (`.storage/core.uuid`) a předá ho agentovi; bez souboru ho načte až restart.
  Agent sám `.storage/` dál nečte (podprofil `connector` ho odepírá i v režimu
  `complain`).
- Panel se ukáže hned po startu; název HA a otisk hostitele doplněk dohledá
  při připojení (každý nejvýš 5 s) a co chybí, zkouší znovu, dokud není
  spárovaný.

## 0.6.1

- Dotazy na Supervisor (`supervisor/api`: stav, instalace a spuštění doplňků)
  jdou z doplňku rovnou na Supervisor. Supervisor je doplňkům přes WebSocket
  jádra HA nepouští (`unauthorized`). Homecraft dostane odpověď ve stejném
  tvaru jako dřív.
- Ingress do doplňků (Node-RED, Grafana, InfluxDB, go2rtc): relaci ingressu
  vytvoří Supervisor jen jádru HA a jádro jen správci. Doplněk proto o ni žádá
  jádro jako správce, s **tokenem správce Home Assistantu** z panelu (nová
  sekce, jen zadat a smazat, `/data/ha_token`). Na nic jiného ho nepoužije
  a Homecraftu ho nepošle. Bez tokenu skončí ingress chybou `no_ha_token`.

## 0.6.0

- Vlastní AppArmor profil (`apparmor.txt`): jádro HA OS pustí agenta jen
  k Pythonu, `/data`, `configuration.yaml` (čtení) a složkám `packages/`,
  `custom_templates/` a `themes/`. Shell ani jiný program spustit nesmí,
  `secrets.yaml` a `.storage/` nepřečte. Hodnocení zabezpečení doplňku +1.
- Zatím v režimu `complain` (porušení se jen zapisují do logu); po vyladění
  na živém HA OS ho další verze přepne do vynucování.

## 0.5.1

- `server_url` smí být `ws://` na privátní IP v LAN (vývojový Homecraft bez
  Cloudflare, jen pro test). Doplněk při startu varuje, že spojení i přístupový
  token jdou nešifrovaně. Názvy hostitelů, loopback a veřejné adresy dál jen
  `wss://`.

## 0.5.0

- Homecraft může doplňku poslat nový přístupový token (`access_token.set`,
  rotace tokenu Cloudflare bez obíhání domů). Token se ověří stejně jako
  v panelu a uloží jako čekající. Doplněk se s ním připojí znovu, až nic
  neběží (nejpozději za 15 minut), takže nepřeruší rozběhnutý požadavek.
  Pustí-li ho Cloudflare, platí. Odmítne-li ho, doplněk se v tomtéž pokusu
  připojí s původním a čekající token zkusí příště znovu.
- `hello` posílá `access_token_fp` (prvních 16 znaků SHA-256 celého tokenu,
  nikdy token), aby Homecraft poznal i výměnu samotného secretu.
- Spojení s Homecraftem bez cookies (cookie od Access nenahradí token).
- Panel ukazuje, kdy token aktualizoval Homecraft, a čekající token. Token se
  dál nikde nezobrazuje, nepíše do logu ani do auditu (jen operace a výsledek).

## 0.4.0

- Kontrola obsahu: doplněk odmítne zápis, který by v Home Assistantu spouštěl
  příkazy nebo posílal data ven (chyba `refused_content`, záznam v auditu a logu).
  - Soubory v `packages/`: zakázané integrace (`shell_command`, `command_line`,
    `rest`, `python_script`, `frontend`, `lovelace`…), platformy
    `command_line`/`rest`/`scrape` a akce `shell_command.*`, `hassio.*`,
    `homeassistant.restart` a další. Žádné tagy HA (`!include`, `!secret`,
    `!env_var`), ani v `themes/`. `secrets.yaml` zapsat nelze.
  - Stejná kontrola akcí pro automatizace a skripty přes REST a pro akce karet
    v dashboardech, vždy proti živé konfiguraci: obsah uživatele Homecraft
    neblokuje.
  - Node-RED: nové a změněné uzly a vše, kam vedou, jen typů, které používá
    knihovna (nikdy `exec`). Volání služeb pevně v uzlu, flow uživatele beze
    změny.
  - go2rtc: Homecraft smí měnit jen klíč `webrtc` ve tvaru knihovny, ostatní
    klíče (streamy s `exec:`, `echo:`, `expr:`, `api`…) zůstávají přesně
    uživatele.

## 0.3.0

- Panel doplňku v postranním menu HA (ingress): stav spojení, párovací kód
  s tlačítkem Kopírovat, tlačítko **Připojit znovu** (bez čekání na další pokus).
- Přístupový token Homecraftu se zadává v panelu. Jde jen uložit, změnit nebo
  smazat, zpátky ho panel nikdy neukáže.
- Přepínač **Pozastavit Homecraft**: každý požadavek pak skončí chybou `paused`.
  Pauza hned zavře otevřená sezení do HA a přežije restart; volba `paused`
  ji při startu zapne.
- Audit posledních 200 operací (čas, operace, cíl, výsledek, trvání) bez obsahu
  souborů a tokenů; `/data/audit.jsonl` drží posledních 1000.

## 0.2.0

- Provádí operace z Homecraftu: WebSocket sezení do Home Assistantu (`ws.open`,
  `ws.send`, `ws.close`), REST a ingress doplňků (`http`) a soubory
  (`file.read`, `file.write`, `file.delete`, `file.list`).
- Vše jen podle seznamu povolených operací v kódu doplňku; ostatní odmítne
  s chybou `not_allowed`.

## 0.1.0

- První verze: identita doplňku, párovací kód, připojení k Homecraftu
  (výzva a podpis), udržování spojení a opětovné připojení, self-check při startu.
  Požadavky z Homecraftu zatím odmítá (`not_implemented`).
