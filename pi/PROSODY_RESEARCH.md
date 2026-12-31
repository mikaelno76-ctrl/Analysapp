# Lokalt prosodilabb – första integrationen

Utgår från de fristående PTDB-TUG-mätningar som körts på Mikaels Pi. Lägre FFE och RTF är bättre. RTF avser bearbetningstid delad med ljudlängd, inte end-to-end-latens.

| Kandidat | FFE rent / brus 10 / brus 0 (%) | Medianfel Hz rent / brus 10 / brus 0 | RTF rent |
|---|---|---|---|
| RMVPE | 2,70 / 2,47 / 3,04 | 0,35 / 0,41 / 0,49 | 0,154 |
| FCPE | 3,33 / 3,34 / 3,46 | 1,17 / 1,20 / 1,29 | 0,054 |
| Praat | 3,60 / 3,64 / 5,47 | 1,03 / 1,03 / 1,02 | 0,012 |

## Testa utan att ändra Pi-tjänsten

Från repoets pi-katalog, med befintliga testmiljön:

    ~/prosody-test/.venv/bin/python -m bridge.prosody_research --probe
    ~/prosody-test/.venv/bin/python -m bridge.prosody_research --wav ~/prosody-test/mic_F01_sa1.wav

WAV-kommandot förutsätter en känd ensam talare i filen; det utför inte diarization. Det testar högst 120 s mono PCM16, med ett begränsat urval på högst 12 s. Resultatet visar F0 och överensstämmelse men jämför inte mot PTDB-facit. Modellerna måste vara kompatibla med de waveform-in/360-bin-aktiveringsmodeller som testades tidigare. En avvikande export redovisas som fel. Ingen nedladdning sker automatiskt.

## Integrerat

I befintligt ljudlabb och samtyckesbaserat lokalt helhetstest: högst sex 1–2 s långa urval utan upptäckt talaröverlapp per analys, round-robin över diarization-grupper. Samma signal till varje metod. Alla modeller körs sekventiellt, på CPU, en tråd per ONNX-session. Separat laddningstid, bearbetningstid, RTF, median-F0, 10–90-percentilspann och antal giltiga/tonande ramar. RMS i dBFS är mikrofonens signalnivå, inte kalibrerat ljudtryck. Två modeller jämförs på gemensamma tidsramar; överensstämmelse mäter inte riktighet. 50 cent = en halv halvton. Ingen modellröstning används för beslut. Räckvidden 60–600 Hz begränsar bland annat höga falsetttoner.

Appens befintliga taltempo är en grov indikator; inte verifierat av F0-testerna. Överlapp som diarization missar kan förorena måtten. Talargrupper gäller endast respektive fönster. Ordinarie appanalys ändras inte. Ingen ny inspelning, molntrafik, känsloanalys eller profilinlärning tillkommer.

Testa en samtyckande frivillig talare: normalt, sedan högre/lägre tonhöjd, viskning, ändrad hastighet och avstånd. Märk de faktiska ändringarna med tidsintervall. Upprepa med stillastående bil och bakgrundsljud. Jämför mot märkningen, inte bara modellerna mot varandra. Mät också antalet överhoppade fönster och belastning. Fullständig emotion/avsiktsklassificering ingår inte.

## Nästa tekniska steg

- openSMILE: undersök eGeMAPS (exempelvis HNR, jitter, shimmer, spektrallutning), separat offline. Kontrollera licens innan integration/distribution; forskningslicensen är inte ett generellt kommersiellt tillstånd. Inga nya beroenden installerade. För separat forskning, om licensen medger användningen och paketet redan är installerat, kan samma WAV-kommando köras med `--opensmile`. Det sparar 88 akustiska funktionsmått i JSON-utskriften, inte känsloetiketter.
- Hailo: `--probe` rapporterar ONNX-operatorer om paketet onnx redan finns. En faktisk kompilering till HEF kräver rätt Hailo Dataflow Compiler, kompatibel graf, kalibrering och jämförelsemätning. Ingen kompilerad prosodimodell ingår.
- Den befintliga YAMNet-ljudhändelsemodellen fortsätter använda Hailo om tillgänglig. 

Denna kod har enhetstestats, men inte verifierats med de faktiska ONNX-filerna på Raspberry Pi eller med Android-enheten.

## CPU-optimering

På Mikaels Pi gav 20 s av test.wav identiska redovisade talarsegment för 1/2/3/4 Sherpa-trådar, med 14,196 / 8,631 / 7,070 / 6,775 s bearbetning. Tre trådar väljs preliminärt som balans mellan hastighet och övrigt arbete; `PROSODY_SHERPA_THREADS=1–4` kan åsidosätta det i testtjänsten. Båda Sherpa-delmodellerna får samma trådantal. Detta ändrar inte klustring eller fönsterparametrar. I lokalt helhetstest återanvänds fungerande prosodimodeller inom varje arbetstråd/session, aldrig inspelningar. Sherpa-processen laddas fortfarande om för varje fönster. Ordinarie analys ändras inte.

Kör från pi-katalogen:

    ~/prosody-test/.venv/bin/python -u benchmark_prosody.py --threads 3 --repeats 2 --opensmile

Detta gör två körningar av samma 20 s, redovisar kall/varm modellstart och inkluderar separat openSMILE-process om testmiljön finns. Ingen kamera, Hailo eller tjänsteomstart. Detta är inte ett bevis för realtidsprestanda under full belastning.

