"use strict";
// Evaluate only the libraries embedded in the product; the oracle independently reads the upstream page.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {webcrypto} = require("node:crypto");
const {html,page} = JSON.parse(fs.readFileSync(0,"utf8"));
const oracle = require("./native_oracle.cjs")(html);

async function verify() {
  const bundle = page.match(/<script>([\s\S]*?)<\/script>/)[1];
  const catalog = page.match(/<script id="catalog" type="application\/json">([\s\S]*?)<\/script>/)[1];
  const split = bundle.lastIndexOf("\n(async () => {");
  assert.ok(split > 0);
  const sandbox = vm.createContext({crypto:webcrypto,TextEncoder,TextDecoder,URLSearchParams});
  vm.runInContext(bundle.slice(0,split),sandbox,{timeout:10000});
  const {data,pack,reviewSlots} = JSON.parse(catalog);
  assert.equal(Object.keys(reviewSlots).length,45);
  const engine = await sandbox.PaperEngine.prepare(data,pack);
  assert.equal(engine.report.issues.length,0);
  const modes = new Set();
  let count = 0;
  for (const item of oracle.cases) {
    const original = oracle.render(item);
    const actual = engine.render({...item,mode:"native",options:{W1:true,W2:true,W3:true,W4:true},
      variant:"clean",addition:"ADD-C"});
    assert.ok(Buffer.from(actual,"utf8").equals(Buffer.from(original,"utf8")),"native mismatch");
    modes.add([item.lang,item.selectedId,item.preset].join("."));
    count++;
  }
  assert.equal(count,2752);
  assert.equal(modes.size,344);
  for (const lang of ["zh","en"]) {
    const ds = data[lang];
    assert.equal(ds.directTasks.length,17);
    assert.ok(!ds.directTasks.includes("6.7") && !ds.directTasks.includes("9.1"));
    for (const task of ds.tasks) {
      const keys = oracle.fields(lang,task.id).map(field => field.key);
      assert.ok(reviewSlots[task.id].every(key => keys.includes(key)));
      const original = oracle.cases.find(test=>test.lang===lang && test.selectedId===task.id);
      assert.equal(engine.render({...original,mode:"native"}).includes(ds.direct),ds.directTasks.includes(task.id));
    }
  }
  assert.deepEqual(reviewSlots["6.2"],["f1"]);
  assert.deepEqual(reviewSlots["7.1"],["f1"]);
  assert.deepEqual(reviewSlots["9.1"],["f3"]);
  console.log("product oracle native=2752/2752 byte-differences=0 combinations=344 direct=17 exceptions=2");
}
verify().catch(e => {
  console.error("product oracle failed",e.name,e.stack?.match(/test_product\.cjs:(\d+)/)?.[1]);
  process.exitCode=1;
});
