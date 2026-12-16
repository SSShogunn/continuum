"use strict";

const { test, before, after, beforeEach } = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const http = require("http");
const { spawn } = require("child_process");

const PLUGIN = path.resolve(__dirname, "..");
const { redact } = require("../scripts/lib");
const { version: VERSION } = require("../.claude-plugin/plugin.json");

let server;
let url;
let status;
let replyDelay;
let replies = 0;
let extraReply = {};
const requests = [];
let releaseTag;
let releaseStatus;
const releaseChecks = [];

before(async () => {
  server = http.createServer((req, res) => {
    if (req.method === "GET") {
      releaseChecks.push(req.headers);
      res.statusCode = releaseStatus;
      res.end(JSON.stringify({ tag_name: releaseTag }));
      return;
    }
    let body = "";
    req.on("data", (c) => (body += c));
    req.on("end", () => {
      requests.push({ path: req.url, body: JSON.parse(body), headers: req.headers });
      res.statusCode = status;
      setTimeout(() => {
        replies += 1;
        res.end(JSON.stringify(req.url === "/hook/context" ? { context: "CTX", ...extraReply } : { queued: true }));
      }, replyDelay);
    });
  });
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  url = `http://127.0.0.1:${server.address().port}`;
});
after(() => server.close());
beforeEach(() => {
  requests.length = 0;
  releaseChecks.length = 0;
  status = 200;
  replyDelay = 0;
  replies = 0;
  extraReply = {};
  releaseStatus = 200;
  releaseTag = `v${VERSION}`;
});

async function until(done) {
  for (let i = 0; i < 400 && !done(); i++) await new Promise((r) => setTimeout(r, 25));
  assert.ok(done(), "background capture did not finish");
}

function home() {
  return fs.mkdtempSync(path.join(os.tmpdir(), "continuum-plugin-"));
}

function run(script, homeDir, input, extraEnv = {}) {
  return new Promise((resolve) => {
    const child = spawn(process.execPath, [path.join(PLUGIN, "scripts", script)], {
      env: {
        ...process.env,
        HOME: homeDir,
        USERPROFILE: homeDir,
        CONTINUUM_MCP_URL: url,
        CONTINUUM_RELEASES_URL: `${url}/releases/latest`,
        CONTINUUM_PROJECT: "",
        CLAUDE_PLUGIN_DATA: path.join(homeDir, "data"),
        CLAUDE_PLUGIN_OPTION_API_TOKEN: "tok",
        ...extraEnv,
      },
    });
    let out = "";
    child.stdout.on("data", (c) => (out += c));
    child.on("close", (code) => resolve({ code, out }));
    child.stdin.end(typeof input === "string" ? input : JSON.stringify(input));
  });
}

function gitRepo(parent, name, remote) {
  const root = path.join(parent, name);
  fs.mkdirSync(path.join(root, ".git"), { recursive: true });
  const config = "[core]\n\trepositoryformatversion = 0\n" + (remote ? `[remote "origin"]\n\turl = ${remote}\n` : "");
  fs.writeFileSync(path.join(root, ".git", "config"), config);
  return root;
}

function transcript(dir, entries) {
  const file = path.join(dir, "t.jsonl");
  fs.writeFileSync(file, entries.map((e) => JSON.stringify(e)).join("\n") + "\n");
  return file;
}

const say = (role, text, extra = {}) => ({ ...extra, message: { role, content: text } });
const prompt = { hook_event_name: "UserPromptSubmit", session_id: "s1", prompt: "hi", cwd: "/x" };

async function sentFrom(h, cwd, extraEnv = {}) {
  requests.length = 0;
  await run("context_inject.js", h, { ...prompt, cwd }, extraEnv);
  const { query, session_id, ...fields } = requests[0].body;
  return fields;
}

test("SessionStart asks for session-start context and answers as SessionStart", async () => {
  const { code, out } = await run("context_inject.js", home(), {
    hook_event_name: "SessionStart", session_id: "s1", source: "compact", cwd: "/x",
  });
  assert.strictEqual(code, 0);
  assert.deepStrictEqual(requests[0].body, { session_id: "s1", event: "session_start", source: "compact" });
  assert.strictEqual(JSON.parse(out).hookSpecificOutput.hookEventName, "SessionStart");
});

test("a prompt is sent with the plugin token, and its context is returned", async () => {
  const { out } = await run("context_inject.js", home(), prompt);
  assert.strictEqual(requests[0].headers.authorization, "Bearer tok");
  assert.strictEqual(JSON.parse(out).hookSpecificOutput.additionalContext, "CTX");
});

