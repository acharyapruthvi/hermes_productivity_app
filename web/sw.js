// Hermes service worker: shows push notifications from the desktop app.
// No fetch handler: the app always talks to the live PC, nothing is cached.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));

self.addEventListener("push", e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = { body: e.data ? e.data.text() : "" }; }
  // Always show something: iOS stops delivering pushes that don't show a notification.
  e.waitUntil(self.registration.showNotification(d.title || "Hermes", {
    body: d.body || "",
    tag: d.tag || "hermes",
    icon: "/icon.png",
    badge: "/icon.png",
    data: { url: d.url || "/" },
  }));
});

self.addEventListener("notificationclick", e => {
  e.notification.close();
  const url = new URL((e.notification.data && e.notification.data.url) || "/", self.location.origin).href;
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const c of wins) {
      if (new URL(c.url).origin === self.location.origin && "focus" in c) {
        c.postMessage({ url });
        return c.focus();
      }
    }
    return self.clients.openWindow(url);
  })());
});
