# Pulskärnan Test Lab 0.1

Fristående Androidapp (paket `se.pulskarnan.testlab`), ingen förändring av
huvudappens analys eller Pi-tjänst. För lokala försök med eget/behörigt
material och samtyckande deltagare där det behövs. Ingen molntrafik,
automatisk inspelning, ansikts-/röstidentifiering eller attraktionstolkning.

1. På Pi: `cd ~/Analysapp && git pull --ff-only` på feature/prosody-research.
   Ingen tjänsteomstart behövs för Test Lab. Befintlig pi/.venv, ffmpeg,
   Sherpa, RMVPE, FCPE och Praat används. Vid test av openSMILE krävs den
   befintliga separata forskningsmiljön och att config.json har
   `"opensmile_research": true` (ändra inte licensvillkoren).
2. Installera Test Lab-APK från "Bygg Test Lab" → Pulskarnan-TestLab-debug.
3. I telefonens lokala Termux (inte efter SSH), kör en gång
   `termux-setup-storage` och godkänn lagringsåtkomst. `ssh` måste finnas
   (Termux-paket openssh); använd samma Pi-SSH-adress som vanligt.
4. Appen kopierar den valda filen till Hämtade filer/PulskarnanTestLab
   med slumpmässigt test-ID. Ingen originalfil ändras. Välj Kopiera
   Termux-kommando, klistra in och kör i lokala Termux. SSH överför filen
   som stdin; Pi använder en temporär fil som rensas efter analys.
   Kör inte samtidigt med en pågående analys på Pi.
5. Resultatet sparas som ID.result.json bredvid kopian. I appen väljs
   "Öppna resultatsfil" och därefter en bedömning, som sparas per test-ID
   i appen. Själva JSON-filen innehåller detaljerade mätvärden och fel,
   inte bedömningen. Kopior och resultat kan tas bort i telefonens
   filhanterare. Ingen originalmedia läggs in i rapporten.

## Begränsningar i första utkastet
- Högst 100 MiB, första 90 s, bildrutestickprov cirka 1/s vid 640×360.
  Ljudblock om 20 s; mindre än 2 s i sista blocket redovisas som för kort.
- CPU för både akustik och bild; inte Hailo/YAMNet i detta första utkast
  (undviker konflikt med huvudtjänstens accelerator).
- Sherpa används inom varje ljudblock; inga talar-ID över blockgränser.
  RMVPE/FCPE/Praat i befintliga begränsade prosodiurval, openSMILE
  separat om aktiverat. Visuell klassificering med befintliga FER+
  och YuNet/Haar, bara när exakt ett ansikte detekteras. Ingen
  akustisk känsloklassificering, uttråknings-/attraktionsklass eller
  säker slutsats om verkliga känslor. Är modell eller ström otillgänglig
  anges det, ingen påhittad klass. Ingen ljud/bild-fusion, endast parallella tidsserier.
- Bedömningen sker i efterhand; filnamn/facit skickas inte till analysen.
- Import av redan inspelade filer, ingen inspelningsfunktion i v0.1.
- Fysiskt test på Pi och telefon återstår.