## Hailo-förstudie – fasta indatastorlekar

Pi har HailoRT 4.23.0. ONNX-inventering: FCPE 45,58 MB (127 noder), embedding 37,76 MB (516 noder), RMVPE 177,24 MB (806 noder, GRU), segmentering 1,47 MB (176 noder, DynamicQuantizeLSTM och If). Alla fyra har dynamiska dimensioner. Kandidatordningen för första parserförsök är FCPE och embedding, inte en garanti för stöd; RMVPE kan behöva delas före GRU, och segmentering behöver sannolikt mer förarbete. Fast dimension ändrar inte i sig operatorstödet.

Från pi-katalogen:

    ~/prosody-test/.venv-onnx-audit/bin/python -u prepare_hailo.py

Skapar lokala kopior i `~/prosody-test/hailo-fixed-candidates` med fast FCPE-indata [1,32000] och embedding [1,200,80]. CPU-paritet jämförs på exakt samma waveform respektive syntetiska 80-dimensionella features. Det senare är inte ett kvalitetstest av talarigenkänning. Fasta input-dimensioner garanterar inte att interna former kan bestämmas eller att Hailo kan kompilera. Inga originalmodeller ändras, inga modeller laddas upp, inga HEF-filer skapas. DFC 3.x för rätt Hailo-8-variant måste anskaffas officiellt; därefter parse, kalibrering, kompilering och faktisk mätning på hårdvaran.

## Huvudvyn – ljud med kamera av

Välj lokalt helhetstest med samtycke, välj kamera av om så önskas och starta via huvudvyn. Kamera av öppnar ingen videoenhet, även i demokonfiguration; kräver ny Pi och ny APK. Kamerabortfall räknas inte när kameran avsiktligt är av. Stoppa innan kamerakälla ändras. Vanlig analys och eventuell aktiv tjänst installeras inte om automatiskt. Ingen ljud- eller videofil sparas i sessionsloggen.

JSONL skriver färdiga ljudfönster direkt: Sherpas tidssegment och grupper (lokala per fönster), modellvägar/metod/backend, trådantal och tider, heuristiska akustiska mått per grupp, YAMNet-händelser med råpoäng, prosodimodellernas jämförelser och individuella F0-värden på gemensamt 10 ms-rutnät i valda avsnitt (0 = otonande/utanför valt F0-område, null = saknad ram). Detaljerade F0-serier går bara till loggen, inte livepanelen. Inga röstvektorer, råmedia, transkript eller molnanrop tillkommer. Mätvärden är inte säkra slutsatser om känslor eller avsikter.

## Separat openSMILE-logg från huvudvyn

För privat forskning med samtyckande deltagare kan `"opensmile_research": true` läggas in i Pi:s lokala config.json. Standard är av; ordinarie analys aktiverar aldrig modulen. Starta om Pi-tjänsten efter ändringen. Ingen ny APK eller installation behövs om `~/prosody-test/.venv-opensmile/bin/python` redan fungerar. Den miljön används i en separat CPU-process med 15 s timeout per 20 s block, ingen nätverkstrafik eller råljudsfil. Samma begränsade talaravsnitt som prosodiforskningen skickas via stdin; openSMILE räknar upp till 88 eGeMAPSv02 functionals per avsnitt. Tider är relativa till blockstart och talar-ID gäller endast det blocket. Inga känsloetiketter, inga röstavtryck och ingen klinisk tolkning. Nollvärden är inte automatiskt kvalitetsgodkända.

`session_*.opensmile.ndjson` är en egen fil bredvid huvudloggen; samma sessionsnamn, länk "openSMILE" under /logs samt `opensmile_file` i sessions-JSON. Den innehåller start, fönster med version, mätvärden, null för icke-finita värden, urval, analystider och felstatus samt stopp med kö-/bortfallsstatus. Detaljerna kopieras inte in i huvudrapporten. Misslyckad extra analys ska inte förhindra övrig ljudanalys. Vid avbruten session kan pågående fönster saknas; stoppredovisningen anger detta. Kör en kontrollerad session längre än 40 s och vänta tills fönstret är färdigt före stopp. Belastning på riktig Pi är ännu inte verifierad för denna integration.

### Samtycke och frivillig lokal talbuffert

START och DIAGNOS öppnar separata samtyckesdialoger. Ett nej till analys
startar ingenting. Ett nej till extra tallagring tillåter analys utan den
nya talbufferten. Valet sparas inte mellan sessioner. Diagnostik är fortsatt
lokalt helhetstest i förgrunden; openSMILE kräver det befintliga uttryckliga
forskningsvalet i konfigurationen.

Vid ja till tallagring hålls de senast mottagna 180 sekunderna PCM16/16 kHz
i RAM, förutsatt att mikrofonen är aktiv. Endast ett uttryckligt STOPP
sparar ljudet och startar lokal Whisper-transkribering. Automatiskt stopp
och serveravslut kastar bufferten. Ljud och text sparas med 0600 bredvid
sessionsloggen som .speech.wav och .speech.txt. Text kan komma senare eller
innehålla felstatus om den lokala modellen inte är redo. De följer befintlig
loggrensning, men kan raderas tidigare via SSH. De nya filerna exponeras
inte av den befintliga logg-HTTP-tjänsten. Vanliga analysfunktioner och
deras befintliga logg-/molninställningar är separata från detta val.