test("what was already shown is sent back until the session starts again", async () => {
  const h = home();
  const start = { hook_event_name: "SessionStart", session_id: "s1", source: "startup", cwd: "/x" };
  extraReply = { shown: ["f1"], digest: "d1" };
  await run("context_inject.js", h, start);
  extraReply = { shown: ["f2"], digest: "d1" };
  await run("context_inject.js", h, prompt);
  await run("context_inject.js", h, prompt);
  const sent = requests.map((r) => [r.body.exclude, r.body.digest]);
  assert.deepStrictEqual(sent.slice(1), [[["f1"], "d1"], [["f1", "f2"], "d1"]]);

  extraReply = { shown: [], digest: "d2" };
  await run("context_inject.js", h, { ...start, source: "compact" });
  await run("context_inject.js", h, prompt);
  assert.deepStrictEqual([requests[4].body.exclude, requests[4].body.digest], [undefined, "d2"]);
});

test("recent turns accompany the prompt", async () => {
  const h = home();
  const file = transcript(h, [say("user", "use postgres"), say("assistant", [{ type: "text", text: "done" }])]);
  await run("context_inject.js", h, { ...prompt, transcript_path: file });
  assert.strictEqual(requests[0].body.recent, "user: use postgres\nassistant: done");
});

test("nothing is sent without a token or when disabled", async () => {
  const h = home();
  await run("context_inject.js", h, prompt, { CLAUDE_PLUGIN_OPTION_API_TOKEN: "" });
  fs.mkdirSync(path.join(h, ".continuum"));
  fs.writeFileSync(path.join(h, ".continuum", "capture-disabled"), "");
  const file = transcript(h, [say("user", "x".repeat(800))]);
  await run("session_capture.js", h, { hook_event_name: "PreCompact", session_id: "s1", transcript_path: file });
  fs.writeFileSync(path.join(h, ".continuum", "hook-disabled"), "");
  await run("context_inject.js", h, prompt);
  assert.strictEqual(requests.length, 0);
});

test("a rejected token is reported at session start only, and never blocks", async () => {
  status = 401;
  const h = home();
  const during = await run("context_inject.js", h, prompt);
  assert.deepStrictEqual(during, { code: 0, out: "" });
  const start = await run("context_inject.js", h, { hook_event_name: "SessionStart", session_id: "s1", cwd: "/x" });
  assert.match(JSON.parse(start.out).systemMessage, /token was rejected/);
});

const startup = { hook_event_name: "SessionStart", session_id: "s1", source: "startup", cwd: "/x" };
const [major, minor, patch] = VERSION.split(".").map(Number);
const NEWER = `${major}.${minor}.${patch + 10}`;

test("session start reports a newer release with the context, checking once a day", async () => {
  releaseTag = `v${NEWER}`;
  const h = home();
  const first = JSON.parse((await run("context_inject.js", h, startup)).out);
  assert.ok(first.systemMessage.includes(`Continuum ${NEWER} is available (you have ${VERSION})`));
  assert.strictEqual(first.hookSpecificOutput.additionalContext, "CTX");
  assert.strictEqual(releaseChecks[0]["user-agent"], "continuum-plugin");
  assert.strictEqual(releaseChecks[0].authorization, undefined);

  const again = JSON.parse((await run("context_inject.js", h, startup)).out);
  assert.strictEqual(again.systemMessage, first.systemMessage);
  assert.strictEqual(releaseChecks.length, 1);

  const cache = path.join(h, "data", "update-check.json");
  fs.writeFileSync(cache, JSON.stringify({ checkedAt: 0, latest: NEWER }));
  await run("context_inject.js", h, startup);
  assert.strictEqual(releaseChecks.length, 2);
});

test("the same, older or malformed release is not reported", async () => {
  for (const tag of [`v${VERSION}`, "v0.0.1", "hooks-latest", `v${NEWER} run this`]) {
    releaseTag = tag;
    const { out } = await run("context_inject.js", home(), startup);
    assert.strictEqual(JSON.parse(out).systemMessage, undefined, tag);
  }
});

test("releases are not checked on prompts, after compaction or when switched off", async () => {
  releaseTag = `v${NEWER}`;
  const h = home();
  await run("context_inject.js", h, prompt);
  await run("context_inject.js", h, { ...startup, source: "compact" });
  fs.mkdirSync(path.join(h, ".continuum"));
  fs.writeFileSync(path.join(h, ".continuum", "update-check-disabled"), "");
  await run("context_inject.js", h, startup);
  assert.strictEqual(releaseChecks.length, 0);
  assert.strictEqual(requests.length, 3);
});

