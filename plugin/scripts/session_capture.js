#!/usr/bin/env node
"use strict";

const fs = require("fs");
const path = require("path");
const { spawn } = require("child_process");
const { USER_DIR, apiToken, disabled, post, projectFields, runHook, turnsOf } = require("./lib");

const BACKGROUND_FLAG = "--background";
const CAPTURE_STATE_DIR = path.join(process.env.CLAUDE_PLUGIN_DATA || USER_DIR, "capture-state");
const TIMEOUT_MS = 10000;
const TURN_CHARS = 4000;
const TRANSCRIPT_CHARS = 40000;
const MIN_NEW_CHARS = 400;
const STATE_MAX_AGE_MS = 14 * 24 * 3600 * 1000;

function transcriptSince(transcriptPath, fromLine) {
  const lines = fs.readFileSync(transcriptPath, "utf-8").split("\n").slice(0, -1);
  const start = fromLine <= lines.length ? fromLine : 0;
  const text = turnsOf(lines.slice(start), TURN_CHARS)
    .filter((turn) => !turn.meta && !turn.body.startsWith("<"))
    .map((turn) => turn.text)
    .join("\n\n")
    .slice(-TRANSCRIPT_CHARS);
  return { text, lineCount: lines.length };
}

function statePath(sessionId) {
  const safe = String(sessionId).replace(/[^A-Za-z0-9_-]/g, "") || "unknown";
  return path.join(CAPTURE_STATE_DIR, safe + ".json");
}

function capturedLines(sessionId) {
  try {
    return JSON.parse(fs.readFileSync(statePath(sessionId), "utf-8")).lines || 0;
  } catch {
    return 0;
  }
}

function saveCapturedLines(sessionId, lines) {
  try {
    fs.mkdirSync(CAPTURE_STATE_DIR, { recursive: true });
    fs.writeFileSync(statePath(sessionId), JSON.stringify({ lines }), "utf-8");
  } catch {}
}

function pruneState() {
  try {
    for (const name of fs.readdirSync(CAPTURE_STATE_DIR)) {
      const file = path.join(CAPTURE_STATE_DIR, name);
      if (Date.now() - fs.statSync(file).mtimeMs > STATE_MAX_AGE_MS) fs.unlinkSync(file);
    }
  } catch {}
}

async function capture(data) {
  const token = apiToken();
  if (!token || disabled("capture-disabled")) return;

  const transcriptPath = data.transcript_path || "";
  if (!transcriptPath) return;
  const sessionId = data.session_id || "";
  const isEnd = data.hook_event_name !== "PreCompact";
  const { text, lineCount } = transcriptSince(transcriptPath, sessionId ? capturedLines(sessionId) : 0);
  if (text.trim().length < MIN_NEW_CHARS) {
    if (isEnd && sessionId) fs.rmSync(statePath(sessionId), { force: true });
    return;
  }

  const payload = { transcript: text, session_id: sessionId };
  Object.assign(payload, projectFields(data.cwd || ""));

  const result = await post("/hook/session", token, payload, TIMEOUT_MS);
  if (result.ok && sessionId) {
    if (isEnd) fs.rmSync(statePath(sessionId), { force: true });
    else saveCapturedLines(sessionId, lineCount);
  }
  pruneState();
}

function captureInBackground(data) {
  spawn(process.execPath, [__filename, BACKGROUND_FLAG, JSON.stringify(data)], {
    detached: true,
    stdio: "ignore",
    windowsHide: true,
  }).unref();
}

if (process.argv[2] === BACKGROUND_FLAG) {
  capture(JSON.parse(process.argv[3]))
    .catch(() => {})
    .finally(() => process.exit(0));
} else {
  runHook(async (data) => {
    if (data.hook_event_name === "PreCompact") await capture(data);
    else captureInBackground(data);
  });
}
