// The node tests leave nothing in the system temp folder: each scenario runs a
// script of its own whose TEMP stands in for the system temp folder and whose
// COMPASS_TEST_TMP names the base of the run folders.

"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const { makeTempDir, removeTree } = require("./tmp_folders.js");

const HELPER = path.join(__dirname, "tmp_folders.js");
const TEST_FOLDERS = [__dirname, path.join(__dirname, "..", "..", "vscode", "tests")];

const LEAVES_FOLDERS = `
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");
const { makeTempDir } = require(${JSON.stringify(HELPER)});
function readOnlyFile(folder) {
  const file = path.join(folder, "read-only");
  fs.writeFileSync(file, "x");
  fs.chmodSync(file, 0o444);
}
readOnlyFile(makeTempDir("made-"));
readOnlyFile(fs.mkdtempSync(path.join(os.tmpdir(), "direct-")));
const child = spawnSync(process.execPath, ["-e",
  "require('node:fs').mkdtempSync(require('node:path').join(require('node:os').tmpdir(), 'child-'))"]);
if (child.status !== 0) process.exit(2);
`;

function runScript(script) {
  const root = makeTempDir("tmp-folders-");
  const systemTemp = path.join(root, "system-temp");
  const base = path.join(root, "base");
  fs.mkdirSync(systemTemp);
  fs.mkdirSync(base);
  const env = { ...process.env, TEMP: systemTemp, TMP: systemTemp, TMPDIR: systemTemp, COMPASS_TEST_TMP: base };
  delete env.COMPASS_TEST_RUN_TMP;
  delete env.COMPASS_TEST_KEEP;
  const done = spawnSync(process.execPath, ["-e", script], { env, encoding: "utf8" });
  return { done, root, systemTemp, base };
}

test("a script leaves neither a temp folder nor a run folder", () => {
  const { done, systemTemp, base } = runScript(LEAVES_FOLDERS);
  assert.equal(done.status, 0, done.stderr);
  assert.deepEqual(fs.readdirSync(systemTemp), []);
  assert.deepEqual(fs.readdirSync(base), []);
});

test("a script that throws still removes its folders", () => {
  const { done, systemTemp, base } = runScript(`${LEAVES_FOLDERS}\nthrow new Error("stop here");`);
  assert.notEqual(done.status, 0);
  assert.match(done.stderr, /stop here/);
  assert.deepEqual(fs.readdirSync(systemTemp), []);
  assert.deepEqual(fs.readdirSync(base), []);
});

test("the default base is the project temp folder", () => {
  const env = { ...process.env };
  delete env.COMPASS_TEST_TMP;
  delete env.COMPASS_TEST_RUN_TMP;
  delete env.GIT_CEILING_DIRECTORIES;
  const script = `const made = require(${JSON.stringify(HELPER)}).makeTempDir("x-");`
    + "process.stdout.write(JSON.stringify([made, process.env.GIT_CEILING_DIRECTORIES]))";
  const done = spawnSync(process.execPath, ["-e", script], { env, encoding: "utf8" });
  assert.equal(done.status, 0, done.stderr);
  const [made, ceiling] = JSON.parse(done.stdout);
  const base = path.resolve(__dirname, "..", "..", "..", ".tmp-tests");
  assert.equal(path.relative(base, made).startsWith(".."), false, made);
  assert.equal(ceiling, base);
});

test("a project temp base is kept out of git", () => {
  const base = path.join(makeTempDir("project-"), ".tmp-tests");
  const env = { ...process.env, COMPASS_TEST_TMP: base };
  delete env.COMPASS_TEST_RUN_TMP;
  const done = spawnSync(process.execPath, ["-e", `require(${JSON.stringify(HELPER)})`], { env, encoding: "utf8" });
  assert.equal(done.status, 0, done.stderr);
  assert.deepEqual(fs.readdirSync(base), [".gitignore"]);
  assert.equal(fs.readFileSync(path.join(base, ".gitignore"), "utf8"), "*\n");
});

test("removeTree removes a tree of read-only files", () => {
  const root = makeTempDir("read-only-");
  const inner = path.join(root, "a", "b");
  fs.mkdirSync(inner, { recursive: true });
  fs.writeFileSync(path.join(inner, "object"), "x");
  fs.chmodSync(path.join(inner, "object"), 0o444);
  assert.equal(removeTree(root), true);
  assert.equal(fs.existsSync(root), false);
});

test("every node test takes its temp folders from tmp_folders.js", () => {
  const own = new Set([HELPER, __filename]);
  const offenders = TEST_FOLDERS.flatMap((folder) => fs.readdirSync(folder)
    .filter((name) => name.endsWith(".js"))
    .map((name) => path.join(folder, name)))
    .filter((file) => !own.has(file) && /tmpdir\(|mkdtemp/.test(fs.readFileSync(file, "utf8")));
  assert.deepEqual(offenders, []);
});
