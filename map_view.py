import base64
import json
import logging
import os
import re
import sys

from PySide6.QtCore import QFile, QObject, QUrl, Signal, Slot
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtGui import QDesktopServices

from models import BAND_COLORS

log = logging.getLogger(__name__)

# Nominativi ammessi: base 2-7 caratteri con almeno una cifra, prefisso e
# suffisso opzionali con barra (es. 3A/IK1XYZ, IK1XYZ/P)
CALL_RE = re.compile(r"^(?:[A-Z0-9]{1,4}/)?[A-Z0-9]{2,7}(?:/[A-Z0-9]{1,4})?$")


def valid_call(call) -> bool:
    """True se il nominativo è plausibile e sicuro da usare in un URL/link."""
    if not call:
        return False
    text = str(call).strip().upper()
    if not CALL_RE.match(text):
        return False
    # richiede almeno una cifra (i veri nominativi le hanno sempre)
    return any(c.isdigit() for c in text)


class ExternalLinkPage(QWebEnginePage):
    """Pagina WebEngine bloccata: solo il caricamento iniziale è permesso;
    i click sui link vengono aperti nel browser di sistema."""

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            QDesktopServices.openUrl(url)
            return False
        # Consenti solo la navigazione iniziale (setHtml)
        if nav_type == QWebEnginePage.NavigationType.NavigationTypeRedirect:
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)


class MapBridge(QObject):
    """Ponte QWebChannel JS -> Python per i clic sulla mappa."""

    pointClicked = Signal(float, float)
    targetRequested = Signal(str)
    targetCleared = Signal()
    offlineModeChanged = Signal(bool)
    mapModeChanged = Signal(str)
    spotClicked = Signal(str)

    @Slot(float, float)
    def mapClicked(self, lat, lng):
        self.pointClicked.emit(float(lat), float(lng))

    @Slot(str)
    def setTarget(self, locator):
        self.targetRequested.emit(str(locator))

    @Slot()
    def clearTarget(self):
        self.targetCleared.emit()

    @Slot(bool)
    def setOffline(self, offline):
        self.offlineModeChanged.emit(bool(offline))

    @Slot(str)
    def setMapMode(self, mode):
        self.mapModeChanged.emit(str(mode))

    @Slot(str)
    def focusSpot(self, spot_id):
        self.spotClicked.emit(str(spot_id))


def _asset_path(name: str) -> str:
    """Percorso di una risorsa, sia in sviluppo sia nel pacchetto PyInstaller."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def _vendor_text(rel_path: str) -> str:
    path = _asset_path(os.path.join("vendor", rel_path))
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _inline_css(rel_path: str) -> str:
    """Legge un CSS locale e incorpora le immagini url(...) come data URI."""
    css = _vendor_text(rel_path)
    css_dir = os.path.dirname(_asset_path(os.path.join("vendor", rel_path)))

    def repl(match):
        raw = match.group(1).strip().strip("'\"")
        if not raw or raw.startswith(("data:", "#", "http:", "https:")):
            return match.group(0)
        local = os.path.join(css_dir, raw)
        if not os.path.isfile(local):
            return match.group(0)
        mime = "image/png" if raw.lower().endswith(".png") else "application/octet-stream"
        with open(local, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("ascii")
        return f"url(data:{mime};base64,{b64})"

    return re.sub(r"url\(([^)]+)\)", repl, css)


def _qwebchannel_js() -> str:
    """Sorgente di qwebchannel.js fornito da Qt (risorsa interna)."""
    f = QFile(":/qtwebchannel/qwebchannel.js")
    if not f.open(QFile.OpenModeFlag.ReadOnly):
        return ""
    try:
        return bytes(f.readAll()).decode("utf-8", errors="replace")
    finally:
        f.close()


def _safe_js(text: str) -> str:
    """Evita che il contenuto chiuda prematuramente il tag <script>."""
    return text.replace("</script", "<\\/script")


HTML_TEMPLATE = """<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8">
  <style>
/*__LEAFLET_CSS__*/
/*__CLUSTER_CSS__*/
  </style>
  <style>
    html, body, #map { height: 100%; margin: 0; }

    /* FIX PER LE LINEE DEI TASSELLI (TILE SEAMS) */
    .leaflet-tile {
      width: 256.5px !important;
      height: 256.5px !important;
    }

    /* --- MAPPA 2D IN STILE ANTEPRIMA (vettoriale, senza tasselli) --- */
    #map {
      background: radial-gradient(circle at 55% 45%, #0b2035 0%, #06121f 58%, #030912 100%);
    }
    .leaflet-container { background: transparent; }
    .leaflet-control-zoom a {
      background: rgba(9,23,40,0.86) !important; color: #cfe3f5 !important;
      border-color: rgba(115,190,255,0.20) !important; font-weight: 700;
    }
    .leaflet-control-zoom a:hover { background: #12304e !important; color: #fff !important; }
    .leaflet-bar { border: none !important; box-shadow: 0 6px 18px rgba(0,0,0,0.35); }
    .leaflet-popup-content { font-family: Inter, "Segoe UI", "Noto Sans", sans-serif; font-size: 12px; }
    body.dark-popups .leaflet-popup-content-wrapper,
    body.dark-popups .leaflet-popup-tip {
      background: #0c1c2e; color: #e8f3ff;
      border: 1px solid rgba(115,190,255,0.22);
    }
    body.dark-popups .leaflet-popup-content-wrapper { box-shadow: 0 12px 34px rgba(0,0,0,.45); }
    body.dark-popups .leaflet-popup-close-button { color: #8fa7bf !important; }
    .user-station { background: none; border: none; width: 170px; height: 20px; }
    .user-station .user-dot {
      position: absolute; left: 2px; top: 5px; width: 10px; height: 10px;
      border-radius: 50%; background: #8dffd4; border: 2px solid rgba(255,255,255,.95);
      box-shadow: 0 0 12px #7cf7c8;
    }
    .user-station .user-tag {
      position: absolute; left: 17px; top: 2px; white-space: nowrap;
      color: #8dffd4; font: 700 10px Inter, "Segoe UI", "Noto Sans", sans-serif;
      text-shadow: 0 1px 3px rgba(0,0,0,.85);
    }
    .spot-label {
      background: rgba(6,20,36,0.92) !important;
      border: 1px solid rgba(255,190,80,0.55) !important;
      color: #ffe7bf !important; border-radius: 6px !important;
      font: 700 10px Inter, "Segoe UI", "Noto Sans", sans-serif !important;
      padding: 2px 6px !important; box-shadow: 0 4px 12px rgba(0,0,0,.35) !important;
    }
    .spot-label::before { display: none !important; }
    #flatLegend {
      position: absolute; left: 50%; bottom: 18px; transform: translateX(-50%);
      z-index: 1300; display: flex; align-items: center; gap: 10px;
      padding: 6px 12px; border-radius: 999px;
      background: rgba(6,17,30,0.72); border: 1px solid rgba(115,190,255,0.18);
      backdrop-filter: blur(8px);
      font-family: Inter, "Segoe UI", "Noto Sans", sans-serif;
      font-size: 10px; color: #cfe3f5; white-space: nowrap; pointer-events: none;
    }
    #flatLegend b { display: flex; align-items: center; gap: 4px; font-weight: 600; }
    #flatLegend i {
      width: 7px; height: 7px; border-radius: 50%;
      background: currentColor; box-shadow: 0 0 7px currentColor; display: block;
    }
    .dist { margin-top: 6px; padding-top: 6px; border-top: 1px solid #ccc;
            color: #0a5; font-weight: bold; }
    .country { font-weight: bold; margin-bottom: 4px; color: #555; }
    .dark-popup .country { color: #ccc; }
    .popup-link { color: inherit; text-decoration: underline; font-weight: bold; }
    .popup-link:hover { text-decoration: none; color: #0a5; }
    .popup-btn { margin-top: 6px; padding: 4px 10px; border-radius: 5px;
                 border: 1px solid #00a5ff; background: #00a5ff; color: #06121c;
                 font-weight: bold; cursor: pointer; font-size: 12px; }
    .popup-btn:hover { filter: brightness(1.08); }

    /* --- LEGENDA BANDE (12) --- */
    #legend {
      position: absolute; top: 52px; right: 10px; z-index: 1000;
      background: rgba(255,255,255,0.92); border: 1px solid #bbb;
      border-radius: 6px; padding: 6px 10px; font-size: 11px;
      box-shadow: 0 1px 5px rgba(0,0,0,0.25); display: none;
      max-height: 90%; overflow-y: auto;
    }
    #legend h4 { margin: 0 0 4px 0; font-size: 11px; color: #333; }
    #legend .row { display: flex; align-items: center; gap: 6px; line-height: 1.5; }
    #legend .swatch { display: inline-block; width: 10px; height: 10px;
                      border-radius: 50%; border: 1px solid #222; }
    #legend.dark { background: rgba(40,40,40,0.92); border-color: #555; }
    #legend.dark h4 { color: #ccc; }
    #legend.dark .row { color: #ccc; }

    /* --- AVVISO MAPPA OFFLINE --- */
    #offline-note {
      position: absolute; top: 76px; left: 10px; z-index: 1000;
      display: none; background: rgba(255,255,255,0.92); color: #333;
      border: 1px solid #bbb; border-radius: 6px; padding: 4px 8px;
      font-size: 11px; box-shadow: 0 1px 5px rgba(0,0,0,0.25);
    }
    body.dark-popups #offline-note {
      background: rgba(40,40,40,0.92); color: #ccc; border-color: #555;
    }

    /* --- POPUP SCURI (9) --- */
    body.dark-popups .leaflet-popup-content-wrapper .country { color: #a9c1d8; }
    body.dark-popups .leaflet-popup-content-wrapper a.popup-link { color: #7fd7ff; }

    /* --- MARKER UTENTE (11) --- */
    .user-marker { font-size: 18px; text-align: center; line-height: 18px;
                   text-shadow: 0 0 3px #fff, 0 0 3px #fff; }
    .sat-marker { font-size: 20px; text-align: center; line-height: 20px;
                  text-shadow: 0 0 4px #000; }
    .sat-label { background: rgba(0,0,0,0.75); color: #fff; border: none;
                 border-radius: 3px; font-size: 11px; padding: 1px 5px;
                 box-shadow: none; font-weight: bold; }
    .sat-label::before { display: none; }

    /* --- GLOBO 3D (vista alternativa, senza CDN) --- */
    #globe3d {
      position: absolute; inset: 0; width: 100%; height: 100%;
      display: none; z-index: 1200; background: #040b15;
      cursor: grab; touch-action: none;
    }
    #globe3d:active { cursor: grabbing; }
    #mapModeToggle {
      position: absolute; top: 10px; right: 10px; z-index: 1450;
      display: flex; gap: 2px; padding: 3px; border-radius: 11px;
      background: rgba(8,21,36,0.90); border: 1px solid rgba(115,190,255,0.22);
      box-shadow: 0 8px 24px rgba(0,0,0,0.35);
      font-family: Inter, "Segoe UI", "Noto Sans", sans-serif;
    }
    #mapModeToggle button {
      display: flex; align-items: center; gap: 5px;
      padding: 6px 10px; border-radius: 8px; border: none;
      background: transparent; color: #8fa7bf; font-size: 11px;
      font-weight: 700; cursor: pointer; font-family: inherit;
    }
    #mapModeToggle button:hover { color: #e8f3ff; }
    #mapModeToggle button.active {
      color: #041322;
      background: linear-gradient(180deg, #5fe0ff, #2eb8ff);
      box-shadow: 0 4px 14px rgba(53,200,255,0.35);
    }
    #globe3dLegend {
      position: absolute; left: 50%; bottom: 18px; transform: translateX(-50%);
      z-index: 1300; display: none; align-items: center; gap: 10px;
      padding: 6px 12px; border-radius: 999px;
      background: rgba(6,17,30,0.72); border: 1px solid rgba(115,190,255,0.18);
      backdrop-filter: blur(8px);
      font-family: Inter, "Segoe UI", "Noto Sans", sans-serif;
      font-size: 10px; color: #cfe3f5; white-space: nowrap; pointer-events: none;
    }
    #globe3dLegend b { display: flex; align-items: center; gap: 4px; font-weight: 600; }
    #globe3dLegend i {
      width: 7px; height: 7px; border-radius: 50%;
      background: currentColor; box-shadow: 0 0 7px currentColor; display: block;
    }
    body:not(.dark-popups) #mapModeToggle { background: rgba(255,255,255,0.92); border-color: #b8c4d0; }
    body:not(.dark-popups) #mapModeToggle button { color: #4a5a6c; }
    body:not(.dark-popups) #mapModeToggle button.active { color: #041322; }
  </style>
