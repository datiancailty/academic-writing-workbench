"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const zlib = require("node:zlib");
if (!globalThis.crypto) globalThis.crypto = require("node:crypto").webcrypto;
require("./static/engine.js");
require("./static/model.js");
require("./static/ingest.js");
const {data, pack, html, docx} = JSON.parse(fs.readFileSync(0, "utf8"));
const oracle = require("./native_oracle.cjs")(html);

function state(selectedId, lang = "zh", more = {}) {
  return {lang, selectedId, preset: "general", mode: "fusion", includeExtra: false, rawPasteMode: false,
    rawPasteText: "", fieldValues: {}, options: {}, ...more};
}
function equalBytes(a, b, context) {
  if (!Buffer.from(a, "utf8").equals(Buffer.from(b, "utf8"))) throw new Error("byte mismatch " + context);
}
function contains(text, words, label) {
  words.forEach((word, i) => assert.ok(text.includes(word), label + " term " + i));
}

async function comparison(engine) {
  let count = 0;
  let comparedFields = 0;
  let fused = 0;
  let isolated = 0;
  const extras = {W1:true, W2:true, W3:true, W4:true};
  for (const test of oracle.cases) {
    const original = oracle.render(test);
    const context = [test.lang, test.selectedId, test.preset, test.includeExtra, test.rawPasteMode].join("/");
    const output = engine.render({...test, mode: "native", variant: "clean", addition: "ADD-C", options: extras});
    equalBytes(output, original, context);
    count++;
    const on = {...test, mode: "fusion"};
    const altered = engine.render(on);
    assert.ok(altered !== original, context);
    const entry = pack.tasks[on.selectedId];
    for (const edit of entry.edits) {
      if (edit.when && edit.when !== entry.modes[0]) continue;
      const text = (edit.ref ? pack.engineering[edit.ref] : edit)[on.lang];
      assert.equal(altered.split(text).length - 1, 1, context + "/" + edit.at);
    }
    if (!on.rawPasteMode) {
      for (const [field, value] of Object.entries(on.fieldValues)) {
        if (value) assert.ok(altered.includes(value.trim()), context + "/" + field);
      }
    }
    const flags = engine.enabled(on);
    const off = Object.fromEntries(Object.keys(extras).filter(k => !flags.includes(k)).map(k => [k, true]));
    equalBytes(engine.render({...on, options: off}), altered, "disabled " + context);
    isolated++;
    const allOn = engine.render({...on, options: extras});
    for (const code of flags) {
      const cue = pack.options[code][entry.options[code]][on.lang];
      assert.ok(!altered.includes(cue), "default-on " + code);
      assert.equal(allOn.split(cue).length - 1, 1, "switch " + context + "/" + code);
    }
    fused++;
  }
  for (const lang of ["zh", "en"]) {
    const ds = data[lang];
    assert.equal(ds.tasks.length, 43);
    assert.equal(ds.directTasks.length, 17);
    for (const task of ds.tasks) {
      const ref = oracle.fields(lang, task.id);
      assert.deepEqual(PaperEngine.fields(task.template), ref);
      assert.deepEqual(engine.importTarget(state(task.id, lang)), ref.find(f => f.multiline) || ref.at(-1));
      assert.equal(engine.importTarget(state(task.id, lang, {rawPasteMode: true})).key, "raw");
      comparedFields += ref.length;
      for (const preset of ds.presets) {
        assert.ok(engine.permits(lang, task.id, preset.id));
      }
      const rendered = engine.render(state(task.id, lang));
      assert.equal(rendered.includes(ds.direct), ds.directTasks.includes(task.id));
    }
  }
  assert.equal(count, 2752);
  console.log("native bytes=" + count + "/2752 combinations=344 fields=" + comparedFields +
    " fusion=" + fused + " disabled-residue=" + isolated + " import-targets=172");
}

