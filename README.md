# Analysapp

Android-app (Kotlin + Jetpack Compose) som styr en Raspberry Pi 5 med Hailo-8 AI HAT+.
Telefonen kopplas till Pi:n med USB-kabel. Ingen Wi-Fi, ingen IP-adress.

## Så fungerar kopplingen

```
Telefon (appen)  --http://127.0.0.1:8000-->  USB-kabel (adb reverse)  -->  Pi: pi_bridge.py :8000
```

`adb reverse tcp:8000 tcp:8000` körs **på Pi:n**. Det gör att telefonens
`127.0.0.1:8000` leder rakt in i Pi:ns port 8000.

## Kom igång

### 1. På Pi:n (en gång)
```bash
git clone https://github.com/mikaelno76-ctrl/Analysapp.git
cd Analysapp/pi
./setup_pi.sh
```
Skriptet installerar allt, hämtar AI-modellerna (rätt Hailo-version väljs automatiskt),
fixar telefonkameran och lägger in två tjänster som startar av sig själva vid uppstart:
`pi-bridge` (API:t) och `adb-reverse` (USB-kopplingen). Första gången: godkänn
"Tillåt USB-felsökning" på telefonen.

Loggar: `journalctl -u pi-bridge -f` · Omstart: `sudo systemctl restart pi-bridge`

Test utan kamera: `PI_BRIDGE_DEMO=synthetic .venv/bin/python pi_bridge.py`
(eller sökvägen till en videofil i stället för `synthetic`).

### 2. Bygg appen
Öppna mappen i Android Studio → vänta på Gradle-synk → tryck ▶ Run.

## Hur analysen fungerar (pi/)

```
kamera ─► ansikten (Hailo-8: SCRFD) ─► uppräta ansiktet ─► känslor (FER+, 8 st)
                                                         ─► följ person över tid (utjämning)
                                                         ─► grupp: snitt, valens, trend
```

| Läge | Max ansikten | Detalj |
|---|---|---|
| `dialog` | 2 | Varje person, snabb uppdatering |
| `sittande_grupp` | 12 | Varje person + gruppen |
| `stor_grupp` | 60 | Bara gruppens stämning |

Värmekameran ger ingen känsloläsning: den räknar varma områden (troliga personer)
och följer en relativ "värmenivå" över tid. Bilden är okalibrerad.

Saknas Hailo-modellen faller pi_bridge tillbaka på CPU (YuNet, sist Haar), så det
fungerar alltid men långsammare. `GET /status` visar vilken detektor som används.

Personer med låg säkerhet markeras `"uncertain": true`, där moln-AI kan kopplas in senare.

Inställningar: kopiera `pi/config.example.json` till `pi/config.json`.

## Moln-AI när Pi:n är osäker

Lägg en eller flera API-nycklar i `pi/secrets.env` (skapas av `setup_pi.sh`) och kör
`sudo systemctl restart pi-bridge`. Leverantörer utan nyckel hoppas över.

Så hålls kostnaden nere:
- Molnet tillfrågas bara när en person varit osäker i **4 sekunder** i sträck.
- Upp till **4 ansikten i en enda bild** (112 px per ansikte) per anrop, aldrig hela bilden.
- Kort fråga på engelska och ett kort JSON-svar (högst ~50–110 tokens ut).
- Spärrar: minst 10 s mellan anrop, samma person högst 1 gång/minut, **200 anrop/dygn**.
- Svaret hänger kvar i 90 s och klingar av, så samma person frågas inte om i onödan.
- Kedja: `anthropic` → `gemini` → `openai`. Svarar den första inte provas nästa.

Förbrukningen syns i `GET /cloud` och i appens statusrad. Modeller och kvoter ändras i `config.json`.

## Få ut informationen

