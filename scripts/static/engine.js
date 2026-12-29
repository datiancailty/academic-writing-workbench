(() => {
  "use strict";
  const languages = ["zh", "en"];
  const presets = ["general", "journal", "thesis", "review"];
  const switches = ["W1", "W2", "W3", "W4"];
  const ids = [2, 3, 5, 3, 8, 7, 5, 4, 3, 3].flatMap((n, ch) =>
    Array.from({length: n}, (_, i) => (ch + 1) + "." + (i + 1)));

  function freeze(value) {
    if (value && typeof value === "object" && !Object.isFrozen(value)) {
      Object.values(value).forEach(freeze);
      Object.freeze(value);
    }
    return value;
  }

  function fields(template) {
    const result = [];
    for (const line of template.split("\n")) {
      for (const hit of line.matchAll(/\{\{([^}]+)\}\}/g)) {
        const hint = hit[1].trim();
        let label = line.slice(0, hit.index).trim().replace(/[:：]\s*$/, "").trim();
        if (!label || label.length > 36) label = hint;
        const multiline = /材料|草稿|正文|段落|文本|审稿|记录|数据|原文|notes|draft|text|materials|comments|excerpt/i.test(label + " " + hint);
        const [token] = hit;
        result.push({key: "f" + result.length, token, label, hint, multiline});
      }
    }
    return result;
  }

  function positions(template) {
    const out = new Map();
    const counts = new Map();
    let ordinal = 0;
    for (const m of template.matchAll(/\{\{[^}\n]+\}\}/g)) {
      const occurrence = (counts.get(m[0]) || 0) + 1;
      counts.set(m[0], occurrence);
      out.set("f" + ordinal++, {start: m.index, end: m.index + m[0].length, occurrence});
    }
    let begin = 0;
    template.split("\n\n").forEach((block, i) => {
      const p = "p" + (i + 1);
      out.set(p, {start: begin, end: begin + block.length});
      let offset = begin;
      block.split("\n").forEach((line, j) => {
        if (j) out.set(p + "." + j, {start: offset, end: offset + line.length});
        offset += line.length + 1;
      });
      begin += block.length + 2;
    });
    return out;
  }

  async function hash(value) {
    const text = typeof value === "string" ? value : JSON.stringify(value);
    const data = new TextEncoder().encode(text);
    const digest = await globalThis.crypto.subtle.digest("SHA-256", data);
    return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  }

  function one(rows, id) {
    const matches = rows.filter(row => row.id === id);
    return matches.length === 1 ? matches[0] : null;
  }

  function select(data, s) {
    if (!languages.includes(s.lang)) throw new RangeError("language");
    const ds = data[s.lang];
    const task = one(ds.tasks, s.selectedId);
    const preset = one(ds.presets, s.preset);
    if (!task || !preset) throw new RangeError("selection");
    return {ds, task, preset};
  }

  function marker(lang) { return lang === "zh" ? "我的材料：" : "My materials:"; }

  async function audit(data, pack) {
    const issues = [];
    const anchors = pack.anchors;
    const validations = [];
    let fragments = 0;
    const fault = (code, lang = "*", id = "*", preset = "*") => {
      issues.push({lang, id, preset, code});
    };
    if (!globalThis.crypto?.subtle) {
      fault("digest-unavailable");
      return {issues, fragments};
    }
    function check(actual, expected, ...context) {
      validations.push(hash(actual).then(value => {
        if (value !== expected) fault(...context);
      }));
    }
    if (anchors.version !== 1) fault("schema");
    if (data.license !== anchors.license) fault("license");
    for (const name of ["extractPlaceholders", "updatePreview", "loadSample", "insertImportedText"]) {
      if (!data.logic[name] || data.logic[name] !== anchors.logic[name]) fault("logic." + name);
    }
    for (const name of ["engineering", "styles", "options", "additions"]) {
      check(pack[name], anchors.shared[name], "rules." + name, "*", name === "additions" ? "additions" : "*");
    }
    for (const lang of languages) {
      const ds = data[lang];
      const baseline = anchors.languages[lang];
      check(ds.extra, baseline.extra, "extra", lang);
      check(ds.directTasks, baseline.directTasks, "direct-list", lang, "new");
      check(ds.direct, baseline.direct, "direct", lang);
      check([ds.rawPh, ds.emptyFallback], baseline.labels, "raw-labels", lang);
      if (new Set(ds.directTasks).size !== ds.directTasks.length || ds.directTasks.some(id => !ids.includes(id))) {
        fault("direct-set", lang);
      }
      if (ds.tasks.some(t => !ids.includes(t.id))) fault("unknown-task", lang, "new");
      if (ds.presets.some(p => !presets.includes(p.id))) fault("unknown-preset", lang, "new");
      if (Object.keys(ds.stages).some(k => !baseline.stages[k])) fault("unknown-stage", lang, "new");
      for (const preset of presets) {
        const p = one(ds.presets, preset);
        if (!p) fault("preset-id", lang, "*", preset);
        else check(p, baseline.presets[preset], "preset", lang, "*", preset);
      }
      for (const id of ids) {
        const fail = code => fault(code, lang, id);
        const t = one(ds.tasks, id);
        const spec = pack.tasks[id];
        const snap = baseline.tasks[id];
        if (!t || !spec || !snap) { fail("task-id"); continue; }
        if (typeof t.template !== "string") { fail("template-type"); continue; }
        if (spec.stage !== t.stage || snap.stage !== t.stage || id.split(".")[0] !== t.stage) fail("stage-id");
        if (ds.directTasks.includes(id) !== snap.direct) fail("direct-membership");
        const stage = baseline.stages[snap.stage];
        if (!stage || !Object.hasOwn(ds.stages, snap.stage) || !Object.hasOwn(ds.samples, snap.stage)) {
          fail("stage-or-example");
        } else {
          check([ds.stages[snap.stage], ds.short[snap.stage]], stage.heading, "stage-heading", lang, id);
          check(ds.samples[snap.stage], stage.sample, "example", lang, id);
        }
        check([t.title, t.stageLabel], snap.label, "task-label", lang, id);
        check(t.template, snap.template, "template", lang, id);
        check(spec, snap.instructions, "instructions", lang, id);
        const places = positions(t.template);
        const boundary = t.template.indexOf(marker(lang));
        if (boundary < 0) fail("materials-marker");
        const all = Object.entries(snap.positions);
        if (all.filter(([key]) => key[0] === "f").length !== fields(t.template).length) fail("field-count");
        for (const [key, expected] of all) {
          const place = places.get(key);
          if (!place) { fail(key + ".missing"); continue; }
          fragments++;
          const {start, end, occurrence} = place;
          const left = Array.from(t.template.slice(0, start)).slice(-48).join("");
          const right = Array.from(t.template.slice(end)).slice(0, 48).join("");
          check(t.template.slice(start, end), expected.sha256, key + ".fragment", lang, id);
          check(left + "␟" + right, expected.context, key + ".context", lang, id);
          if (occurrence !== expected.occurrence) fail(key + ".ordinal");
        }
        if (!Array.isArray(spec.edits) || !spec.edits.length) { fail("missing-edits"); continue; }
        for (const edit of [...spec.edits, {at: spec.at, styleAnchor: true}]) {
          const zone = places.get(edit.at);
          if (!zone || !snap.positions[edit.at] || zone.end > boundary) { fail("target-zone"); continue; }
          if (edit.styleAnchor) continue;
          if (edit.occurrence !== zone.occurrence) fail("field-ordinal");
          const text = (edit.ref ? pack.engineering[edit.ref] : edit)?.[lang];
          if (typeof text !== "string" || !text.trim() || text.includes("{{") || text.includes(marker(lang))) fail("instruction");
          if (edit.op && edit.op !== "prepend" && (edit.op !== "replace" || !spec.modes?.includes(edit.when) ||
              t.template.slice(zone.start, zone.end).includes("{{"))) fail("replacement");
        }
        for (const code of switches) {
          const variant = spec.options[code];
          if (variant && !pack.options[code]?.[variant]?.[lang]) fail("option." + code);
        }
        if (spec.style && !presets.slice(1).every(p => pack.styles[spec.style]?.[p]?.[lang])) fail("style-id");
      }
    }
    await Promise.all(validations);
    issues.sort((a, b) => JSON.stringify(a).localeCompare(JSON.stringify(b)));
    return {issues, fragments};
  }

  function selectedOptions(spec, requested) {
    return switches.filter(code => spec.options[code] && requested?.[code] === true);
  }

  function fuse(task, spec, s, pack) {
    const zones = positions(task.template);
    const byPlace = new Map();
    const variant = spec.modes?.includes(s.variant) ? s.variant : spec.modes?.[0];
    function add(at, text, operation = "append") {
      if (!byPlace.has(at)) byPlace.set(at, {at, before: [], pieces: []});
      const row = byPlace.get(at);
      if (operation === "replace") row.replacement = text;
      else if (operation === "prepend") row.before.push(text);
      else if (!row.pieces.includes(text)) row.pieces.push(text);
    }
    for (const edit of spec.edits) {
      if (edit.when && variant !== edit.when) continue;
      const words = edit.ref ? pack.engineering[edit.ref] : edit;
      add(edit.at, words[s.lang], edit.op);
    }
    if (spec.style && s.preset !== "general") add(spec.at, pack.styles[spec.style][s.preset][s.lang]);
    const active = selectedOptions(spec, s.options);
    if (active.length > 1) add(spec.at, pack.options.precedence[s.lang]);
    for (const code of active) {
      add(spec.at, pack.options[code][spec.options[code]][s.lang]);
      if (code === "W4" && spec.options.languageCheck) add(spec.at, pack.options.W4.language[s.lang]);
    }
    // All coordinates refer to the unfilled source, so later insertions come first.
    const rows = Array.from(byPlace.values()).sort((a, b) => zones.get(b.at).start - zones.get(a.at).start);
    let body = task.template;
    for (const row of rows) {
      const {start, end} = zones.get(row.at);
      const original = row.replacement ?? body.slice(start, end);
      const joiner = s.lang === "zh" ? "" : " ";
      const amended = [...row.before, original, ...row.pieces].join(joiner);
      body = body.slice(0, start) + amended + body.slice(end);
    }
    return body;
  }

  function fill(template, s, ds) {
    if (s.rawPasteMode) {
      const label = marker(s.lang);
      const pos = template.indexOf(label);
      const head = pos < 0 ? template : template.slice(0, pos + label.length);
      return head.replace(/\{\{([^}]+)\}\}/g, ds.emptyFallback) + "\n\n" + (s.rawPasteText.trim() || "{{" + ds.rawPh + "}}");
    }
    let i = 0;
    return template.split("\n").map(line => line.replace(/\{\{[^}]+\}\}/g, hit => {
      const value = s.fieldValues["f" + i++];
      return (value && value.trim()) || hit;
    })).join("\n");
  }

  function additional(pack, s) {
    const task = pack.additions[s.addition];
    const lang = s.lang;
    const intro = s.addition === "ADD-B" ? task.turn : task.input;
    const values = task.fields.map((row, i) => row[lang] + (lang === "zh" ? "：\n" : ":\n") +
      (s.additionValues?.["a" + i]?.trim() || "{{" + row[lang] + "}}"));
    return [intro[lang], task.review[lang], ...values].join("\n\n");
  }

  async function prepare(data, pack) {
    freeze(data);
    freeze(pack);
    const report = await audit(data, pack);
    freeze(report);
    const permits = (lang, id, preset) => ids.includes(id) && presets.includes(preset) &&
      !report.issues.some(item => (item.lang === "*" || item.lang === lang) &&
        (item.id === "*" || item.id === id) && (item.preset === "*" || item.preset === preset));
    const additionsOK = !report.issues.some(item => item.id === "additions" || item.code === "digest-unavailable");
    const isAdd = s => s.mode === "fusion" && additionsOK && ["ADD-B", "ADD-C"].includes(s.addition);
    function enabled(s) {
      if (s.mode !== "fusion" || isAdd(s) || !permits(s.lang, s.selectedId, s.preset)) return [];
      return switches.filter(code => Boolean(pack.tasks[s.selectedId].options[code]));
    }
    function render(s) {
      if (isAdd(s)) return additional(pack, s);
      const {task, preset, ds} = select(data, s);
      const use = s.mode === "fusion" && permits(s.lang, task.id, preset.id);
      const template = use ? fuse(task, pack.tasks[task.id], s, pack) : task.template;
      const parts = [];
      if (s.includeExtra) parts.push(ds.extra);
      if (preset.prefix) parts.push(preset.prefix);
      if (ds.directTasks.includes(task.id)) parts.push(ds.direct);
      parts.push(fill(template, s, ds));
      return parts.join("\n\n---\n\n");
    }
    function importTarget(s) {
      if (isAdd(s)) {
        const i = s.addition === "ADD-C" && s.targetIndex === 1 ? 1 : 0;
        return {key: "a" + i, label: pack.additions[s.addition].fields[i][s.lang]};
      }
      if (s.rawPasteMode) return {key: "raw", label: s.lang === "zh" ? "整段材料" : "Whole passage"};
      const entries = fields(select(data, s).task.template);
      return entries.find(f => f.multiline) || entries.at(-1);
    }
    return {report, permits, isAdd, enabled, render, importTarget, additionsOK};
  }
  globalThis.PaperEngine = Object.freeze({prepare, fields, select, switches: Object.freeze(switches)});
})();
