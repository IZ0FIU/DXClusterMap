# DX Cluster Map

Mappa interattiva degli spot radioamatoriali per desktop: sorgenti multiple
(Spothole, DX Cluster telnet diretto con invio spot manuale, WSJT-X, PSK
Reporter, SOTA/POTA/WWFF), satelliti in tempo reale, previsione dei passaggi,
worked-before dal log ADIF, propagazione HF (HamQSL) e avvisi sonori/vocali.

[![Release](https://img.shields.io/github/v/release/IZ0FIU/dxcluster-map?color=ffb02e&label=versione)](https://github.com/IZ0FIU/dxcluster-map/releases/latest)
[![Piattaforme](https://img.shields.io/badge/Windows%20%7C%20Linux-3a3c42)](#download)
[![COPR](https://img.shields.io/badge/Fedora%20COPR-onimatsu%2Fdxcluster--map-51a2da)](https://copr.fedorainfracloud.org/coprs/onimatsu/dxcluster-map/)
[![Licenza](https://img.shields.io/badge/licenza-MIT-8d9099)](#licenza)

![DX Cluster Map — schermata principale con globo 3D](docs/screenshot.png)

## Download

Dalla pagina [Releases](https://github.com/IZ0FIU/dxcluster-map/releases/latest):

| Piattaforma | File | Avvio |
|---|---|---|
| **Windows 10/11 (64 bit)** | `DXClusterMap-vX.Y.Z-windows-setup.exe` | esegui l'installer: installazione per utente, senza permessi di amministratore |
| **Windows (portable)** | `DXClusterMap-vX.Y.Z-windows-x64.zip` | scompatta e avvia `DXClusterMap.exe` |
| **Linux (AppImage)** | `DXClusterMap-vX.Y.Z-x86_64.AppImage` | rendi eseguibile e avvia: nessuna installazione |
| **Linux (sorgenti)** | `DXClusterMap-vX.Y.Z-linux.tar.gz` | scompatta, crea il venv, `pip install -r requirements.txt`, poi `./run.sh` |

Su Windows non serve installare Python: l'eseguibile contiene già Python e
Qt/PySide6. L'installer crea i collegamenti nel menu Start e, se vuoi, sul
desktop; la versione portable non scrive nulla nel sistema. I dati utente
(impostazioni e log) restano in `%LOCALAPPDATA%\DXClusterMap`.

Al primo avvio Windows SmartScreen potrebbe chiedere conferma perché
l'eseguibile non è firmato: scegli **Ulteriori informazioni → Esegui comunque**.

### Fedora (COPR)

Per Fedora 43, 44 e 45 (x86_64 e aarch64) c'è il pacchetto RPM nel
[repository COPR](https://copr.fedorainfracloud.org/coprs/onimatsu/dxcluster-map/):

```bash
sudo dnf copr enable onimatsu/dxcluster-map
sudo dnf install dxcluster-map
```

Poi avvia **DX Cluster Map** dal menu applicazioni (o con `DXClusterMap`).
Le dipendenze (PySide6/QtWebEngine, sgp4, requests) arrivano dai repository
Fedora.

### Linux

L'**AppImage** contiene già Python e Qt: è un singolo file, non serve
installare nulla.

```bash
chmod +x DXClusterMap-vX.Y.Z-x86_64.AppImage
./DXClusterMap-vX.Y.Z-x86_64.AppImage
```

Per integrare l'icona nel menu applicazioni puoi usare
[AppImageLauncher](https://github.com/TheAssassin/AppImageLauncher) o spostare
il file in `~/Applications`.

Se l'AppImage non parte perché manca FUSE 2 (su alcune distribuzioni recenti
non è installato per default), avviala così:

```bash
./DXClusterMap-vX.Y.Z-x86_64.AppImage --appimage-extract-and-run
```

In alternativa, dai **sorgenti** (serve Python 3.10 o superiore con
`python3-venv` e una connessione a Internet per le mappe e i dati TLE):

```bash
tar xzf DXClusterMap-vX.Y.Z-linux.tar.gz
cd DXClusterMap-vX.Y.Z
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./run.sh
```

> **Voce Piper dai sorgenti:** `piper-tts`/`onnxruntime` non hanno ancora
> pacchetti per Python 3.15, quindi la voce Serena risulta “non disponibile”
> se l'app gira con Python 3.15. Per usarla anche da sorgente crea un
> ambiente Python 3.12 (`uv venv --python 3.12 .venv312` e
> `uv pip install -r requirements.txt -r requirements-voice.txt`):
> `./run.sh` lo usa automaticamente. Nei pacchetti AppImage e Windows la
> voce è già inclusa.

## Funzioni principali

- **Sorgenti dati** — Spothole (cluster web), **DX Cluster via telnet
  diretto** (ricezione in diretta dal nodo, con filtro opzionale per
  RBN/skimmer e invio spot manuale), WSJT-X via UDP locale (porta 2237), PSK
  Reporter (polling ogni 10 minuti con backoff) e attivazioni
  **SOTA/POTA/WWFF** via Spothole v3 (doppio clic per sintonizzare); al cambio
  di sorgente una **riga rossa** separa nella lista gli spot del blocco
  precedente da quelli nuovi, e le decodifiche WSJT-X non sono nascoste dai
  filtri banda/continente del cluster
- **Ponte UDP** — inoltro byte-per-byte dei datagrammi WSJT-X ad altri
  programmi (es. WavelogGate) su una porta separata, per default
  `127.0.0.1:2238`; il ponte resta attivo in ogni modalità di
  visualizzazione, così il fine QSO registrato da WSJT-X arriva al log
  anche guardando il Cluster. Per renderlo **indipendente dall'app**
  (il log funziona anche a DX Cluster Map chiusa), usa il pulsante
  **Installa ponte autonomo** in *Impostazioni → Sorgenti* (Linux:
  servizio systemd o autostart; Windows: avvio automatico) oppure, dai
  sorgenti, `./packaging/install_bridge.sh`: un piccolo demone
  (`udp_bridge.py`, sola libreria standard) in ascolto sulla 2237 che
  inoltra a WavelogGate (2238) e una copia a DX Cluster Map (2240);
  i Reply viaggiano sulla sua porta di controllo (2241). Nei pacchetti
  scaricabili il ponte è incluso e il pulsante lo installa da lì
- **Satelliti** — circa 100 satelliti radioamatoriali con posizione in tempo
  reale, etichetta e traiettoria orbitale (clic sul marker); cache TLE su disco
  per 24 ore
- **Passaggi satelliti** (`F10`) — previsione AOS/LOS, elevazione massima,
  azimut e **polar plot** del passaggio, calcolata con SGP4; con
  **Satelliti → Avvisi di passaggio (AOS)** l'app avvisa 10 minuti prima
  dell'AOS dei satelliti selezionati (anche via push, se attive)
- **Worked-before da log ADIF** — legge `wsjtx_log.adi`, marca **B4** gli spot
  già a log e segnala **NUOVO** (nuova entità DXCC) e **BANDA** (nuova banda);
  copre le bande da 160 m a 23 cm (4 m, 2 m, 70 cm incluse) e si ricarica
  automaticamente quando WSJT-X aggiorna il log
- **Avvisi sonori e vocali** — suoni distinti per alert, nuovo DXCC e
  "ti sta chiamando" (decodifiche WSJT-X col proprio nominativo), con sintesi
  vocale e notifica di sistema
- **Filtri** — bande (160 m–23 cm), modo, **continenti dello spotter**
  selezionabili ed escludibili singolarmente (menu *Spot da* e *Impostazioni
  → Filtri*: NA, SA, EU, AS, AF, OC, AN; funziona anche con il DX Cluster
  telnet tramite il nominativo dello spotter), età degli spot, satellite,
  nominativi in alert, **ricerca testuale** (DX, spotter, paese, commento,
  banda, modo), **nominativi nascosti** e filtro **Da lavorare** (nuovi DXCC,
  nuova banda, nuovi nominativi, escludi B4)
- **Mappa 2D e Globo 3D** — oltre alla mappa Leaflet (grayline, heatmap,
  legenda bande, distanza e bearing dal proprio locator, rotta a grande
  cerchio verso il target; **clic su un punto** per coordinate, locator
  Maidenhead, distanza/azimut e **Rotta verso**) c'è un **globo 3D**
  interattivo con i marker degli spot colorati per banda, gli archi di
  collegamento dalla propria stazione e il trascinamento/zoom con mouse o
  rotella. Si sceglie con il pulsante **Mappa 2D / Globo 3D** in alto a destra
  sulla mappa (o dall'icona *Globo* nella barra laterale); la scelta viene
  ricordata. Il globo usa i confini Natural Earth già inclusi nel pacchetto,
  quindi funziona anche senza CDN né connessione. Se i tasselli della mappa 2D
  non si caricano, compare il fallback vettoriale locale
- **Interfaccia** — dashboard scura blu notte/ciano con barra superiore
  (ricerca, propagazione HF, orologio UTC in alto a destra), barra laterale
  di navigazione con scorciatoie alle sorgenti (**Spot** = Spothole,
  **DX Cluster** = telnet, **xOTA** = menu SOTA/POTA/WWFF, **WSJT-X** =
  decodifiche UDP) e ai pannelli (Log, Avvisi, Propagazione, Globo, Setup);
  il tasto della sorgente attiva resta evidenziato con bordo e sfondo ciano.
  Elenco spot a card con pillole banda e chip modo, pannello dettaglio
  laterale; restano disponibili tutte le sezioni delle Impostazioni, i menu,
  i dock spostabili, l'icona nel system tray e il tema scuro/chiaro (scuro
  predefinito)
- **Impostazioni a schede** — un unico dialogo con sezioni in una riga in
  alto: *Stazione*, *Log ADIF*, *Avvisi*, *Filtri*, *Radio*, *Cluster*,
  *Sorgenti*, *Aggiornamenti* e **Guida** (scorciatoie, barra laterale e
  funzioni principali); il menu omonimo apre direttamente la sezione scelta

## Passaggi satelliti

Apri la finestra da **Satelliti → Passaggi e polar plot…** oppure con `F10`.

![Passaggi satelliti — tabella AOS/LOS e polar plot](docs/passes.png)

- Tabella con **AOS, LOS, durata, elevazione massima, azimut** e conto alla
  rovescia, con orari in UTC
- **Polar plot** con nord in alto, cerchi a 30/60/90°, traiettoria del
  passaggio, punti di AOS/LOS e di massima elevazione
- Posizione attuale del satellite: se è sotto l'orizzonte il plot lo indica
  invece di disegnare un punto fuorviante
- Filtri per satellite, elevazione minima e orizzonte (6/12/24/48 ore)
- Richiede il **locator** impostato in *Impostazioni → Locator*

## Worked-before dal log ADIF

Il percorso di `wsjtx_log.adi` viene rilevato automaticamente; puoi indicarne
uno diverso in *Impostazioni → File ADIF* (con pulsante **Sfoglia…**).

| Badge | Significato |
|---|---|
| **B4** | Nominativo già a log su quella banda (riga attenuata) |
| **NUOVO** | Nuova entità DXCC, mai lavorata |
| **BANDA** | Entità già lavorata, ma non su quella banda |

Il file viene ricaricato automaticamente quando cambia; puoi forzare la
rilettura con `F9`. Lo stato è visibile anche nel **Dettaglio stazione** e
nelle statistiche del log.

### Ricerca, nominativi nascosti e filtro “Da lavorare”

Sopra l'elenco degli spot trovi il campo di **ricerca** (`Ctrl+Shift+F`) e il
filtro **Da lavorare**:

- la ricerca accetta più parole (devono comparire tutte) e guarda nominativo,
  spotter, paese, commento, banda, modo e frequenza;
- **Da lavorare** filtra in base al log ADIF: *Nuovi DXCC*, *Nuova banda*,
  *Nuovi nominativi* oppure *Escludi B4*; se il log non è caricato non nasconde
  nulla;
- per **nascondere un nominativo** fai clic destro su uno spot nell'elenco e
  scegli *Nascondi nominativo*, oppure usa il pulsante nel pannello Dettaglio.
  Gli spot nascosti spariscono da elenco, mappa e avvisi; l'elenco è
  gestibile da *Impostazioni → Filtri → Nominativi nascosti*; eventuali
  suffissi portatili come `/P` vengono normalizzati.

### Clic sulla mappa

Cliccando un punto libero della mappa compare un popup con coordinate,
**locator Maidenhead**, distanza e azimut dalla tua stazione e il pulsante
**Rotta verso** (imposta il target e disegna la rotta a grande cerchio). Le
stesse informazioni del punto restano nella barra di stato. Chiudendo il popup
con la **X** (o cliccando un altro punto) la rotta blu e il target vengono
rimossi; una rotta impostata a mano dal campo **Rotta verso** resta invece
indipendente dal popup.

Nel **globo 3D** puoi trascinare per ruotare la Terra, usare la rotella per lo
zoom e cliccare un marker per aprire il dettaglio dello spot; gli archi colorati
collegano la tua stazione agli spot più recenti, mentre quello arancio evidenzia
lo spot selezionato o la rotta impostata. Il pulsante **Mappa 2D / Globo 3D**
in alto a destra (o l'icona *Globo* nella barra laterale) cambia vista al volo
mantenendo filtro e spot correnti.

## Avvisi sonori e vocali

In *Impostazioni → Avvisi* puoi attivare suono e voce, regolare il volume e
usare **Prova**.

- Suoni distinti per alert generico, **nuovo DXCC** e **"ti sta chiamando"**
- **Tipo di voce** in *Impostazioni → Avvisi*: **Piper — Serena**, voce
  neurale italiana inclusa nel pacchetto (funziona offline, ritmo leggermente
  rallentato per essere più comprensibile), oppure la voce di sistema
- Se Piper non è disponibile, la voce usa `QtTextToSpeech` (motore
  `speechd`) e in ultima istanza `spd-say`/`espeak-ng`
- I nomi dei satelliti vengono adattati alla voce: l'ISS è scandita
  chiaramente ("I. Esse. Esse."), le designazioni OSCAR come `SO-50` o
  `AO-73` vengono lette lettera per lettera; più passaggi imminenti sono
  letti in un'unica frase e una nuova voce non si sovrappone mai alla
  precedente
- "Ti sta chiamando" riconosce le decodifiche WSJT-X indirizzate al tuo
  nominativo (es. `W1ABC IK1XYZ -10`) e mostra anche una notifica di sistema
- Il campo **Nominativo** in *Impostazioni* è usato per questo controllo; se
  vuoto viene usato il nominativo di PSK Reporter

### Push sul telefono (Telegram / ntfy)

In *Impostazioni → Avvisi → Avvisi sul telefono* puoi far arrivare gli alert
anche sul telefono, ovunque ti trovi (il PC deve restare acceso con l'app
aperta):

- **Telegram**: crea un bot con `@BotFather` (`/newbot`), incolla qui il
  token, abilita la casella e premi **Prova push** (prima apri la chat col
  bot e premi **Avvia**: il Chat ID viene rilevato automaticamente). Gli
  alert arrivano come normali messaggi Telegram.
- **ntfy**: installa l'app ntfy sul telefono e abbonati a un topic lungo e
  casuale (es. `dxcm-9f3ka82xz`); è la chiave di accesso, chi non lo conosce
  non può leggere né inviare. Il server si può cambiare (anche self-hosted).

Le notifiche sono diradate (al massimo una ogni 10 secondi) per non
intassare il telefono durante le raffiche di decodifiche FT8.

## DX Cluster (telnet) e invio spot

In *Impostazioni → Cluster* puoi configurare un nodo **DX Cluster** telnet
(predefinito `dxc.w3lpl.net`, porta `23`; sono accettati anche `host:porta` e
`telnet://host:porta`; altre alternative pubbliche sono ad esempio
`ve7cc.net:23` e `dxusa.net:7300`):

- **Nominativo cluster**: usato per il login e come spotter; se vuoto vale il
  nominativo della Stazione (o quello di PSK Reporter).
- **Password (facoltativa)**: serve solo se il nodo la richiede (ad esempio per
  un login registrato); lasciala vuota se il nodo non la chiede. È salvata in
  chiaro nelle impostazioni locali.
- **Prova**: verifica connessione e login senza inviare alcuno spot.
- **Nascondi gli spot automatici RBN/skimmer**: gli spot dei nodi automatici
  (spotter con `-#`, commenti con skimmer/RBN o `CW … dB … WPM`) spariscono da
  elenco e mappa solo nella sorgente DX Cluster.

Scegliendo **DX Cluster (telnet)** come sorgente l'app apre **una sola**
connessione verso il nodo, riceve gli spot in diretta (con deduplica dei
doppioni ravvicinati) e si riconnette automaticamente con attesa crescente se
la connessione cade. Dopo il login legge gli ultimi spot inviati dal nodo in
formato tabellare (tipici di DX Spider) e invia il solo comando fisso di sola
lettura `SH/DX 30` per caricare gli ultimi 30 spot, così da partire con uno
storico simile al portale web del nodo; gli spot ricevuti accettano anche i
nominativi speciali di evento più lunghi del normale (es. `II0YOTA`,
`EO35UARL`, `RAEM`). Il filtro continente dello spotter non si applica a questa
sorgente perché il flusso telnet non riporta il continente dello spotter.
Cambiando sorgente la sessione viene chiusa; se invece l'invio spot parte da
un'altra sorgente, la sessione viene aperta al bisogno e richiusa subito dopo.

**Invio spot manuale** (spento di default: va attivato con *Abilita invio spot
manuale al cluster* in *Impostazioni → Cluster*):

- si apre da **Cluster → Invia spot…**, dal pulsante **📡 Invia spot al
  cluster…** nel Dettaglio oppure dal clic destro su uno spot dell'elenco;
- il dialogo propone nominativo, frequenza e commento dello spot selezionato.
  Per le decodifiche WSJT-X viene proposta la frequenza **dial** della radio
  (non dial + offset audio) e un commento tipo `FT8 -12 dB`;
- prima dell'invio compare l'**anteprima del comando** `DX <freq_kHz> <call>
  [commento]` e serve una **conferma esplicita**; nessuno spot parte mai in
  automatico dalle decodifiche;
- il nominativo deve essere valido e non può essere il proprio (anche con
  suffisso `/P`); la frequenza è arrotondata a 0,1 kHz e deve stare nelle bande
  radioamatoriali riconosciute; il commento è solo ASCII stampabile, senza a
  capo, massimo 100 caratteri;
- limiti di sicurezza: uno spot ogni 10 secondi, nessun doppione dello stesso
  nominativo/frequenza entro 10 minuti, massimo 30 spot l'ora;
- l'esito viene letto dalla risposta del nodo fino al prompt. Se il nodo
  rifiuta lo spot viene segnalato; se la connessione cade o non arriva conferma
  l'esito resta **incerto** e lo spot **non viene reinviato automaticamente**.

Il nodo predefinito è pubblico e non è gestito dal progetto: verifica le sue
regole prima di inviare spot.

## Sintonizzazione radio (Hamlib)

Se sul computer è in ascolto un demone **`rigctld`** (Hamlib), DX Cluster Map
può sintonizzare la radio:

- **doppio clic** su uno spot della lista, oppure pulsante **📻 Sintonizza
  radio** nel pannello Dettaglio;
- **QSY rapidi** dal menu **Radio → QSY rapidi**: frequenze FT8/FT4/CW
  preimpostate per banda, comprese 4 m, 2 m e 70 cm, con un clic;
- in modalità WSJT-X il **doppio clic** su una decodifica invia a WSJT-X il
  **Reply** (come doppio clic nella sua finestra Band Activity), se
  l'opzione è attiva in *Impostazioni → Radio*. Nella vista WSJT-X compare
  la barra con il selettore **Tutti (CQ + QSO)** / **Solo CQ / QRZ** per
  mostrare anche i collegamenti in corso: per i messaggi diretti
  *DESTINATARIO TRASMETTITORE report* viene usato il nominativo di destra
  (il trasmettitore effettivamente ricevuto). In WSJT-X va attivata
  *Settings → Reporting → Accept UDP requests*;
- in *Impostazioni → Radio* si impostano server e porta (`127.0.0.1:4532` di
  default), si abilita la funzione e si può scegliere se inviare **solo la
  frequenza** o anche il modo;
- i modi digitali (FT8, FT4, PSK…) vengono mappati su **USB-D** (`PKTUSB` in
  Hamlib), così la radio resta in modalità dati; se il rig non supporta
  `PKTUSB` l'app ripiega automaticamente su USB;
- il pulsante **Prova** mostra frequenza corrente e stato PTT (la versione
  Hamlib è mostrata quando il rig la espone).

`rigctld` è pensato per **condividere la radio tra più programmi**: WSJT-X,
WavelogGate e DX Cluster Map possono collegarsi allo stesso server TCP. Ogni
sintonizzazione apre una connessione breve e la chiude, quindi non resta
occupato nulla.

```bash
# esempio: IC-7300 su /dev/ttyUSB0, condiviso da tutti i programmi
rigctld -m 3073 -r /dev/ttyUSB0 -s 19200 -t 4532
```

In WSJT-X imposta *Radio → Rig* su **Hamlib NET rigctl**,
`127.0.0.1:4532`: in questo modo il cavo seriale resta a `rigctld` e tutti i
client lo condividono. Se invece WSJT-X apre direttamente la porta seriale,
un secondo programma non può usarla: è il caso in cui va spostato su
“Hamlib NET rigctl”.

Per sicurezza la frequenza **non viene cambiata mentre la radio trasmette**
(viene letto il PTT), le frequenze fuori dalle bande radioamatoriali
riconosciute vengono rifiutate e le operazioni hanno un timeout breve: se la
radio è spenta o scollegata l'app avvisa senza bloccarsi.

## Aggiornamenti

All'avvio DX Cluster Map può controllare su GitHub se è disponibile una nuova
release. Se c'è, compare un avviso con il link alla pagina di download; non
viene scaricato nulla automaticamente. Il controllo si può disattivare in
*Impostazioni → Aggiornamenti* e, per una singola versione, con “Non avvisare
per questa versione”.

## Scorciatoie da tastiera

| Tasto | Azione |
|---|---|
| `Ctrl+1` | Sorgente **Spot / Cluster (Spothole)** |
| `Ctrl+2` | Sorgente **DX Cluster (telnet)** |
| `Ctrl+3` | Sorgente **xOTA** (SOTA → POTA → WWFF) |
| `Ctrl+4` | Apre *Impostazioni → Log ADIF* |
| `Ctrl+5` | Apre *Impostazioni → Avvisi* |
| `Ctrl+6` | Apre la scheda **Propagazione** |
| `Ctrl+7` | Alterna **Mappa 2D / Globo 3D** |
| `Ctrl+8` | Sorgente **WSJT-X** |
| `Ctrl+0` | Apre le **Impostazioni** |
| `F5` | Aggiorna gli spot |
| `F9` | Ricarica il log ADIF |
| `F10` | Passaggi satelliti e polar plot |
| `F11` | Mappa a tutto schermo |
| `Esc` | Torna alla lista / esci da tutto schermo |
| `Ctrl+F` | Vai al campo Avvisi |
| `Ctrl+Shift+F` | Vai al campo di ricerca dell'elenco |

La stessa tabella, con la spiegazione dei tasti della barra laterale e delle
funzioni principali, è disponibile nell'app in **Impostazioni → Guida** (o
**Aiuto → Guida rapida**).

## Primo avvio

1. Imposta il **locator** della tua stazione in *Impostazioni → Locator*
2. Indica il tuo **nominativo** in *Impostazioni → Nominativo* (per gli avvisi
   "ti sta chiamando")
3. Controlla il percorso del **file ADIF** in *Impostazioni → File ADIF*
4. Scegli la **Modalità operativa** nella barra dei filtri: Cluster, DX
   Cluster (telnet), WSJT-X, PSK Reporter, SOTA, POTA o WWFF

## Sviluppo

Il progetto è in Python con PySide6; la mappa usa Leaflet. Per eseguire dal
sorgente, eseguire i test e pubblicare una release vedi
[CONTRIBUTING.md](CONTRIBUTING.md).

## Licenza

MIT — vedi [LICENSE](LICENSE). Il software è fornito così com'è, senza
garanzie; puoi usarlo, modificarlo e ridistribuirlo mantenendo l'avviso di
copyright.

La voce neurale **Serena** (Piper) è inclusa nei pacchetti e deriva dal
dataset [committa/serena-synthetic-it-27h](https://huggingface.co/datasets/committa/serena-synthetic-it-27h),
distribuito con licenza **CC-BY-4.0**. Le voci Piper sono di
[rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices).
