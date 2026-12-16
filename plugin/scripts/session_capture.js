#!/usr/bin/env node
"use strict";

const fs = require("fs");
const { spawn } = require("child_process");
const { apiToken, disabled, post, projectFields, runHook, sessionState, turnsOf } = require("./lib");

const BACKGROUND_FLAG = "--background";
const captured = sessionState("capture-state");
const TIMEOUT_MS = 10000;
const TURN_CHARS = 4000;
const TRANSCRIPT_CHARS = 40000;
const MIN_NEW_CHARS = 400;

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

async function capture(data) {
  const token = apiToken();
  if (!token || disabled("capture-disabled")) return;

  const transcriptPath = data.transcript_path || "";
  if (!transcriptPath) return;
  const sessionId = data.session_id || "";
  const isEnd = data.hook_event_name !== "PreCompact";
  const { text, lineCount } = transcriptSince(transcriptPath, sessionId ? captured.read(sessionId).lines || 0 : 0);
  if (text.trim().length < MIN_NEW_CHARS) {
    if (isEnd && sessionId) captured.remove(sessionId);
    return;
  }

  const payload = { transcript: text, session_id: sessionId };
  Object.assign(payload, projectFields(data.cwd || ""));

  const result = await post("/hook/session", token, payload, TIMEOUT_MS);
  if (result.ok && sessionId) {
    if (isEnd) captured.remove(sessionId);
    else captured.write(sessionId, { lines: lineCount });
  }
  captured.prune();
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
