(function () {
  "use strict";

  const listeners = new Map();
  let bridgeReady = Boolean(window.pywebview && window.pywebview.api);
  const readyQueue = [];

  function flushQueue() {
    bridgeReady = Boolean(window.pywebview && window.pywebview.api);
    if (!bridgeReady) return;
    while (readyQueue.length > 0) {
      const resolve = readyQueue.shift();
      resolve();
    }
  }

  window.addEventListener("pywebviewready", flushQueue);
  const readyPoll = setInterval(() => {
    if (window.pywebview && window.pywebview.api) {
      clearInterval(readyPoll);
      flushQueue();
    }
  }, 25);

  function waitForBridge() {
    if (window.pywebview && window.pywebview.api) {
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      readyQueue.push(resolve);
    });
  }

  window.__offlinemindDispatch = function (envelope) {
    if (!envelope || !envelope.event) return;
    const set = listeners.get(envelope.event);
    if (!set) return;
    for (const fn of set) {
      try {
        fn(envelope.data || {});
      } catch (err) {
        console.error("Event handler error:", envelope.event, err);
      }
    }
  };

  window.NebulaAPI = {
    on(eventName, handler) {
      if (!listeners.has(eventName)) listeners.set(eventName, new Set());
      listeners.get(eventName).add(handler);
      return () => listeners.get(eventName).delete(handler);
    },

    async call(methodName, ...args) {
      await waitForBridge();
      const api = window.pywebview && window.pywebview.api;
      if (!api || typeof api[methodName] !== "function") {
        return { ok: false, error: `Backend method '${methodName}' is unavailable.` };
      }
      try {
        const res = await api[methodName](...args);
        return res ?? { ok: true };
      } catch (err) {
        return { ok: false, error: err && err.message ? err.message : String(err) };
      }
    },
  };
})();