function semantics(engine) {
  const show = (id, more = {}, lang = "zh") => engine.render(state(id, lang, more));
  const both = {fieldValues: {f0:"甲类读者", f1:"乙类篇幅", f2:"合成证据"}};
  const related = show("2.3", both);
  contains(related, ["甲类读者（据此", "乙类篇幅（只约束", "每段至多出现一次", "缺筛选记录", "来源身份与版本"], "2.3");
  contains(show("2.3", both, "en"), ["甲类读者 (use this audience", "乙类篇幅 (apply the length"], "2.3.en");
  for (const id of ["4.3", "5.4", "7.1", "7.3", "9.2", "10.1"]) {
    const text = show(id);
    contains(text, ["对象", "时段", "情景", "单位", "分母", "百分点", "SD", "SE", "容积", "流率", "累计",
      "实测", "模拟", "上下标", "非零", "量纲", "可编辑性", "坐标截断", "灰度", "色盲", "原图未查",
      "正文", "表格", "图注", "双语摘要", "结论", "回复", "已更新", "未获准", "待核"], id);
    contains(show(id, {}, "en"), ["SD", "SE", "flow rate", "nonzero", "editability", "truncated axes",
      "grayscale", "color-blind", "uninspected", "not authorized", "pending verification"], id + ".en");
  }
  contains(show("4.3"), ["分辨率", "流程箭头", "重复层级"], "4.3");
  contains(show("5.4"), ["相对变化", "基线", "收益和代价"], "5.4");
  const clean = show("6.2", {variant:"clean"});
  const dual = show("6.2", {variant:"dual"});
  contains(show("6.2"), ["原句—改句—理由", "长修饰链", "否定范围"], "6.2");
  contains(clean, ["只输出一份", "净稿", "不附标题"], "clean");
  assert.ok(!clean.includes("再给出少量") && !clean.includes("输出两版"));
  assert.ok(!clean.includes("单独标出来") && !clean.includes("时标待确认"));
  contains(clean, ["不新增待核标记","通用核查与诊断只在内部执行"], "clean-safe");
  contains(show("6.2", {variant:"compare"}), ["单独标出来", "时标待确认"], "compare-retained");
  contains(dual, ["单独标出来", "时标待确认"], "dual-retained");
  const cleanEn = show("6.2", {variant:"clean"}, "en");
  assert.ok(!cleanEn.includes("Flag suspected factual errors") && !cleanEn.includes("Mark ambiguity"));
  contains(cleanEn, ["Keep general checks and diagnostics internal", "without inventing values"], "clean-en");
  contains(dual, ["两版", "实质结构差异", "同一事实"], "dual");
  for (const id of ["6.2", "6.3"]) {
    contains(show(id), ["口号", "口头转折", "先否后肯", "机械分序", "直接引文", "正式术语", "规范条文",
      "步骤编号", "比较符", "限定", "动宾"], id);
  }
  contains(show("6.3", {variant:"clean"}), ["最小改动版本"], "6.3");
  assert.ok(!show("6.3", {variant:"clean"}).includes("净稿"));
  assert.deepEqual(engine.enabled(state("6.4")), []);
  contains(show("6.4"), ["未发现语法、拼写或格式错误", "不改句式"], "6.4");
  contains(show("6.4", {}, "en"), ["No grammar, spelling, or formatting errors found."], "6.4.en");
  contains(show("6.5"), ["单层科学限定", "不能改成“无显著差异”", "不证明等效", "缺少独立依据"], "6.5");
  contains(show("6.7"), ["已执行", "已独立复核", "作者已确认", "第二版改稿", "历史索引"], "6.7");
  assert.ok(!show("6.7").includes(data.zh.direct) && !show("9.1").includes(data.zh.direct));
  const diagnosis = show("7.2", {variant:"diagnosis"});
  assert.ok(diagnosis.includes("不给改稿方案") && !diagnosis.includes("最小解决办法"));
  contains(show("7.3"), ["十项检查", "六列", "匿名稿", "受影响位置"], "7.3");
  contains(show("9.2"), ["联动表", "版本漂移", "暂停", "未获准"], "9.2");
  contains(show("10.1"), ["接收稿", "校样", "表头跨页", "希腊字母", "编辑确认"], "10.1");
  for (const [id, keys] of [["5.4", ["f1", "f2"]], ["9.3", ["f1", "f0"]]]) {
    ["zh", "en"].forEach((lang, j) => assert.equal(engine.importTarget(state(id, lang)).key, keys[j]));
  }
  assert.ok(!engine.enabled(state("5.7")).includes("W3"));
  assert.ok(!engine.enabled(state("5.8")).includes("W2"));
  contains(show("6.2", {options:{W1:true,W2:true,W3:true,W4:true}}),
    ["70/30", "95%–105%", "Unicode", "落单句", "长坨句", "标题、表头、图注、公式", "未测", "不报检测比率"], "options");
  for (const lang of ["zh", "en"]) {
    for (const addition of ["ADD-B", "ADD-C"]) {
      const test = state("6.2",lang,{addition, additionValues:{a0:"one",a1:"two"},fieldValues:{f0:"native-only"},
        includeExtra:true, preset:"thesis", options:{W3:true},variant:"clean"});
      assert.deepEqual(engine.enabled(test), []);
      const result = engine.render(test);
      assert.ok(!result.includes("native-only") && !result.includes(data[lang].extra) &&
        !result.includes(data[lang].direct) && !result.includes("95%"));
      contains(result, ["one", "two", pack.additions[addition].review[lang]], addition);
      assert.equal(engine.importTarget({...test,targetIndex:1}).key, addition === "ADD-C" ? "a1" : "a0");
    }
  }
  contains(show("6.2", {addition:"ADD-B"}), ["一个尚未确认", "超时不算同意", "停下"], "teaching");
  contains(show("6.2", {addition:"ADD-C"}), ["逐块对齐", "反例", "确认前不启用"], "reverse");
  assert.throws(() => show("99.9"), RangeError);
  assert.throws(() => show("1.1", {preset:"unavailable"}), RangeError);
  console.log("semantics focus=12 additions=2 modes=OK unsupported-selection=blocked");
}

