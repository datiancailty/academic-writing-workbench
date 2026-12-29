(() => {
  "use strict";
  function create(data, pack, engine, search) {
    const url = new URLSearchParams(search);
    const lang = url.get("lang") === "en" ? "en" : "zh";
    const ds = data[lang];
    const requested = url.get("task") ?? "6.3";
    const preset = url.get("preset") ?? "general";
    const draft = {fieldValues:{}, rawPasteText:"", rawPasteMode:false, additionValues:{}};
    const memory = new Map();
    const valid = (items, item) => items.filter(x => x.id === item).length === 1;
    const s = {
      lang, selectedId:requested, preset, mode:"native", addition:null, variant:null,
      options:{}, includeExtra:false, targetIndex:0, search:"", ...draft,
      diagOpen:url.has("state"), diagnostic:valid(ds.diagnostic, url.get("state")) ? url.get("state") : "draft",
      theme:["night","paper"].includes(url.get("theme")) ? url.get("theme") : "",
      chapters:url.get("chapters") === "sample", evidence:url.get("evidence") === "sample",
      takeover:url.get("takeover") === "1"
    };
    let revision = 0;
    const dataset = () => data[s.lang];
    const task = () => valid(dataset().tasks, s.selectedId) ? dataset().tasks.find(x => x.id === s.selectedId) : null;
    const isAddition = () => engine.isAdd(s);
    const canRender = () => isAddition() || Boolean(task() && valid(dataset().presets, s.preset));
    const canFuse = () => Boolean(task() && engine.permits(s.lang, s.selectedId, s.preset));
    const key = () => s.lang + "/" + (s.addition || s.selectedId);
    const modes = () => !isAddition() && s.mode === "fusion" && canFuse() ? pack.tasks[s.selectedId].modes || [] : [];

    function route(changes) {
      memory.set(key(), {fieldValues:s.fieldValues, rawPasteText:s.rawPasteText,
        rawPasteMode:s.rawPasteMode, additionValues:s.additionValues});
      Object.assign(s, changes);
      Object.assign(s, memory.get(key()) || {fieldValues:{},rawPasteMode:false,rawPasteText:"",additionValues:{}});
      s.options = {};
      s.variant = modes()[0] || null;
      s.targetIndex = 0;
      if (s.addition) s.includeExtra = false;
      revision++;
    }

    function chooseTask(id) {
      if (!valid(dataset().tasks, id)) throw new RangeError("task");
      route({selectedId:id, addition:null, search:""});
    }
    function chooseMode(mode) {
      if (!["fusion","native"].includes(mode)) throw new RangeError("mode");
      route({mode, addition:null});
    }
    function chooseAddition(id) {
      if (!engine.additionsOK || !["ADD-B","ADD-C"].includes(id)) throw new RangeError("addition");
      route({mode:"fusion", addition:id, search:""});
    }
    function choosePreset(id) {
      if (!valid(dataset().presets, id) || isAddition()) throw new RangeError("preset");
      s.preset = id;
      if (!canFuse()) { s.options = {}; s.variant = null; }
      else if (!s.variant) s.variant = modes()[0] || null;
      revision++;
    }
    function changeOption(code, checked) {
      if (engine.enabled(s).includes(code)) s.options[code] = checked === true;
      else delete s.options[code];
      revision++;
    }
    function setExtra(value) {
      if (!isAddition()) s.includeExtra = Boolean(value);
      revision++;
    }
    function chooseVariant(variant) {
      if (!modes().includes(variant)) throw new RangeError("variant");
      s.variant = variant;
      revision++;
    }
    function changeLanguage() {
      route({lang:s.lang === "zh" ? "en" : "zh", search:""});
    }
    function setRaw(value) {
      if (!isAddition()) s.rawPasteMode = Boolean(value);
      revision++;
    }
    function input(field, text) {
      if (isAddition()) s.additionValues[field] = text;
      else if (field === "raw") s.rawPasteText = text;
      else s.fieldValues[field] = text;
      revision++;
    }
    function getValue(field) {
      if (isAddition()) return s.additionValues[field] || "";
      return field === "raw" ? s.rawPasteText : s.fieldValues[field] || "";
    }
    function fieldList() {
      if (isAddition()) return pack.additions[s.addition].fields.map((f,i) =>
        ({key:"a" + i, label:f[s.lang], hint:"", multiline:true}));
      if (!task()) return [];
      if (s.rawPasteMode) return [{key:"raw", label:s.lang === "zh" ? "草稿或材料" : "Draft or materials",
        hint:dataset().rawPh, multiline:true}];
      return PaperEngine.fields(task().template);
    }
    function sample() {
      const zh = s.lang === "zh";
      if (isAddition()) {
        const old = zh ? "在相同条件下，甲组的平均用时为 12 秒，乙组为 10 秒。" :
          "Under matched conditions, mean times were 12 seconds in A and 10 seconds in B.";
        const revised = zh ? "两组条件相同。甲、乙两组的平均用时分别为 12 秒和 10 秒。" :
          "Conditions were matched. Groups A and B averaged 12 and 10 seconds, respectively.";
        s.additionValues = {a0:old, a1:s.addition === "ADD-C" ? revised : ""};
      } else {
        const text = dataset().samples[task().stage];
        if (s.rawPasteMode) s.rawPasteText = text;
        else {
          const rows = fieldList();
          rows.forEach((field,i) => {
            s.fieldValues[field.key] = field.multiline || i === rows.length - 1 ? text :
              (zh ? "中文学术论文（示例）" : "Academic manuscript (sample)");
          });
        }
      }
      revision++;
    }
    function clear() {
      s.fieldValues = {};
      s.rawPasteText = "";
      s.additionValues = {};
      revision++;
    }
    function beginImport() {
      const target = engine.importTarget(s);
      return {revision, key:target.key, label:target.label};
    }
    function finishImport(ticket, text) {
      if (revision !== ticket.revision || engine.importTarget(s).key !== ticket.key) return false;
      input(ticket.key, text.replace(/\r\n?/g, "\n"));
      return true;
    }
    function query() {
      const params = new URLSearchParams();
      params.set("lang", s.lang);
      if (task()) params.set("task", s.selectedId);
      if (valid(dataset().presets, s.preset) && s.preset !== "general") params.set("preset", s.preset);
      if (s.diagOpen) params.set("state", s.diagnostic);
      if (s.theme) params.set("theme", s.theme);
      if (s.chapters && task()?.stage === "5") params.set("chapters","sample");
      if (s.evidence && ["6.2","7.4"].includes(s.selectedId)) params.set("evidence","sample");
      if (s.takeover) params.set("takeover","1");
      return "?" + params.toString();
    }
    function matches() {
      const query = s.search.trim().toLowerCase();
      return dataset().tasks.filter(t => !query || (t.id + " " + t.title + " " + t.template).toLowerCase().includes(query));
    }
    return {s, dataset, task, modes, isAddition, canRender, canFuse, chooseTask, chooseMode, chooseAddition,
      choosePreset, changeOption, chooseVariant, changeLanguage, setRaw, input, getValue, fieldList,
      sample, clear, beginImport, finishImport, query, matches, setExtra, revision:() => revision};
  }
  globalThis.PaperModel = Object.freeze({create});
})();
