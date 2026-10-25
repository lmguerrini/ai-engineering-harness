# Mission Control — operational UI

REAL mode defaults to the existing loopback HTTP/SSE projection. DEMO is explicitly selected and labelled; its immutable public-safe fixture exercises the same application pages without writing runtime records. There is no archived snapshot masquerading as live REAL data. Monitoring and inspection are read-only.

Implementation responsibilities: `fixture.js` synthetic scenario; `domain.js` validated models/derivations; `telemetry.js` fetch/SSE generations/disposal; `components.js` shared visual primitives; `pages.js` views; `app.js` navigation/state/rendering; `tokens.css` global monochrome design system; `index.html` shell; `icon.svg` approved coordinated-window symbol. No framework migration or build dependency.

Settings persist only allowlisted presentation values in localStorage. Mode/credentials/runtime authority are not preferences. The display timezone defaults to System; Europe/Rome and UTC are explicit preferences, and the zone is presentation only — source windows and UTC Git buckets retain their native semantics. The existing legacy Dashboard and backend are preserved separately.

