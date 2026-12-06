# Manual Phone & Field Testing Checklist (`MANUAL_TESTS.md`)

Automated Playwright tests cover desktop Chromium, mobile viewport emulation (`375×812`, `768×1024`), synthetic touch pointer events, and `axe-core` accessibility checks. The items below can only be verified reliably by a human on a real phone (iOS Safari and Android Chrome):

## 1. Real Touch Freehand Drawing
- [ ] Open the Analysis view, zoom to Western Ghats, tap **Freehand**.
- [ ] Draw a closed loop with one finger (~2–3 seconds) and lift your finger: confirm the preview line tracks your finger smoothly without jumping and returns an area result.
- [ ] Draw an irregular figure-8 / self-crossing loop: confirm the backend repairs it and shows the repair notice.
- [ ] Tap **Cancel** or press **Clear**: confirm map panning/dragging is immediately restored.

## 2. Scroll vs Draw Conflicts & Pinch-Zoom
- [ ] With **Freehand** active, verify dragging inside the map draws rather than scrolling the page or triggering browser pull-to-refresh.
- [ ] With **Inspect** (point mode) active, verify normal one-finger panning and two-finger pinch-zoom work smoothly without lag or accidental point clicks.
- [ ] Scroll the side/bottom results drawer on a small screen (`~375 px` wide): confirm no horizontal overflow and all metric cards, caveats, and Export buttons remain reachable.

## 3. Orientation & Layout
- [ ] Rotate phone between **portrait** and **landscape**: confirm the map resizes cleanly (no grey half-rendered tiles), toolbar buttons remain tappable, and text does not clip.

## 4. Slow Mobile Network & Interruption
- [ ] Test on throttled 3G / weak cellular signal: confirm loading state appears (`Reading tree-cover cells within your shape…`), tapping **Cancel analysis** aborts cleanly, and drawing a second shape while the first is still loading replaces the first without stale results flashing.
- [ ] Toggle Airplane Mode briefly: confirm the backend-unreachable banner appears with a working **Reconnect** button once connectivity returns.

## 5. Exports on Mobile
- [ ] Tap **Export result** (JSON), **Export shape** (GeoJSON), and **Export CSV**: confirm files download cleanly on iOS Safari / Android Chrome and open without corruption.

## 6. Thermal & Battery Check
- [ ] Keep the map open for 5–10 minutes while panning, toggling **Satellite**, and running 5–10 area drawings: confirm the device does not get unusually warm or drain battery rapidly (no runaway animation loop; verify **Motion off** reduces animation).
