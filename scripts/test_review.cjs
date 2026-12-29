"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");

require(path.join(__dirname, "static", "review.js"));
const review = globalThis.PaperReview;
const RUN_ID = "0123456789abcdef0123456789abcdef";
const STREAM_ERROR = "流读取失败";

assert.ok(review && Object.isFrozen(review));
assert.deepEqual(Object.keys(review).sort(), ["lockReason", "readStream", "replaceRange"]);

function frame(event, data, ending = "\n") {
  const json = JSON.stringify(data, null, 2);
  return [`event: ${event}`, ...json.split("\n").map(line => `data: ${line}`), ""].join(ending) + ending;
}

function validStream(ending = "\n") {
  return `: pulse${ending}${ending}` +
    frame("status", {run_id: RUN_ID, state: "running"}, ending) +
    frame("status", {run_id: RUN_ID, state: "checking"}, ending) +
    frame("delta", {run_id: RUN_ID, text: "甲😀"}, ending) +
    frame("terminal", {run_id: RUN_ID, state: "completed", code: "done_ok"}, ending);
}

function makeResponse(chunks, options = {}) {
  let offset = 0;
  const state = options.state || {eof: false, reads: 0, released: false};
  const response = {
    ok: options.ok !== undefined ? options.ok : true,
    headers: {get: () => options.type || "text/event-stream; charset=utf-8"},
    body: {
      getReader() {
        return {
          async read() {
            state.reads += 1;
            if (options.readError) throw new Error(options.readError);
            if (offset < chunks.length) return {done: false, value: chunks[offset++]};
            state.eof = true;
            return {done: true};
          },
          releaseLock() { state.released = true; }
        };
      }
    }
  };
  return {response, state};
}

function byteChunks(text, everyByte = false) {
  const bytes = new TextEncoder().encode(text);
  if (everyByte) return Array.from(bytes, byte => Uint8Array.of(byte));
  return [bytes];
}

async function consume(chunks, expected = true, options = {}) {
  const {response, state} = makeResponse(chunks, options);
  const seen = [];
  if (!expected) {
    await assert.rejects(
      review.readStream(response, (event, data) => seen.push({event, data, eof: state.eof})),
      error => error instanceof Error && error.message === STREAM_ERROR
    );
    return {seen, state};
  }
  const result = await review.readStream(response, (event, data) => {
    seen.push({event, data, eof: state.eof});
  });
  return {result, seen, state};
}

async function streamChecks() {
  for (const ending of ["\n", "\r", "\r\n"]) {
    const output = await consume(byteChunks(validStream(ending), true));
    assert.equal(output.result.state, "completed");
    assert.deepEqual(output.seen.map(item => item.event), ["status", "status", "delta", "terminal"]);
    assert.ok(output.seen.every(item => item.data.run_id === RUN_ID));
    assert.equal(output.seen.at(-1).eof, true);
    assert.equal(output.state.released, true);
  }

  const splitText =
    frame("status", {run_id: RUN_ID, state: "running"}, "\r\n") +
    frame("delta", {run_id: RUN_ID, text: "甲\n😀"}, "\r\n") +
    frame("terminal", {run_id: RUN_ID, state: "stopped"}, "\r\n");
  const splitOutput = await consume(byteChunks(splitText, false));
  assert.equal(splitOutput.result.state, "stopped");
  assert.equal(splitOutput.seen[1].data.text, "甲\n😀");

  const terminalChunk = byteChunks(
    frame("status", {run_id: RUN_ID, state: "running"}) +
    frame("terminal", {run_id: RUN_ID, state: "failed", code: "engine_error"})
  );
  const terminalSeen = {eof: false};
  const terminalResponse = makeResponse(terminalChunk, {state: terminalSeen});
  const terminalEvents = [];
  const terminalResult = await review.readStream(terminalResponse.response, (event, data) => {
    terminalEvents.push({event, data, eof: terminalSeen.eof});
  });
  assert.equal(terminalResult.state, "failed");
  assert.equal(terminalEvents.at(-1).event, "terminal");
  assert.equal(terminalEvents.at(-1).eof, true);

  const wrongType = makeResponse(byteChunks(validStream()), {type: "application/json"});
  await assert.rejects(review.readStream(wrongType.response, () => {}), error => error.message === STREAM_ERROR);
  const badStatus = makeResponse(byteChunks(validStream()), {ok: false});
  await assert.rejects(review.readStream(badStatus.response, () => {}), error => error.message === STREAM_ERROR);
  await consume(byteChunks(frame("status", {run_id: RUN_ID, state: "running"})), false);

  const badCases = [
    frame("delta", {run_id: RUN_ID, text: "no first"}) + frame("terminal", {run_id: RUN_ID, state: "completed"}),
    frame("status", {run_id: RUN_ID, state: "running"}) + frame("status", {run_id: RUN_ID, state: "running"}),
    frame("status", {run_id: RUN_ID, state: "running"}) + frame("delta", {run_id: "fedcba9876543210fedcba9876543210", text: "x"}),
    frame("status", {run_id: RUN_ID, state: "running"}) + frame("other", {run_id: RUN_ID, state: "checking"}),
    frame("status", {run_id: RUN_ID, state: "running"}) + frame("terminal", {run_id: RUN_ID, state: "checking"}),
    frame("status", {run_id: RUN_ID, state: "running"}) + frame("terminal", {run_id: RUN_ID, state: "completed", code: "Bad-code"}),
    frame("status", {run_id: RUN_ID, state: "running"}) + frame("delta", {run_id: RUN_ID, text: ""}),
    frame("status", {run_id: RUN_ID, state: "running"}) + frame("terminal", {run_id: RUN_ID, state: "completed"}) +
      frame("delta", {run_id: RUN_ID, text: "late"}),
    "event: status\ndata: {\"run_id\":\"" + RUN_ID + "\",\"state\":\"running\"}\n"
  ];
  for (const item of badCases) await consume(byteChunks(item), false);

  await consume([Uint8Array.of(0xe4), Uint8Array.of(0x00)], false);
  await consume([], false, {readError: "hidden read detail"});
  await consume(byteChunks(":" + "x".repeat(8 * 1024 * 1024 + 1) + "\n\n"), false);

  const commentAfterTerminal = await consume(byteChunks(
    frame("status", {run_id: RUN_ID, state: "running"}) +
    frame("terminal", {run_id: RUN_ID, state: "completed"}) + ": end\n\n"
  ));
  assert.equal(commentAfterTerminal.result.state, "completed");
}

