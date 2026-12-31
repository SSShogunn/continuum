"use strict";

const fs = require("fs");
const os = require("os");
const path = require("path");

const USER_DIR = path.join(os.homedir(), ".continuum");
const CONTINUUM_URL = (process.env.CONTINUUM_MCP_URL || "https://continuum-mcp.sshogunn.org").replace(/\/$/, "");
const REDACTED = "[redacted]";
const DATA_DIR = process.env.CLAUDE_PLUGIN_DATA || USER_DIR;
const STATE_MAX_AGE_MS = 14 * 24 * 3600 * 1000;

const SECRET_PATTERNS = [
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)/g, REDACTED],
  [/\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}/g, REDACTED],
  [/\b(sk-[\w-]{20,}|gh[opsur]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|(AKIA|ASIA)[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[\w-]{35})/g, REDACTED],
  [/\b(Bearer\s+)[\w.~+/=-]{16,}/g, `$1${REDACTED}`],
  [/\b([a-z][a-z0-9+.-]*:\/\/[^/\s:@]*:)[^/\s@]+@/gi, `$1${REDACTED}@`],
  [/\b([A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*\s*[=:]\s*["']?)(?!\$)[^\s"']{8,}/g, `$1${REDACTED}`],
  [/(["'](?:password|secret|token|api_?key|client_secret|access_token|refresh_token)["']\s*:\s*["'])[^"']{8,}/gi, `$1${REDACTED}`],
];

function redact(text) {
  return SECRET_PATTERNS.reduce((result, [pattern, replacement]) => result.replace(pattern, replacement), text);
}

function sessionState(folder) {
  const dir = path.join(DATA_DIR, folder);
  const file = (sessionId) =>
    path.join(dir, (String(sessionId).replace(/[^A-Za-z0-9_-]/g, "") || "unknown") + ".json");
  return {
    read(sessionId) {
      try {
        return JSON.parse(fs.readFileSync(file(sessionId), "utf-8")) || {};
      } catch {
        return {};
      }
    },
    write(sessionId, value) {
      try {
        fs.mkdirSync(dir, { recursive: true });
        fs.writeFileSync(file(sessionId), JSON.stringify(value), "utf-8");
      } catch {}
    },
    prune() {
      try {
        for (const name of fs.readdirSync(dir)) {
          const entry = path.join(dir, name);
          if (Date.now() - fs.statSync(entry).mtimeMs > STATE_MAX_AGE_MS) fs.unlinkSync(entry);
        }
      } catch {}
    },
  };
}

function apiToken() {
  return (process.env.CLAUDE_PLUGIN_OPTION_API_TOKEN || "").trim();
}

function disabled(...names) {
  return ["hook-disabled", ...names].some((name) => fs.existsSync(path.join(USER_DIR, name)));
}

function textOf(message) {
  const content = message.content;
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .filter((block) => block && typeof block === "object" && block.type === "text")
      .map((block) => block.text || "")
      .join(" ");
  }
  return "";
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

function captureOff() {
  return process.env.CLAUDE_PLUGIN_OPTION_AUTO_CAPTURE === "false" || disabled("capture-disabled");
}

function turnsOf(lines, maxChars) {
  const turns = [];
  for (const line of lines) {
    if (!line.trim()) continue;
    let entry;
    try {
      entry = JSON.parse(line);
    } catch {
      continue;
    }
    const message = entry.message;
    if (!message || typeof message !== "object") continue;
    const role = message.role;
    if (role !== "user" && role !== "assistant") continue;
    const body = textOf(message).trim();
    if (body) turns.push({ role, body, meta: Boolean(entry.isMeta), text: `${role}: ${redact(body).slice(0, maxChars)}` });
  }
  return turns;
}

function readGitFile(file) {
  try {
    return fs.readFileSync(file, "utf-8");
  } catch {
    return "";
  }
}

function remoteUrl(config) {
  const remotes = {};
  let current = null;
  for (const raw of config.split(/\r?\n/)) {
    const line = raw.trim();
    const section = line.match(/^\[remote\s+"([^"]+)"\]$/);
    if (section) {
      current = section[1];
      continue;
    }
    if (line.startsWith("[")) {
      current = null;
      continue;
    }
    const url = current && line.match(/^url\s*=\s*(.+)$/);
    if (url && !remotes[current]) remotes[current] = url[1].trim();
  }
  const chosen = remotes.origin || Object.values(remotes)[0] || "";
  return chosen.replace(/^([a-z+]+:\/\/)[^/@]*@/i, "$1");
}

function repoInfo(cwd) {
  if (!cwd) return null;
  for (let dir = path.resolve(cwd); ; dir = path.dirname(dir)) {
    const dotGit = path.join(dir, ".git");
    let gitDir = null;
    try {
      if (fs.statSync(dotGit).isDirectory()) {
        gitDir = dotGit;
      } else {
        const pointer = readGitFile(dotGit).match(/^gitdir:\s*(.+)$/m);
        if (pointer) gitDir = path.resolve(dir, pointer[1].trim());
      }
    } catch {}
    if (gitDir) {
      const common = readGitFile(path.join(gitDir, "commondir")).trim();
      const configDir = common ? path.resolve(gitDir, common) : gitDir;
      return { root: dir, remote: remoteUrl(readGitFile(path.join(configDir, "config"))) };
    }
    if (path.dirname(dir) === dir) return null;
  }
}

function projectFields(cwd) {
  const forced = (process.env.CONTINUUM_PROJECT || "").trim();
  if (forced) return { project: forced === "-" ? "" : forced };
  const repo = repoInfo(cwd);
  if (!repo) return {};
  const fields = { repo_root: repo.root };
  if (repo.remote) fields.git_remote = repo.remote;
  return fields;
}

async function post(route, token, payload, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${CONTINUUM_URL}${route}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });
    const body = response.ok ? await response.json() : null;
    return { ok: response.ok, status: response.status, body };
  } finally {
    clearTimeout(timer);
  }
}

function readStdin() {
  return new Promise((resolve, reject) => {
    let data = "";
    process.stdin.setEncoding("utf-8");
    process.stdin.on("data", (chunk) => (data += chunk));
    process.stdin.on("end", () => resolve(data));
    process.stdin.on("error", reject);
  });
}

async function runHook(main) {
  try {
    await main(JSON.parse(await readStdin()));
  } catch {}
  process.exit(0);
}

module.exports = {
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
};
