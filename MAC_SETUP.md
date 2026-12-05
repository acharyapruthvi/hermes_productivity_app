# Using Hermes from your MacBook

The desktop app on the PC has a small built-in web server. Your Mac opens it in Safari over
Tailscale and sees the same live app: tasks, timer, Pixel, calendar, chat and daily review.
Nothing needs installing on the Mac, and everything stays in sync because there is only one copy
of the data (on the PC).

## One-time setup

1. **PC:** start Hermes as usual. It now also starts automatically when you log in to Windows
   (minimised to the tray, next to the clock). The sidebar button **Mac access: On** means it is
   ready. *Waiting for Tailscale* means Tailscale isn't connected on the PC yet.
2. **PC:** click **Mac access** → **Show access key…** and note the key.
   (Or use **Copy sign-in link**, which includes the key, and send it to yourself.)
3. **Mac or iPhone:** make sure Tailscale is connected, then open Safari and go to
   **https://desktop-bujbhpp.tail892e49.ts.net:8443** (the secure address, needed for notifications).
   The plain addresses **http://desktop-bujbhpp:8787** and **http://100.67.213.99:8787** still work,
   but they can't send notifications.
4. Enter the key. You stay signed in for 30 days.
5. Install it as an app:
   - **iPhone:** Share → **Add to Home Screen**, then open Hermes from the new icon.
   - **Mac:** in Safari choose **File → Add to Dock**.
6. In the installed app, tap **🔔 Turn on notifications** (top right of Today) and allow them.
   A welcome notification arrives within a few seconds. iPhone needs iOS 16.4 or later.

## Notifications

Hermes notifies every device that turned them on when:
- a focus session or a break ends (the timer runs on the PC, so this works with your phone locked)
- it's time for your daily review (evening)
- Hermes finishes planning your day or replies in chat

Tap **🔔 Notifications on** for **Send a test notification** or **Turn off on this device**.
On iPhone you can also manage them in Settings → Notifications → Hermes.

How it works: the secure address comes from `tailscale serve --bg --https=8443 http://127.0.0.1:8787`
(Tailscale provides the certificate, and it is still reachable only from your tailnet). To undo it, run
`tailscale serve --https=8443 off`. Notifications go through Apple's/Google's push service, encrypted
end to end for each device. Needs `pip install pywebpush` on the PC; without it the button is hidden.

## Day to day

- The PC must be on (or asleep with wake-on-LAN) with Tailscale connected.
- Everything you do on the Mac happens in the PC app instantly, and the other way round.
- Closing the PC window hides Hermes to the tray, so the Mac keeps working. Use the tray icon → **Quit**
  to stop it completely.
- Keyboard shortcuts work on the Mac too: ⌘1–⌘4 switch pages, ⌘↩ starts or pauses the timer.
- "Nudge me if I drift off-task" watches the PC's apps, not the Mac's.

## Security

- The server only listens on the PC itself (127.0.0.1) and on its Tailscale address. It is not
  reachable from your Wi-Fi network or the internet.
- Every page and API call needs the access key (a signed, HttpOnly session cookie after sign-in).
  Ten wrong tries lock that device out for ten minutes.
- To change the key, delete `web_key.txt` in the app's config folder (and `web/access_key.txt`
  if it exists), then restart Hermes. A new key is generated and all devices have to sign in again.
- **Mac access → Turn off** stops the server. **Start Hermes when I log in** turns autostart off or on
  (or run `python autostart.py --off`).

## If the Mac can't connect

1. On the PC, check the sidebar says **Mac access: On** (not *Waiting for Tailscale* or *Off*).
2. On the Mac, check `ping 100.67.213.99` works in Terminal. If it doesn't, it's a Tailscale problem.
3. If ping works but Safari times out, Windows Firewall is blocking the port. In an
   **administrator** PowerShell on the PC, run this. It only allows Tailscale addresses:

       New-NetFirewallRule -DisplayName "Hermes web (Tailscale)" -Direction Inbound -Protocol TCP -LocalPort 8787 -RemoteAddress 100.64.0.0/10 -Action Allow

4. Port in use? Set `"web_port": 8788` in `app_data.json` and restart Hermes.

Don't run the old `web/remote_server.py` at the same time. It writes `app_data.json` directly and
would overwrite changes made in the app.
