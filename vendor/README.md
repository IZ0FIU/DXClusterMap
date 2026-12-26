# Librerie locali per la mappa

Incluse nel pacchetto per funzionare senza CDN e senza rete (le uniche
richieste esterne restano i tasselli della mappa, con fallback vettoriale
locale).

| Libreria | Versione | Licenza | Sorgente |
|---|---|---|---|
| Leaflet | 1.9.4 | BSD-2-Clause | https://unpkg.com/leaflet@1.9.4/ |
| Leaflet.markercluster | 1.4.1 | MIT | https://unpkg.com/leaflet.markercluster@1.4.1/ |
| @joergdietrich/leaflet.terminator | 1.1.0 | MIT | https://cdn.jsdelivr.net/npm/@joergdietrich/leaflet.terminator@1.1.0/ |
| satellite.js | 5.0.0 | MIT | https://cdn.jsdelivr.net/npm/satellite.js@5.0.0/ |
| leaflet.heat | 0.2.0 | BSD-2-Clause | https://cdn.jsdelivr.net/npm/leaflet.heat@0.2.0/ |
| Natural Earth (paesi 1:110m) | — | Pubblico dominio | https://www.naturalearthdata.com/ — dati da https://github.com/nvkelso/natural-earth-vector |

Il file `naturalearth/ne_110m_countries.geojson` deriva da
`ne_110m_admin_0_countries.geojson` con proprietà ridotte al solo nome e
coordinate arrotondate a 2 decimali.

I testi delle licenze sono nelle rispettive cartelle (`LICENSE`).