</head>
<body>
  <div id="map"></div>
  <canvas id="globe3d"></canvas>
  <div id="mapModeToggle">
    <button id="btnMode2d" class="active" title="Mappa piana (Leaflet)">▱ Mappa 2D</button>
    <button id="btnMode3d" title="Globo 3D interattivo">◍ Globo 3D</button>
  </div>
  <div id="globe3dLegend"></div>
  <div id="flatLegend"></div>
  <div id="legend"><h4>Bande</h4></div>
  <div id="offline-note">Mappa offline — confini Natural Earth</div>
  <script>
/*__WEBCHANNEL_JS__*/
  </script>
  <script>
/*__LEAFLET_JS__*/
/*__CLUSTER_JS__*/
/*__TERMINATOR_JS__*/
/*__SATELLITE_JS__*/
/*__HEAT_JS__*/
  </script>
  <script>
    // ---------- SICUREZZA: utilità ----------
    // Canale dati sicuro: Python invia base64(JSON), qui decodifichiamo e facciamo JSON.parse.
    // Nessun dato di rete viene mai interpolato come codice JavaScript.
    window.__recv = function(fn, b64args) {
      try {
        var dec = new TextDecoder("utf-8");
        var args = b64args.map(function(b) {
          var bin = atob(b);
          var bytes = new Uint8Array(bin.length);
          for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
          return JSON.parse(dec.decode(bytes));
        });
        var f = window[fn];
        if (typeof f === "function") f.apply(null, args);
      } catch (e) { console.error("recv error:", e); }
    };

    // Escape HTML: tutti i dati provenienti dall'esterno passano da qui prima di andare nei popup.
    function esc(s) {
      return String(s == null ? "" : s).replace(/[&<>"']/g, function(c) {
        return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c];
      });
    }

    // Link QRZ solo per nominativi plausibili (nessun URL costruito da dati non validati).
    var CALL_RE = /^(?:[A-Z0-9]{1,4}\\/)?[A-Z0-9]{2,7}(?:\\/[A-Z0-9]{1,4})?$/;
    function qrzLink(call) {
      var c = String(call || "").trim().toUpperCase();
      if (!CALL_RE.test(c) || !/[0-9]/.test(c)) return esc(c || "—");
      return '<a href="https://www.qrz.com/db/' + encodeURIComponent(c) + '" class="popup-link">' + esc(c) + '</a>';
    }

    // ---------- PONTE VERSO PYTHON (QWebChannel) ----------
    let bridge = null;
    function initBridge() {
      try {
        if (typeof QWebChannel === "undefined" || !window.qt || !qt.webChannelTransport) return;
        new QWebChannel(qt.webChannelTransport, function(channel) {
          bridge = channel.objects.dxcm || null;
        });
      } catch (e) { console.error("QWebChannel:", e); }
    }
    initBridge();
    window.addEventListener('load', function() { if (!bridge) initBridge(); });

    const WORLD_GEOJSON = /*__WORLD_GEOJSON__*/;
    const map = L.map('map', {
      worldCopyJump: true, attributionControl: false, zoomControl: true,
      minZoom: 1, maxZoom: 10, zoomSnap: 0.25
    }).setView([22, 10], 1.5);

    // --- SFONDO VETTORIALE STILE ANTEPRIMA (Natural Earth, nessuna CDN) ---
    const basePane = map.createPane('basePane');
    basePane.style.zIndex = 200;
    basePane.style.pointerEvents = 'none';
    const gridPane = map.createPane('gridPane');
    gridPane.style.zIndex = 210;
    gridPane.style.pointerEvents = 'none';
    const arcPane = map.createPane('arcPane');
    arcPane.style.zIndex = 420;
    arcPane.style.pointerEvents = 'none';
    map.createPane('nePane');
    const nePane = map.getPane('nePane');
    if (nePane) nePane.style.zIndex = 215;
    const arcLayer = L.layerGroup().addTo(map);

    function baseMapStyle() {
      return {
        color: '#6fe3ff', weight: 0.7, opacity: 0.48,
        fillColor: '#16566a', fillOpacity: 0.70
      };
    }
    const BASE_GEOJSON = {
      type: 'FeatureCollection',
      features: WORLD_GEOJSON.features.filter(function(f) {
        return !(f.properties && f.properties.name === 'Antarctica');
      })
    };
    const vectorBaseLayer = L.geoJSON(BASE_GEOJSON, {
      pane: 'basePane',
      renderer: L.canvas({ pane: 'basePane' }),
      style: baseMapStyle,
      interactive: false
    }).addTo(map);

    // Inquadratura 2D: mondo intero, come nell'anteprima. Resta stabile
    // finché l'utente non sposta/zooma manualmente la mappa.
    let fittingWorld = false;
    let userMoved2D = false;
    function fitWorld2D() {
      fittingWorld = true;
      try {
        map.fitBounds([[-58, -180], [78, 180]], { padding: [8, 8], animate: false });
      } finally { fittingWorld = false; }
    }
    fitWorld2D();
    map.on('dragstart', function() { userMoved2D = true; });
    map.on('zoomstart', function() { if (!fittingWorld) userMoved2D = true; });
    if (window.ResizeObserver) {
      let mapResizeTimer = null;
      new ResizeObserver(function() {
        if (mapResizeTimer) clearTimeout(mapResizeTimer);
        mapResizeTimer = setTimeout(function() {
          try {
            map.invalidateSize();
            if (mapMode !== "3d" && !userMoved2D) fitWorld2D();
          } catch (e) {}
        }, 120);
      }).observe(document.getElementById('map'));
    }

    // graticola leggera
    (function addGraticule() {
      const gs = { pane: 'gridPane', color: '#6ec8ff', weight: 0.6, opacity: 0.10, interactive: false };
      for (let lat = -60; lat <= 60; lat += 30) {
        L.polyline([[lat, -180], [lat, 180]], gs).addTo(map);
      }
      for (let lon = -180; lon < 180; lon += 30) {
        L.polyline([[-85, lon], [85, lon]], gs).addTo(map);
      }
    })();

    // --- FALLBACK VETTORIALE (funzione mantenuta per compatibilità) ---
    let fallbackActive = false;
    function setOfflineFallback(active) {
      active = !!active;
      fallbackActive = active;
      const note = document.getElementById('offline-note');
      if (note) note.style.display = active ? 'block' : 'none';
      if (bridge && bridge.setOffline) bridge.setOffline(active);
    }

    window.setTheme = function(isDark) {
      var lg = document.getElementById('legend');
      if (lg) lg.className = isDark ? 'dark' : '';
      document.body.classList.toggle('dark-popups', !!isDark);
      if (vectorBaseLayer) vectorBaseLayer.setStyle(baseMapStyle());
    };

    // --- LEGENDA BANDE (12) ---
    var BAND_COLORS_LEGEND = /*__BAND_COLORS__*/;
    (function buildLegend() {
      var lg = document.getElementById('legend');
      for (var band in BAND_COLORS_LEGEND) {
        if (band === "?") continue;
        var row = document.createElement('div');
        row.className = 'row';
        row.innerHTML = '<span class="swatch" style="background:' + BAND_COLORS_LEGEND[band] + '"></span>' + band;
        lg.appendChild(row);
      }
    })();
    window.toggleLegend = function(show) {
      var lg = document.getElementById('legend');
      if (lg) lg.style.display = show ? 'block' : 'none';
    };

    // --- GRAYLINE ---
    let terminator = null;
    window.toggleGrayline = function(show) {
      try {
        if (typeof L.terminator !== 'function') return;
        if (show) {
          if (!terminator) {
            terminator = L.terminator().addTo(map);
            if (terminator.bringToFront) terminator.bringToFront();
            setInterval(() => { if (terminator) terminator.setTime(); }, 60000);
          } else {
            if (!map.hasLayer(terminator)) {
              terminator.addTo(map);
              if (terminator.bringToFront) terminator.bringToFront();
            }
          }
        } else {
          if (terminator && map.hasLayer(terminator)) map.removeLayer(terminator);
        }
      } catch (e) { console.error("Errore Grayline:", e); }
    };

    // --- GEOLOCALIZZAZIONE E PERCORSO ---
    let userLat = null;
    let userLng = null;
    let distanceUnit = "km";
    let pathLine = null;

    // --- ICONA UTENTE (11) ---
    let userMarker = null;

    window.setUserLocation = function(lat, lng) {
      userLat = lat; userLng = lng;
      if (lat === null || lng === null) {
        if (userMarker) { map.removeLayer(userMarker); userMarker = null; }
        if (typeof updateArcs === "function") updateArcs();
        if (typeof requestGlobeDraw === "function") requestGlobeDraw();
        return;
      }
      const icon = L.divIcon({
        className: 'user-station',
        html: '<span class="user-dot"></span><span class="user-tag">LA MIA STAZIONE</span>',
        iconSize: [170, 20], iconAnchor: [-2, 10]
      });
      if (userMarker) {
        userMarker.setLatLng([lat, lng]);
      } else {
        userMarker = L.marker([lat, lng], { icon: icon, zIndexOffset: 1000 }).addTo(map);
        userMarker.bindPopup('<b>La tua stazione</b><small> (locator impostato)</small>');
      }
      if (typeof updateArcs === "function") updateArcs();
      if (typeof requestGlobeDraw === "function") requestGlobeDraw();
    };

    window.setDistanceUnit = function(unit) {
      distanceUnit = unit;
    };

    // Locator Maidenhead 4/6 caratteri calcolato nel browser (stessa formula
    // di geo.latlon_to_maidenhead lato Python).
    function latLngToLocator(lat, lng, precision) {
      precision = precision || 6;
      lat = Math.max(-90, Math.min(89.999999, lat));
      lng = ((lng + 180) % 360 + 360) % 360 - 180;
      lng = Math.min(179.999999, lng);
      const A = 65; // 'A'
      const lonField = Math.floor((lng + 180) / 20);
      const latField = Math.floor((lat + 90) / 10);
      let lonRem = (lng + 180) - lonField * 20;
      let latRem = (lat + 90) - latField * 10;
      const lonSq = Math.min(9, Math.max(0, Math.floor(lonRem / 2)));
      const latSq = Math.min(9, Math.max(0, Math.floor(latRem / 1)));
      let loc = String.fromCharCode(A + lonField) + String.fromCharCode(A + latField) + lonSq + latSq;
      if (precision >= 6) {
        lonRem -= lonSq * 2;
        latRem -= latSq * 1;
        const lonSub = Math.min(23, Math.max(0, Math.floor(lonRem / (2 / 24))));
        const latSub = Math.min(23, Math.max(0, Math.floor(latRem / (1 / 24))));
        loc += String.fromCharCode(A + lonSub) + String.fromCharCode(A + latSub);
      }
      return loc.slice(0, precision);
    }

    function clearPath() {
      if (pathLine) {
        map.removeLayer(pathLine);
        pathLine = null;
      }
    }

    function getGreatCirclePoints(lat1, lon1, lat2, lon2, numPoints = 64) {
      const d2r = Math.PI / 180;
      const r2d = 180 / Math.PI;
      const phi1 = lat1 * d2r;
      const lambda1 = lon1 * d2r;
      const phi2 = lat2 * d2r;
      const lambda2 = lon2 * d2r;

      const d = 2 * Math.asin(Math.sqrt(Math.pow(Math.sin((phi1 - phi2) / 2), 2) +
                  Math.cos(phi1) * Math.cos(phi2) * Math.pow(Math.sin((lambda1 - lambda2) / 2), 2)));

      if (d === 0) return [[lat1, lon1], [lat2, lon2]];

      const points = [];
      for (let i = 0; i <= numPoints; i++) {
        const f = i / numPoints;
        const A = Math.sin((1 - f) * d) / Math.sin(d);
        const B = Math.sin(f * d) / Math.sin(d);
        const x = A * Math.cos(phi1) * Math.cos(lambda1) + B * Math.cos(phi2) * Math.cos(lambda2);
        const y = A * Math.cos(phi1) * Math.sin(lambda1) + B * Math.cos(phi2) * Math.sin(lambda2);
        const z = A * Math.sin(phi1) + B * Math.sin(phi2);
        const lat = Math.atan2(z, Math.sqrt(Math.pow(x, 2) + Math.pow(y, 2)));
        const lon = Math.atan2(y, x);
        points.push([lat * r2d, lon * r2d]);
      }
      return points;
    }

    function drawPath(targetLat, targetLng) {
      clearPath();
      if (userLat === null || userLng === null) return;

      const curvePoints = getGreatCirclePoints(userLat, userLng, targetLat, targetLng);

      // Segmentazione per evitare la linea orizzontale all'antimeridiano
      const segments = [];
      let currentSegment = [];

      for (let i = 0; i < curvePoints.length; i++) {
        const point = curvePoints[i];
        if (currentSegment.length > 0) {
          const lastLon = currentSegment[currentSegment.length - 1][1];
          if (Math.abs(point[1] - lastLon) > 180) {
            segments.push(currentSegment);
            currentSegment = [];
          }
        }
        currentSegment.push(point);
      }
      if (currentSegment.length > 0) {
        segments.push(currentSegment);
      }

      pathLine = L.polyline(segments, {
        color: '#ff8c00', weight: 2, opacity: 0.8, dashArray: '5, 5'
      }).addTo(map);
    }

    // --- ROTTA VERSO TARGET (16) ---
    let routeLine = null;
    let routeMarker = null;
    let routeFromPopup = false;
    let pendingRouteLocator = null;
    let globeRouteTarget = null;

    window.showRoute = function(lat, lng) {
      if (routeLine) { map.removeLayer(routeLine); routeLine = null; }
      if (routeMarker) { map.removeLayer(routeMarker); routeMarker = null; }
      globeRouteTarget = [lat, lng];
      if (typeof requestGlobeDraw === "function") requestGlobeDraw();
      if (userLat === null || userLng === null) return false;

      // La rotta è legata al banner del clic sulla mappa solo se il locator
      // richiesto coincide con quello del clic; una rotta impostata a mano
      // dalla barra filtri resta invece indipendente dal banner.
      const shownLoc = latLngToLocator(lat, lng, 6);
      routeFromPopup = !!(pendingRouteLocator && pendingRouteLocator === shownLoc);
      pendingRouteLocator = null;

      const curvePoints = getGreatCirclePoints(userLat, userLng, lat, lng);
      const segments = [];
      let currentSegment = [];
      for (let i = 0; i < curvePoints.length; i++) {
        const point = curvePoints[i];
        if (currentSegment.length > 0) {
          const lastLon = currentSegment[currentSegment.length - 1][1];
          if (Math.abs(point[1] - lastLon) > 180) {
            segments.push(currentSegment);
            currentSegment = [];
          }
        }
        currentSegment.push(point);
      }
      if (currentSegment.length > 0) segments.push(currentSegment);

      routeLine = L.polyline(segments, {
        color: '#00a5ff', weight: 2, opacity: 0.9, dashArray: '1, 7'
      }).addTo(map);
      routeMarker = L.circleMarker([lat, lng], {
        radius: 7, weight: 2, color: '#00a5ff', fillColor: '#00a5ff', fillOpacity: 0.4
      }).addTo(map);
      routeMarker.bindPopup('<b>Target locator</b>');
      return true;
    };

    window.clearRoute = function() {
      if (routeLine) { map.removeLayer(routeLine); routeLine = null; }
      if (routeMarker) { map.removeLayer(routeMarker); routeMarker = null; }
      routeFromPopup = false;
      pendingRouteLocator = null;
      globeRouteTarget = null;
      if (typeof requestGlobeDraw === "function") requestGlobeDraw();
    };

    // --- HEATMAP PER QUADRATO GRIGLIA (26) ---
    let heatLayer = null;
    let heatData = [];

    window.updateHeat = function(points) {
      heatData = points || [];
      if (heatLayer) heatLayer.setLatLngs(heatData);
    };

    window.toggleHeat = function(show) {
      try {
        if (typeof L.heatLayer !== 'function') return;
        if (show) {
          if (!heatLayer) {
            heatLayer = L.heatLayer(heatData, {
              radius: 40, blur: 22, maxZoom: 8, minOpacity: 0.35,
              gradient: { 0.2: '#2a6496', 0.5: '#ffaa00', 0.9: '#ff4500' }
            }).addTo(map);
          }
        } else if (heatLayer) {
          map.removeLayer(heatLayer);
          heatLayer = null;
        }
      } catch (e) { console.error("Errore heatmap:", e); }
    };

    // Distanza (km/mi) e azimuth iniziale dalla stazione dell'operatore.
    function formatDistanceAz(lat, lng) {
      if (userLat === null || userLng === null) return null;
      const R = 6371.0;
      const phi1 = userLat * Math.PI / 180;
      const phi2 = lat * Math.PI / 180;
      const dphi = (lat - userLat) * Math.PI / 180;
      const dlambda = (lng - userLng) * Math.PI / 180;
      const a = Math.sin(dphi/2)**2 + Math.cos(phi1) * Math.cos(phi2) * Math.sin(dlambda/2)**2;
      let dist = 2 * R * Math.asin(Math.sqrt(Math.min(1, a)));

      const y = Math.sin(dlambda) * Math.cos(phi2);
      const x = Math.cos(phi1) * Math.sin(phi2) - Math.sin(phi1) * Math.cos(phi2) * Math.cos(dlambda);
      const az = (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;

      let unitStr = "km";
      if (distanceUnit === "mi") {
        dist = dist * 0.621371;
        unitStr = "mi";
      }
      return `${dist.toFixed(0)} ${unitStr} — az ${az.toFixed(0)}°`;
    }

    function getDistanceHtml(s) {
      return formatDistanceAz(s.lat, s.lng);
    }

    // --- CLIC SULLA MAPPA: coordinate, locator, distanza e rotta ---
    let clickMarker = null;
    let clickPopup = null;

    function pointInfoHtml(lat, lng) {
      const loc = latLngToLocator(lat, lng, 6);
      let html =
        '<b>Punto sulla mappa</b><br>' +
        '<span class="coords">' + esc(lat.toFixed(5)) + '°, ' + esc(lng.toFixed(5)) + '°</span><br>' +
        'Locator: <b>' + esc(loc) + '</b>';
      const distHtml = formatDistanceAz(lat, lng);
      if (distHtml) {
        html += '<div class="dist">↔ ' + esc(distHtml) + '</div>';
      }
      html += '<div><button type="button" class="popup-btn route-btn">Rotta verso</button></div>';
      return html;
    }

    window.routeToLocator = function(loc) {
      if (bridge && bridge.setTarget) {
        const target = String(loc || "").toUpperCase();
        pendingRouteLocator = target;
        bridge.setTarget(target);
        return true;
      }
      pendingRouteLocator = null;
      return false;
    };

    map.on('click', function(e) {
      const lat = e.latlng.lat;
      const lng = e.latlng.lng;
      // Un nuovo clic sulla mappa chiude di fatto il banner precedente:
      // se la rotta blu veniva da quel banner, va rimossa insieme al target.
      if (routeFromPopup) {
        window.clearRoute();
        if (bridge && bridge.clearTarget) bridge.clearTarget();
      }
      if (clickMarker) {
        clickMarker.setLatLng([lat, lng]);
      } else {
        clickMarker = L.circleMarker([lat, lng], {
          radius: 6, weight: 2, color: '#00a5ff',
          fillColor: '#00a5ff', fillOpacity: 0.35
        }).addTo(map);
      }
      clearPath();
      clickMarker.unbindPopup();
      clickMarker.bindPopup(pointInfoHtml(lat, lng));
      clickPopup = clickMarker.getPopup();
      clickMarker.openPopup();
      const popupEl = clickPopup && clickPopup.getElement();
      const btn = popupEl && popupEl.querySelector('.route-btn');
      if (btn) {
        btn.addEventListener('click', function(ev) {
          ev.preventDefault();
          window.routeToLocator(latLngToLocator(lat, lng, 6));
        });
      }
      if (bridge && bridge.mapClicked) bridge.mapClicked(lat, lng);
    });

    // Chiusura del banner del clic (X o nuovo clic): se la rotta blu era
    // stata tracciata da quel banner, sparisce anche la rotta e il target
    // viene svuotato anche nella barra filtri e nelle impostazioni.
    map.on('popupclose', function(e) {
      if (!clickPopup || e.popup !== clickPopup) return;
      clickPopup = null;
      if (routeFromPopup) {
        window.clearRoute();
        if (bridge && bridge.clearTarget) bridge.clearTarget();
      }
    });

    // --- MARKER E CLUSTER ---
    const clusterGroup = L.markerClusterGroup({
      maxClusterRadius: 10, disableClusteringAtZoom: 1, spiderfyOnMaxZoom: true,
      showCoverageOnHover: false, zoomToBoundsOnClick: true
    });
    map.addLayer(clusterGroup);

    let spotDataById = {};
    let focusedSpotId = null;
    let lastNewestSpotId = null;
    let selectedTooltipMarker = null;
    let spotMarkers = {};

    function greatCircleSegments(lat1, lon1, lat2, lon2, steps) {
      const pts = getGreatCirclePoints(lat1, lon1, lat2, lon2, steps || 44);
      const segments = [];
      let cur = [];
      for (const p of pts) {
        if (cur.length && Math.abs(p[1] - cur[cur.length - 1][1]) > 180) {
          segments.push(cur); cur = [];
        }
        cur.push(p);
      }
      if (cur.length) segments.push(cur);
      return segments;
    }

    function updateArcs() {
      if (!arcLayer) return;
      arcLayer.clearLayers();
      if (userLat === null || userLat === undefined ||
          userLng === null || userLng === undefined) return;
      // Un solo collegamento alla volta: lo spot attivo (nuovo spot in
      // arrivo oppure ultimo cliccato manualmente). Il precedente sparisce.
      const s = (focusedSpotId && spotDataById[focusedSpotId]) || null;
      if (!s || s.lat == null || s.lng == null) return;
      const segs = greatCircleSegments(userLat, userLng, s.lat, s.lng, 44);
      if (!segs.length) return;
      L.polyline(segs, {
        pane: 'arcPane', color: '#ffbe50', weight: 7, opacity: 0.14,
        interactive: false, lineCap: 'round'
      }).addTo(arcLayer);
      L.polyline(segs, {
        pane: 'arcPane', color: '#ffbe50', weight: 2.1, opacity: 0.95,
        interactive: false, lineCap: 'round'
      }).addTo(arcLayer);
      const pts = getGreatCirclePoints(userLat, userLng, s.lat, s.lng, 44);
      const mid = pts[Math.floor(pts.length * 0.55)];
      if (mid) {
        L.circleMarker(mid, {
          pane: 'arcPane', radius: 2.8, stroke: false,
          fillColor: '#ffe2a6', fillOpacity: 1, interactive: false
        }).addTo(arcLayer);
      }
    }

    function applySelectedMarker() {
      for (const id in spotMarkers) {
        const s = spotDataById[id];
        if (s && spotMarkers[id]) {
          spotMarkers[id].setStyle(markerStyle(s, id === focusedSpotId));
        }
      }
      if (selectedTooltipMarker) {
        try { selectedTooltipMarker.unbindTooltip(); } catch (e) {}
        selectedTooltipMarker = null;
      }
      if (focusedSpotId && spotMarkers[focusedSpotId] && spotDataById[focusedSpotId]) {
        const s = spotDataById[focusedSpotId];
        const m = spotMarkers[focusedSpotId];
        m.bindTooltip(s.dx_call + ' · ' + s.band + ' ' + s.mode, {
          permanent: true, direction: 'right', offset: [10, -4],
          className: 'spot-label'
        });
        selectedTooltipMarker = m;
      }
    }

    function buildPopup(s) {
      let distHtml = getDistanceHtml(s);
      let countryHtml = s.country ? '<div class="country">' + esc(s.country) + '</div>' : '';

      let dxLink = qrzLink(s.dx_call);
      let spotterCountry = s.spotter_country ? ' <small>' + esc(s.spotter_country) + '</small>' : '';
      let spotterLink = s.spotter ? 'Spotter: ' + qrzLink(s.spotter) + spotterCountry + '<br>' : '';

      let html =
        '<b>' + dxLink + '</b> (' + esc(s.band) + ')<br>' +
        esc(Number(s.freq).toFixed(1)) + ' kHz ' + esc(s.mode) + '<br>' +
        countryHtml +
        spotterLink +
        (s.dxcc ? 'DXCC: ' + esc(s.dxcc) + '<br>' : '') +
        (s.comment ? '<small>' + esc(s.comment) + '</small><br>' : '') +
        '<small>' + esc(s.timestamp) + '</small>';
      if (distHtml) {
        html += '<div class="dist">↔ ' + esc(distHtml) + '</div>';
      }
      return html;
    }

    window.updateSpots = function(spots) {
      clearPath();
      clusterGroup.clearLayers();
      spotDataById = {};
      spotMarkers = {};
      selectedTooltipMarker = null;
      const incoming = spots || [];
      let newestId = null;
      let newestCreated = -1;
      for (const s0 of incoming) {
        if (s0 && s0.lat != null && s0.lng != null) {
          const cr = s0.created || 0;
          if (newestId === null || cr > newestCreated) {
            newestId = s0.id; newestCreated = cr;
          }
        }
      }

      incoming.forEach(s => {
        if (s.lat == null || s.lng == null) return;
        spotDataById[s.id] = s;
        const m = L.circleMarker([s.lat, s.lng], Object.assign(
          markerStyle(s, s.id === focusedSpotId), { fillColor: s.color || '#35c8ff' }));
        m.bindPopup(buildPopup(s));
        m.on('click', function() {
          // Clic manuale su una stazione: il collegamento passa a questa
          // e il precedente viene rimosso.
          focusedSpotId = s.id;
          globeFocusedId = s.id;
          applySelectedMarker();
          updateArcs();
          if (bridge && bridge.focusSpot) {
            try { bridge.focusSpot(String(s.id)); } catch (e) {}
          }
        });
        clusterGroup.addLayer(m);
        spotMarkers[s.id] = m;
      });

      // Nuovo spot in arrivo dal cluster/decodifiche: il collegamento passa
      // automaticamente al più recente (e il precedente sparisce).
      if (newestId !== lastNewestSpotId) {
        lastNewestSpotId = newestId;
        focusedSpotId = newestId;
      }
      if (focusedSpotId && !spotDataById[focusedSpotId]) {
        focusedSpotId = newestId;
      }
      globeFocusedId = focusedSpotId;
      applySelectedMarker();
      updateArcs();
      if (typeof requestGlobeDraw === "function") requestGlobeDraw();
    };

    // --- ETA' DEI MARKER (7): piu' lo spot e' fresco, piu' e' grande e visibile ---
    function markerStyle(s, selected) {
      if (selected) {
        return { radius: 7.4, fillOpacity: 1, weight: 2.4, color: '#ffffff' };
      }
      const ageMin = (Date.now() - (s.created || 0)) / 60000;
      const f = Math.max(0, Math.min(1, 1 - ageMin / 30)); // sfuma in 30 minuti
      return {
        radius: 3.2 + 4.0 * f, fillOpacity: 0.45 + 0.5 * f,
        weight: 1.1, color: '#d8f3ff'
      };
    }

    function restyleMarkers() {
      for (const id in spotMarkers) {
        const s = spotDataById[id];
        if (s) spotMarkers[id].setStyle(markerStyle(s, id === focusedSpotId));
      }
    }
    // Aggiorna il "fade" dei marker ogni 30 secondi
    setInterval(restyleMarkers, 30000);

    window.focusOn = function(id) {
      const s = spotDataById[id];
      if (!s) return;
      focusedSpotId = id;
      globeFocusedId = id;
      applySelectedMarker();
      updateArcs();
      if (mapMode === "3d" && s.lat != null && s.lng != null) {
        globeCenterOn(s.lat, s.lng);
        requestGlobeDraw();
        return;
      }

      let targetMarker = null;
      clusterGroup.eachLayer(function(marker) {
        if (marker.getLatLng().lat === s.lat && marker.getLatLng().lng === s.lng) {
          targetMarker = marker;
        }
      });
      // In 2D la vista resta sul mondo intero (come nell'anteprima):
      // evidenziamo marker, etichetta e arco senza zoomare né aprire popup.
      if (targetMarker && map.getZoom() >= 4) {
        map.panTo([s.lat, s.lng], { animate: true });
      }
    };

    // --- SATELLITI ---
    let allTles = [];
    let selectedSatNames = [];
    let satMarkers = {};
    let satInterval = null;
    let trajectoryLine = null;
    let pendingSatCenter = false;

    function clearTrajectory() {
      if (trajectoryLine) {
        map.removeLayer(trajectoryLine);
        trajectoryLine = null;
      }
    }

    function drawTrajectory(satName) {
      clearTrajectory();
      const sat = allTles.find(t => t.name === satName);
      if (!sat) return;

      const satrec = satellite.twoline2satrec(sat.line1, sat.line2);
      const segments = [];
      let currentSegment = [];
      const now = new Date();
      const stepMinutes = 1;
      const totalMinutes = 90;

      for (let i = 0; i <= totalMinutes; i += stepMinutes) {
        const time = new Date(now.getTime() + i * 60000);
        try {
          const posVel = satellite.propagate(satrec, time);
          if (posVel.position) {
            const gmst = satellite.gstime(time);
            const geodetic = satellite.eciToGeodetic(posVel.position, gmst);
            const lat = satellite.degreesLat(geodetic.latitude);
            const lon = satellite.degreesLong(geodetic.longitude);

            if (currentSegment.length > 0) {
              const lastLon = currentSegment[currentSegment.length - 1][1];
              if (Math.abs(lon - lastLon) > 180) {
                segments.push(currentSegment);
                currentSegment = [];
              }
            }
            currentSegment.push([lat, lon]);
          }
        } catch (e) {}
      }
      if (currentSegment.length > 0) {
        segments.push(currentSegment);
      }

      if (segments.length > 0) {
        trajectoryLine = L.polyline(segments, {
          color: '#ffaa00', weight: 2, opacity: 0.7, dashArray: '5, 5'
        }).addTo(map);
      }
    }

    window.updateSatellites = function(tles, selectedNames) {
      allTles = tles || [];
      selectedSatNames = selectedNames || [];
      // Nessun pan automatico sui satelliti: la mappa 2D resta sul mondo.
      pendingSatCenter = false;

      for (let key in satMarkers) {
        if (!selectedSatNames.includes(key)) {
          try { if (map.hasLayer(satMarkers[key])) map.removeLayer(satMarkers[key]); } catch (e) {}
          delete satMarkers[key];
        }
      }
      clearTrajectory();

      if (satInterval) clearInterval(satInterval);
      if (allTles.length === 0) return;

      const updatePositions = () => {
        const now = new Date();
        allTles.forEach(sat => {
          if (!selectedSatNames.includes(sat.name)) return;

          try {
            const satrec = satellite.twoline2satrec(sat.line1, sat.line2);
            const positionAndVelocity = satellite.propagate(satrec, now);
            const positionEci = positionAndVelocity.position;

            if (positionEci) {
              const gmst = satellite.gstime(now);
              const positionGd = satellite.eciToGeodetic(positionEci, gmst);
              const lat = satellite.degreesLat(positionGd.latitude);
              const lon = satellite.degreesLong(positionGd.longitude);
              const alt = positionGd.height;

              if (satMarkers[sat.name] && map.hasLayer(satMarkers[sat.name])) {
                satMarkers[sat.name].setLatLng([lat, lon]);

                let extraInfo = "";
                if (userLat !== null && userLng !== null) {
                  const observerGd = {
                    latitude: satellite.degreesToRadians(userLat),
                    longitude: satellite.degreesToRadians(userLng),
                    height: 0
                  };
                  const lookAngles = satellite.ecfToLookAngles(observerGd, satellite.eciToEcf(positionEci, gmst));
                  const elev = satellite.radiansToDegrees(lookAngles.elevation);
                  const az = satellite.radiansToDegrees(lookAngles.azimuth);
                  extraInfo = `<br><b>El:</b> ${elev.toFixed(1)}° <b>Az:</b> ${az.toFixed(1)}°`;
                }
                satMarkers[sat.name].setPopupContent(`<b>${esc(sat.name)}</b><br>Alt: ${alt.toFixed(0)} km${extraInfo}`);
              } else {
                const icon = L.divIcon({ className: 'sat-marker', html: '🛰️', iconSize: [20, 20], iconAnchor: [10, 10] });
                const marker = L.marker([lat, lon], { icon: icon, zIndexOffset: 1000 }).addTo(map);
                marker.bindPopup(`<b>${esc(sat.name)}</b>`);
                // Etichetta permanente: il satellite si riconosce a colpo d'occhio
                marker.bindTooltip(sat.name, { permanent: true, direction: 'right', offset: [10, 0], className: 'sat-label' });
                marker.on('click', function() {
                  drawTrajectory(sat.name);
                });
                satMarkers[sat.name] = marker;
                // Alla (ri)selezione, centra la mappa sul satellite appena creato
                if (pendingSatCenter) {
                  map.panTo([lat, lon]);
                  pendingSatCenter = false;
                }
              }
            }
          } catch (e) {}
        });
      };

      updatePositions();
      satInterval = setInterval(updatePositions, 5000);
    };

    // ================= GLOBO 3D (proiezione ortografica, solo su richiesta) =================
    // Nessun ciclo di animazione continuo: si ridisegna solo quando serve
    // (trascinamento, zoom, nuovo spot, selezione). Geometria precalcolata e
    // sfondo in cache per restare leggero anche durante il trascinamento.
    let mapMode = "2d";
    let globeFocusedId = null;
    let globeYaw = 35 * Math.PI / 180;
    let globeTilt = 0.32;
    let globeZoom = 1;
    let globeDrag = false;
    let globeDragMoved = false;
    let globeLastX = 0;
    let globeLastY = 0;
    let globeRings = null;
    let globeGrid = null;
    let globeStars = [];
    let globeMarkerHits = [];
    let globeDrawQueued = false;
    const globeCanvasEl = document.getElementById('globe3d');
    const globeCtx = globeCanvasEl.getContext('2d');
    const globeBgCanvas = document.createElement('canvas');
    const globeBgCtx = globeBgCanvas.getContext('2d');
    let globeW = 0, globeH = 0, globeDpr = 1;
    const G_RAD = Math.PI / 180;

    function globeCenterOn(lat, lon) {
      globeYaw = -lon * G_RAD;
      globeTilt = Math.max(0.05, Math.min(0.55, lat * G_RAD * 0.55 + 0.12));
    }
    function globeLLToVec(lat, lon) {
      const phi = lat * G_RAD, lam = lon * G_RAD;
      return [Math.cos(phi) * Math.sin(lam), Math.sin(phi), Math.cos(phi) * Math.cos(lam)];
    }
    function globeSlerpTo(a, b, t, out) {
      const dot = Math.max(-1, Math.min(1, a[0]*b[0] + a[1]*b[1] + a[2]*b[2]));
      const omega = Math.acos(dot);
      if (omega < 1e-5) { out[0]=a[0]; out[1]=a[1]; out[2]=a[2]; return; }
      const s = Math.sin(omega);
      const k1 = Math.sin((1 - t) * omega) / s;
      const k2 = Math.sin(t * omega) / s;
      out[0] = a[0]*k1 + b[0]*k2;
      out[1] = a[1]*k1 + b[1]*k2;
      out[2] = a[2]*k1 + b[2]*k2;
    }
    function globeBuildGeometry() {
      if (globeRings) return;
      globeRings = [];
      globeGrid = [];
      try {
        for (const f of WORLD_GEOJSON.features) {
          const g = f.geometry;
          if (!g) continue;
          const polys = g.type === "Polygon" ? [g.coordinates]
            : g.type === "MultiPolygon" ? g.coordinates : [];
          for (const poly of polys) {
            for (const ring of poly) {
              let minLat = 90;
              for (const p of ring) if (p[1] < minLat) minLat = p[1];
              if (minLat < -78) continue;  // niente Antartide
              const n = ring.length;
              const arr = new Float32Array(n * 3);
              for (let i = 0; i < n; i++) {
                const v = globeLLToVec(ring[i][1], ring[i][0]);
                arr[i*3] = v[0]; arr[i*3+1] = v[1]; arr[i*3+2] = v[2];
              }
              globeRings.push(arr);
            }
          }
        }
        // graticola precalcolata (meridiani e paralleli)
        for (let lat = -60; lat <= 60; lat += 30) {
          const pts = [];
          for (let lon = -180; lon <= 180; lon += 6) pts.push(globeLLToVec(lat, lon));
          globeGrid.push(pts);
        }
        for (let lon = -180; lon < 180; lon += 30) {
          const pts = [];
          for (let lat = -80; lat <= 80; lat += 6) pts.push(globeLLToVec(lat, lon));
          globeGrid.push(pts);
        }
      } catch (e) { console.error("globo: geojson", e); }
    }
    function globeBuildBackground() {
      globeBgCanvas.width = globeCanvasEl.width;
      globeBgCanvas.height = globeCanvasEl.height;
      const b = globeBgCtx;
      b.setTransform(globeDpr, 0, 0, globeDpr, 0, 0);
      const g = globeGeometry();

      // stelle (una tantum, poi in cache)
      globeStars = [];
      let seed = 1337;
      const rnd = () => { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; };
      const bg = b.createRadialGradient(globeW*0.52, globeH*0.42, 10,
                                        globeW*0.52, globeH*0.5, Math.max(globeW, globeH)*0.75);
      bg.addColorStop(0, "#081a2d"); bg.addColorStop(0.55, "#05101d"); bg.addColorStop(1, "#030912");
      b.fillStyle = bg; b.fillRect(0, 0, globeW, globeH);
      const n = Math.max(30, Math.round((globeW * globeH) / 6500));
      b.fillStyle = "#cfe9ff";
      for (let i = 0; i < n; i++) {
        b.globalAlpha = 0.15 + rnd() * 0.6;
        b.beginPath();
        b.arc(rnd() * globeW, rnd() * globeH, 0.35 + rnd() * 1.1, 0, 6.283);
        b.fill();
      }
      b.globalAlpha = 1;

      // alone atmosferico
      const halo = b.createRadialGradient(g.cx, g.cy, g.R * 0.94, g.cx, g.cy, g.R * 1.26);
      halo.addColorStop(0, "rgba(40,185,255,.42)");
      halo.addColorStop(0.55, "rgba(28,120,255,.16)");
      halo.addColorStop(1, "rgba(10,40,90,0)");
      b.fillStyle = halo;
      b.beginPath(); b.arc(g.cx, g.cy, g.R * 1.28, 0, 6.283); b.fill();

      // sfera oceano
      const ocean = b.createRadialGradient(g.cx - g.R*0.34, g.cy - g.R*0.38, g.R*0.08,
                                           g.cx, g.cy, g.R * 1.02);
      ocean.addColorStop(0, "#115170"); ocean.addColorStop(0.35, "#0a324c");
      ocean.addColorStop(0.72, "#072238"); ocean.addColorStop(1, "#041527");
      b.beginPath(); b.arc(g.cx, g.cy, g.R, 0, 6.283);
      b.fillStyle = ocean; b.fill();

      // ombra / luce radente
      b.save();
      b.beginPath(); b.arc(g.cx, g.cy, g.R, 0, 6.283); b.clip();
      const shade = b.createRadialGradient(g.cx - g.R*0.42, g.cy - g.R*0.45, g.R*0.15,
                                           g.cx, g.cy, g.R * 1.08);
      shade.addColorStop(0, "rgba(255,255,255,.08)");
      shade.addColorStop(0.45, "rgba(0,0,0,0)");
      shade.addColorStop(1, "rgba(0,4,12,.67)");
      b.fillStyle = shade;
      b.fillRect(g.cx - g.R - 2, g.cy - g.R - 2, g.R * 2 + 4, g.R * 2 + 4);
      b.restore();

      // bordo luminoso della sfera
      const rim = b.createLinearGradient(g.cx - g.R, g.cy - g.R, g.cx + g.R, g.cy + g.R);
      rim.addColorStop(0, "rgba(140,240,255,.85)");
      rim.addColorStop(0.5, "rgba(53,180,255,.30)");
      rim.addColorStop(1, "rgba(30,90,180,.15)");
      b.strokeStyle = rim; b.lineWidth = 1.6;
      b.beginPath(); b.arc(g.cx, g.cy, g.R, 0, 6.283); b.stroke();
    }
    function resizeGlobe() {
      const r = globeCanvasEl.getBoundingClientRect();
      if (!r.width || !r.height) return;
      // DPR limitato a 1.5: su schermi HiDPI il risparmio è sensibile.
      globeDpr = Math.min(1.5, window.devicePixelRatio || 1);
      globeW = r.width; globeH = r.height;
      globeCanvasEl.width = Math.round(globeW * globeDpr);
      globeCanvasEl.height = Math.round(globeH * globeDpr);
      globeCtx.setTransform(globeDpr, 0, 0, globeDpr, 0, 0);
      globeBuildGeometry();
      globeBuildBackground();
    }
    function globeGeometry() {
      const baseR = Math.min(globeW * 0.39, globeH * 0.41);
      return { cx: globeW * 0.52, cy: globeH * 0.50 + 6, R: baseR * globeZoom };
    }
    function globeRoundRect(ctx, x, y, w, h, r) {
      ctx.beginPath();
      ctx.moveTo(x + r, y);
      ctx.arcTo(x + w, y, x + w, y + h, r);
      ctx.arcTo(x + w, y + h, x, y + h, r);
      ctx.arcTo(x, y + h, x, y, r);
      ctx.arcTo(x, y, x + w, y, r);
      ctx.closePath();
    }
    function globeDraw() {
      if (!globeW || !globeH) resizeGlobe();
      if (!globeW || !globeH) return;
      const g = globeGeometry();
      const cx = g.cx, cy = g.cy, R = g.R;
      const ctx = globeCtx;
      ctx.clearRect(0, 0, globeW, globeH);
      ctx.drawImage(globeBgCanvas, 0, 0, globeW, globeH);

      const cyaw = Math.cos(globeYaw), syaw = Math.sin(globeYaw);
      const ct = Math.cos(globeTilt), st = Math.sin(globeTilt);
      function rx(vx, vy, vz) {
        const x1 = vx * cyaw + vz * syaw;
        const z1 = -vx * syaw + vz * cyaw;
        return [x1, vy * ct - z1 * st, vy * st + z1 * ct];
      }

      ctx.save();
      ctx.beginPath(); ctx.arc(cx, cy, R, 0, 6.283); ctx.clip();

      // graticola
      ctx.lineWidth = 0.6; ctx.strokeStyle = "rgba(110,200,255,.10)";
      for (const line of globeGrid) {
        ctx.beginPath();
        let pen = false;
        for (const p of line) {
          const x1 = p[0]*cyaw + p[2]*syaw;
          const z1 = -p[0]*syaw + p[2]*cyaw;
          const y2 = p[1]*ct - z1*st;
          const z2 = p[1]*st + z1*ct;
          if (z2 > 0) {
            const px = cx + R * x1, py = cy - R * y2;
            if (!pen) { ctx.moveTo(px, py); pen = true; } else ctx.lineTo(px, py);
          } else pen = false;
        }
        ctx.stroke();
      }

      // terre emerse (vettori precalcolati, nessuna ombra costosa)
      ctx.fillStyle = "rgba(21,83,96,.60)";
      ctx.strokeStyle = "rgba(104,232,255,.46)";
      ctx.lineWidth = 0.75;
      for (const arr of globeRings) {
        const n = arr.length / 3;
        ctx.beginPath();
        let pen = false, any = false;
        let ppx = 0, ppy = 0, ppz = 0, pvis = false;
        for (let i = 0; i < n; i++) {
          const vx = arr[i*3], vy = arr[i*3+1], vz = arr[i*3+2];
          const x1 = vx * cyaw + vz * syaw;
          const z1 = -vx * syaw + vz * cyaw;
          const y2 = vy * ct - z1 * st;
          const z2 = vy * st + z1 * ct;
          if (z2 >= 0) {
            const px = cx + R * x1, py = cy - R * y2;
            if (!any) { ctx.moveTo(px, py); pen = true; any = true; }
            else if (!pen && pvis === false) {
              const t = ppz / (ppz - z2);
              ctx.lineTo(ppx + (px - ppx) * t, ppy + (py - ppy) * t);
              ctx.lineTo(px, py); pen = true;
            } else ctx.lineTo(px, py);
            ppx = px; ppy = py; ppz = z2; pvis = true;
          } else {
            if (pen && pvis) {
              const t = ppz / (ppz - z2);
              ctx.lineTo(ppx + ((cx + R * x1) - ppx) * t, ppy + ((cy - R * y2) - ppy) * t);
              pen = false;
            }
            ppx = cx + R * x1; ppy = cy - R * y2; ppz = z2; pvis = false;
          }
        }
        if (any) { ctx.closePath(); ctx.fill(); ctx.stroke(); }
      }

      // spot correnti
      const spots = Object.keys(spotDataById).map(k => spotDataById[k]);
      const focusId = (focusedSpotId && spotDataById[focusedSpotId])
        ? focusedSpotId
        : ((globeFocusedId && spotDataById[globeFocusedId]) ? globeFocusedId : null);
      const hasUser = (userLat !== null && userLat !== undefined &&
                       userLng !== null && userLng !== undefined);
      const baseVec = hasUser ? globeLLToVec(userLat, userLng) : null;
      const sorted = spots.slice().sort((a, b) => (b.created || 0) - (a.created || 0));

      if (hasUser) {
        // archi (nessuna ombra: solo doppio tratto per l'evidenziazione)
        function drawArc(endLat, endLng, color, width, steps, liftMax) {
          const endVec = globeLLToVec(endLat, endLng);
          const tmp = [0, 0, 0];
          ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineCap = "round";
          ctx.beginPath();
          let started = false;
          for (let i = 0; i <= steps; i++) {
            const t = i / steps;
            globeSlerpTo(baseVec, endVec, t, tmp);
            const lift = 1 + liftMax * Math.sin(Math.PI * t);
            const vx = tmp[0] * lift, vy = tmp[1] * lift, vz = tmp[2] * lift;
            const x1 = vx * cyaw + vz * syaw;
            const z1 = -vx * syaw + vz * cyaw;
            const y2 = vy * ct - z1 * st;
            const z2 = vy * st + z1 * ct;
            if (z2 >= 0) {
              const px = cx + R * x1, py = cy - R * y2;
              if (!started) { ctx.moveTo(px, py); started = true; } else ctx.lineTo(px, py);
            } else started = false;
          }
          ctx.stroke();
        }
        if (globeRouteTarget) {
          drawArc(globeRouteTarget[0], globeRouteTarget[1], "rgba(53,200,255,.95)", 2.0, 36, 0.16);
        }
        // Un solo collegamento alla volta, verso lo spot attivo.
        const activeSpot = (focusId && spotDataById[focusId]) || null;
        if (activeSpot && activeSpot.lat != null && activeSpot.lng != null) {
          drawArc(activeSpot.lat, activeSpot.lng, "rgba(255,190,80,.16)", 7.0, 34, 0.16);
          drawArc(activeSpot.lat, activeSpot.lng, "rgba(255,190,80,.94)", 2.0, 34, 0.16);
          const endVec = globeLLToVec(activeSpot.lat, activeSpot.lng);
          const tmp = [0, 0, 0];
          globeSlerpTo(baseVec, endVec, 0.55, tmp);
          const lift = 1 + 0.16 * Math.sin(Math.PI * 0.55);
          const x1 = tmp[0]*lift*cyaw + tmp[2]*lift*syaw;
          const z1 = -tmp[0]*lift*syaw + tmp[2]*lift*cyaw;
          const y2 = tmp[1]*lift*ct - z1*st;
          const z2 = tmp[1]*lift*st + z1*ct;
          if (z2 >= 0) {
            ctx.fillStyle = "#ffe2a6";
            ctx.beginPath();
            ctx.arc(cx + R * x1, cy - R * y2, 2.5, 0, 6.283); ctx.fill();
          }
        }
      }

      // marker spot
      globeMarkerHits = [];
      let labeled = 0;
      for (const s of sorted) {
        if (s.lat == null || s.lng == null) continue;
        const v = globeLLToVec(s.lat, s.lng);
        const x1 = v[0] * cyaw + v[2] * syaw;
        const z1 = -v[0] * syaw + v[2] * cyaw;
        const y2 = v[1] * ct - z1 * st;
        const z2 = v[1] * st + z1 * ct;
        if (z2 < 0.03) continue;
        const px = cx + R * x1, py = cy - R * y2;
        const selected = (s.id === focusId);
        const color = s.color || "#35c8ff";
        const rad = selected ? 5.4 : 3.6;
        globeMarkerHits.push({ id: s.id, x: px, y: py, r: Math.max(12, rad + 7) });
        ctx.fillStyle = color;
        ctx.beginPath(); ctx.arc(px, py, rad, 0, 6.283); ctx.fill();
        ctx.strokeStyle = "rgba(255,255,255,.85)";
        ctx.lineWidth = selected ? 1.6 : 1; ctx.stroke();
        if (selected) {
          ctx.beginPath(); ctx.arc(px, py, rad + 4.5, 0, 6.283);
          ctx.strokeStyle = "rgba(255,255,255,.45)"; ctx.lineWidth = 1; ctx.stroke();
        }
        const showLabel = selected || (labeled < 4 && z2 > 0.45);
        if (showLabel) {
          if (!selected) labeled += 1;
          const label = selected ? (s.dx_call + " · " + s.band + " " + s.mode) : s.dx_call;
          ctx.font = (selected ? "700 11px " : "600 10px ") + "Inter, Segoe UI, sans-serif";
          const tw = ctx.measureText(label).width;
          const bx = Math.min(px + 10, globeW - tw - 30), by = Math.max(py - 26, 10);
          ctx.fillStyle = selected ? "rgba(6,20,36,.92)" : "rgba(6,20,36,.72)";
          ctx.strokeStyle = selected ? "rgba(255,190,80,.55)" : "rgba(115,190,255,.25)";
          ctx.lineWidth = 1;
          globeRoundRect(ctx, bx, by, tw + 14, 19, 6); ctx.fill(); ctx.stroke();
          ctx.fillStyle = selected ? "#ffe7bf" : "#bfe3fb";
          ctx.fillText(label, bx + 7, by + 13);
        }
      }

      // la mia stazione
      if (hasUser) {
        const v = globeLLToVec(userLat, userLng);
        const x1 = v[0] * cyaw + v[2] * syaw;
        const z1 = -v[0] * syaw + v[2] * cyaw;
        const y2 = v[1] * ct - z1 * st;
        const z2 = v[1] * st + z1 * ct;
        if (z2 >= 0) {
          const px = cx + R * x1, py = cy - R * y2;
          ctx.shadowColor = "#7cf7c8"; ctx.shadowBlur = 10;
          ctx.fillStyle = "#8dffd4";
          ctx.beginPath(); ctx.arc(px, py, 4.4, 0, 6.283); ctx.fill();
          ctx.shadowBlur = 0; ctx.strokeStyle = "rgba(255,255,255,.95)";
          ctx.lineWidth = 1.5; ctx.stroke();
          ctx.beginPath(); ctx.arc(px, py, 10, 0, 6.283);
          ctx.strokeStyle = "rgba(141,255,212,.35)"; ctx.lineWidth = 1; ctx.stroke();
          ctx.font = "700 10px Inter, Segoe UI, sans-serif";
          ctx.fillStyle = "rgba(141,255,212,.9)";
          ctx.fillText("LA MIA STAZIONE", Math.min(px + 13, globeW - 120), py + 4);
        }
      } else {
        ctx.font = "600 11px Inter, Segoe UI, sans-serif";
        ctx.fillStyle = "rgba(126,150,176,.85)";
        ctx.fillText("Imposta il locator per vedere la tua stazione e i collegamenti",
                     Math.max(16, cx - 190), globeH - 22);
      }
      ctx.restore();
    }

    function requestGlobeDraw() {
      if (mapMode !== "3d" || globeDrawQueued) return;
      globeDrawQueued = true;
      requestAnimationFrame(function() {
        globeDrawQueued = false;
        if (mapMode === "3d") globeDraw();
      });
    }

    function globeScreenToLatLon(sx, sy) {
      const g = globeGeometry();
      const x = (sx - g.cx) / g.R, y = -(sy - g.cy) / g.R;
      const r2 = x*x + y*y;
      if (r2 > 1) return null;
      const z = Math.sqrt(1 - r2);
      const y1 = y * Math.cos(globeTilt) + z * Math.sin(globeTilt);
      const z1 = -y * Math.sin(globeTilt) + z * Math.cos(globeTilt);
      const x0 = x * Math.cos(globeYaw) - z1 * Math.sin(globeYaw);
      const z0 = x * Math.sin(globeYaw) + z1 * Math.cos(globeYaw);
      return [Math.asin(Math.max(-1, Math.min(1, y1))) * 180 / Math.PI,
              Math.atan2(x0, z0) * 180 / Math.PI];
    }

    function setGlobeMode(mode, notify) {
      mode = (mode === "3d") ? "3d" : "2d";
      mapMode = mode;
      const leg = document.getElementById('globe3dLegend');
      const b2 = document.getElementById('btnMode2d');
      const b3 = document.getElementById('btnMode3d');
      const flatLeg = document.getElementById('flatLegend');
      if (mode === "3d") {
        globeCanvasEl.style.display = "block";
        if (leg) leg.style.display = "flex";
        if (flatLeg) flatLeg.style.display = "none";
        b2.classList.remove('active'); b3.classList.add('active');
        resizeGlobe();
        requestGlobeDraw();
      } else {
        globeCanvasEl.style.display = "none";
        if (leg) leg.style.display = "none";
        if (flatLeg) flatLeg.style.display = "flex";
        b3.classList.remove('active'); b2.classList.add('active');
        // La mappa 2D resta sempre viva sotto il canvas: al ritorno
        // ridimensioniamo e ridisegniamo archi/marker senza perdere nulla.
        setTimeout(function() {
          try {
            map.invalidateSize();
            if (!userMoved2D) fitWorld2D();
          } catch (e) {}
          try { restyleMarkers(); applySelectedMarker(); updateArcs(); } catch (e) {}
        }, 60);
      }
      if (notify !== false && bridge && bridge.setMapMode) {
        try { bridge.setMapMode(mode); } catch (e) {}
      }
    }
    window.__applyMapMode = function(mode) { setGlobeMode(mode, false); };
    window.setMapMode = function(mode) { setGlobeMode(mode, true); };
    window.toggleMapMode = function() { setGlobeMode(mapMode === "3d" ? "2d" : "3d", true); };

    document.getElementById('btnMode2d').addEventListener('click', function() {
      setGlobeMode('2d', true);
    });
    document.getElementById('btnMode3d').addEventListener('click', function() {
      setGlobeMode('3d', true);
    });

    // interazione globo: trascina / zoom / clic (ridisegno su richiesta)
    globeCanvasEl.addEventListener('pointerdown', function(e) {
      if (mapMode !== '3d') return;
      globeDrag = true; globeDragMoved = false;
      globeLastX = e.clientX; globeLastY = e.clientY;
      try { globeCanvasEl.setPointerCapture(e.pointerId); } catch (err) {}
    });
    globeCanvasEl.addEventListener('pointermove', function(e) {
      if (!globeDrag || mapMode !== '3d') return;
      const dx = e.clientX - globeLastX, dy = e.clientY - globeLastY;
      globeLastX = e.clientX; globeLastY = e.clientY;
      if (Math.abs(dx) + Math.abs(dy) > 1.5) globeDragMoved = true;
      globeYaw += dx * 0.006;
      globeTilt = Math.max(-0.9, Math.min(1.05, globeTilt + dy * 0.005));
      requestGlobeDraw();
    });
    function globeEndDrag(e) {
      if (!globeDrag) return;
      globeDrag = false;
      if (!globeDragMoved && e && mapMode === '3d') {
        const rect = globeCanvasEl.getBoundingClientRect();
        const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
        let hit = null, best = 1e9;
        for (const m of globeMarkerHits) {
          const d = Math.hypot(m.x - sx, m.y - sy);
          if (d <= m.r && d < best) { hit = m; best = d; }
        }
        if (hit) {
          globeFocusedId = hit.id;
          if (bridge && bridge.focusSpot) { try { bridge.focusSpot(String(hit.id)); } catch (err) {} }
        } else {
          const ll = globeScreenToLatLon(sx, sy);
          if (ll && bridge && bridge.mapClicked) {
            try { bridge.mapClicked(ll[0], ll[1]); } catch (err) {}
          }
        }
      }
    }
    globeCanvasEl.addEventListener('pointerup', globeEndDrag);
    globeCanvasEl.addEventListener('pointercancel', function() { globeDrag = false; });
    globeCanvasEl.addEventListener('wheel', function(e) {
      if (mapMode !== '3d') return;
      e.preventDefault();
      globeZoom = Math.max(0.72, Math.min(1.6, globeZoom * (e.deltaY < 0 ? 1.08 : 0.93)));
      globeBuildBackground();
      requestGlobeDraw();
    }, { passive: false });

    let globeResizeTimer = null;
    window.addEventListener('resize', function() {
      if (mapMode !== '3d') return;
      if (globeResizeTimer) clearTimeout(globeResizeTimer);
      globeResizeTimer = setTimeout(function() {
        resizeGlobe();
        requestGlobeDraw();
      }, 120);
    });

    // legenda bande (globo 3D e mappa 2D)
    (function buildLegends() {
      const bands = ['20m', '40m', '15m', '10m', '6m', '80m'];
      const html = bands.map(function(b) {
        const col = (BAND_COLORS_LEGEND && BAND_COLORS_LEGEND[b]) || '#35c8ff';
        return '<b><i style="color:' + col + '"></i>' + b + '</b>';
      }).join('');
      const el3 = document.getElementById('globe3dLegend');
      if (el3) el3.innerHTML = html;
      const el2 = document.getElementById('flatLegend');
      if (el2) el2.innerHTML = html;
    })();
  </script>
</body>
</html>
"""


def _build_html() -> str:
    """Compone l'HTML della mappa con tutte le librerie locali incorporate."""
    legend_colors = {k: v for k, v in BAND_COLORS.items() if k != "?"}
    world_geojson = _safe_js(_vendor_text("naturalearth/ne_110m_countries.geojson"))
    replacements = {
        "/*__LEAFLET_CSS__*/": _inline_css("leaflet/leaflet.css"),
        "/*__CLUSTER_CSS__*/": (
            _inline_css("leaflet.markercluster/MarkerCluster.css") + "\n" +
            _inline_css("leaflet.markercluster/MarkerCluster.Default.css")
        ),
        "/*__WEBCHANNEL_JS__*/": _safe_js(_qwebchannel_js()),
        "/*__LEAFLET_JS__*/": _safe_js(_vendor_text("leaflet/leaflet.js")),
        "/*__CLUSTER_JS__*/": _safe_js(_vendor_text("leaflet.markercluster/leaflet.markercluster.js")),
        "/*__TERMINATOR_JS__*/": _safe_js(_vendor_text("leaflet.terminator/L.Terminator.min.js")),
        "/*__SATELLITE_JS__*/": _safe_js(_vendor_text("satellite.js/satellite.min.js")),
        "/*__HEAT_JS__*/": _safe_js(_vendor_text("leaflet.heat/leaflet-heat.js")),
        "/*__BAND_COLORS__*/": json.dumps(legend_colors),
        "/*__WORLD_GEOJSON__*/": world_geojson,
    }
    html = HTML_TEMPLATE
    for token, content in replacements.items():
        html = html.replace(token, content)
    return html


HTML = _build_html()


class MapView(QWebEngineView):
    point_clicked = Signal(float, float)
    target_requested = Signal(str)
    target_cleared = Signal()
    offline_changed = Signal(bool)
    map_mode_changed = Signal(str)
    spot_clicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setPage(ExternalLinkPage(self))
        self._apply_security_settings()
        self._bridge = MapBridge(self)
        self._channel = QWebChannel(self)
        self._channel.registerObject("dxcm", self._bridge)
        self.page().setWebChannel(self._channel)
        self._bridge.pointClicked.connect(self.point_clicked)
        self._bridge.targetRequested.connect(self.target_requested)
        self._bridge.targetCleared.connect(self.target_cleared)
        self._bridge.offlineModeChanged.connect(self.offline_changed)
        self._bridge.mapModeChanged.connect(self.map_mode_changed)
        self._bridge.spotClicked.connect(self.spot_clicked)
        self.setHtml(HTML, QUrl("https://spothole.app/"))

    def _apply_security_settings(self):
        """Rinforza il profilo del WebEngine: nessun accesso a file/contenuto
        locale, niente auditing link, niente pagine di errore."""
        s = self.settings()
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.HyperlinkAuditingEnabled, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.ErrorPageEnabled, False)
        s.setAttribute(QWebEngineSettings.WebAttribute.ShowScrollBars, True)

    def createWindow(self, _type):
        # Blocca window.open / popup generati dalla pagina
        return None

    def contextMenuEvent(self, event):
        event.ignore()

    # ---------- Canale sicuro Python -> JS ----------
    @staticmethod
    def _b64(obj) -> str:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        return base64.b64encode(raw).decode("ascii")

    def _run(self, fn: str, *args):
        """Chiama window.__recv(fn, [b64args]) invece di interpolare dati
        (potenzialmente ostili) dentro una stringa JavaScript."""
        payload = ",".join(json.dumps(self._b64(a)) for a in args)
        self.page().runJavaScript(
            f'if (window.__recv) window.__recv({json.dumps(fn)}, [{payload}]);'
        )

    # ---------- API pubbliche ----------
    def update_spots(self, spots):
        data = []
        for s in spots:
            if not s.has_coords:
                continue
            data.append({
                "id": s.id,
                "lat": float(s.lat),
                "lng": float(s.lng),
                "dx_call": str(s.dx_call or "")[:16],
                "freq": float(s.freq_khz),
                "mode": str(s.mode or "")[:16],
                "band": str(s.band or "")[:8],
                "spotter": str(s.spotter or "")[:16],
                "spotter_country": str(s.spotter_country or "")[:48] if getattr(s, "spotter_country", None) else None,
                "dxcc": str(s.dxcc or "")[:64] if s.dxcc else None,
                "country": str(s.country or "")[:64] if getattr(s, "country", None) else None,
                "comment": str(s.comment or "")[:120] if s.comment else None,
                "color": s.color if re.match(r"^#[0-9a-fA-F]{6}$", s.color or "") else "#888888",
                "timestamp": s.timestamp.strftime("%H:%M UTC"),
                # Età del marker (7): epoch ms di creazione dello spot
                "created": int(s.timestamp.timestamp() * 1000) if s.timestamp else 0,
            })
        self._run("updateSpots", data)

    def focus_on(self, spot_id):
        self._run("focusOn", str(spot_id))

    def set_user_location(self, lat, lng):
        self._run("setUserLocation", lat, lng)

    def set_distance_unit(self, unit):
        self._run("setDistanceUnit", "mi" if unit == "mi" else "km")

    def toggle_grayline(self, show):
        self._run("toggleGrayline", bool(show))

    def toggle_legend(self, show):
        """Mostra/nasconde la legenda delle bande sulla mappa (miglioramento 12)."""
        self._run("toggleLegend", bool(show))

    def show_route(self, lat, lng):
        """Rotta a grande cerchio verso il target locator (16)."""
        self._run("showRoute", float(lat), float(lng))

    def clear_route(self):
        self._run("clearRoute")

    def set_map_mode(self, mode):
        """Applica la vista mappa (``2d`` Leaflet o ``3d`` globo)."""
        self._run("__applyMapMode", "3d" if mode == "3d" else "2d")

    def toggle_map_mode(self):
        self._run("toggleMapMode")

    def update_heat(self, points):
        """Punti heatmap: lista [lat, lng, peso] (26)."""
        self._run("updateHeat", points)

    def toggle_heat(self, show):
        self._run("toggleHeat", bool(show))

    def set_theme(self, is_dark):
        self._run("setTheme", bool(is_dark))

    def update_satellites(self, tles, selected_names):
        data = [{"name": str(t.name)[:64], "line1": t.line1, "line2": t.line2} for t in tles]
        self._run("updateSatellites", data, list(selected_names))
