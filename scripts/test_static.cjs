"use strict";
const fs = require("node:fs");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const {webcrypto, createHash} = require("node:crypto");

class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.attrs = new Map();
    this.textContent = "";
    this.value = "";
    this.isConnected = true;
    this.disabled = false;
    const names = new Set();
    this.classList = {
      toggle: (name, on) => on ? names.add(name) : names.delete(name),
      contains: name => names.has(name)
    };
  }
  get childElementCount() { return this.children.length; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name,value) { this.attrs.set(name,value); }
  click() { if (!this.disabled && this.onclick) return this.onclick({target:this}); }
  focus() { this.focused = true; }
  select() { this.selected = true; }
  showModal() { this.open = true; }
  close() { this.open = false; }
}

async function test(page) {
  const style = page.match(/<style>([\s\S]*?)<\/style>/)[1];
  const app = page.match(/<script>([\s\S]*?)<\/script>/)[1];
  const payload = page.match(/<script id="catalog" type="application\/json">([\s\S]*?)<\/script>/)[1];
  const markup = page.slice(0,page.indexOf('<script id="catalog"'));
  const policy = page.match(/Content-Security-Policy" content="([^"]+)"/)[1];
  for (const [type,source] of [["style",style],["script",app]]) {
    const result = createHash("sha256").update(source).digest("base64");
    assert.ok(policy.includes(type + "-src 'sha256-" + result + "'"));
  }
  assert.ok(policy.includes("default-src 'none'"));
  assert.deepEqual(policy.split(";").map(x => x.trim()).filter(x => x.startsWith("connect-src")),
    ["connect-src http://127.0.0.1:* http://localhost:*"]);
  assert.equal((app.match(/\bfetch\s*\(/g) || []).length,1);
  assert.ok(app.includes('targetAddressSpace: "loopback"'));
  assert.ok(!/\b(?:EventSource|WebSocket|XMLHttpRequest|localStorage|sessionStorage|indexedDB|sendBeacon)\b/.test(app));
  assert.equal((page.match(/<script\b/g) || []).length,2);
  assert.ok(!/\b(?:src|href|formaction|action)=|\bon[a-z]+=/.test(markup));
  const nodes = new Map();
  for (const match of markup.matchAll(/<([a-z0-9]+)\b[^<>]*?\bid="([^"]+)"/g)) {
    assert.ok(!nodes.has(match[2]));
    nodes.set(match[2],new Element(match[1]));
  }
  const get = id => {
    if (!nodes.has(id)) throw new Error("missing-node");
    return nodes.get(id);
  };
  nodes.set("catalog",Object.assign(new Element("script"),{textContent:payload}));
  const handlers = {};
  let selected = null;
  let copied = "";
  const doc = {
    documentElement:new Element("html"), getElementById:get, createElement:tag => new Element(tag),
    createRange:() => ({selectNodeContents:item => {selected=item;}}),
    addEventListener:(name, fn) => {handlers[name]=fn;}
  };
  const location = {search:"?lang=zh&task=6.2&preset=thesis&evidence=sample&theme=paper&state=review&takeover=1"};
  const history = {replaceState:(_,__,query) => {location.search=query;}};
  const navigator = {clipboard:{writeText:async text => {copied=text;}}};
  const context = vm.createContext({document:doc,location,history,navigator,URLSearchParams,TextEncoder,TextDecoder,
    window:{getSelection:() => ({removeAllRanges(){},addRange(){}})},crypto:webcrypto,Blob,File,
    Response,DecompressionStream,ArrayBuffer,Uint8Array,DataView});
  await vm.runInContext(app,context,{timeout:10000});
  assert.ok(get("heading").textContent && !get("heading").textContent.includes("失败"));
  assert.equal(get("navigation").children.length,10);
  assert.equal(get("connect").textContent,"连接本地桥");
  assert.ok(get("offline").textContent.includes("离线"));
  assert.ok(get("engineCodex").disabled && get("engineGemini").disabled);
  assert.ok(get("connectedTools").hidden);
  assert.ok(!get("localStatus").textContent.includes("不可用"));
  assert.equal(get("presets").children.length,4);
  assert.equal(get("switches").children.length,4);
  assert.ok(get("switches").children.every(x => x.children[0].disabled));
  assert.equal(get("additionLinks").children.length,2);
  assert.ok(!get("demo").hidden && !get("diagnosis").hidden);
  get("modes").children[1].click();
  assert.equal(get("variants").children.length,3);
  get("variants").children[1].click();
  assert.ok(get("preview").textContent.includes("净稿"));
  const option = get("switches").children[2].children[0];
  option.checked = true;
  option.onchange();
  assert.ok(get("preview").textContent.includes("95%"));
  get("sample").click();
  assert.ok(get("destination").textContent.includes("f1"));
  get("importFile").click();
  await get("file").onchange({target:{files:[new File(["synthetic-part\nLine two"],"local.txt")]}});
  assert.ok(get("inputStatus").textContent.includes("已写入 f1"));
  assert.ok(get("preview").textContent.includes("synthetic-part\nLine two"));
  assert.ok(!location.search.includes("synthetic-part"));
  await get("copy").click();
  assert.equal(copied,get("preview").textContent);
  navigator.clipboard.writeText = async () => {throw new Error("clipboard-denied");};
  await get("copy").click();
  assert.equal(selected,get("preview"));
  assert.ok(get("copyStatus").textContent.includes("Ctrl+C"));
  get("modes").children[0].click();
  assert.ok(!get("preview").textContent.includes("95%"));
  get("additionLinks").children[1].click();
  assert.ok(!get("importSelect").hidden);
  assert.equal(get("fields").children.length,2);
  assert.ok(!get("preview").textContent.includes("synthetic-part"));
  get("language").click();
  assert.equal(doc.documentElement.lang,"en");
  assert.ok(get("preview").textContent.includes("counterexample"));
  get("modes").children[0].click();
  get("search").oninput({target:{value:"5.4"}});
  const match = get("navigation").children.flatMap(group => group.children.slice(1)).find(item => item.children[0].textContent === "5.4");
  match.click();
  assert.ok(get("destination").textContent.includes("f2"));
  get("raw").onchange({target:{checked:true}});
  assert.ok(get("destination").textContent.includes("raw"));
  get("sample").click();
  get("clear").click();
  assert.ok(get("preview").textContent.includes("{{Paste paragraph"));
  console.log("static CSP-digests=2 nodes=" + nodes.size + " UI-events=OK copy=identical fallback=selected offline=OK");
}

module.exports = {Element};
if (require.main === module) test(fs.readFileSync(0,"utf8")).catch(err => {
  const frame = err.stack.split("\n").find(line => line.includes("test_static.cjs:"));
  console.error("FAILED static fixture",err.name,frame?.match(/test_static\.cjs:(\d+)/)?.[1]);
  process.exitCode = 1;
});
