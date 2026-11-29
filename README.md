# PS5 finder

Controleert elke 10 minuten automatisch de PS5-productpagina's van legitieme Nederlandse
winkels en Amazon (NL, DE, FR en ES) en stuurt meteen een melding zodra er één te bestellen is voor een
normale prijs. Werkt hetzelfde als de Malaga-ticketwatcher: GitHub Actions + **ntfy.sh**-push.


## Marktsituatie (onderzoek van 28 november 2026)

Sinds de release van GTA VI (19 november) is de PS5 bijna overal uitverkocht. Sony gaf geen
Black Friday-korting op consoles, alleen op games en accessoires. Op Bol/Amazon-marketplace en
Marktplaats vragen doorverkopers tot 80% boven de adviesprijs.

| Versie | Adviesprijs (sinds voorjaar 2026) | Gezien bij scalpers | Max. prijs voor melding |
|---|---|---|---|
| PS5 Slim Digital (1TB) | €599,99 | €770 – €1.085 (Amazon-marketplace) | €650 |
| PS5 Slim Disc (1TB) | €649,99 | tot ~€750 | €700 |
| PS5 Pro (2TB, digitaal) | €899,99 | €1.599 (Coolblue-bundels) – €1.889 (Amazon-marketplace) | €950 |
| PS5 Digital + GTA VI bundel (MediaMarkt) | €749,99 | – | €760 |
| PS5 Slim Disc + GTA VI bundel (MediaMarkt) | €799,99 | – | €810 |
| PS5 Pro Certified Refurbished (PS Direct) | €849,99 | – | – |

De maximumprijzen staan in `products.json` en kun je zelf aanpassen. Alles daarboven wordt genegeerd,
zodat je geen melding krijgt van een marketplace-verkoper die €1.600 vraagt.

### Waar je de beste kans maakt

1. **PlayStation Direct**: krijgt als eerste nieuwe voorraad, verkoopt voor de adviesprijs, max. 1 per
   klant en gebruikt een wachtrij (Queue-it). De watcher ziet die wachtrij aangaan, en dat is het
   sterkste signaal dat er een drop bezig is. **Maak nu alvast een account aan en sla je adres en
   betaalgegevens op**, want een drop is vaak binnen minuten op.
2. **Amazon.nl / .de / .fr / .es**: je koopt daar al vaak. Je Amazon-account werkt op alle vier en ze leveren
   (meestal) in Nederland. Check bij .fr/.es in het afrekenscherm of bezorging naar NL kan; dat staat niet altijd
   vast voor consoles. Het zijn gewone EU-modellen met Europese stekker. Je krijgt alleen een melding
   als **Amazon zelf de verkoper is**. Externe verkopers (ook als Amazon voor ze verzendt) en Amazon Warehouse
   (tweedehands) worden genegeerd. Zet 1-Click/snel afrekenen aan.
3. **Coolblue en MediaMarkt**: vullen meestal 's ochtends en doordeweeks aan. MediaMarkt heeft de
   GTA VI-bundels, waar de vraag naar de losse console iets lager is.
4. **bol.com**: let op, veel listings daar zijn van externe verkopers. De prijsgrens filtert die eruit.

Tip: wees bij elke melding binnen 1–2 minuten op de site. Log vooraf overal in.

## Meldingen ontvangen

### Push (ntfy) werkt direct
Installeer de ntfy-app (dezelfde als bij Malaga), tik op "+" en abonneer op topic:

```
ps5-alert-1d0b4568
```

Voorraad-meldingen hebben de hoogste prioriteit (ook geluid bij "niet storen", afhankelijk van je
telefooninstellingen). Je krijgt **alleen** een melding als er een PS5 te koop is (of de PS Direct-wachtrij
opengaat): geen status- of foutmeldingen. Wil je zien of de watcher draait, kijk dan in de Actions-tab.

### Testen
**Actions → "Send test notification" → Run workflow** stuurt een nep-"op voorraad"-melding naar het topic.

## Hoe het werkt

- `.github/workflows/ps5-watcher.yml` draait elke 10 minuten (en handmatig via "Run workflow").
- `watcher.py` opent elke pagina uit `products.json` in een headless Chrome, en `detect.py` bepaalt de status:
  - Coolblue, MediaMarkt, bol.com en PS Direct: via de gestructureerde productdata (`schema.org` availability + prijs),
    met tekstherkenning ("uitverkocht", "niet leverbaar") als terugval.
  - Amazon: via de "In winkelwagen"-knop, de beschikbaarheidstekst, de prijs en de verkoper.
  - PS Direct: wachtrij (Queue-it) = drop bezig = directe melding.
- Je krijgt alleen een melding bij de **overgang** van "niet te koop" naar "te koop" voor een prijs ≤ max. Je krijgt dus
  geen spam elke 10 minuten zolang iets op voorraad blijft.
- Kan een pagina even niet gelezen worden (captcha, bezorglocatie), dan blijft de laatst bekende status staan.
  Daar krijg je geen melding van; het staat alleen in de log van de run.
- De status wordt bijgehouden in `state.json` (de workflow commit die zelf).

## Aanpassen

- **Product toevoegen**: voeg een regel toe aan `products.json` (unieke `id`, `shop`, `model`, `url`, `max_price`).
- **Stoppen**: Actions → "PS5 watcher" → "…" → *Disable workflow*. Doe dit zodra je er een hebt!
- **Interval**: pas de `cron`-regel aan in de workflow.
- Lokaal testen: `pip install -r requirements.txt && playwright install chromium && pytest && python watcher.py`.

De watcher koopt of reserveert niets. Hij bekijkt alleen publieke productpagina's, één keer per 10 minuten.
