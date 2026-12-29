"use strict";
// Exercise the built app with a minimal DOM and a real loopback HTTP server, without browser automation.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {webcrypto} = require("node:crypto");
const {Element} = require("./test_static.cjs");
const input = JSON.parse(fs.readFileSync(0,"utf8"));

function text(item) {
  return (item.textContent || "") + (item.children || []).map(text).join("");
}
function lookup(item,id) {
  if (item.id === id) return item;
  for (const child of item.children || []) {
    const found = lookup(child,id);
    if (found) return found;
  }
}

async function run() {
  const {page,code,port} = input;
  const program = page.match(/<script>([\s\S]*?)<\/script>/)[1];
  const catalog = page.match(/<script id="catalog" type="application\/json">([\s\S]*?)<\/script>/)[1];
  const markup = page.slice(0,page.indexOf('<script id="catalog"'));
  const nodes = new Map();
  for (const match of markup.matchAll(/<([a-z0-9]+)\b[^<>]*?\bid="([^"]+)"[^<>]*>/g)) {
    const item = new Element(match[1]);
    item.hidden = /\bhidden\b/.test(match[0]);
    item.disabled = /\bdisabled\b/.test(match[0]);
    item.checked = false;
    item.id = match[2];
    nodes.set(item.id,item);
  }
  nodes.set("catalog",Object.assign(new Element("script"),{textContent:catalog}));
  const get = id => nodes.get(id) || lookup(nodes.get("fields"),id) || lookup(nodes.get("factFields"),id);
  const doc = {
    documentElement:new Element("html"),getElementById:get,createElement:tag => new Element(tag),
    addEventListener() {}
  };
  const base = "http://127.0.0.1:" + port;
  const location = {protocol:"http:",hostname:"127.0.0.1",port:String(port),origin:base,search:"?task=6.3"};
  const history = {replaceState(_s,_t,value) {location.search = value;}};
  const calls = [];
  let refuse = false;
  let currentPayload;
  let copied = "";
  async function localFetch(url,init) {
    assert.ok(url.startsWith(base + "/api/"));
    assert.ok(!url.includes(code) && !url.includes("?"));
    assert.equal(init.redirect,"error");
    assert.equal(init.credentials,"omit");
    assert.equal(init.targetAddressSpace,"loopback");
    assert.equal(init.referrerPolicy,"origin");
    assert.ok(["POST","DELETE"].includes(init.method));
    const route = url.slice((base + "/api/").length);
    if (route !== "health") assert.ok(init.headers["X-Bridge-Token"] === code);
    if (route === "run") currentPayload = JSON.parse(init.body);
    calls.push(route);
    if (refuse) throw new Error("synthetic denial");
    // Node has no document origin. Model the browser's POST/DELETE Origin header explicitly.
    const wire = {...init,headers:{...init.headers,Origin:base}};
    delete wire.targetAddressSpace;
    return fetch(url,wire);
  }
  const sandbox = vm.createContext({document:doc,location,history,URLSearchParams,TextEncoder,TextDecoder,
    window:{confirm:() => true,addEventListener() {}},navigator:{clipboard:{writeText:async v => {copied=v;}}},
    crypto:webcrypto,AbortController,fetch:localFetch,setTimeout,clearTimeout,Blob,File,Response,
    DecompressionStream,ArrayBuffer,Uint8Array,DataView});
  await vm.runInContext(program,sandbox,{timeout:10000});
  const click = id => get(id).click();
  const set = (id,value) => {const e = get(id); e.value=value; e.oninput?.({target:e});};
  const tick = (id,on=true) => {const e=get(id);e.checked=on;e.onchange?.({target:e});};
  assert.equal(calls.length,0);
  assert.equal(get("connect").textContent,"连接本地桥");
  assert.ok(get("connectedTools").hidden);
  const source = "前言🙂甲组耗时 12 秒，见[23]。结语";
  const scope = "甲组耗时 12 秒，见[23]。";
  const candidate = "甲组用时 12 秒，见[23]。";
  set("field-f0",source);
  await click("copy");
  assert.ok(copied.includes(source));
  assert.equal(calls.length,0);
  await click("connect");
  assert.equal(calls.length,0);
  assert.equal(get("bridgePort").value,String(port));
  set("bridgePort","8888/other");
  set("pairCode",code);
  await click("pairSubmit");
  assert.equal(calls.length,0);
  assert.equal(get("pairCode").value,"");
  set("bridgePort",String(port));
  set("pairCode",code);
  await click("pairSubmit");
  assert.deepEqual(calls,["health","engines/status"]);
  assert.equal(get("pairCode").value,"");
  assert.ok(!get("engineCodex").disabled && get("engineGemini").disabled);
  assert.ok(get("connectedTools").hidden === false);
  await click("engineCodex");
  const first = get("field-f0");
  first.selectionStart = source.indexOf(scope);
  first.selectionEnd = first.selectionStart + scope.length;
  await click("useSelection");
  assert.ok(get("scopeInfo").textContent.includes("4–"));
  await click("gateCheck");
  assert.equal(calls.length,2);
  get("fact-section").value="methods";
  get("fact-section").onchange();
  set("checkText",scope.replace("12","13"));
  await click("gateCheck");
  assert.equal(calls.at(-1),"gate/check");
  assert.ok(text(get("gateColumns")).includes("已阻断"));
  assert.equal(get("fillTools").hidden,true);
  set("checkText","");
  tick("authorizeRun");
  await click("run");
  assert.ok(currentPayload.prompt.includes(scope));
  assert.ok(!currentPayload.prompt.includes("前言🙂"));
  assert.equal(currentPayload.snapshot.start,3);
  assert.equal(currentPayload.snapshot.end,3+Array.from(scope).length);
  assert.ok(text(get("comparison")).includes(candidate));
  assert.ok(!get("fillTools").hidden && get("applyRevision").disabled);
  assert.equal(get("field-f0").value,source);
  tick("confirmed");
  assert.ok(!get("applyRevision").disabled);
  set("field-f0",source + "变更");
  assert.ok(get("applyRevision").disabled);
  await click("applyRevision");
  assert.equal(get("field-f0").value,source + "变更");
  set("field-f0",source);
  await click("useSelection");
  tick("authorizeRun");
  await click("run");
  tick("confirmed");
  await click("applyRevision");
  assert.equal(get("field-f0").value,source.replace(scope,candidate));
  assert.ok(get("applyRevision").disabled);
  assert.equal(get("preview").textContent.includes(candidate),true);
  assert.ok(!location.search.includes(code) && !location.search.includes("甲组"));
  await click("historyOpen");
  assert.equal(get("historyList").children.length,2);
  await get("historyList").children[0].children[1].click();
  assert.ok(text(get("historyDetail")).includes(candidate));
  await get("historyList").children[0].children[2].click();
  assert.equal(get("historyList").children.length,1);
  assert.equal(get("field-f0").value,source.replace(scope,candidate));
  await click("historyClose");
  await click("clear");
  assert.equal(get("field-f0").value,"");
  assert.ok(!get("connectedTools").hidden);
  await click("historyOpen");
  assert.equal(get("historyList").children.length,1);
  await click("historyClose");
  await click("connect");
  assert.equal(calls.at(-1),"disconnect");
  assert.ok(get("connectedTools").hidden);
  assert.equal(get("pairCode").value,"");
  refuse = true;
  await click("connect");
  set("pairCode",code);
  await click("pairSubmit");
  assert.ok(get("offline").textContent.includes("离线"));
  assert.equal(get("pairCode").value,"");
  const count = calls.length;
  await click("copy");
  assert.equal(calls.length,count);
  assert.equal(calls.filter(k=>k==="run").length,2);
  console.log("online opt-in=OK LNA=OK runs=2 facts=OK scope=OK stale-lock=OK apply=OK history=OK offline=OK");
}

run().catch(err => {
  const line = err.stack?.match(/test_online\.cjs:(\d+)/)?.[1];
  console.error("online fixture failed",err.name,line);
  process.exitCode=1;
});
