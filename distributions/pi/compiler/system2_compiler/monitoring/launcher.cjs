// Shared by Pi and the three command-hook hosts. Never pass event text in argv.
const { execFile } = require("node:child_process");
const { existsSync } = require("node:fs");
const { delimiter, isAbsolute, join, resolve } = require("node:path");

const windows = process.platform === "win32";
const probe = "import json,sys;print(json.dumps(sys.executable if sys.version_info >= (3,11) else None))";
const normalize = dir => windows ? resolve(dir).toLowerCase() : resolve(dir);
const paths = (process.env.PATH || "").split(delimiter)
  .filter(dir => isAbsolute(dir) && normalize(dir) !== normalize(process.cwd()));

async function discover() {
  const candidates = windows ? ["python.exe", "py.exe", "python3.exe"] : ["python3", "python"];
  const deadline = Date.now() + 1500;
  for (const name of candidates) {
    for (const dir of paths) {
      const file = join(dir, name);
      if (!existsSync(file)) continue;
      const timeout = Math.min(900, deadline - Date.now());
      if (timeout <= 0) return;
      const prefix = name === "py.exe" ? ["-3"] : [];
      const executable = await new Promise(done => {
        execFile(file, [...prefix, "-ISB", "-c", probe], { timeout, killSignal: "SIGKILL", windowsHide: true }, (err, out) => {
          if (!err) {
            try {
              const path = JSON.parse(out);
              if (typeof path === "string" && isAbsolute(path) && existsSync(path) &&
                  (!windows || /\.exe$/i.test(path))) return done(path);
            } catch { /* Not a usable interpreter. */ }
          }
          done();
        });
      });
      if (executable) return executable;
    }
  }
}

let python;
async function request(host, input, parent = process.ppid) {
  if (process.env.S2_META_REVIEW) return {};
  python ??= await discover();
  if (!python) return { notice: "System2 monitor unavailable: Python 3.11+ not found on PATH." };
  return new Promise(done => {
    const child = execFile(python, ["-ISB", join(__dirname, "hook.py"), host, String(parent)],
      { timeout: 3000, killSignal: "SIGKILL", windowsHide: true }, (err, out) => {
        if (err) {
          python = undefined;
          return done({ notice: err.killed ? "System2 monitor hook timed out." : "System2 monitor hook startup failed." });
        }
        try {
          const result = JSON.parse(out);
          if (result && typeof result === "object" && !Array.isArray(result) &&
              ["notice", "advice", "assignment"].every(k => !(k in result) || typeof result[k] === "string")) {
            return done(result);
          }
        } catch { /* Do not echo stdout, stderr or event contents. */ }
        done({ notice: "System2 monitor communication failed: invalid hook response." });
      });
    child.stdin?.on("error", () => {}).end(input);
  });
}

module.exports = { request };

if (require.main === module) {
  let input = "";
  process.stdin.setEncoding("utf8").on("data", chunk => { input += chunk; }).on("end", async () => {
    const host = process.argv[2];
    const parent = !windows && host === "agy" && /^\d+$/.test(process.argv[3]) ? process.argv[3] : undefined;
    const result = await request(host, input, parent);
    if (!result.notice) return console.log(JSON.stringify(result));
    // Launch failures should not emit a warning on every unmonitored hook.
    let event;
    try { event = JSON.parse(input); } catch { return console.log("{}"); }
    const prompt = host === "agy" ? event?.lastUserInput : event?.prompt;
    if (!/^(?:\/system2(?::run)?|\$system2:system2)\s+(?:--no-default\s+)?--monitor(?:\s|$)/.test(prompt)) {
      return console.log("{}");
    }
    console.log(JSON.stringify(host === "agy"
      ? { injectSteps: [{ systemMessage: { systemMessage: result.notice } }] }
      : { systemMessage: result.notice }));
  });
}
