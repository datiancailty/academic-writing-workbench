"use strict";
const fs = require("node:fs");
if (!globalThis.crypto) globalThis.crypto = require("node:crypto").webcrypto;
require("./static/engine.js");
const {data, pack} = JSON.parse(fs.readFileSync(0, "utf8"));
PaperEngine.prepare(data, pack).then(engine => {
  process.stdout.write(JSON.stringify(engine.report));
}).catch(() => {
  process.stderr.write("Invalid validation input.\n");
  process.exitCode = 1;
});