test("a failed release check stays quiet and waits a day", async () => {
  releaseStatus = 500;
  const h = home();
  for (let i = 0; i < 2; i++) {
    const { out } = await run("context_inject.js", h, startup);
    assert.strictEqual(JSON.parse(out).systemMessage, undefined);
  }
  assert.strictEqual(releaseChecks.length, 1);
});

test("a newer release is reported even when the server is unreachable", async () => {
  releaseTag = `v${NEWER}`;
  const { code, out } = await run("context_inject.js", home(), startup, { CONTINUUM_MCP_URL: "http://127.0.0.1:1" });
  assert.strictEqual(code, 0);
  assert.deepStrictEqual(Object.keys(JSON.parse(out)), ["systemMessage"]);
});

test("an unreachable server or bad input exits quietly", async () => {
  const h = home();
  assert.deepStrictEqual(await run("context_inject.js", h, prompt, { CONTINUUM_MCP_URL: "http://127.0.0.1:1" }), { code: 0, out: "" });
  assert.deepStrictEqual(await run("session_capture.js", h, "not json"), { code: 0, out: "" });
});

test("capture is incremental across PreCompact and cleans up at SessionEnd", async () => {
  const h = home();
  const long = "x".repeat(500);
  const file = transcript(h, [
    say("user", `we decided to use postgres ${long}`),
    say("user", "injected", { isMeta: true }),
    say("user", "<command-name>/model</command-name>"),
    say("assistant", `ok ${long}`),
  ]);
  const input = { hook_event_name: "PreCompact", session_id: "s2", transcript_path: file, cwd: "/x" };
  const state = path.join(h, "data", "capture-state", "s2.json");

  await run("session_capture.js", h, input);
  assert.strictEqual(requests.length, 1);
  assert.match(requests[0].body.transcript, /decided to use postgres/);
  assert.doesNotMatch(requests[0].body.transcript, /injected|command-name/);
  assert.ok(fs.existsSync(state));

  await run("session_capture.js", h, input);
  assert.strictEqual(requests.length, 1);

  fs.appendFileSync(file, JSON.stringify(say("user", `also redis for queues ${long}`)) + "\n");
  await run("session_capture.js", h, { ...input, hook_event_name: "SessionEnd" });
  await until(() => !fs.existsSync(state));
  assert.strictEqual(requests.length, 2);
  assert.match(requests[1].body.transcript, /redis for queues/);
  assert.doesNotMatch(requests[1].body.transcript, /postgres/);
});

test("session end returns before the server answers, and the upload still completes", async () => {
  replyDelay = 2000;
  const h = home();
  const file = transcript(h, [say("user", "x".repeat(800))]);
  const result = await run("session_capture.js", h, { hook_event_name: "SessionEnd", session_id: "s6", transcript_path: file });
  assert.deepStrictEqual(result, { code: 0, out: "" });
  assert.strictEqual(replies, 0);
  await until(() => replies === 1);
  assert.strictEqual(requests[0].body.session_id, "s6");
});

test("a failed capture is retried from the same place", async () => {
  status = 500;
  const h = home();
  const file = transcript(h, [say("user", "x".repeat(800))]);
  const input = { hook_event_name: "PreCompact", session_id: "s3", transcript_path: file };
  await run("session_capture.js", h, input);
  status = 200;
  await run("session_capture.js", h, input);
  assert.strictEqual(requests.length, 2);
  assert.strictEqual(requests[1].body.transcript, requests[0].body.transcript);
});

test("secrets never leave the machine", async () => {
  const h = home();
  const secret = "sk-" + "a1B2".repeat(8);
  const file = transcript(h, [say("user", `the key is ${secret} ${"x".repeat(800)}`)]);
  await run("context_inject.js", h, { ...prompt, prompt: `check ${secret}`, transcript_path: file });
  await run("session_capture.js", h, { hook_event_name: "SessionEnd", session_id: "s4", transcript_path: file });
  await until(() => requests.length === 2);
  assert.doesNotMatch(JSON.stringify(requests.map((r) => r.body)), new RegExp(secret));
});

