(() => {
  "use strict";
  // One transport. The caller cannot choose a host, a protocol or an arbitrary operation.
  function create(port, pairing) {
    if (!/^[1-9]\d{0,4}$/.test(port) || Number(port) > 65535) throw new Error("port");
    if (typeof pairing !== "string" || !pairing.trim() || pairing.length > 60 ||
        !/^[A-Za-z0-9._-]+$/.test(pairing)) throw new Error("pairing");
    const base = "http://127.0.0.1:" + port + "/";
    const inflight = new Set();
    async function send(route, data = {}, frame = null, remove = false) {
      if (!pairing || !/^(?:health|engines\/status|run|run\/[0-9a-f]{32}\/stop|gate\/check|runs(?:\/[0-9a-f]{32})?|disconnect)$/.test(route) ||
          (remove && !/^runs\/[0-9a-f]{32}$/.test(route)) || ((route === "run") !== (typeof frame === "function"))) {
        throw new Error("contract");
      }
      const headers = {};
      if (route !== "health") headers["X-Bridge-Token"] = pairing;
      if (!remove) headers["Content-Type"] = "application/json";
      const control = new AbortController();
      if (route !== "disconnect") inflight.add(control);
      const wait = frame ? 690000 : route === "gate/check" ? 75000 : 15000;
      const timer = setTimeout(() => control.abort(), wait);
      try {
        const response = await fetch(base + "api/" + route, {
          method: remove ? "DELETE" : "POST", body: remove ? undefined : JSON.stringify(data), headers,
          cache: "no-store", credentials: "omit", redirect: "error", mode: "cors", referrerPolicy: "origin",
          targetAddressSpace: "loopback", signal: control.signal, keepalive: route === "disconnect"
        });
        if (!response.ok) {
          const code = [401,403].includes(response.status) ? "pairing" : response.status === 409 ? "busy" :
            response.status === 404 ? "missing" : [400,413,415,422].includes(response.status) ? "input" : "offline";
          throw new Error(code);
        }
        if (frame) return await PaperReview.readStream(response, frame);
        if (!/^application\/json\b/i.test(response.headers.get("content-type") || "")) throw new Error("offline");
        return await response.json();
      } catch (e) {
        control.abort();
        if (["pairing","busy","missing","input"].includes(e.message)) throw e;
        throw new Error("offline");
      } finally {
        clearTimeout(timer);
        inflight.delete(control);
      }
    }
    function close(unpair = false) {
      for (const control of inflight) control.abort();
      inflight.clear();
      const notified = unpair && pairing ? send("disconnect").then(() => true, () => false) : Promise.resolve(false);
      pairing = "";
      return notified;
    }
    return Object.freeze({send, close});
  }
  globalThis.PaperConnection = Object.freeze({create});
})();