| Var | Vad | Hur |
|---|---|---|
| Appen, live | Gruppens känsla, valensstapel, trend, varje person (☁ = moln-AI:s svar) | Syns medan analysen kör |
| Telefonens aviseringar | Varningar (stark negativ känsla i 3 s, stämningen sjunker, fel) och info | Välj Alla / Viktiga / Av i appen. Följer med till klockan om den speglar telefonen |
| Pi:ns loggar | En rad per sekund + alla händelser (`.jsonl`), summering per session (`.json`) | `pi/logs/ÅÅÅÅ-MM-DD/` |
| Excel | `sessions.csv`: en rad per session med längd, antal personer, snittvalens, vanligaste känslor | Knappen "Öppna loggar" i appen → ladda ner |
| Webbläsaren i telefonen | Loggsida, senaste bilden, moln-förbrukning | `http://127.0.0.1:8000/logs` |

Varningarnas känslighet ställs in i `config.json` (`alert_strong_emotion`, `alert_mood_shift` …).

## Byte från den gamla pi_bridge.py

`setup_pi.sh` ersätter den gamla `pi-bridge.service` (som pekade på `/home/mikael/pi_bridge.py`)
och flyttar undan udev-regeln `99-adb-reverse.rules`, eftersom den startar adb som root och
krockar med tjänsten `adb-reverse`. Den gamla filen ligger kvar orörd i `/home/mikael`.
API:t är bakåtkompatibelt: samma `/status`, `/start`, `/stop`, samma kameranycklar och `/dev/video10`.

## API som appen använder

| Anrop | Body | Används till |
|---|---|---|
| `GET /status` | – | Var 3:e sekund. Svar 200 = grön lampa. Valfritt fält `running: true/false` |
| `POST /start` | `{"mode": "dialog", "camera": "phone_v4l2"}` | Startknappen |
| `POST /stop` | `{}` | Stoppknappen |
| `GET /latest` | – | Senaste analysen (JSON) |
| `WS /ws` | – | Ström: `{"type":"analysis"}` och `{"type":"event"}` |
| `GET /preview.jpg` | – | Senaste bilden med rutor och känslor |
| `GET /events?since=N` | – | Händelser efter nummer N |
| `GET /logs` | – | Loggsida (HTML), `?format=json` för data |
| `GET /cloud` | – | Moln-AI: leverantörer och dagens förbrukning |
| `GET /cameras` | – | Vilka kameror Pi:n ser (felsökning) |

Lägen: `dialog`, `sittande_grupp`, `stor_grupp`
Kameror: `phone_v4l2`, `usb_cam`, `thermal_cam`

## Kodens upplägg

```
app/src/main/java/se/analysapp/
├── model/CameraSource.kt   ← ny kameratyp = en ny rad här
├── model/AnalysisMode.kt   ← nytt läge = en ny rad här
├── data/PiApi.kt           ← vad appen kan be Pi:n om
├── data/OkHttpPiApi.kt     ← HTTP-anropen (bakgrundstråd)
├── live/AnalysisStream.kt  ← förberedd WebSocket för framtida live-vy
├── ui/MainViewModel.kt     ← logik: pollning, start/stopp
├── ui/MainScreen.kt        ← utseendet
└── MainActivity.kt

pi/
├── pi_bridge.py            ← API:t (FastAPI)
├── bridge/cameras.py       ← ny kameratyp = ny klass + en rad i CAMERAS
├── bridge/modes.py         ← nytt läge = en ny rad i MODES
├── bridge/detectors.py     ← Hailo-8 SCRFD + CPU-reserv
├── bridge/emotion.py       ← känslomodellen
├── bridge/tracker.py       ← följer personer mellan bildrutor
├── bridge/analyzer.py      ← motorn som binder ihop allt
└── setup_pi.sh             ← installerar allt
```

## Färdig APK utan Android Studio

Varje push till `main` bygger appen automatiskt på GitHub:
**Actions → Bygg APK → senaste körningen → Artifacts → Analysapp-debug**.
Packa upp zip-filen och installera APK:n på telefonen.

## Nyanser och rapporter

Utöver de åtta grundkänslorna tolkas finare lägen (road, nöjd, lättad, förvirrad, skeptisk, frustrerad, spänd, koncentrerad m.fl.). Det är gissningar, inte mätningar.

