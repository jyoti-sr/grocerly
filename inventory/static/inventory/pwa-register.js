/* Register the service worker only on browsers that support installable web apps. */
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/service-worker.js").catch(() => {
      // The app remains fully usable online if service-worker registration fails.
    });
  });
}
