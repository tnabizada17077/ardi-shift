# Phone and tablet access

Növbətçi AI uses the same Streamlit server, employee permissions and SQLite records across screen sizes. There is no second app to install. It needs a connection to the running server.

| Worker briefing | Supervisor shift details |
|---|---|
| ![Mobile briefing](phone-briefing.png) | ![Expanded shift](phone-schedule.png) |

[Open the HTTPS demo](https://tnabizada17077.github.io/novbetci-ai/) to explore sample shifts on a phone. To enable tap-to-call in the Streamlit app, set `CONTACT_PHONE` in your local `.env` in international format and restart. This number is visible before login and omitted from the static demo.

## Preview on a computer

Start the app using the README. Open the app in a narrow browser window and refresh. Use the same login as desktop. At phone widths, tap a tab to switch screens and tap a shift to open or close details. Wide tables can scroll inside their panels. Save your draft before leaving a handover.

## Test on Android over USB

1. Start the server on 127.0.0.1 and finish initial administrator setup on your own computer. Create a demo employee. Use synthetic data.
2. Follow [Chrome's USB port forwarding guide](https://developer.chrome.com/docs/devtools/remote-debugging/local-server) on a trusted development computer. In desktop Chrome open chrome://inspect/#devices and connect the Android device. Map device port 8501 to 127.0.0.1:8501 on the computer.
3. With forwarding active, visit http://localhost:8501 on the phone in Chrome. Sign in as the demo employee. Keep the computer and server running. Disconnect forwarding and disable USB debugging after testing.

## iPhone or ordinary browser access

Use a trusted HTTPS address for the host running the app, with WebSocket support and access restricted to your users. A computer's loopback address is not accessible directly on a phone. This release does not provision hosting, certificates or firewall changes. Avoid exposing the development server publicly.

[Microphone capture](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia) needs browser permission and a secure context such as HTTPS or localhost. Speech transcription also requires Gemini credentials configured on the server. Use text if recording is unavailable.

## Verification

Chrome touch emulation covered 320, 375, 390 and 430 CSS pixels, plus a 1366-pixel desktop check. A simulated microphone at 390 pixels exercised recording and text fallback with no provider key. Physical devices, Safari and live transcription require separate validation.
