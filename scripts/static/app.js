(async () => {
  "use strict";
  const el = id => document.getElementById(id);
  const {data, pack, reviewSlots} = JSON.parse(el("catalog").textContent);
  const engine = await PaperEngine.prepare(data, pack);
  const model = PaperModel.create(data, pack, engine, location.search);
  const {s} = model;
  const say = (zh,en) => s.lang === "zh" ? zh : en;
  const node = (tag, text, cls) => {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (cls) item.className = cls;
    return item;
  };
  const tell = (id, message = "", problem = false) => {
    el(id).textContent = message;
    el(id).classList.toggle("problem", problem);
  };
  const btn = (text, action, selected) => {
    const b = node("button",text);
    b.type = "button";
    b.onclick = action;
    if (selected !== undefined) b.setAttribute("aria-pressed", String(selected));
    return b;
  };
  const selectItem = (select, text, value, active) => {
    const option = node("option",text);
    option.value = value;
    option.selected = active;
    select.append(option);
  };
  const variantLabels = {
    compare:["原稿对照","With comparisons"], clean:["只要净稿","Clean copy"], dual:["结构双稿","Two structures"],
    reviewer:["审稿建议","Review advice"], diagnosis:["纯诊断","Diagnosis only"]
  };
  const expanded = new Set(model.task() ? [model.task().stage] : []);
  let pendingImport = null;
  let urlWarning = false;
  function syncLocation() {
    if (!model.canRender() || model.isAddition()) return;
    const query = model.query();
    if (location.search === query) return;
    try {
      history.replaceState(null,"",query);
      urlWarning = false;
    } catch (e) {
      if (e.name !== "SecurityError") throw e;
      urlWarning = true;
    }
  }

  function menu(open) {
    el("rail").classList.toggle("open",open);
    el("menu").setAttribute("aria-expanded",String(open));
  }

  function choose(id) {
    model.chooseTask(id);
    expanded.add(model.task().stage);
    menu(false);
    render();
  }

  function nav() {
    const matches = model.matches();
    const ds = model.dataset();
    const list = el("navigation");
    list.replaceChildren();
    el("resultCount").textContent = matches.length + " / " + ds.tasks.length;
    for (const stage of Object.keys(ds.stages)) {
      const rows = matches.filter(task => task.stage === stage);
      if (!rows.length) continue;
      const group = node("details");
      const active = !model.isAddition() && model.task()?.stage === stage;
      if (active) group.className = "current";
      group.open = Boolean(s.search.trim()) || expanded.has(stage);
      group.ontoggle = () => {
        if (s.search.trim() || !group.isConnected) return;
        if (group.open) expanded.add(stage);
        else expanded.delete(stage);
      };
      const heading = node("summary");
      heading.append(node("span",stage.padStart(2,"0"),"chapter-number"),
        node("span",ds.short[stage]), node("span",String(rows.length),"chapter-count"));
      group.append(heading);
      rows.forEach(t => {
        const item = btn("",() => choose(t.id));
        item.append(node("span",t.id,"task-no"),node("span",t.title));
        if (active && s.selectedId === t.id) item.setAttribute("aria-current","true");
        group.append(item);
      });
      list.append(group);
    }
    if (!matches.length) list.append(node("p",say("没有匹配的任务","No matching tasks"),"quiet"));
    const extra = el("additionLinks");
    extra.replaceChildren();
    for (const [id,item] of Object.entries(pack.additions)) {
      const link = btn("", () => {
        model.chooseAddition(id);
        menu(false);
        render();
      });
      link.disabled = !engine.additionsOK;
      if (s.addition === id) link.setAttribute("aria-current","true");
      link.append(node("span",id,"task-no"),node("span",item.title[s.lang]));
      extra.append(link);
    }
  }

  function chrome() {
    document.documentElement.lang = say("zh-CN","en");
    const labels = {
      brandName:["论文写作工作台","Writing Workbench"],
      menu:["目录","Index"], locate:["写作阶段","Stage"], language:["EN","中文"],
      navTitle:["任务目录","Tasks"], additionTitle:["独立任务","Separate tasks"],
      presetTitle:["文体","Paper type"], variantTitle:["输出方式","Deliverable"],
      switchTitle:["个人选项","Personal options"], formTitle:["写作材料","Materials"],
      rawLabel:["整段粘贴","Whole passage"],extraLabel:["附带 14 条防幻觉规则","Include 14 safeguards"],
      sample:["填入示例","Sample"],clear:["清空输入","Clear inputs"], importFile:["选择单个文件","Import one file"],
      previewTitle:["提示词预览","Prompt preview"],copy:["复制提示词","Copy prompt"],
      selectAll:["全选文本","Select text"],footnote:["复制内容与上方纯文本一致","Copies the exact text above"],
      privacy:["离线材料仅在本页内存中保留。私密原稿请在受信任的本机页面离线处理，勿授权外发。","Offline material stays in page memory. Keep private drafts on a trusted local page and do not send them to an engine."]
    };
    for (const [id, words] of Object.entries(labels)) el(id).textContent = say(...words);
    el("search").value = s.search;
    el("search").placeholder = say("搜索任务或关键词","Search tasks or keywords");
    el("search").setAttribute("aria-label",el("search").placeholder);
    el("locate").setAttribute("aria-expanded",String(s.diagOpen));
    el("diagnosis").hidden = !s.diagOpen;
    el("importFile").title = say("TXT、MD、CSV 统计摘要、DOCX 正文、PDF 可提取文字","TXT, MD, CSV summary, DOCX body, extractable PDF text");
    el("modes").setAttribute("aria-label",say("提示词模式","Prompt mode"));
    el("presets").setAttribute("aria-label",el("presetTitle").textContent);
    el("variants").setAttribute("aria-label",el("variantTitle").textContent);
    el("importSelect").setAttribute("aria-label",say("导入目标","Import destination"));
    el("navigation").setAttribute("aria-label",el("navTitle").textContent);
    el("preview").setAttribute("aria-label",el("previewTitle").textContent);
    if (urlWarning) el("privacy").textContent += say(" 当前浏览器限制了地址栏同步。"," The browser blocked address updates.");
  }

  function diagnostics() {
    const panel = el("diagnosis");
    panel.replaceChildren();
    if (s.diagOpen) {
      const choices = node("select");
      choices.setAttribute("aria-label",el("locate").textContent);
      const ds = model.dataset();
      for (const row of ds.diagnostic) selectItem(choices,row.label,row.id,row.id === s.diagnostic);
      choices.onchange = () => { s.diagnostic = choices.value; syncLocation(); diagnostics(); };
      const focus = ds.diagnostic.find(x => x.id === s.diagnostic);
      const tips = node("ul");
      focus.tips.forEach(t => tips.append(node("li",t)));
      panel.append(choices,node("p",focus.summary),tips);
      for (const id of focus.recommended) {
        const target = ds.tasks.find(t => t.id === id);
        if (target) panel.append(btn(id + " " + target.title, () => {s.diagOpen = false; choose(id);}));
      }
    }
    const demo = el("demo");
    demo.replaceChildren();
    if (!model.isAddition() && s.chapters && model.task()?.stage === "5") {
      demo.append(node("strong",say("章节示例 · 只读","Chapter sample · read only")));
      const labels = {paused:["进行中","In progress"], finished:["已完成","Completed"], changed:["有变更","Changed"]};
      for (const [name, rows] of Object.entries(data.demos.chapters)) {
        const block = node("details");
        block.append(node("summary",say(...labels[name])));
        for (const row of rows) block.append(node("p",row.title + " · " + row.status));
        demo.append(block);
      }
    }
    if (!model.isAddition() && s.evidence && ["6.2","7.4"].includes(s.selectedId)) {
      demo.append(node("strong",say("证据示例 · 只读","Evidence sample · read only")));
      for (const item of data.demos.evidence) {
        const part = node("details");
        part.append(node("summary",item.section + " · " + item.sentence),node("p",item.reason));
        demo.append(part);
      }
    }
    if (s.takeover) {
      demo.append(node("p",say("接续已有稿件时，先选任务，再将单个文件导入下方标明的槽位。本页不拆章，也不执行自动改稿。",
        "To continue a draft, select a task and import one file into the indicated field. This page does not split chapters or revise the file.")));
    }
    if (demo.childElementCount) demo.append(btn(say("收起示例与提示","Dismiss"), () => {
      s.chapters = false; s.evidence = false; s.takeover = false; syncLocation(); diagnostics();
    }));
    demo.hidden = !demo.childElementCount;
  }

  function options() {
    const add = model.isAddition();
    const spec = pack.tasks[s.selectedId];
    const native = s.mode === "native";
    const allowed = engine.enabled(s);
    el("modes").replaceChildren(...["native","fusion"].map((mode,i) => {
      const label = i ? say("融合","Fusion") : say("原生","Native");
      const control = btn(label,() => {
        if (mode !== s.mode || add) { model.chooseMode(mode); render(); }
      },!add && s.mode === mode);
      control.title = i ? say("应用已校验的任务补丁","Apply verified task edits") :
        say("关闭全部个人规则并返回原生任务","Disable all personal layers and return to the native task");
      return control;
    }));
    el("layers").hidden = add;
    el("entryOptions").hidden = add;
    el("presets").replaceChildren(...model.dataset().presets.map(p => btn(p.label,
      () => {model.choosePreset(p.id); render();},s.preset === p.id)));
    const variants = model.modes();
    el("variantRow").hidden = !variants.length;
    el("variants").replaceChildren(...variants.map(name => btn(say(...variantLabels[name]), () => {
      model.chooseVariant(name); options(); preview();
    },s.variant === name)));
    el("switchNote").textContent = native ? say("原生模式已关闭全部个人层","All personal layers are off") :
      allowed.length ? say("默认关闭，仅可选当前任务适用项","Off by default. Only applicable choices are available.") :
      say("当前任务不启用个人选项","Personal options unavailable for this task");
    const flags = el("switches");
    flags.replaceChildren();
    for (const code of PaperEngine.switches) {
      const control = node("input");
      control.type = "checkbox";
      control.id = "option-" + code;
      control.disabled = !allowed.includes(code);
      control.checked = !control.disabled && s.options[code] === true;
      control.onchange = () => {model.changeOption(code,control.checked); preview();};
      const label = node("label");
      label.htmlFor = control.id;
      label.title = control.disabled ? el("switchNote").textContent : pack.options[code][spec.options[code]][s.lang];
      label.append(control,node("code",code),node("span",pack.options[code].label[s.lang]));
      flags.append(label);
    }
    el("extra").checked = !add && s.includeExtra;
    el("raw").checked = !add && s.rawPasteMode;
    const warn = el("drift");
    warn.hidden = add || (model.canRender() && model.canFuse());
    if (!warn.hidden) warn.textContent = !model.canRender() ?
      say("所选任务或文体不可用。请从目录和文体栏重新选择。","This task or preset is unavailable. Select an available task and preset.") :
      say("模板校验不符，已停用此项融合补丁。仍可复制当前任务的原生提示词。",
          "The template does not match. Fusion is off for this selection. Its native prompt can still be copied.");
  }

  function destination() {
    const selector = el("importSelect");
    selector.hidden = s.addition !== "ADD-C";
    selector.replaceChildren();
    if (!selector.hidden) model.fieldList().forEach((f,i) => selectItem(selector,f.label,String(i),s.targetIndex === i));
    if (!model.canRender()) { el("destination").textContent = ""; return; }
    const target = engine.importTarget(s);
    const replace = Boolean(model.getValue(target.key));
    el("destination").textContent = (replace ? say("将替换 ","Replaces ") : say("将写入 ","Writes to ")) +
      target.key + " · " + target.label;
  }

  function form() {
    const list = el("fields");
    list.replaceChildren();
    const entries = model.fieldList();
    for (const f of entries) {
      const row = node("div",undefined,"field");
      const value = model.getValue(f.key);
      const long = f.multiline || entries.length === 1 || /[\r\n]/.test(value);
      const input = node(long ? "textarea" : "input");
      input.id = "field-" + f.key;
      input.autocomplete = "off";
      input.spellcheck = false;
      if (entries.length === 1) input.className = "single";
      if (!long) input.type = "text";
      input.value = value;
      input.placeholder = f.hint && !f.hint.endsWith("…") ? f.hint + "…" : f.hint;
      input.oninput = () => {model.input(f.key,input.value); tell("inputStatus"); destination(); preview();};
      const label = node("label");
      label.htmlFor = input.id;
      label.append(node("span",f.key,"task-no"),node("span",f.label));
      row.append(label,input);
      list.append(row);
    }
    for (const id of ["importFile","sample","clear","extra","raw"]) el(id).disabled = !model.canRender();
    destination();
  }

  let online;
  function preview() {
    tell("copyStatus");
    const ready = model.canRender();
    const text = ready ? engine.render(s) : "";
    el("preview").textContent = text;
    el("copy").disabled = !ready;
    el("selectAll").disabled = !ready;
    el("stamp").textContent = Array.from(text).length + say(" 字符"," characters") + " · " +
      (model.isAddition() ? s.addition : s.mode === "fusion" && model.canFuse() ? say("融合","Fusion") : say("原生","Native"));
    online?.changed();
  }

  function render() {
    syncLocation();
    chrome();
    nav();
    diagnostics();
    const t = model.task();
    const add = model.isAddition();
    const chapter = add ? s.addition : (t ? t.stageLabel + "  /  " + t.id : say("任务不可用","Task unavailable"));
    const title = add ? pack.additions[s.addition].title[s.lang] : (t?.title || say("请选择任务","Select a task"));
    el("chapter").textContent = chapter;
    el("heading").textContent = title;
    document.title = title + " · " + el("brandName").textContent;
    tell("inputStatus");
    options();
    form();
    preview();
  }

  function selectPreview() {
    const area = el("preview");
    area.focus();
    const range = document.createRange();
    range.selectNodeContents(area);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    tell("copyStatus",say("已选中纯文本，请按 ⌘C 或 Ctrl+C 复制。","Text selected. Press ⌘C or Ctrl+C to copy."));
  }
  el("copy").onclick = async () => {
    const text = el("preview").textContent;
    if (!navigator.clipboard?.writeText) { selectPreview(); return; }
    try {
      await navigator.clipboard.writeText(text);
      if (el("preview").textContent === text) tell("copyStatus",say("已复制当前提示词。","Prompt copied."));
    } catch {
      if (el("preview").textContent === text) selectPreview();
    }
  };
  el("selectAll").onclick = selectPreview;
  el("importSelect").onchange = e => {s.targetIndex = Number(e.target.value); destination(); online?.changed();};
  el("importFile").onclick = () => {
    pendingImport = model.beginImport();
    el("file").value = "";
    el("file").click();
  };
  el("file").onchange = async event => {
    const ticket = pendingImport;
    const files = event.target.files;
    if (!ticket || !files?.length) return;
    if (files.length !== 1) {tell("inputStatus",say("请只选一个文件。","Choose one file."),true); return;}
    tell("inputStatus",say("正在本地读取…","Reading locally…"));
    try {
      const result = await PaperImport.ingest(files[0],s.lang);
      if (ticket !== pendingImport || !model.finishImport(ticket,result.text)) {
        tell("inputStatus",say("目标或输入已变化，文件未写入。","Destination or input changed. No data was inserted."),true);
        return;
      }
      form();
      preview();
      const detail = result.kind === "csv" ? say("（CSV 统计摘要）"," (CSV summary)") : "";
      tell("inputStatus",say("已写入 ","Imported into ") + ticket.key + " · " + ticket.label + detail + " " + result.warning);
    } catch (error) {
      tell("inputStatus",say("导入失败。","Import failed. ") + error.message,true);
    }
  };
  el("search").oninput = e => {s.search = e.target.value; nav();};
  el("language").onclick = () => {model.changeLanguage(); render();};
  el("raw").onchange = e => {model.setRaw(e.target.checked); render();};
  el("extra").onchange = e => {model.setExtra(e.target.checked); preview();};
  el("clear").onclick = () => {model.clear(); online?.clearLocal(); render(); tell("inputStatus",say("已清空当前任务的两种输入。","Both input forms for this task were cleared."));};
  el("sample").onclick = () => {model.sample(); render(); tell("inputStatus",say("已填入示例，数据仅供演示。","Sample inserted for illustration only."));};
  el("locate").onclick = () => {s.diagOpen = !s.diagOpen; render();};
  el("menu").onclick = () => menu(!el("rail").classList.contains("open"));
  document.addEventListener("keydown",event => {
    if (event.key === "Escape") {
      menu(false);
      if (s.diagOpen) {s.diagOpen = false; render();}
    }
    const typing = ["INPUT","TEXTAREA","SELECT"].includes(document.activeElement?.tagName);
    if ((!typing && event.key === "/") || ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k")) {
      event.preventDefault();
      menu(true);
      el("search").focus();
      el("search").select();
    }
  });
  render();
  try {
    online = PaperOnline.mount({el, node, btn, tell, say, selectItem, render, engine, model, reviewSlots});
    online.changed();
  } catch {
    tell("localStatus",say("联机组件不可用，仍可离线复制。","Local review is unavailable. Offline copying still works."),true);
  }
})().catch(() => {
  document.getElementById("heading").textContent = "工作台载入失败，请核对本地构建。 / Verify the local build.";
  document.getElementById("copy").disabled = true;
});
