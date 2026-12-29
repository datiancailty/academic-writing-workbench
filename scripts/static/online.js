(() => {
  "use strict";
  const words = {
    pairTitle:["本机配对","Pair with this computer"], portLabel:["回环端口","Loopback port"],
    codeLabel:["终端配对码","Terminal pairing code"], pairSubmit:["配对并连接","Pair and connect"],
    pairInfo:["只在受信任的页面配对。浏览器可能询问本地网络访问权限。拒绝后仍可离线复制。",
      "Pair only on a trusted page. Your browser may ask for local network access. You can decline and keep copying offline."],
    historyOpen:["运行历史","History"],localTitle:["本机审阅","Local review"],
    jumpReview:["查看审阅 ↓","View review ↓"],engineCopy:["仅复制提示词","Copy only"],
    slotLabel:["审阅槽位","Manuscript field"],useSelection:["采用选区","Use selection"],useWhole:["整槽","Whole field"],
    optionalTitle:["核查依据与附加检查","Evidence and optional checks"],
    termLabel:["正式术语（每行一个，须同时见于两稿）","Formal terms in both versions, one per line"],
    idsLabel:["已核文献编号（每行一个）","Verified reference IDs, one per line"],
    reviewLabel:["本范围属于文献综述","This is a literature review"],
    numbersLabel:["对照两稿的数值与样本线索","Compare numbers and sample sizes"],
    doctorLabel:["诊断本次提供的材料","Diagnose the supplied material"],
    manualTitle:["另贴同范围候选稿做本地检查","Check another revision of the same passage"],
    manualHint:["留空时检查当前原文。手工检查不调用引擎，也不写入历史。",
      "Leave blank to check the source. This check uses no engine and creates no history."],
    sendNotice:["执行会发送所选正文及任务中的其他已填材料。模型仅返回这段正文，诊断或记录类任务请用复制模式。",
      "A run sends the selected passage and other filled task fields. Only revised prose is returned. Use Copy only for diagnostic or log tasks."],
    authorizeLabel:["我确认材料可交给所选会员服务处理，并同意在本机留存本次记录。",
      "I authorize this material for the selected subscription service and local run history."],
    run:["执行改稿","Run revision"],stop:["停止","Stop"],gateCheck:["检查双层门禁","Check both layers"],
    reviewTitle:["改稿审阅","Revision review"],returnForm:["返回材料 ↑","Back to materials ↑"],
    confirmationLabel:["我已核实差异与人工待确认项，确认替换这一范围。","I reviewed the changes and manual checks, and approve replacing this passage."],
    applyRevision:["回填并继续","Apply and continue"],historyTitle:["本地运行历史","Local run history"],
    historyClose:["关闭","Close"],historyNote:["记录保存在本机。清理记录不会清空当前输入或断开连接。",
      "History is local. Removing a record does not clear your inputs or disconnect the bridge."]
  };
  const engineNames = {copy:"engineCopy",codex:"engineCodex",gemini:"engineGemini"};
  const stages = ["running","completed","failed","stopped","blocked"];
  const sections = [["abstract","摘要","Abstract"],["intro","引言","Introduction"],["related-work","相关研究","Related work"],
    ["methods","方法","Methods"],["results","结果","Results"],["discussion","讨论","Discussion"],
    ["conclusion","结论","Conclusion"],["title","标题","Title"],["body","其他正文","Other prose"],["worklog","工作记录","Work log"]];
  const paradigms = [["QUANTITATIVE","定量研究","Quantitative"],["QUALITATIVE","定性研究","Qualitative"],
    ["ARCHIVAL_TEXTUAL","档案或文本研究","Archival or textual"],["THEORETICAL","理论研究","Theoretical"],
    ["FOCUSED_REVIEW","专题综述","Focused review"]];
  const times = [["PRE_STUDY","研究前","Pre-study"],["IN_PROGRESS","进行中","In progress"],["POST_RESULTS","已有结果","Results available"]];
  const yesNo = [["yes","是","Yes"],["no","否","No"]];
  const emphasis = /(\[\s*\d+(?:\s*[,，;–—-]\s*\d+)*\s*\]|[+±−-]?\d+(?:\.\d+)?[%％‰]?|不低于|不高于|至少|至多|不超过|可能|必须|应当|大于|小于|高于|低于|显著|未|不|仅|无|[<>≤≥!=≈≠]=?|\b(?:may|might|not|never|must|only|unless|at least|at most)\b)/gi;

  function mount({el,node,btn,tell,say,selectItem,render,engine,model,reviewSlots}) {
    const {s} = model;
    let client = null, pairing = false, available = {}, selected = "copy", busy = false, active = null;
    let lastRoute = "", slot = "", range = null, lastRevision = -1, factRevision = 0;
    let ticket = null, record = null, requestVersion = null, operation = 0, historyView = 0;
    const selectors = new Map();
    const local = (msg, problem = false) => tell("localStatus",msg,problem);
    const scroll = id => el(id).scrollIntoView?.({block:"start",behavior:"auto"});
    const task = () => s.addition || s.selectedId;
    const chapter = () => Number(task().split(".")[0]);
    const title = state => {
      const labels = {
        completed:["已完成","Completed"],running:["执行中","Running"],stopped:["已停止 · 草稿","Stopped · Draft"],
        failed:["失败 · 草稿","Failed · Draft"],blocked:["门禁阻断 · 草稿","Blocked · Draft"],
        PASS:["通过","Pass"], WARN:["有提醒","Review"], BLOCKED:["已阻断","Blocked"]
      };
      return labels[state] ? say(...labels[state]) : say("状态未核实","Unknown status");
    };
    const list = id => el(id).value.split(/\r?\n/).map(v => v.trim()).filter(Boolean);
    const stamp = () => [model.revision(),factRevision,slot,range?.start,range?.end,task(),s.lang].join("|");

    function translate() {
      for (const [id,text] of Object.entries(words)) el(id).textContent = say(...text);
      el("pairClose").setAttribute("aria-label",say("关闭","Close"));
      const viaFile = location.protocol === "file:";
      el("pairOrigin").textContent = viaFile ?
        say("本地文件没有可核验的来源。请在启动桥后打开终端显示的本机网址，再配对。",
            "Local files have no verifiable origin. Open the local address shown by the terminal, then pair.") :
        say("仅在确认当前来源可信后输入。配对码只在本标签页内存中使用。当前来源 ",
            "Trust this origin before pairing. The code stays in tab memory. Current origin ") + (location.origin || "");
      el("pairSubmit").disabled = viaFile || pairing;
    }

    function controls() {
      const connected = Boolean(client);
      el("offline").textContent = connected ? say("已连本机","Connected") : say("离线 · 仅复制提示词","Offline · Copy only");
      el("offline").classList.toggle("lit",connected);
      el("connect").textContent = connected ? say("断开桥接","Disconnect") : say("连接本地桥","Connect local bridge");
      el("historyOpen").hidden = !connected;
      el("connectedTools").hidden = !connected;
      const states = [];
      for (const [name,id] of Object.entries(engineNames)) {
        const control = el(id);
        const ready = name === "copy" || (connected && available[name]?.available === true);
        control.disabled = !ready || busy;
        control.setAttribute("aria-pressed",String(selected === name));
        if (name === "copy") continue;
        control.classList.toggle("lit",ready);
        const note = !connected ? say("未连接","Offline") : ready ? say("会员登录已核实，未测额度","Signed in, quota untested") :
          available[name]?.reason === "missing" ? say("未安装","Not installed") : say("程序或会员态未核实","Client or membership unverified");
        control.title = note;
        states.push(control.textContent + " · " + note);
      }
      el("engineSummary").textContent = states.join("　");
      el("authorizeRun").disabled = busy || selected === "copy";
      el("run").disabled = busy || !connected || !model.canRender() || selected === "copy" ||
        !available[selected]?.available || !el("authorizeRun").checked;
      el("gateCheck").disabled = busy || !connected || !model.canRender();
      el("stop").hidden = !active;
      el("stop").disabled = !active?.id || active.stopping;
      el("jumpReview").hidden = el("reviewSpace").hidden;
      protect();
    }

    function field(name, label, choices) {
      const row = node("label",undefined,"stack");
      const select = node("select");
      select.id = "fact-" + name;
      selectItem(select,say("请选择真实情况","Select the actual condition"),"",true);
      for (const [value,zh,en] of choices) selectItem(select,say(zh,en),value,false);
      select.value = "";
      select.onchange = changedFacts;
      row.append(node("span",say(...label)),select);
      el("factFields").append(row);
      selectors.set(name,{select,isFlag:choices === yesNo});
    }

    function setupFacts() {
      selectors.clear();
      el("factFields").replaceChildren();
      const ch = chapter();
      if (ch === 3 || ch === 4) {
        field("paradigm",["研究范式","Research paradigm"],paradigms);
        field("time_state",["研究阶段","Study stage"],times);
        if (task() === "4.2") {
          field("prover_verified",["是否实际运行过交互式定理证明器","Was an interactive theorem prover run?"],yesNo);
        }
      }
      if (ch === 5 || ch === 6) field("section",["本段所属章节","Manuscript section"],sections);
      if (ch >= 7) {
        field("no_new_experiments",["是否未补做新实验","No new experiments conducted?"],yesNo);
        field("partial_scope",["是否仅核查部分材料","Partial scope only?"],yesNo);
        field("unconfirmed_declarations",["是否还有未经确认的声明","Any unconfirmed declarations?"],yesNo);
      }
      el("idsRow").hidden = !(ch === 1 || ch === 2);
      el("isReview").checked = task() === "2.3";
      el("isReview").disabled = task() === "2.3";
    }

    function facts() {
      const result = {doctor:el("doDoctor").checked === true,numbers:el("doNumbers").checked === true,
        terms:list("formalTerms"),literature_review:el("isReview").checked === true};
      if (!el("idsRow").hidden) result.allowed_ids = list("allowedIds");
      for (const [key,{select,isFlag}] of selectors) {
        if (!select.value) {
          select.focus();
          throw new Error("facts");
        }
        result[key] = isFlag ? select.value === "yes" : select.value;
      }
      return result;
    }

    function changedFacts() {
      factRevision++;
      el("confirmed").checked = false;
      el("authorizeRun").checked = false;
      controls();
    }
    function resetExtras() {
      for (const id of ["allowedIds","formalTerms","checkText"]) el(id).value = "";
      for (const id of ["doDoctor","doNumbers","confirmed","authorizeRun"]) el(id).checked = false;
      el("manualCheck").open = false;
      el("moreFacts").open = false;
    }
    function point() {
      const source = model.getValue(slot);
      return {task:task(),slot,source,start:range?.start ?? 0,end:range?.end ?? Array.from(source).length};
    }
    const slice = p => Array.from(p.source).slice(p.start,p.end).join("");
    function scopedPrompt(p) {
      const text = slice(p);
      const state = {...s,fieldValues:{...s.fieldValues},additionValues:{...s.additionValues}};
      if (p.slot === "raw") state.rawPasteText = text;
      else (model.isAddition() ? state.additionValues : state.fieldValues)[p.slot] = text;
      return engine.render(state);
    }
    async function snapshot() {
      const p = point();
      const rev = model.revision();
      if (!slice(p).trim() || !model.canRender()) throw new Error("scope");
      const hash = await crypto.subtle.digest("SHA-256",new TextEncoder().encode(p.source));
      p.version = rev + ":" + Array.from(new Uint8Array(hash),n => n.toString(16).padStart(2,"0")).join("");
      return p;
    }

    function describeScope() {
      const p = point();
      const extent = range ? (p.start + 1) + "–" + p.end : say("整槽","Whole field");
      el("scopeInfo").textContent = slot + " · " + extent + " · " + (p.end-p.start) +
        say(" 个字符。可先选中正文，再点「采用选区」。"," characters. Highlight text, then choose Use selection.");
    }
    function changed() {
      const route = [task(),s.lang,s.rawPasteMode,model.isAddition() ? s.targetIndex : ""].join("/");
      if (route !== lastRoute) {
        lastRoute = route;
        resetExtras();
        translate();
        setupFacts();
        const allowed = s.rawPasteMode && !model.isAddition() ? ["raw"] : (reviewSlots[task()] || []);
        const fields = model.fieldList().filter(f => allowed.includes(f.key));
        const imported = model.canRender() ? engine.importTarget(s).key : "";
        slot = allowed.includes(imported) ? imported : allowed[0] || "";
        el("scopeSlot").replaceChildren();
        for (const item of fields) selectItem(el("scopeSlot"),item.key + " · " + item.label,item.key,item.key === slot);
        el("scopeSlot").value = slot;
        el("scopeSlot").disabled = fields.length <= 1;
        range = null;
        factRevision++;
      }
      if (lastRevision !== model.revision()) {
        lastRevision = model.revision();
        range = null;
        el("authorizeRun").checked = false;
        el("confirmed").checked = false;
      }
      if (!record && ticket && requestVersion !== stamp() && !el("reviewSpace").hidden && !busy) {
        tell("lockMessage",say("材料或检查依据已变化，以上检查对应旧版本。","The check refers to the previous version."),true);
      }
      describeScope();
      controls();
    }

    function consentReset() {
      el("confirmed").checked = false;
      el("authorizeRun").checked = false;
      describeScope();
      controls();
    }

    function protect() {
      let reason = "";
      if (!ticket || !record) reason = say("没有可回填的完整候选稿。","No complete revision is available.");
      else if (busy) reason = say("请等待本次操作结束。","Wait for this operation to finish.");
      else if (!client) reason = say("本地桥已断开，回填锁定。","Disconnected. Applying changes is locked.");
      else if (record.meta.conflict) reason = say("核定值存在冲突，回填锁定。","Unresolved evidence conflict.");
      else if (record.meta.state !== "completed") reason = title(record.meta.state) + say("，不可回填。",". Applying is locked.");
      else if (requestVersion !== stamp()) reason = say("任务、版本、槽位、范围或核查依据已变，请重新运行。",
        "The task, version, field, range or evidence changed. Run again.");
      else reason = PaperReview.lockReason(ticket,{...point(),version:ticket.version},record);
      el("confirmed").disabled = Boolean(reason);
      el("applyRevision").disabled = Boolean(reason) || !el("confirmed").checked;
      if (!el("fillTools").hidden) tell("lockMessage",reason,Boolean(reason));
    }

    function describeFailure(error) {
      const messages = {
        scope:["请先填写并选择正文范围。","Fill a manuscript field and choose a passage."],
        facts:["请按实际情况填写本任务的核查依据。","Supply the actual conditions for this task."],
        changed:["材料或核查依据已变，请重新操作。","The input or evidence changed. Try again."],
        busy:["本地桥正在处理其他操作，请稍后手动重试。","The bridge is busy. Try again later."],
        input:["请核对任务、范围、事实或材料长度，确认没有无效字段。","Check the task, range, facts and input size."],
        missing:["记录已清理或当前操作已经结束。","The record was removed or the operation ended."],
        port:["端口须为 1 至 65535 的十进制整数。","Enter a decimal port from 1 to 65535."],
        pairing:["配对无效、来源不受信任或已过期。请核对终端和页面来源。","Pairing failed or expired. Check the terminal and page origin."],
        offline:["未能保持本机连接，可能是权限未授予或桥已停止。已退回离线复制，没有自动重发。",
          "The local connection failed or was denied. Copying is available offline. Nothing was resent."]
      };
      return say(...(messages[error.message] || messages.offline));
    }

    function closeHistory() {
      historyView++;
      if (el("historyDrawer").open) el("historyDrawer").close();
      el("historyDetail").replaceChildren();
      el("historyList").replaceChildren();
    }

    function offline(notify = false) {
      const old = client;
      operation++;
      historyView++;
      client = null; pairing = false; busy = false; active = null; selected = "copy"; available = {};
      requestVersion = null;
      el("pairCode").value = "";
      el("authorizeRun").checked = false;
      el("confirmed").checked = false;
      closeHistory();
      controls();
      return old?.close(notify);
    }

    function handle(error) {
      if (!["input","busy","missing","scope","facts","changed"].includes(error.message)) offline();
      local(describeFailure(error),true);
    }

    function panel(open) {
      el("pairPanel").hidden = !open;
      el("connect").setAttribute("aria-expanded",String(open));
      el("pairCode").value = "";
      tell("pairStatus");
      if (!open && pairing && !client) operation++;
      if (open) {
        translate();
        el("bridgePort").value = location.port && ["127.0.0.1","localhost"].includes(location.hostname) ? location.port : "8765";
        el("pairCode").focus();
      } else {
        el("connect").focus();
      }
    }
    el("connect").onclick = async () => {
      if (!client) {panel(el("pairPanel").hidden); return;}
      const interrupted = Boolean(active);
      const old = offline(true);
      panel(false);
      if (interrupted) tell("reviewStatus",say("已断开，本次稿件按中断草稿处理。","Disconnected. This is an interrupted draft."),true);
      local(say("已回到离线复制。","Back to offline copying."));
      const done = await old;
      if (!done && !client) local(say("已清除本页配对。未收到桥端确认，请在终端核实运行状态。",
        "Tab pairing cleared. The bridge did not confirm the stop. Check the terminal."),true);
    };
    el("pairClose").onclick = () => panel(false);
    el("pairSubmit").onclick = async () => {
      if (pairing || client || location.protocol === "file:") return;
      const serial = ++operation;
      pairing = true;
      translate();
      let attempt;
      try {
        const port = el("bridgePort").value.trim();
        attempt = PaperConnection.create(port,el("pairCode").value.trim());
        el("pairCode").value = "";
        tell("pairStatus",say("正在核实本机服务和会员登录方式…","Checking the local service and login type…"));
        const health = await attempt.send("health");
        if (health.ok !== true || serial !== operation || el("pairPanel").hidden) throw new Error("offline");
        const info = await attempt.send("engines/status");
        if (!["codex","gemini"].every(k => typeof info[k]?.available === "boolean") ||
            serial !== operation || el("pairPanel").hidden) throw new Error("offline");
        client = attempt; available = info; selected = "copy";
        panel(false);
        controls();
        local(say("已配对。可仅检查门禁，或选择可用引擎。","Paired. Check locally or select an available engine."));
        scroll("localTitle");
      } catch (error) {
        attempt?.close();
        if (serial !== operation) return;
        tell("pairStatus",describeFailure(error),true);
        local(describeFailure(error),true);
      } finally {
        el("pairCode").value = "";
        pairing = false;
        translate();
      }
    };
    el("pairCode").onkeydown = e => {
      if (e.key === "Enter") {e.preventDefault();el("pairSubmit").click();}
    };
    for (const [name,id] of Object.entries(engineNames)) el(id).onclick = () => {
      if (busy || (name !== "copy" && !available[name]?.available)) return;
      selected = name;
      el("authorizeRun").checked = false;
      controls();
    };
    el("scopeSlot").onchange = () => {
      slot = el("scopeSlot").value; range = null; changedFacts(); describeScope();
    };
    el("useSelection").onclick = () => {
      const input = el("field-" + slot);
      if (!input || input.selectionEnd <= input.selectionStart || input.value !== model.getValue(slot)) {
        local(say("请先在所选槽位中选中一段正文。","Highlight a passage in the selected field first."),true); return;
      }
      const toPoints = index => Array.from(input.value.slice(0,index)).length;
      range = {start:toPoints(input.selectionStart),end:toPoints(input.selectionEnd)};
      local(""); changedFacts(); describeScope();
    };
    el("useWhole").onclick = () => {range = null; changedFacts(); describeScope();};
    for (const id of ["isReview","doDoctor","doNumbers"]) el(id).onchange = changedFacts;
    for (const id of ["allowedIds","formalTerms","checkText"]) el(id).oninput = changedFacts;
    el("authorizeRun").onchange = controls;
    el("confirmed").onchange = protect;
    el("jumpReview").onclick = () => scroll("reviewSpace");
    el("returnForm").onclick = () => scroll("fields");

    function compare(where, data, currentText = "") {
      const columns = node("div",undefined,"diff-grid");
      const left = node("pre"), right = node("pre");
      for (const [label,content] of [[say("原文","Source"),left],[say("改后","Revision"),right]]) {
        const sheet = node("section");
        content.dir = "auto"; content.tabIndex = 0;
        sheet.append(node("h3",label),content); columns.append(sheet);
      }
      function paint(area, value, kind, important) {
        if (!value) return;
        const part = node(kind);
        if (important) {
          const split = value.split(emphasis);
          for (let i=0;i<split.length;i++) if (split[i]) part.append(node(i%2 ? "mark" : "span",split[i]));
        } else part.textContent = value;
        area.append(part);
      }
      if (data?.candidate?.diff?.length) {
        for (const operation of data.candidate.diff) {
          const same = operation.op === "equal";
          paint(left,operation.before,same ? "span" : "del",operation.important);
          paint(right,operation.after,same ? "span" : "ins",operation.important);
        }
      } else {
        left.textContent = data?.snapshot?.source ? slice(data.snapshot) : currentText;
        right.textContent = data?.candidate?.text || "";
      }
      where.replaceChildren(columns,node("p",say("红色为删改前，绿色为新增。重点标出数值、引文和限定词。",
        "Red shows original changes, green shows additions. Numbers, references and qualifiers are highlighted."),"quiet diff-key"));
      return right;
    }

    function details(label,value) {
      const box = node("details");
      const pre = node("pre",typeof value === "string" ? value : JSON.stringify(value,null,2));
      pre.dir = "auto"; pre.tabIndex = 0;
      box.append(node("summary",label),pre);
      return box;
    }
    function reports(where, report) {
      where.replaceChildren();
      for (const [key,label] of [["upstream",say("上游脚本","Upstream checks")],["personal",say("个人规则","Personal checks")]]) {
        const data = report[key];
        const box = node("section",undefined,"report");
        const heading = node("div",undefined,"row spread");
        heading.append(node("h3",label),node("strong",title(data.status),data.status === "BLOCKED" ? "blocked" : "passed"));
        box.append(heading);
        if (key === "personal" && data.metrics) {
          const m = data.metrics, size = m.candidate_chars + " / " + m.source_chars;
          const ratio = typeof m.length_ratio === "number" ? " · " + (m.length_ratio*100).toFixed(1) + "%" : "";
          if (Number.isInteger(m.candidate_chars)) box.append(node("p",say("去空白字数 · 改后 / 原文 ","Characters · revised / source ") +
            size + ratio + say("　AI 检测未测","　AI detection untested"),"quiet"));
        }
        if (key === "upstream" && Array.isArray(data.reports)) {
          box.append(node("p",data.reports.map(r => (r.script || "—") + " · " +
            (r.executed ? title(r.status) : say("未运行","Not run"))).join("　"),"quiet"));
        }
        for (const [level,caption] of [["block",say("阻断","Blockers")],["warn",say("提醒","Warnings")],["manual",say("人工核对","Manual review")]]) {
          const rows = data.findings.filter(r => r.severity === level);
          if (!rows.length) continue;
          const group = node("ul",undefined,"issues " + level);
          for (const issue of rows) {
            const item = node("li");
            if (issue.location) item.append(node("span",issue.location,"at"));
            item.append(node("span",issue.message));
            group.append(item);
          }
          box.append(node("h4",caption + " · " + rows.length),group);
        }
        if (!data.findings.length) box.append(node("p",say("本层未发现问题。","No findings in this layer.")));
        box.append(details(say("完整检查记录","Full check record"),data));
        where.append(box);
      }
    }

    function showReview(p, heading) {
      el("reviewSpace").hidden = false;
      el("reviewScope").textContent = [p.task,p.slot,(p.start+1)+"–"+p.end].join("  /  ");
      el("reviewTitle").textContent = heading;
      el("gateColumns").replaceChildren();
      el("comparison").replaceChildren();
      el("fillTools").hidden = true;
      el("confirmed").checked = false;
      tell("lockMessage");
      tell("reviewStatus");
      controls();
      scroll("reviewSpace");
    }
    function settings() {
      const mode = model.isAddition() || (s.mode === "fusion" && model.canFuse()) ? "fusion" : "native";
      const enabled = engine.enabled(s);
      return {lang:s.lang,preset:s.preset,mode,extra:!model.isAddition() && Boolean(s.includeExtra),
        variant:mode === "fusion" && model.modes().includes(s.variant) ? s.variant : null,
        switches:Object.fromEntries(PaperEngine.switches.map(k => [k,enabled.includes(k) && s.options[k] === true]))};
    }

    function resultMessage(meta) {
      const messages = {
        unavailable:["所选会员引擎当前不可用，未更换引擎。","The selected engine is unavailable. No fallback was used."],
        unsafe_input:["材料疑似包含敏感信息，已拦截。历史只记录脱敏状态。","Sensitive input was blocked. Only a redacted record was kept."],
        unsafe_output:["输出含敏感内容或复述了指令，已拦截。","Sensitive or reflected output was blocked."],
        missing_terminal:["未收到完整终态。请勿回填。","The engine did not finish cleanly."],
        invalid_output:["没有收到可核实的独立正文。","A standalone revision could not be verified."],
        no_revision:["本任务没有可回填的候选正文。","The task produced no revised prose."],
        conflict:["存在核定冲突，须人工复核。","Resolve the evidence conflict first."],
        storage_failed:["无法安全留存，已锁定回填。","Could not store the run safely. Applying is locked."],
        timeout:["引擎超时，已中止本次执行。","The engine timed out and was stopped."],
        expired:["本次配对已结束。","The pairing expired."]
      };
      return title(meta.state) + (messages[meta.code] ? " · " + say(...messages[meta.code]) : "");
    }

    async function execute(checkOnly) {
      if (busy || !client || !model.canRender()) return;
      if (!checkOnly && (selected === "copy" || !available[selected]?.available || !el("authorizeRun").checked)) return;
      const serial = ++operation, version = stamp(), connection = client;
      let shown = false;
      try {
        const evidence = facts();
        busy = true;
        controls();
        const p = await snapshot();
        if (serial !== operation) return;
        if (version !== stamp()) throw new Error("changed");
        const source = slice(p);
        ticket = p; record = null; requestVersion = version;
        const explicit = el("checkText").value;
        showReview(p,checkOnly ? say("双层门禁","Two-layer check") : say("改稿审阅","Revision review"));
        shown = true;
        local("");
        if (checkOnly) {
          const manual = explicit.trim() ? explicit : source;
          tell("reviewStatus",say("正在本机检查…","Checking on this computer…"));
          const checks = await connection.send("gate/check",{task:p.task,source,candidate:manual,facts:evidence});
          if (serial !== operation) return;
          if (explicit.trim()) compare(el("comparison"),{snapshot:p,candidate:{text:manual,diff:checks.diff || []}});
          reports(el("gateColumns"),checks);
          const label = explicit.trim() ? say("手工候选稿","Manual revision") : say("当前原文自查","Source self-check");
          tell("reviewStatus",label + " · " + title(checks.status) + say(" · 未调用引擎，不写入历史。"," · No engine or history."),
            checks.status === "BLOCKED");
          if (stamp() !== version) tell("lockMessage",say("材料已变化，以上结果对应旧版本。","The results refer to the previous version."),true);
          return;
        }
        active = {id:null,stopping:false};
        controls();
        const revision = compare(el("comparison"),null,source);
        let draft = "";
        tell("reviewStatus",say("等待本机引擎，当前内容为草稿。","Waiting for the local engine. Output is a draft."));
        const terminal = await connection.send("run",{snapshot:p,engine:selected,settings:settings(),
          facts:evidence,prompt:scopedPrompt(p)},(event,data) => {
          if (serial !== operation) return;
          if (event === "status") {
            active.id = data.run_id;
            controls();
            if (data.state === "checking") tell("reviewStatus",say("候选稿已到，正在运行双层门禁…","Checking the revision in both layers…"));
            else local(say("引擎运行中，可停止本次改稿。","Engine running. You can stop this revision."));
          } else if (event === "delta") {
            draft += data.text;
            revision.textContent = draft;
          }
        });
        if (serial !== operation) return;
        active = null; controls();
        if (terminal.code === "storage_failed") {
          tell("reviewStatus",resultMessage(terminal),true);
          local(resultMessage(terminal),true);
          return;
        }
        const saved = await connection.send("runs/" + terminal.run_id);
        if (serial !== operation) return;
        if (saved.meta.run_id !== terminal.run_id || saved.meta.state !== terminal.state ||
            (terminal.state === "completed" && saved.candidate.text !== draft)) throw new Error("offline");
        record = saved;
        compare(el("comparison"),record);
        reports(el("gateColumns"),record.gates);
        el("fillTools").hidden = false;
        tell("reviewStatus",resultMessage(record.meta),record.meta.state !== "completed");
        local(resultMessage(record.meta),record.meta.state !== "completed");
      } catch (error) {
        if (serial !== operation) return;
        if (shown) {
          record = null;
          const interrupted = checkOnly ? say("检查未完成。","Check incomplete.") :
            say("本次未完整结束，已收到的内容仅作草稿，不可回填。","Incomplete run. Any output is a locked draft.");
          tell("reviewStatus",interrupted,true);
          tell("lockMessage",describeFailure(error),true);
        }
        handle(error);
      } finally {
        if (serial === operation) {
          active = null; busy = false;
          el("authorizeRun").checked = false;
          controls();
        }
      }
    }

    el("gateCheck").onclick = () => execute(true);
    el("run").onclick = () => execute(false);
    el("stop").onclick = async () => {
      if (!client || !active?.id || active.stopping) return;
      const current = active;
      current.stopping = true; controls();
      try {
        await client.send("run/" + current.id + "/stop");
        if (current === active) tell("reviewStatus",say("已请求停止，等待引擎退出并留存草稿…","Stop requested. Waiting for shutdown and draft storage…"));
      } catch (error) {
        if (current !== active) return;
        if (error.message !== "missing") handle(error);
        else local(say("停止请求到达时运行已结束，正在核对记录。","The run already ended. Checking its record."));
      }
    };
    el("applyRevision").onclick = async () => {
      protect();
      if (el("applyRevision").disabled) return;
      const version = stamp();
      try {
        el("applyRevision").disabled = true;
        const current = await snapshot();
        if (!client || version !== stamp() || version !== requestVersion || busy || !el("confirmed").checked) throw new Error("changed");
        const updated = PaperReview.replaceRange(ticket,current,record,true);
        model.input(current.slot,updated);
        el("confirmed").checked = false;
        render();
        tell("lockMessage",say("已替换核对范围。该记录保留旧版快照，请重新执行下一轮。","Applied. This snapshot is now read-only. Run again to iterate."));
        local(say("已回填至 ","Applied to ") + current.slot);
        scroll("fields");
      } catch {
        el("confirmed").checked = false;
        protect();
        tell("lockMessage",say("输入或门禁状态已变化，未回填。","Inputs or checks changed. Nothing was applied."),true);
      }
    };

    function showHistory(data) {
      const area = el("historyDetail");
      const meta = data.meta;
      const heading = node("h3",meta.task + " · " + resultMessage(meta));
      const paper = node("div");
      const columns = node("div",undefined,"report-columns");
      compare(paper,data); reports(columns,data.gates);
      area.replaceChildren(heading,paper,columns,details(say("输入快照","Source snapshot"),data.snapshot),
        details(say("实际提示词","Sent prompt"),data.prompt),details(say("运行信息","Run metadata"),meta));
      area.scrollIntoView?.({block:"start"});
    }

    function historyError(error) {
      if (!client) return;
      if (["pairing","offline"].includes(error.message)) handle(error);
      else tell("historyStatus",describeFailure(error),true);
    }

    async function listHistory() {
      if (!client) return;
      const view = ++historyView;
      const dialog = el("historyDrawer");
      if (!dialog.open) dialog.showModal();
      el("historyList").replaceChildren();
      el("historyDetail").replaceChildren();
      tell("historyStatus",say("读取中…","Loading…"));
      try {
        const response = await client.send("runs");
        if (view !== historyView) return;
        if (!Array.isArray(response.runs)) throw new Error("offline");
        tell("historyStatus",response.runs.length ? "" : say("暂无本地记录。","No local runs yet."));
        for (const item of response.runs) {
          if (!/^[0-9a-f]{32}$/.test(item.run_id) || !stages.includes(item.state)) continue;
          const row = node("div",undefined,"history-row");
          const time = new Date(item.started_at).toLocaleString(s.lang === "zh" ? "zh-CN" : "en");
          const name = item.task + " · " + item.engine + " · " + title(item.state);
          const label = node("div");
          label.append(node("strong",name),node("p",time + " · " + item.run_id.slice(0,8),"quiet"));
          const open = btn(say("回看","View"),async () => {
            const selection = ++historyView;
            try {
              const data = await client.send("runs/" + item.run_id);
              if (selection === historyView && data.meta.run_id === item.run_id) showHistory(data);
            } catch (error) {if (selection === historyView) historyError(error);}
          });
          const remove = btn(say("清理","Delete"),async () => {
            if (!window.confirm(say("确认永久清理这次运行的五类记录？","Permanently delete all five artifacts for this run?") + "\n" + name + "\n" + time)) return;
            try {
              await client.send("runs/" + item.run_id,{},null,true);
              if (record?.meta.run_id === item.run_id) {
                record = null; ticket = null;
                el("reviewSpace").hidden = true; el("comparison").replaceChildren(); el("gateColumns").replaceChildren();
                controls();
              }
              if (dialog.open) await listHistory();
            } catch (error) {historyError(error);}
          });
          row.append(label,open,remove); el("historyList").append(row);
        }
      } catch (error) {if (view === historyView) historyError(error);}
    }
    el("historyOpen").onclick = listHistory;
    el("historyClose").onclick = closeHistory;
    el("historyDrawer").onclose = closeHistory;
    window.addEventListener?.("pagehide",() => {offline(true);});
    document.addEventListener("keydown",e => {
      if (e.key === "Escape" && !el("pairPanel").hidden) panel(false);
    });
    function clearLocal() {
      resetExtras();
      setupFacts();
      factRevision++;
      if (!busy) {
        ticket = null; record = null;
        el("comparison").replaceChildren();
        el("gateColumns").replaceChildren();
        el("reviewSpace").hidden = true;
        local("");
      }
      consentReset();
    }
    return {changed,clearLocal};
  }
  globalThis.PaperOnline = Object.freeze({mount});
})();
