#!/usr/bin/env node
"use strict";

const fs = require("fs");
const { apiToken, disabled, post, projectFields, redact, runHook, turnsOf } = require("./lib");

const TIMEOUT_MS = 3000;
const RECENT_TURNS = 6;
const RECENT_TURN_CHARS = 600;
const RECENT_TOTAL_CHARS = 2000;

const REJECTED_MESSAGE =
  "Continuum: your token was rejected, so memory context and session capture are paused. " +
  "Create a new token on the dashboard's Connections page, then update it under continuum in /plugin.";

function recentTurns(transcriptPath) {
  if (!transcriptPath) return "";
  let raw;
  try {
    raw = fs.readFileSync(transcriptPath, "utf-8");
  } catch {
    return "";
  }
  return turnsOf(raw.split("\n"), RECENT_TURN_CHARS)
    .slice(-RECENT_TURNS)
    .map((turn) => turn.text)
    .join("\n")
    .slice(-RECENT_TOTAL_CHARS);
}

runHook(async (data) => {
  const token = apiToken();
  if (!token || disabled()) return;

  const event = data.hook_event_name === "SessionStart" ? "SessionStart" : "UserPromptSubmit";
  const payload = {};
  if (data.session_id) payload.session_id = data.session_id;
  Object.assign(payload, projectFields(data.cwd || ""));

  if (event === "SessionStart") {
    payload.event = "session_start";
    if (data.source) payload.source = data.source;
  } else {
    const prompt = data.prompt || "";
    if (!prompt) return;
    payload.query = redact(prompt);
    const recent = recentTurns(data.transcript_path || "");
    if (recent) payload.recent = recent;
  }

  const result = await post("/hook/context", token, payload, TIMEOUT_MS);
  if (result.status === 401 && event === "SessionStart") {
    process.stdout.write(JSON.stringify({ systemMessage: REJECTED_MESSAGE }) + "\n");
    return;
  }
  const context = result.body && result.body.context;
  if (context) {
    process.stdout.write(
      JSON.stringify({ hookSpecificOutput: { hookEventName: event, additionalContext: context } }) + "\n"
    );
  }
});
