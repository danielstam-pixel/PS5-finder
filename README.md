# PS5 finder

Controleert elke 10 minuten automatisch de PS5-productpagina's van legitieme Nederlandse
(en Duitse Amazon-)winkels en stuurt meteen een melding zodra er één te bestellen is voor een
normale prijs. Werkt hetzelfde als de Malaga-ticketwatcher: GitHub Actions + **ntfy.sh**-push,
met daarnaast optioneel **e-mail** en **WhatsApp**.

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
2. **Amazon.nl / Amazon.de**: je koopt daar al vaak. Amazon.de levert ook in Nederland. Check bij een
   melding altijd of de verkoper *Amazon* is (dat staat in de melding). Zet 1-Click/snel afrekenen aan.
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
telefooninstellingen). Elke ochtend na 9:00 komt er een stille "draait nog"-melding, zodat je weet dat de
watcher werkt.

### E-mail en WhatsApp (optioneel, via GitHub-secrets)
Ga naar **Settings → Secrets and variables → Actions → New repository secret** in deze repo:

| Secret | Waarde | Effect |
|---|---|---|
| `NOTIFY_EMAIL` | je e-mailadres | voorraadmelding per mail (via ntfy.sh, zonder verdere instellingen) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | bijv. `smtp.gmail.com`, `587`, je Gmail, een [app-wachtwoord](https://myaccount.google.com/apppasswords) | optioneel: mail via je eigen account in plaats van ntfy (betrouwbaarder, belandt minder snel in spam) |
| `WHATSAPP_PHONE` | je nummer, bijv. `+316xxxxxxxx` | voorraadmelding via WhatsApp |
| `CALLMEBOT_APIKEY` | de key die je van CallMeBot krijgt | nodig voor WhatsApp |

WhatsApp-key aanvragen: volg de stappen op
[callmebot.com](https://www.callmebot.com/blog/free-api-whatsapp-messages/). Je voegt het CallMeBot-nummer
dat daar staat toe als WhatsApp-contact en stuurt `I allow callmebot to send me messages`. Binnen een
paar minuten krijg je je API-key terug.

Daarna testen: **Actions → "Send test notification" → Run workflow**. Je hoort dan op alle
ingestelde kanalen een test-"op voorraad"-melding te krijgen.

## Hoe het werkt

- `.github/workflows/ps5-watcher.yml` draait elke 10 minuten (en handmatig via "Run workflow").
- `watcher.py` opent elke pagina uit `products.json` in een headless Chrome, en `detect.py` bepaalt de status:
  - Coolblue, MediaMarkt, bol.com en PS Direct: via de gestructureerde productdata (`schema.org` availability + prijs),
    met tekstherkenning ("uitverkocht", "niet leverbaar") als terugval.
  - Amazon: via de "In winkelwagen"-knop, de beschikbaarheidstekst, de prijs en de verkoper.
  - PS Direct: wachtrij (Queue-it) = drop bezig = directe melding.
- Je krijgt alleen een melding bij de **overgang** van "niet te koop" naar "te koop" voor een prijs ≤ max. Je krijgt dus
  geen spam elke 10 minuten zolang iets op voorraad blijft.
- Blokkeert een winkel de checker ruim 2 uur lang (captcha/bot-detectie), dan krijg je één melding met lage prioriteit.
- De status wordt bijgehouden in `state.json` (de workflow commit die zelf).

## Aanpassen

- **Product toevoegen**: voeg een regel toe aan `products.json` (unieke `id`, `shop`, `model`, `url`, `max_price`).
- **Stoppen**: Actions → "PS5 watcher" → "…" → *Disable workflow*. Doe dit zodra je er een hebt!
- **Interval**: pas de `cron`-regel aan in de workflow.
- Lokaal testen: `pip install -r requirements.txt && playwright install chromium && pytest && python watcher.py`.

De watcher koopt of reserveert niets. Hij bekijkt alleen publieke productpagina's, één keer per 10 minuten.
