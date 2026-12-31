#!/usr/bin/env node
"use strict";

const crypto = require("crypto");
const fs = require("fs");
const path = require("path");
const { DATA_DIR, apiToken, disabled, post, projectFields, redact, runHook } = require("./lib");

const QUEUE_DIR = path.join(DATA_DIR, "capture");
const TIMEOUT_MS = 10000;
const PROMPT_CHARS = 2500;
const ANSWER_CHARS = 3000;
const BATCH = 20;
const ABANDONED_MS = 3600 * 1000;
const MAX_AGE_MS = 14 * 24 * 3600 * 1000;
const HARNESS_BLOCKS =
  /<(ide_opened_file|ide_selection|system-reminder|browser_instruction|task-notification|local-command-caveat|local-command-stdout|command-message|command-name|command-args)(\s[^>]*)?>[\s\S]*?<\/\1>/g;

function clean(text, limit) {
  return redact(String(text || "").replace(HARNESS_BLOCKS, "").trim()).slice(0, limit);
}

function excluded(cwd, fields) {
  const patterns = (process.env.CLAUDE_PLUGIN_OPTION_CAPTURE_EXCLUDE || "")
    .split(",")
    .map((pattern) => pattern.trim().toLowerCase())
    .filter(Boolean);
  if (!patterns.length) return false;
  const home = process.env.CLAUDE_PROJECT_DIR || "";
  const places = [cwd, home, ...Object.values(fields), ...Object.values(projectFields(home))]
    .filter(Boolean)
    .join("\n")
    .toLowerCase();
  return patterns.some((pattern) => places.includes(pattern));
}

function entryName(sessionId, promptId) {
  return `${sessionId}--${promptId}`.replace(/[^A-Za-z0-9_-]/g, "") + ".json";
}

function write(name, entry) {
  fs.mkdirSync(QUEUE_DIR, { recursive: true });
  const file = path.join(QUEUE_DIR, name);
  fs.writeFileSync(`${file}.tmp`, JSON.stringify(entry), "utf-8");
  fs.renameSync(`${file}.tmp`, file);
}

function read(name) {
  try {
    return JSON.parse(fs.readFileSync(path.join(QUEUE_DIR, name), "utf-8"));
  } catch {
    return null;
  }
}

function remove(name) {
  fs.rmSync(path.join(QUEUE_DIR, name), { force: true });
}

function queued() {
  let names = [];
  try {
    names = fs.readdirSync(QUEUE_DIR).filter((name) => name.endsWith(".json"));
  } catch {}
  return names
    .map((name) => ({ name, ...read(name) }))
    .filter((entry) => {
      const usable = entry.session_id && Date.now() - entry.at < MAX_AGE_MS;
      if (!usable) remove(entry.name);
      return usable;
    })
    .sort((a, b) => a.at - b.at);
}

function remember(data, fields) {
  const prompt = clean(data.prompt, PROMPT_CHARS);
  if (!prompt || /^\/[\w:-]+$/.test(prompt)) return;
  write(entryName(data.session_id, data.prompt_id), {
    session_id: data.session_id,
    prompt_id: data.prompt_id,
    prompt,
    fields,
    at: Date.now(),
  });
}

function complete(data, fields) {
  const name = entryName(data.session_id, data.prompt_id);
  const entry = read(name) || {
    session_id: data.session_id,
    prompt_id: data.prompt_id,
    prompt: "",
    fields,
    at: Date.now(),
  };
  const answer = clean(data.last_assistant_message, ANSWER_CHARS);
  if (answer) write(name, { ...entry, answer });
  return entry.at;
}

function ready(entry, data, currentAt) {
  if (entry.answer) return true;
  if (entry.session_id !== data.session_id) return Date.now() - entry.at > ABANDONED_MS;
  return entry.prompt_id !== data.prompt_id && entry.at < currentAt;
}

function turnId(entry) {
  const digest = crypto.createHash("sha256").update(entry.answer || "").digest("hex").slice(0, 8);
  return `${entry.prompt_id}-${digest}`;
}

async function flush(token, data, currentAt) {
  const groups = new Map();
  for (const entry of queued().filter((item) => ready(item, data, currentAt))) {
    const key = JSON.stringify([entry.session_id, entry.fields]);
    groups.set(key, [...(groups.get(key) || []), entry]);
  }
  for (const entries of groups.values()) {
    const batch = entries.slice(0, BATCH);
    const payload = {
      session_id: batch[0].session_id,
      ...batch[0].fields,
      turns: batch.map((entry) => ({ id: turnId(entry), prompt: entry.prompt, answer: entry.answer || "" })),
    };
    const result = await post("/hook/capture", token, payload, TIMEOUT_MS);
    if (!result.ok && result.status !== 400) return;
    batch.forEach((entry) => remove(entry.name));
  }
}

runHook(async (data) => {
  const token = apiToken();
  if (!token || disabled("capture-disabled")) return;
  if (process.env.CLAUDE_PLUGIN_OPTION_AUTO_CAPTURE === "false") return;
  if (data.agent_id || !data.session_id || !data.prompt_id) return;

  const fields = projectFields(data.cwd || "");
  if (excluded(data.cwd, fields)) return;
  if (data.hook_event_name === "UserPromptSubmit") remember(data, fields);
  else if (data.hook_event_name === "Stop") await flush(token, data, complete(data, fields));
});
