// The temporary folders of a node test process.
//
// Requiring this file gives the process a run folder under the Compass test
// temp base (`.compass-test-runs/<name>/` beside the repository, or
// `COMPASS_TEST_TMP`) and points TEMP,
// TMP and TMPDIR at it, so `os.tmpdir()` and every child process write there.
// A process that inherits `COMPASS_TEST_RUN_TMP` makes its folder inside that
// run folder instead. The folder is removed when the process exits, read-only
// files included; `COMPASS_TEST_KEEP=1` keeps it. A run folder is named like
// the ones `plugin/cli/runtmp.py` makes, so its sweep removes the folder of a
// killed process after a day.

"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

// Bound here, so a test that stands in for `fs` functions changes nothing below.
const { chmodSync, existsSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, rmSync } = fs;

const RUN_ENV = "COMPASS_TEST_RUN_TMP";

// Give the owner write access to `target` and everything under it.
function makeWritable(target) {
  try {
    const entry = lstatSync(target);
    if (entry.isSymbolicLink()) return;
    chmodSync(target, entry.mode | (entry.isDirectory() ? 0o700 : 0o600));
    if (entry.isDirectory()) for (const name of readdirSync(target)) makeWritable(path.join(target, name));
  } catch (error) { /* the entry is gone or out of reach; the removal reports it */ }
}

// Remove `target` with everything in it. Returns whether it is gone.
function removeTree(target) {
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      rmSync(target, { recursive: true, force: true, maxRetries: 5, retryDelay: 100 });
    } catch (error) {
      makeWritable(target);
    }
    if (!existsSync(target)) return true;
  }
  return false;
}

// `.compass-test-runs/<name>` beside the outermost git work tree around `root`,
// as `tmplib.project_temp` computes it.
function projectTemp(root) {
  let outermost = root;
  for (let folder = path.dirname(root); folder !== path.dirname(folder) && folder !== os.homedir();
    folder = path.dirname(folder)) {
    if (existsSync(path.join(folder, ".git"))) outermost = folder;
  }
  return path.join(path.dirname(outermost), ".compass-test-runs", path.basename(outermost));
}

function createRunFolder() {
  const inherited = process.env[RUN_ENV];
  if (inherited && existsSync(inherited)) return mkdtempSync(path.join(inherited, "node-"));
  const base = process.env.COMPASS_TEST_TMP || projectTemp(path.resolve(__dirname, "..", "..", ".."));
  mkdirSync(base, { recursive: true });
  return mkdtempSync(path.join(base, `run-${Math.floor(Date.now() / 1000)}-${process.pid}-`));
}

const runFolder = createRunFolder();
for (const name of ["TEMP", "TMP", "TMPDIR", RUN_ENV]) process.env[name] = runFolder;

process.on("exit", () => {
  if (process.env.COMPASS_TEST_KEEP) return;
  if (!removeTree(runFolder)) process.stderr.write(`compass test run: could not remove ${runFolder}\n`);
});

// A new temporary folder of this process, removed with it at the latest.
function makeTempDir(prefix) {
  return mkdtempSync(path.join(runFolder, prefix));
}

module.exports = { makeTempDir, removeTree };
