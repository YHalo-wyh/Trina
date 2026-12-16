// Trina Bun kernel 驱动：stdin/stdout 逐行 JSON 协议。
// 宿主发 {"type":"exec","id":n,"code":"..."}；驱动回 exec_result。
// 内核代码可调用 globalThis.callTool(name, params)（返回 Promise）。
import * as readline from "node:readline";
import * as vm from "node:vm";

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
let outBuffer = [];
const pending = new Map();
let seq = 0;

function send(payload) {
  process.stdout.write(JSON.stringify(payload) + "\n");
}

globalThis.callTool = (name, params = {}) => {
  const id = `tc-${seq++}`;
  send({ type: "tool_call", id, name, params });
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
};

const originalConsole = {
  log: console.log, info: console.info, warn: console.warn, error: console.error,
};

function captureConsole() {
  const push = (...args) => outBuffer.push(args.map((a) =>
    typeof a === "string" ? a : (() => { try { return JSON.stringify(a); } catch { return String(a); } })()).join(" ") + "\n");
  console.log = push;
  console.info = push;
  console.warn = push;
  console.error = push;
}

function restoreConsole() {
  console.log = originalConsole.log;
  console.info = originalConsole.info;
  console.warn = originalConsole.warn;
  console.error = originalConsole.error;
}

async function runExec(msg) {
  outBuffer = [];
  captureConsole();
  let ok = true, error = "", value = "";
  try {
    let v;
    try {
      v = vm.runInThisContext(msg.code);
    } catch (e) {
      if (e instanceof SyntaxError && /\bawait\b/.test(String(msg.code))) {
        v = vm.runInThisContext(`(async () => { ${msg.code}\n })()`);
      } else {
        throw e;
      }
    }
    if (v && typeof v.then === "function") {
      v = await v;
    }
    if (v !== undefined) {
      value = String(v);
    }
  } catch (e) {
    ok = false;
    error = String((e && e.stack) || e);
  }
  restoreConsole();
  send({ type: "exec_result", id: msg.id, ok, stdout: outBuffer.join(""), stderr: "", error, value });
}

rl.on("line", (line) => {
  let msg;
  try {
    msg = JSON.parse(line);
  } catch {
    return;
  }
  if (msg.type === "tool_result") {
    const p = pending.get(msg.id);
    if (p) {
      pending.delete(msg.id);
      if (msg.ok) p.resolve(msg.result);
      else p.reject(new Error(msg.error || "tool failed"));
    }
    return;
  }
  if (msg.type === "exec") {
    runExec(msg);
  }
});