När en session stoppas sparas en rapport på svenska bredvid loggen (`.rapport.txt`). Den öppnas via länken **rapport** på loggsidan. Med moln-nyckel skrivs den i löpande text av den billiga modellen; bara siffror och känsloord skickas. Stäng av med `"report_cloud": false` i `pi/config.json`.

Bilden vänds rätt automatiskt. Vill du låsa den, sätt `"camera_rotation"` till 0, 90, 180 eller 270 i `pi/config.json`.

### Egna rumskonfigurationer

I appens **Rumskonfiguration** väljer du Standard eller skapar en ny
konfiguration. Välj kamerakälla, ge konfigurationen ett namn och redigera
planen uppifrån. Välj en markör och tryck på planen där den ska stå
(K = kamera, M = mikrofon, J = jag, 1–15 = andra deltagarplatser).
Kamera, mikrofon och platser kan placeras oberoende av varandra.
Ange kamerans riktning och ungefärliga horisontella bildvinkel,
samt mikrofontyp. Spara namn med knappen; övriga ändringar sparas direkt.
Du kan spara upp till 20 konfigurationer. Vald profil överlever omstart
och används även av flytknappen.

Pi:n validerar planen vid start. Antalet planerade platser inklusive du
väljer befintligt analysläge: 1–2 dialog, 3–12 möte, 13–16 större grupp
(ingen individuell analys i sistnämnda läge). Läge och kamerakälla
följer profilen. Standard behåller tidigare meny och kan användas med
äldre Pi-versioner. /start har en valfri JSON-parameter `layout`;
/status anger stöd och aktiv profils sammanfattning. Rapporter sparar
namn, antal platser och uppgiven hårdvara, men inga koordinater.
Uppgifterna skickas inte vidare till molnrapporten.

Planen är en manuell, relativ skiss utan verklig längdskala.
Varken positioner eller bildvinkel är kalibrerade. De används inte för
talarlokalisering eller identifiering av personer. Telefonens ljudström är
fortfarande mono även när en array anges. Faktiskt stöd för flermikrofoner
kräver separat flerkanalsinsamling och kalibrering. FOV-reglaget styr
skissen, inte den anslutna kamerans optik eller zoom.
Planera tillsammans med informerade deltagare och redigera när analysen
är stoppad.

### Flerspråkiga samtal och husdjur (experimentellt)

Uppdatera både Pi och Android från `feature/languages-and-pets`.
Kör från projektets rot på Pi:n:

```bash
bash pi/setup_multilingual.sh
bash pi/setup_pets.sh
sudo systemctl restart pi-bridge
```

