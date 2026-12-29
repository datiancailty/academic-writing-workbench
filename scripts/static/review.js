(() => {
  "use strict";

  const STREAM_ERROR_MESSAGE = "流读取失败";
  const FILL_ERROR_MESSAGE = "回填已锁定";
  const RUN_ID_PATTERN = /^[0-9a-f]{32}$/;
  const CODE_PATTERN = /^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$/;
  const MAX_STREAM_BYTES = 32 * 1024 * 1024;
  const MAX_FRAME_CHARS = 8 * 1024 * 1024;
  const MAX_LINE_CHARS = 8 * 1024 * 1024;

  const STREAM_STATES = new Set(["completed", "blocked", "failed", "stopped"]);
  const GATE_STATES = new Set(["PASS", "WARN"]);

  const LOCK_MESSAGES = Object.freeze({
    invalid: "回填快照无效",
    task: "任务已变化",
    slot: "槽位已变化",
    version: "版本已变化",
    range: "范围已变化",
    source: "槽位正文已变化",
    snapshot: "快照冲突",
    state: "运行尚未完成",
    conflict: "存在未解决冲突",
    run: "运行标识缺失",
    draft: "候选稿仍是草稿",
    empty: "候选正文为空",
    gatesMissing: "门禁结果缺失",
    gatesBlocked: "门禁未放行"
  });

  function streamError() {
    return new Error(STREAM_ERROR_MESSAGE);
  }

  function isObject(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }

  function hasOwn(value, key) {
    return Object.prototype.hasOwnProperty.call(value, key);
  }

  function exactKeys(value, required, optional = []) {
    if (!isObject(value)) return false;
    const allowed = new Set(required.concat(optional));
    const keys = Object.keys(value);
    return required.every(key => hasOwn(value, key)) && keys.every(key => allowed.has(key));
  }

  function validRunId(value) {
    return typeof value === "string" && RUN_ID_PATTERN.test(value);
  }

  function validCode(value) {
    return typeof value === "string" && CODE_PATTERN.test(value);
  }

  function bytesFrom(value) {
    if (value instanceof Uint8Array) return value;
    if (typeof ArrayBuffer !== "undefined" && value instanceof ArrayBuffer) {
      return new Uint8Array(value);
    }
    if (typeof ArrayBuffer !== "undefined" && ArrayBuffer.isView(value)) {
      return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
    }
    return null;
  }

  function contentTypeIsEventStream(response) {
    try {
      const headers = response && response.headers;
      if (!headers || typeof headers.get !== "function") return false;
      const value = headers.get("content-type") ?? headers.get("Content-Type");
      if (typeof value !== "string") return false;
      return value.split(";", 1)[0].trim().toLowerCase() === "text/event-stream";
    } catch (_) {
      return false;
    }
  }

  function parseFrame(event, text, runId, first) {
    if (typeof event !== "string" || !event || typeof text !== "string" || !text) {
      throw streamError();
    }
    let data;
    try {
      data = JSON.parse(text);
    } catch (_) {
      throw streamError();
    }
    if (!isObject(data)) throw streamError();

    if (event === "status") {
      if (first) {
        if (!exactKeys(data, ["run_id", "state"]) || data.state !== "running" ||
            !validRunId(data.run_id)) throw streamError();
      } else if (!exactKeys(data, ["run_id", "state"]) || data.state !== "checking" ||
                 !validRunId(data.run_id)) {
        throw streamError();
      }
    } else if (event === "delta") {
      if (first || !exactKeys(data, ["run_id", "text"]) || !validRunId(data.run_id) ||
          typeof data.text !== "string" || data.text.length === 0) throw streamError();
    } else if (event === "terminal") {
      if (first || !exactKeys(data, ["run_id", "state"], ["code"]) ||
          !validRunId(data.run_id) || !STREAM_STATES.has(data.state) ||
          (hasOwn(data, "code") && !validCode(data.code))) throw streamError();
    } else {
      throw streamError();
    }
    if (runId !== null && data.run_id !== runId) throw streamError();
    return data;
  }

  async function readStream(response, onFrame) {
    if (typeof onFrame !== "function") throw streamError();
    let reader;
    try {
      if (!response || response.ok !== true || !contentTypeIsEventStream(response)) {
        throw streamError();
      }
      if (!response.body || typeof response.body.getReader !== "function") {
        throw streamError();
      }
      reader = response.body.getReader();
      if (!reader || typeof reader.read !== "function") throw streamError();
    } catch (_) {
      throw streamError();
    }

    let decoder;
    try {
      decoder = new TextDecoder("utf-8", {fatal: true});
    } catch (_) {
      try { if (typeof reader.releaseLock === "function") reader.releaseLock(); } catch (_) {}
      throw streamError();
    }

    let lineBuffer = "";
    let scanStart = 0;
    let eventName = null;
    let dataLines = [];
    let frameChars = 0;
    let totalBytes = 0;
    let runId = null;
    let frameCount = 0;
    let terminal = null;
    let terminalSeen = false;

    const notify = async (event, data) => {
      try {
        await onFrame(event, data);
      } catch (_) {
        throw streamError();
      }
    };

    const finishFrame = async () => {
      if (eventName === null && dataLines.length === 0) {
        frameChars = 0;
        return;
      }
      if (terminalSeen) throw streamError();
      if (eventName === null || dataLines.length === 0) throw streamError();
      const data = parseFrame(eventName, dataLines.join("\n"), runId, frameCount === 0);
      if (frameCount === 0) runId = data.run_id;
      frameCount += 1;
      if (eventName === "terminal") {
        terminal = data;
        terminalSeen = true;
      } else {
        await notify(eventName, data);
      }
      eventName = null;
      dataLines = [];
      frameChars = 0;
    };

    const line = async value => {
      if (value.startsWith(":")) return;
      if (terminalSeen) throw streamError();
      const colon = value.indexOf(":");
      if (colon < 0) throw streamError();
      const field = value.slice(0, colon);
      let fieldValue = value.slice(colon + 1);
      if (fieldValue.startsWith(" ")) fieldValue = fieldValue.slice(1);
      if (field === "event") {
        if (eventName !== null || !fieldValue) throw streamError();
        eventName = fieldValue;
      } else if (field === "data") {
        dataLines.push(fieldValue);
      } else {
        throw streamError();
      }
      frameChars += value.length;
      if (frameChars > MAX_FRAME_CHARS) throw streamError();
    };

    const text = async (value, final) => {
      if (value) lineBuffer += value;
      while (true) {
        let index = -1;
        for (let i = scanStart; i < lineBuffer.length; i += 1) {
          const char = lineBuffer[i];
          if (char === "\n" || char === "\r") {
            index = i;
            break;
          }
        }
        if (index < 0) {
          if (lineBuffer.length > MAX_LINE_CHARS) throw streamError();
          scanStart = lineBuffer.length;
          break;
        }
        if (index > MAX_LINE_CHARS) throw streamError();
        const char = lineBuffer[index];
        if (char === "\r" && index + 1 === lineBuffer.length && !final) break;
        const end = char === "\r" && lineBuffer[index + 1] === "\n" ? index + 2 : index + 1;
        const current = lineBuffer.slice(0, index);
        lineBuffer = lineBuffer.slice(end);
        scanStart = 0;
        if (current.length === 0) await finishFrame();
        else await line(current);
      }
      if (final && lineBuffer.length !== 0) throw streamError();
    };

    try {
      while (true) {
        let item;
        try {
          item = await reader.read();
        } catch (_) {
          throw streamError();
        }
        if (!isObject(item) || typeof item.done !== "boolean") throw streamError();
        if (item.done) break;
        const bytes = bytesFrom(item.value);
        if (!bytes) throw streamError();
        totalBytes += bytes.byteLength;
        if (totalBytes > MAX_STREAM_BYTES) throw streamError();
        let decoded;
        try {
          decoded = decoder.decode(bytes, {stream: true});
        } catch (_) {
          throw streamError();
        }
        await text(decoded, false);
      }
      let tail;
      try {
        tail = decoder.decode();
      } catch (_) {
        throw streamError();
      }
      await text(tail, true);
      if (terminal === null || frameCount === 0) throw streamError();
      await notify("terminal", terminal);
      return terminal;
    } catch (_) {
      try { if (typeof reader.cancel === "function") await reader.cancel(); } catch (_) {}
      throw streamError();
    } finally {
      try { if (typeof reader.releaseLock === "function") reader.releaseLock(); } catch (_) {}
    }
  }

  function pointSnapshot(value) {
    if (!isObject(value) || typeof value.task !== "string" || !value.task.trim() ||
        typeof value.slot !== "string" || !value.slot.trim() ||
        typeof value.version !== "string" || !value.version.trim() ||
        typeof value.source !== "string") return null;
    if (!Number.isSafeInteger(value.start) || !Number.isSafeInteger(value.end) ||
        value.start < 0 || value.end <= value.start) return null;
    let length;
    try {
      length = Array.from(value.source).length;
    } catch (_) {
      return null;
    }
    if (value.end > length) return null;
    return {
      task: value.task,
      slot: value.slot,
      version: value.version,
      start: value.start,
      end: value.end,
      source: value.source
    };
  }

  function samePoint(left, right) {
    return left.task === right.task && left.slot === right.slot &&
      left.version === right.version && left.start === right.start &&
      left.end === right.end && left.source === right.source;
  }

  function lockReason(ticket, current, record) {
    try {
      const t = pointSnapshot(ticket);
      const c = pointSnapshot(current);
      if (!t || !c) return LOCK_MESSAGES.invalid;
      if (t.task !== c.task) return LOCK_MESSAGES.task;
      if (t.slot !== c.slot) return LOCK_MESSAGES.slot;
      if (t.version !== c.version) return LOCK_MESSAGES.version;
      if (t.start !== c.start || t.end !== c.end) return LOCK_MESSAGES.range;
      if (t.source !== c.source) return LOCK_MESSAGES.source;

      if (!isObject(record) || !isObject(record.meta) || !isObject(record.snapshot) ||
          !isObject(record.candidate) || !isObject(record.gates)) return LOCK_MESSAGES.invalid;
      if (record.meta.state !== "completed") return LOCK_MESSAGES.state;
      if (record.meta.conflict !== false) return LOCK_MESSAGES.conflict;
      if (typeof record.meta.run_id !== "string" || !record.meta.run_id.trim()) {
        return LOCK_MESSAGES.run;
      }

      const snapshot = pointSnapshot(record.snapshot);
      if (!snapshot || !samePoint(snapshot, t) || !samePoint(snapshot, c)) {
        return LOCK_MESSAGES.snapshot;
      }
      if (record.candidate.draft !== false) return LOCK_MESSAGES.draft;
      if (typeof record.candidate.text !== "string" || !record.candidate.text.trim()) {
        return LOCK_MESSAGES.empty;
      }

      const gates = [record.gates.status, record.gates.upstream?.status, record.gates.personal?.status];
      if (gates.some(status => typeof status !== "string" || !status)) {
        return LOCK_MESSAGES.gatesMissing;
      }
      if (gates.some(status => !GATE_STATES.has(status))) return LOCK_MESSAGES.gatesBlocked;
      for (const layer of [record.gates.upstream,record.gates.personal]) {
        if (layer.conflict === true || layer.findings?.some(row => row.severity === "block")) return LOCK_MESSAGES.gatesBlocked;
      }
      return "";
    } catch (_) {
      return LOCK_MESSAGES.invalid;
    }
  }

  function replaceRange(ticket, current, record, confirmed) {
    if (confirmed !== true) throw new Error(FILL_ERROR_MESSAGE);
    if (lockReason(ticket, current, record)) throw new Error(FILL_ERROR_MESSAGE);
    try {
      const source = current.source;
      const replacement = record.candidate.text;
      const codePoints = Array.from(source);
      return codePoints.slice(0, current.start).concat(
        Array.from(replacement),
        codePoints.slice(current.end)
      ).join("");
    } catch (_) {
      throw new Error(FILL_ERROR_MESSAGE);
    }
  }

  globalThis.PaperReview = Object.freeze({readStream, lockReason, replaceRange});
})();