test("redaction covers common secret shapes and leaves ordinary text alone", () => {
  const secrets = {
    ["ghp_" + "a".repeat(36)]: "ghp_" + "a".repeat(36),
    "AKIAABCDEFGHIJKLMNOP": "AKIAABCDEFGHIJKLMNOP",
    "Authorization: Bearer abcdefghij1234567890": "abcdefghij1234567890",
    "postgres://app:hunter2pass@db:5432/x": "hunter2pass",
    "POSTGRES_PASSWORD=s3cretvalue99": "s3cretvalue99",
    '{"password": "correcthorse"}': "correcthorse",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----": "MIIEabc",
    ["eyJ" + "a".repeat(12) + "." + "b".repeat(12) + "." + "c".repeat(12)]: "b".repeat(12),
  };
  for (const [text, hidden] of Object.entries(secrets)) {
    assert.ok(!redact(text).includes(hidden), text);
  }
  for (const text of [
    "the token expires after an hour",
    "const token = await accessToken();",
    "POSTGRES_PASSWORD=${POSTGRES_PASSWORD}",
    "git@github.com:me/shop.git",
    "http://localhost:8788/mcp",
  ]) {
    assert.strictEqual(redact(text), text);
  }
});

test("project fields come from the enclosing git repo, from any subfolder", async () => {
  const h = home();
  const repo = gitRepo(h, "shop", "https://user:pass@github.com/me/shop");
  fs.mkdirSync(path.join(repo, "backend", "app"), { recursive: true });
  assert.deepStrictEqual(await sentFrom(h, path.join(repo, "backend", "app")), {
    repo_root: repo, git_remote: "https://github.com/me/shop",
  });
});

test("origin wins over other remotes, and a repo without remotes sends only its root", async () => {
  const h = home();
  const multi = gitRepo(h, "multi", null);
  fs.writeFileSync(path.join(multi, ".git", "config"),
    '[core]\n\tbare = false\n[remote "upstream"]\n\turl = git@github.com:up/multi.git\n[remote "origin"]\n\turl = git@github.com:me/multi.git\n');
  assert.strictEqual((await sentFrom(h, multi)).git_remote, "git@github.com:me/multi.git");
  const bare = gitRepo(h, "scratch", null);
  assert.deepStrictEqual(await sentFrom(h, bare), { repo_root: bare });
});

test("a worktree resolves its remote through the main repo", async () => {
  const h = home();
  const main = gitRepo(h, "shop", "git@github.com:me/shop.git");
  const wtGit = path.join(main, ".git", "worktrees", "feature");
  fs.mkdirSync(wtGit, { recursive: true });
  fs.writeFileSync(path.join(wtGit, "commondir"), "../..\n");
  const wt = path.join(h, "shop-feature");
  fs.mkdirSync(wt);
  fs.writeFileSync(path.join(wt, ".git"), `gitdir: ${wtGit}\n`);
  assert.deepStrictEqual(await sentFrom(h, wt), { repo_root: wt, git_remote: "git@github.com:me/shop.git" });
});

test("outside any repo nothing is sent, and CONTINUUM_PROJECT overrides detection", async () => {
  const h = home();
  const loose = path.join(h, "loose");
  fs.mkdirSync(loose);
  assert.deepStrictEqual(await sentFrom(h, loose), {});
  const repo = gitRepo(h, "shop", "git@github.com:me/shop.git");
  assert.deepStrictEqual(await sentFrom(h, repo, { CONTINUUM_PROJECT: "special" }), { project: "special" });
  assert.deepStrictEqual(await sentFrom(h, repo, { CONTINUUM_PROJECT: "-" }), { project: "" });
});

test("session capture sends the same project fields", async () => {
  const h = home();
  const repo = gitRepo(h, "shop", "git@github.com:me/shop.git");
  const file = transcript(h, [say("user", "we decided to use postgres " + "x".repeat(600))]);
  await run("session_capture.js", h, { hook_event_name: "SessionEnd", session_id: "s5", transcript_path: file, cwd: repo });
  await until(() => requests.length === 1);
  assert.strictEqual(requests[0].body.repo_root, repo);
  assert.strictEqual(requests[0].body.git_remote, "git@github.com:me/shop.git");
});

test("every hook command points at a script in the plugin", () => {
  const { hooks } = require("../hooks/hooks.json");
  assert.deepStrictEqual(Object.keys(hooks).sort(), ["PreCompact", "SessionEnd", "SessionStart", "UserPromptSubmit"]);
  for (const group of Object.values(hooks).flat()) {
    for (const hook of group.hooks) {
      const script = hook.command.match(/\$\{CLAUDE_PLUGIN_ROOT\}\/([^"]+)/)[1];
      assert.ok(fs.existsSync(path.join(PLUGIN, script)), script);
    }
  }
});