Det första skriptet hämtar flerspråkiga Whisper base och ändrar vid behov
`asr_model` och `asr_language` i config.json, med en säkerhetskopia.
Det andra hämtar MobileNet-SSD från en fast version av
[chuanqi305/MobileNet-SSD](https://github.com/chuanqi305/MobileNet-SSD).
Båda modellerna körs lokalt på CPU. Om någon modell hämtas långsamt, vänta
tills skriptet är klart. Äldre svenska modellen kan återställas med
`"asr_model": "KBLab/kb-whisper-base", "asr_language": "sv"`.

* Språket uppskattas för varje transkriberat talavsnitt. Två avsnitt i följd
  med minst 2 sekunder och modellens språkpoäng minst 0,80 krävs för ett
  stabilt språkbyte. Korta ord, blandade språk och buller kan missas.
  Språkbyten visas i status och rapport, och säger inget säkert om en persons
  språkkunskaper eller avsikter.
* Med **AI-samtalsminne** (frivilligt per session med deltagarnas samtycke)
  tolkas flerspråkig text i sitt sammanhang. Rapporten är på svenska.
  AI:n kan markera uttryckliga kommentarer om översättning, gemensamt språk
  och att stänga en deltagare ute. Ingen full transkription eller översättning
  sparas. Utan samtalsminne används svensk ordlista endast för svenskt tal.
* **Husdjur** aktiveras inför nästa session. En lokal hund-/kattmodell tar
  stickprov med minst 1,5 sekunders mellanrum. Rapporten räknar stickprov med
  upptäckta djur, samtidiga ansikten och förändrad position i bild.
  Detta är inga unika djur-ID:n och ingen säker bedömning av rörelser,
  känslor, hälsa eller läten. Inga djurdata skickas till molnet för analys.
  Värmekamera stöds inte. Modellfilerna laddas vid omstart av Pi-tjänsten.

### AI-samtalsminne i Dialog och Möte

Uppdatera både Pi och Android. Slå på ljudet och kontrollera att Pi:n har en
fungerande molnnyckel och att tal till text är klart. Aktivera **AI-samtalsminne**
med alla deltagares samtycke före start. Valet gäller nästa start, även via
flytknappen. Flaggan `conversation` i POST /start är annars av. Appen visar
senaste språktolkning och antalet tolkade repliker i avsnittet för samtalsminne.

* Pi:n transkriberar lokalt och skickar upp till 24 repliker från de senaste
  tre minuterna som text med tillfälliga röstetiketter till vald AI-leverantör.
  Högst 320 tecken per replik och 3 000 tecken repliktext per fråga.
  Tidigare repliker kan skickas igen för sammanhang. Enkel maskning av
  e-post och långa nummer räcker inte för anonymisering. Namn kan finnas kvar.
  I detta läge ersätts de vanliga molnfrågorna om ansiktsbilder och enskilda
  repliker. Varken bilder, röstprov eller ljud skickas till språkmodellen.
* Svar med fördefinierade kategorier kopplas till lokala observationer.
  Repliktext och nyckelord sparas inte i sessionsloggen i detta läge.
  Efter stopp kan en sista fråga gå iväg. Rapporttråden sparar kategorierna
  sist i sessionens JSONL och släpper textminnet. Rapportens separata
  molnsammanfattning får inte samtalsdelen. `report_cloud` styr bara den
  sammanfattningen. `cloud_enabled` styr molnfunktionerna överlag.
* Högst 30 frågeomgångar per session inom den delade dygnsgränsen
  `cloud_max_calls_per_day` (normalt 200). Med nya repliker är intervallet
  först minst 20 sekunder, efter 10 frågor en minut och efter 20 två minuter.
  Sista frågan reserveras för avslutet och kan göras direkt vid stopp.
  Varje fråga tolkar upp till åtta nya repliker. Kontrollera täckningen
  i rapporten, särskilt vid snabbt tal, långa samtal eller nätfel.
* Rapporten delar tiden från första till sista transkriberade replik i
  tredjedelar om det finns minst sex tolkade repliker och 30 sekunders spann.
  En del behöver två tolkningar. Annars visas brist på underlag.
  Slå även på **Intresseanalys** för att följa personliga följdfrågor i
  båda riktningarna mellan matchade röster, inbjudningar och avböjanden.
  Röstläge kräver en inlärd baslinje och ansiktsvalens kräver en tidsmässigt
  matchad munrörelse. Samtalsintresse hålls separat från ansiktsindexet.

Prova gärna med två införstådda personer. Börja med småprat, följ upp en
detalj från den andra personen och avsluta med ett vänligt nej till ett förslag.
Vänta tills sista repliken transkriberats före stopp. Kontrollera sedan
**rapport** under `http://127.0.0.1:8000/logs`. Testa även att nästa start
sker med samtalsminnet av.

### Experimentellt: intresseanalys

Reglaget under **Experimentellt** är av från början och sparas i telefonens
inställningar. Ändra det innan en session startas. Uppdatera både Androidappen
och Pi-bryggan; äldre klienter utelämnar flaggan och får funktionen avstängd.

I individuella ansiktslägen läggs ett lokalt experimentindex till i
sessionsrapporten: +0,30 om modellens valens är över 0,2 och +0,25 om den
klassar uttrycket som glad. Osäkra/saknade resultat, den egna inlärda profilen
och publik-/värmelägen ger inga individuella index. Minst fem loggade
observationer krävs för ett medelvärde. Rapporten anger antalet observationer.
Inga extra bilder, ljud eller molnanrop tillkommer; experimentdelen skickas
inte till rapportens molnmodell.

Indexet är inte en sannolikhet för romantisk attraktion eller samtycke.
Vikterna är inte vetenskapligt validerade. Spegling och reaktioner finns sedan
tidigare separat i rapporten och ingår inte i indexet. Informera deltagarna
och använd endast med deras godkännande.

### Fördjupad röstanalys (experimentell)

När mikrofonen är på i Dialog eller Möte kan den befintliga lokala
WeSpeaker-modellen skilja flera anonyma röster (högst sex gästprofiler plus
din egen inlärda profil). Profiler skapas endast i arbetsminnet och nollställs
vid sessionens slut. Ingen extern identifiering och inga gästvektorer i loggen.
Reglaget för mikrofonen är fortfarande frivilligt. Använd med informerade deltagare.

* Röst-ID är sessionslokalt och oberoende av bild; appen visar även röster när
  kameran inte hittar ansikten. Varje säker röst har egen tonbaslinje (fem
  yttranden för inlärning).
* Osäkra, korta eller eventuellt blandade yttranden får okänd talare. Modellen
  delar huvudsakligen upp samtalet vid pauser (cirka 0,45 s) och begränsar långa
  avsnitt till åtta sekunder; långvarigt överlappande tal kan
  inte särskiljas säkert med en monomikrofon.
* Ansiktskoppling är en försiktig heuristik: tidsmässig munrörelse jämförs med
  övriga synliga ansikten; upprepad tydlig samstämmighet krävs. En koppling
  kan vara fel och tas bort vid upprepad konflikt. Kameran behöver se munnen.
  Ansiktsvalens används bara när matchningen stöds för aktuellt yttrande.
* Appen och lokala rapporten visar antal yttranden och uppskattad analyserad
  taltid per röst, inklusive okända. Inga nya molnmodeller eller API-anrop
  behövs. De extra röstprofilsuppgifterna skickas inte till rapportmolnet.
* Utgå från läget **Möte** för tre–fyra synliga personer (Dialog följer
  högst två ansikten). Publikläget behåller sin gruppanalys.
* Stäng av separat identifiering i Pi:ns config.json med
  `"speaker_diarization": false`. Justerbara experimenttrösklar:
  `speaker_match_threshold`, `speaker_new_below`, `speaker_match_margin`,
  `speaker_max_guests`. Ingen tröskel är en kalibrerad sannolikhet.

Både telefonens APK och Pi:ns kod behöver uppdateras.

### Flytande analysknapp

Aktivera **Flytande knapp** i Analysapp och ge Android-behörigheten **Visa över
andra appar**. När Analysapp lämnas visas en liten flyttbar knapp: START,
STOPP, VÄNTA eller PI ? (okänd kontakt). Tryck för att styra samma Pi-session;
dra för att flytta knappen. Kamerakälla, analysläge och övriga inställningar
hämtas från appen. Stäng av funktionen i Analysapp för att ta bort knappen.
Vid vänteläge spelar mikrofonen inte in. Om ljud behöver aktiveras, gör det
medan Analysapp är synlig, så att Android kan ge mikrofontjänsten behörighet.
Denna ändring kräver endast uppdatering av Android-APK om Pi:n redan kör
röstanalysgrenen. Använd knappen när du står still.

### Diskreta smartklockeaviseringar

Under **Aviseringar → Visning** kan du välja **Klocka** (nytt standardläge),
**Klocka +** (kompatibilitetsläge) eller **Telefon** (tidigare aviseringar).
Valet Alla/Viktiga/Av styr fortfarande vilka händelser som skickas.
Klocklägena använder separata Androidkanaler med kort text och utan ljud,
telefonvibration eller popup som standard. Klocka försöker även dölja
statusikonen; Klocka + har normal prioritet för klockor som filtrerar
minimala aviseringar. Upprepade meddelanden begränsas och live-status
uppdateras inte löpande som avisering. Android kräver fortfarande en
avisering för bakgrundstjänsten, markerad som lokal.

Anslut din klocka och tillåt Analysapp: i Garmin Connect, Mer → Inställningar
→ Aviseringar → Appaviseringar. Aktivera smartaviseringar och vibration
på klockan. Tryck **Testa klockavisering** och byt gärna app under de tre
sekunderna före testet. Om klockan inte reagerar, prova Klocka +.
Ingen egen Garmin-app eller Pi-ändring krävs. Android och klockan bestämmer
den slutliga visningen och vibrationens längd; detta är en speglad
Androidavisering, inte direkt kommunikation med klockan.

## Experimentellt ljudlabb (feature/advanced-audio)

Stanna ordinarie analys och öppna **Ljudlabb – frivilligt grupptest** i appen. Alla deltagare måste vara med på testet. Inspelningen sker bara på den synliga testskärmen, max 120 s. Vid stopp skickas PCM till Pi:n för lokal offlineanalys. Ingen kamera, molnmodell, röstregistrering eller koppling till riktiga namn används i ljudlabbet. Tillfällig ljudfil tas bort efter talaranalysen; rapporten visas i appen och kan rensas. Undvik att samla känsliga samtal.

På Pi:n (som samma användare som kör pi-bridge):

```bash
cd ~/Analysapp
bash pi/setup_audio_lab.sh
sudo systemctl restart pi-bridge
```

Skriptet återanvänder modellerna under `~/hailo-audio-test` från tidigare tester. Inga Hailo-drivrutiner uppgraderas. Om modellen saknas laddas den ner. För test: Auto (0), gräns 0,7; alternativt ange ett känt antal 1–8 talare. Högre klustringsgräns kan slå ihop olika talare. YAMNet använder Pi-tjänstens befintliga delade Hailo-enhet; om det misslyckas är CPU-talaranalysen fortfarande tillgänglig. Hailo-ljudhändelsernas råvärden är inte sannolikheter. Uppskattat överlapp kan missas; det är inte separata ljudspår. Akustiska mått beräknas på segment utan detekterat överlapp, och taltempo är en grov indikator. Testa olika ljud, avstånd och språk. Modellerna har tidigare testats separat på Pi, men den nya integrationen behöver praktisk verifiering. Ordinarie appfunktioner är oförändrade.


### Lokalt helhetstest (feature/live-acoustic-test)

Uppdatera både APK och Pi till denna gren. Kör `bash pi/setup_audio_lab.sh` som tjänstens användare före omstart av pi-bridge. Välj vanlig kamera och aktivera ljud. Med informerade frivilliga deltagare, markera **Lokalt helhetstest** och tryck på ordinarie START. Samtycke behövs för varje session. Appen måste vara synlig; lämnar du den stoppas testet.

- Löpande anonyma röstobservationer och tillfälliga bildspår. Bildspår och röstgrupper är inte identiteter; en möjlig koppling visas först efter upprepade ledtrådar från munrörelser. Ett bildspår kan bytas efter mörker utan att röstgruppen måste bytas.
- Sherpa CPU analyserar 20 sekunder långa ljudfönster; Hailo-8 används för ljudhändelser när modellen och hårdvaran är tillgängliga. Fönstrens talargrupper är lokala och inte samma som löpande röst-ID. Kö på högst ett väntande fönster; överhoppade fönster visas. Pågående beräkning kan avslutas efter stopp, men resultatet publiceras inte. Ofullständiga fönster kastas. Ingen fysisk källseparering eller ny brusreducering.
- Ljudhändelser som skall är klassificeringar, inte översättning. Visuell djurdetektion används om den redan är installerad.
- Ingen molnanalys, transkription, känslo-/attraktionsanalys eller sparade biometriska profiler i testläget. Pi-loggen innehåller testmått, inte sparade ljud- eller bildfiler; temporär WAV tas bort efter modellkörning. Kameraavbrott som orsakar drivrutinsfel stoppar sessionen. Svart bild utan drivrutinsfel gör inte det.