function stateTransitions(engine) {
  const model = PaperModel.create(data,pack,engine,"?lang=zh&task=6.2&preset=journal&state=review&theme=paper&evidence=sample&takeover=1");
  const {s} = model;
  assert.equal(s.mode,"native");
  assert.equal(s.selectedId,"6.2");
  for (const param of ["lang=zh","task=6.2","preset=journal","state=review","theme=paper","evidence=sample","takeover=1"]) {
    assert.ok(model.query().includes(param));
  }
  model.input("f1","synthetic-never-in-url");
  model.setRaw(true);
  model.input("raw","whole-input");
  assert.ok(!engine.render(s).includes("synthetic-never-in-url"));
  model.setRaw(false);
  assert.ok(engine.render(s).includes("synthetic-never-in-url"));
  model.chooseMode("fusion");
  model.chooseVariant("clean");
  model.changeOption("W3",true);
  assert.ok(engine.render(s).includes("95%"));
  model.chooseTask("6.4");
  assert.deepEqual(s.options,{});
  assert.equal(s.variant,null);
  model.changeOption("W3", true);
  assert.ok(!engine.render(s).includes("95%"));
  model.chooseTask("6.2");
  assert.equal(s.variant,"compare");
  assert.equal(model.getValue("f1"),"synthetic-never-in-url");
  model.chooseAddition("ADD-C");
  s.targetIndex=1;
  const slot=model.beginImport();
  assert.equal(slot.key,"a1");
  assert.ok(model.finishImport(slot,"revision-only"));
  assert.equal(model.getValue("a0"),"");
  assert.ok(!model.query().includes("ADD-C") && !model.query().includes("revision-only"));
  model.chooseMode("native");
  assert.equal(s.addition,null);
  assert.equal(s.mode,"native");
  assert.equal(model.getValue("f1"),"synthetic-never-in-url");
  assert.ok(!model.query().includes("synthetic") && !model.query().includes("whole-input"));
  model.changeLanguage();
  assert.equal(model.getValue("f1"),"");
  model.changeLanguage();
  assert.equal(model.getValue("f1"),"synthetic-never-in-url");
  model.clear();
  assert.equal(model.getValue("f1"),"");
  assert.equal(model.getValue("raw"),"");
  model.chooseTask("5.4");
  const old = model.beginImport();
  model.changeLanguage();
  assert.ok(!model.finishImport(old,"stale"));
  const next=model.beginImport();
  assert.equal(next.key,"f2");
  assert.ok(model.finishImport(next,"first\nsecond\nthird"));
  assert.equal(Object.keys(s.fieldValues).length,1);
  assert.equal(model.getValue("f2"),"first\nsecond\nthird");
  const stale=model.beginImport();
  model.input("f2","new-input");
  assert.ok(!model.finishImport(stale,"stale"));
  model.sample();
  assert.ok(engine.render(s).includes(data.en.samples["5"]));
  s.search="9.3";
  assert.ok(model.matches().some(t => t.id === "9.3"));
  const chapter=PaperModel.create(data,pack,engine,"?lang=en&task=5.1&preset=review&chapters=sample");
  assert.ok(chapter.query().includes("chapters=sample"));
  const bad=PaperModel.create(data,pack,engine,"?lang=en&task=99.99&preset=typo");
  assert.equal(bad.canRender(),false);
  bad.chooseTask("5.4");
  assert.equal(bad.canRender(),false);
  bad.choosePreset("journal");
  assert.equal(bad.canRender(),true);
  assert.equal(bad.s.selectedId,"5.4");
  console.log("model deep-links=8 drafts=isolated mode-reset=OK stale-import=blocked additions=isolated");
}

