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

### 1. På Pi:n
```bash
sudo apt install adb
pip install fastapi uvicorn
cd pi
python3 pi_bridge_test.py        # test-API, byt mot riktiga pi_bridge.py senare
./keep_adb_reverse.sh            # i ett annat fönster – håller USB-kopplingen vid liv
```
Första gången: godkänn "Tillåt USB-felsökning" på telefonen.

### 2. Bygg appen
Öppna mappen i Android Studio → vänta på Gradle-synk → tryck ▶ Run.

## API som appen använder

| Anrop | Body | Används till |
|---|---|---|
| `GET /status` | – | Var 3:e sekund. Svar 200 = grön lampa. Valfritt fält `running: true/false` |
| `POST /start` | `{"mode": "dialog", "camera": "phone_v4l2"}` | Startknappen |
| `POST /stop` | `{}` | Stoppknappen |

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
```

## Färdig APK utan Android Studio

Varje push till `main` bygger appen automatiskt på GitHub:
**Actions → Bygg APK → senaste körningen → Artifacts → Analysapp-debug**.
Packa upp zip-filen och installera APK:n på telefonen.
