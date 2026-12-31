#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");
const {
  DATA_DIR,
  USER_DIR,
  apiToken,
  captureOff,
  disabled,
  excluded,
  post,
  projectFields,
  redact,
  runHook,
  sessionState,
  turnsOf,
} = require("./lib");
const { version: INSTALLED_VERSION } = require("../.claude-plugin/plugin.json");

const TIMEOUT_MS = 3000;
const RECENT_TURNS = 6;
const RECENT_TURN_CHARS = 600;
const RECENT_TOTAL_CHARS = 2000;
const RELEASES_URL =
  process.env.CONTINUUM_RELEASES_URL || "https://api.github.com/repos/SSShogunn/continuum/releases/latest";
const UPDATE_TIMEOUT_MS = 1500;
const UPDATE_INTERVAL_MS = 24 * 3600 * 1000;
const UPDATE_CACHE = path.join(DATA_DIR, "update-check.json");
const MAX_SHOWN = 500;
const injected = sessionState("shown");

const REJECTED_MESSAGE =
  "Continuum: your token was rejected, so memory context is paused. " +
  "Create a new token on the dashboard's Connections page, then update it under continuum in /plugin.";

function allowedLines(lines) {
  const verdicts = new Map();
  let cwd = "";
  return lines.filter((line) => {
    try {
      cwd = JSON.parse(line).cwd || cwd;
    } catch {}
    if (!verdicts.has(cwd)) verdicts.set(cwd, excluded(cwd, projectFields(cwd)));
    return !verdicts.get(cwd);
  });
}

function recentTurns(transcriptPath) {
  if (!transcriptPath) return "";
  let raw;
  try {
    raw = fs.readFileSync(transcriptPath, "utf-8");
  } catch {
    return "";
  }
  return turnsOf(allowedLines(raw.split("\n")), RECENT_TURN_CHARS)
    .slice(-RECENT_TURNS)
    .map((turn) => turn.text)
    .join("\n")
    .slice(-RECENT_TOTAL_CHARS);
}

function isNewer(candidate, current) {
  const [a, b] = [candidate, current].map((version) => version.split(".").map(Number));
  const differs = a.findIndex((part, i) => part !== b[i]);
  return differs !== -1 && a[differs] > b[differs];
}

async function latestVersion() {
  let cache = {};
  try {
    cache = JSON.parse(fs.readFileSync(UPDATE_CACHE, "utf-8")) || {};
  } catch {}
  if (Math.abs(Date.now() - cache.checkedAt) < UPDATE_INTERVAL_MS) return cache.latest || "";

  const next = { checkedAt: Date.now(), latest: cache.latest || "" };
  try {
    const response = await fetch(RELEASES_URL, {
      headers: { Accept: "application/vnd.github+json", "User-Agent": "continuum-plugin" },
      signal: AbortSignal.timeout(UPDATE_TIMEOUT_MS),
    });
    const tag = response.ok ? String((await response.json()).tag_name) : "";
    const released = tag.match(/^v(\d+\.\d+\.\d+)$/);
    if (released) next.latest = released[1];
  } catch {}
  try {
    fs.mkdirSync(path.dirname(UPDATE_CACHE), { recursive: true });
    fs.writeFileSync(UPDATE_CACHE, JSON.stringify(next), "utf-8");
  } catch {}
  return next.latest;
}

async function updateNotice(source) {
  if (!["startup", "resume"].includes(source) || disabled("update-check-disabled")) return "";
  const latest = await latestVersion();
  if (!latest || !isNewer(latest, INSTALLED_VERSION)) return "";
  return (
    `Continuum ${latest} is available (you have ${INSTALLED_VERSION}). To update, run ` +
    `"claude plugin marketplace update continuum" and "claude plugin update continuum@continuum", ` +
    "then restart Claude Code."
  );
}

runHook(async (data) => {
  const token = apiToken();
  if (!token || disabled()) return;

  const event = data.hook_event_name === "SessionStart" ? "SessionStart" : "UserPromptSubmit";
  const payload = {};
  if (data.session_id) payload.session_id = data.session_id;
  const fields = projectFields(data.cwd || "");
  const hidden = excluded(data.cwd, fields);
  if (hidden && event === "UserPromptSubmit") return;
  if (!hidden) Object.assign(payload, fields);

  if (event === "SessionStart") {
    payload.event = "session_start";
    if (data.source) payload.source = data.source;
  } else {
    const prompt = data.prompt || "";
    if (!prompt) return;
    payload.query = redact(prompt);
    if (captureOff()) payload.log = false;
    const recent = recentTurns(data.transcript_path || "");
    if (recent) payload.recent = recent;
  }

  const seen = event === "UserPromptSubmit" && data.session_id ? injected.read(data.session_id) : {};
  if (seen.shown && seen.shown.length) payload.exclude = seen.shown;
  if (seen.digest) payload.digest = seen.digest;

  const [result, notice] = await Promise.all([
    post("/hook/context", token, payload, TIMEOUT_MS).catch(() => ({})),
    event === "SessionStart" ? updateNotice(data.source || "startup") : "",
  ]);
  const output = {};
  const rejected = result.status === 401 && event === "SessionStart" ? REJECTED_MESSAGE : "";
  const messages = [rejected, notice].filter(Boolean);
  if (messages.length) output.systemMessage = messages.join("\n");
  const reply = result.body || {};
  if (data.session_id && reply.digest) {
    const shown = [...(seen.shown || []), ...(reply.shown || [])].slice(-MAX_SHOWN);
    injected.write(data.session_id, { shown, digest: reply.digest });
    if (event === "SessionStart") injected.prune();
  }
  const context = reply.context;
  if (context) output.hookSpecificOutput = { hookEventName: event, additionalContext: context };
  if (Object.keys(output).length) process.stdout.write(JSON.stringify(output) + "\n");
});