function fixture() {
  const point = {
    task: "task-a",
    slot: "slot-a",
    version: "local-rev-2",
    start: 1,
    end: 2,
    source: "甲😀乙"
  };
  return {
    ticket: {...point},
    current: {...point},
    record: {
      meta: {state: "completed", conflict: false, run_id: "stream-run"},
      snapshot: {...point},
      candidate: {text: "新😀", draft: false},
      gates: {status: "WARN", upstream: {status: "PASS"}, personal: {status: "WARN"}}
    }
  };
}

function clone(value) {
  return JSON.parse(JSON.stringify(value));
}

function lockChecks() {
  const state = fixture();
  const before = clone(state);
  assert.equal(review.lockReason(state.ticket, state.current, state.record), "");
  assert.equal(review.replaceRange(state.ticket, state.current, state.record, true), "甲新😀乙");
  assert.deepEqual(state, before);
  assert.throws(() => review.replaceRange(state.ticket, state.current, state.record, false), /回填/);
  assert.throws(() => review.replaceRange(state.ticket, state.current, state.record, 1), /回填/);

  const cases = [
    ["version", value => { value.current.version = "local-rev-3"; }],
    ["task", value => { value.current.task = "task-b"; }],
    ["slot", value => { value.current.slot = "slot-b"; }],
    ["range", value => { value.current.start = 0; }],
    ["source", value => { value.current.source = "甲😀丁"; }],
    ["snapshot", value => { value.record.snapshot.version = "local-rev-3"; }],
    ["state", value => { value.record.meta.state = "blocked"; }],
    ["conflict", value => { value.record.meta.conflict = true; }],
    ["run", value => { delete value.record.meta.run_id; }],
    ["draft", value => { value.record.candidate.draft = true; }],
    ["empty", value => { value.record.candidate.text = "  \n"; }],
    ["gatesMissing", value => { delete value.record.gates.personal; }],
    ["gatesBlocked", value => { value.record.gates.upstream.status = "BLOCKED"; }]
  ];
  for (const [name, change] of cases) {
    const value = fixture();
    change(value);
    const reason = review.lockReason(value.ticket, value.current, value.record);
    assert.ok(reason && /[\u4e00-\u9fff]/u.test(reason), name);
    assert.throws(() => review.replaceRange(value.ticket, value.current, value.record, true), /回填/);
  }

  const malformed = fixture();
  malformed.ticket.version = "";
  assert.ok(review.lockReason(malformed.ticket, malformed.current, malformed.record));
  malformed.ticket.start = -1;
  assert.ok(review.lockReason(malformed.ticket, malformed.current, malformed.record));
  malformed.ticket.end = 99;
  assert.ok(review.lockReason(malformed.ticket, malformed.current, malformed.record));

  const warning = fixture();
  warning.record.gates.status = "PASS";
  warning.record.gates.upstream.status = "WARN";
  warning.record.gates.personal.status = "PASS";
  assert.equal(review.lockReason(warning.ticket, warning.current, warning.record), "");

  const missingRecord = fixture();
  assert.ok(review.lockReason(missingRecord.ticket, missingRecord.current, null));
  assert.ok(review.lockReason(null, missingRecord.current, missingRecord.record));
}

Promise.resolve()
  .then(streamChecks)
  .then(lockChecks)
  .then(() => console.log("review stream=OK utf8=OK boundaries=OK fill-guards=OK"))
  .catch(error => {
    console.error("review checks failed", error.message);
    process.exitCode = 1;
  });
