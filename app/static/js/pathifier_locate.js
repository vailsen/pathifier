// The device's position, once (planner: "Start / Ziel: mein Standort"), and the explanation
// when the browser refuses it - the same text as the map's "Mein Standort" button.

import { tr } from "/static/js/pathifier_i18n.js";

const OS_HINT = tr("Am PC muss außerdem die Ortung des Systems an sein (Windows: Einstellungen → Datenschutz → Position, macOS: Datenschutz → Ortungsdienste).");

// why there is no position: err.code 1 denied, 2 unavailable, 3 timeout (null = unknown)
export function locateHint(code) {
  if (!window.isSecureContext) return tr("Der Standort braucht eine HTTPS-Verbindung.");
  if (code === 2) return tr`Standort nicht ermittelbar. ${OS_HINT}`;
  if (code === 3) return tr("Der Standort kam nicht rechtzeitig – bitte noch einmal versuchen.");
  return tr`Standortzugriff ist für diese Seite blockiert: im Browser beim Schloss neben der Adresse „Standort“ erlauben. ${OS_HINT}`;
}

// -> Promise<{ ll: [lon, lat], accuracy }>; rejects with { code } (see locateHint).
// High accuracy only where there is GPS: desktop browsers can time out waiting for it.
export function locate({ timeout = 15000, maxAge = 60000 } = {}) {
  return new Promise((resolve, reject) => {
    if (!("geolocation" in navigator) || !window.isSecureContext) return reject({ code: null });
    const coarse = window.matchMedia("(pointer: coarse)").matches;
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ ll: [p.coords.longitude, p.coords.latitude], accuracy: p.coords.accuracy }),
      (err) => reject({ code: err?.code ?? null }),
      { enableHighAccuracy: coarse, timeout, maximumAge: maxAge },
    );
  });
}