async function drift() {
  const scenarios = [
    ["fragment", (d) => {d.zh.tasks.find(t => t.id === "2.3").template =
      d.zh.tasks.find(t => t.id === "2.3").template.replace("本次篇幅与语言", "本次语言与篇幅");}, "f1.context"],
    ["ordinal", (_,p) => {p.anchors.languages.zh.tasks["2.3"].positions.f1.occurrence = 1;}, "f1.ordinal"],
    ["context", (_,p) => {p.anchors.languages.zh.tasks["2.3"].positions.f1.context = "0".repeat(64);}, "f1.context"],
    ["hash", (_,p) => {p.anchors.languages.zh.tasks["2.3"].positions.f1.sha256 = "0".repeat(64);}, "f1.fragment"],
    ["patch", (_,p) => {p.tasks["2.3"].edits[0].zh += "甲";}, "instructions"],
    ["stage", d => {d.zh.tasks.find(t => t.id === "2.3").stage = "1";}, "stage-id"],
    ["example", d => {d.zh.samples["2"] += "甲";}, "example"],
    ["preset", d => {d.zh.presets[1].prefix += "甲";}, "preset"],
    ["direct", d => {d.zh.directTasks = d.zh.directTasks.filter(id => id !== "2.3");}, "direct-membership"],
    ["extra", d => {d.zh.extra += "甲";}, "extra"],
    ["task", d => {d.zh.tasks.find(t => t.id === "2.3").id = "2.99";}, "task-id"],
    ["logic", d => {d.logic.updatePreview = "0".repeat(64);}, "logic.updatePreview"]
  ];
  for (const [label, change, expected] of scenarios) {
    const d = structuredClone(data);
    const p = structuredClone(pack);
    change(d,p);
    const e = await PaperEngine.prepare(d,p);
    assert.ok(e.report.issues.some(row => row.code === expected), label);
    const s = state("2.3","zh",{preset:"journal", includeExtra:true,options:{W1:true,W4:true}, fieldValues:{f0:"甲",f1:"乙"}});
    assert.ok(!e.permits(s.lang, s.selectedId, s.preset), label);
    if (label === "task") {
      assert.throws(() => e.render(s), RangeError);
    } else {
      equalBytes(e.render(s), e.render({...s, mode:"native"}), "fallback." + label);
      if (!["fragment","preset","direct","extra"].includes(label)) equalBytes(e.render(s), oracle.render(s), label);
      assert.deepEqual(e.enabled(s), []);
    }
    if (label !== "logic") assert.ok(e.permits("en", "4.3", "thesis"), label);
    if (label === "preset") assert.ok(e.permits("zh", "2.3", "review"));
  }
  console.log("drift scenarios=" + scenarios.length + " same-task-fallback=OK missing-id=blocked");
}

async function ingest() {
  const local = (name, value) => PaperImport.ingest(new File([value], name), "zh");
  assert.equal((await local("one.txt","甲\n乙")).text,"甲\n乙");
  assert.equal((await local("two.md","# Synthetic")).text,"# Synthetic");
  const csv = await local("sample.csv","a,b\n1,x\n3,\n");
  contains(csv.text, ["2.000","1.414"],"csv");
  assert.ok(!csv.text.includes("sample.csv"));
  const word = await local("doc.docx", Buffer.from(docx, "base64"));
  contains(word.text, ["A & B","第二段"], "docx");
  const stream = "BT (Alpha) Tj [(one) 14 (two)] TJ ET";
  const pdf = await local("draft.pdf","%PDF-1.5\n<< >>\nstream\n" + stream + "\nendstream\n%%EOF");
  contains(pdf.text, ["Alpha","one","two"],"pdf");
  assert.ok(pdf.warning && !pdf.text.includes("draft.pdf"));
  const compressed = Buffer.concat([Buffer.from("%PDF-1.5\n<< /Filter /FlateDecode >>\nstream\n"),
    zlib.deflateSync(Buffer.from(stream)), Buffer.from("\nendstream\n%%EOF")]);
  assert.ok((await local("compressed.pdf", compressed)).text.includes("Alpha"));
  await assert.rejects(local("scan.pdf","%PDF-1.5\n%%EOF"));
  await assert.rejects(local("broken.docx","bad"));
  await assert.rejects(local("t.csv",'a,b\n"open'));
  await assert.rejects(local("t.bin","input"));
  console.log("ingest supported=5 synthetic-positive=6 rejection=4");
}

(async () => {
  const engine = await PaperEngine.prepare(data,pack);
  assert.deepEqual(engine.report.issues, []);
  assert.equal(engine.report.fragments, 496);
  await comparison(engine);
  semantics(engine);
  stateTransitions(engine);
  await drift();
  await ingest();
})().catch(error => {
  const frame = String(error.stack).split("\n").find(line => line.includes("regression.cjs:"));
  const number = frame?.match(/regression\.cjs:(\d+)/)?.[1] || "?";
  console.error("FAILED", error.name, "regression line", number, (error.code === "ERR_ASSERTION" && error.generatedMessage) ? "" : error.message.slice(0,100));
  process.exitCode = 1;
});
