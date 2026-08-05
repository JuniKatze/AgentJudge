import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import crypto from "node:crypto";

// Skill discovery and reads deliberately use promise-based filesystem APIs.
// Large managed roots therefore yield to approval hooks and WebSocket traffic
// instead of blocking OpenClaw's event-loop thread with synchronous traversal.

const _SKIP_DIRS = new Set([
  ".git", "node_modules", "dist", "build", ".venv", "venv", "__pycache__",
]);
const _MAX_FILE = 200 * 1024;
const _MAX_TOTAL = 1_500_000;
const _MAX_DISCOVERY_DEPTH = 6;
const _MAX_SKILL_FILE_DEPTH = 12;
const _MAX_SKILL_FILES = 2_000;
const _MAX_DISCOVERED_SKILLS = 1_000;
const _DEFAULT_SYNC_INTERVAL_MS = 10_000;

function _resolveUserPath(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  const raw = value.trim();
  if (raw === "~") return os.homedir();
  if (raw.startsWith("~/")) return path.join(os.homedir(), raw.slice(2));
  return path.resolve(raw);
}

function _candidateDirs(api) {
  const configDir = _resolveUserPath(process.env.OPENCLAW_CONFIG_DIR)
    || path.join(os.homedir(), ".openclaw");
  const configuredWorkspace = api.config?.agents?.defaults?.workspace;
  const workspace = _resolveUserPath(process.env.OPENCLAW_WORKSPACE)
    || _resolveUserPath(configuredWorkspace)
    || path.join(configDir, "workspace");
  const extraDirs = Array.isArray(api.config?.skills?.load?.extraDirs)
    ? api.config.skills.load.extraDirs.map(_resolveUserPath).filter(Boolean)
    : [];
  const explicit = _resolveUserPath(api.pluginConfig?.skillsDir);
  const bundled = [
    _resolveUserPath(process.env.OPENCLAW_BUNDLED_SKILLS_DIR),
    path.join(process.cwd(), "skills"),
    "/app/skills",
  ].filter(Boolean);

  // OpenClaw precedence: extra < bundled < managed < personal < project < workspace.
  return [...new Set([
    ...extraDirs,
    ...bundled,
    path.join(configDir, "plugin-skills"),
    path.join(configDir, "skills"),
    path.join(os.homedir(), ".agents", "skills"),
    path.join(workspace, ".agents", "skills"),
    path.join(workspace, "skills"),
    ...(explicit ? [explicit] : []),
  ])];
}

function _aborted(signal) {
  return Boolean(signal?.aborted);
}

async function _isDirectory(value) {
  try { return (await fs.stat(value)).isDirectory(); } catch { return false; }
}

async function _discoverSkillDirs(root, followPublishedLinks = false, signal = null) {
  const found = [];
  const queue = [{ dir: root, depth: 0 }];
  const visited = new Set();
  while (queue.length && found.length < _MAX_DISCOVERED_SKILLS && !_aborted(signal)) {
    const current = queue.shift();
    let real;
    try { real = await fs.realpath(current.dir); } catch { continue; }
    if (visited.has(real)) continue;
    visited.add(real);
    if (current.depth > 0) {
      try {
        const stat = await fs.stat(path.join(current.dir, "SKILL.md"));
        if (stat.isFile()) {
          found.push(current.dir);
          continue;
        }
      } catch { /* not a Skill root */ }
    }
    if (current.depth >= _MAX_DISCOVERY_DEPTH) continue;
    let entries;
    try { entries = await fs.readdir(current.dir, { withFileTypes: true }); } catch { continue; }
    for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      if (_aborted(signal)) break;
      if (entry.name.startsWith(".") || _SKIP_DIRS.has(entry.name)) continue;
      const child = path.join(current.dir, entry.name);
      let isDirectory = entry.isDirectory();
      // Only OpenClaw's managed published-Skill root may follow directory links.
      if (!isDirectory && followPublishedLinks && entry.isSymbolicLink()) {
        isDirectory = await _isDirectory(child);
      }
      if (isDirectory) queue.push({ dir: child, depth: current.depth + 1 });
    }
  }
  return found;
}

async function _skillName(skillDir) {
  try {
    const raw = await fs.readFile(path.join(skillDir, "SKILL.md"));
    const text = raw.subarray(0, 32 * 1024).toString("utf-8");
    const match = text.match(/^---\s*\n[\s\S]*?^name:\s*["']?([^\n"']+)["']?\s*$[\s\S]*?^---\s*$/m);
    if (match?.[1]?.trim()) return match[1].trim();
  } catch { /* fall back to directory name */ }
  return path.basename(skillDir);
}

async function _walkRegularFiles(root, visitor, signal = null) {
  const queue = [{ dir: root, rel: "", depth: 0 }];
  let filesSeen = 0;
  while (queue.length && filesSeen < _MAX_SKILL_FILES && !_aborted(signal)) {
    const current = queue.shift();
    let entries;
    try { entries = await fs.readdir(current.dir, { withFileTypes: true }); } catch { continue; }
    for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      if (_aborted(signal) || filesSeen >= _MAX_SKILL_FILES) break;
      if (entry.name.startsWith(".") || _SKIP_DIRS.has(entry.name)) continue;
      const absolute = path.join(current.dir, entry.name);
      const relative = current.rel ? `${current.rel}/${entry.name}` : entry.name;
      if (entry.isDirectory()) {
        if (current.depth < _MAX_SKILL_FILE_DEPTH) {
          queue.push({ dir: absolute, rel: relative, depth: current.depth + 1 });
        }
        continue;
      }
      if (!entry.isFile()) continue;
      filesSeen += 1;
      await visitor(absolute, relative);
    }
  }
}

async function _readSkillFiles(skillDir, signal = null) {
  const files = {};
  let total = 0;
  await _walkRegularFiles(skillDir, async (absolute, relative) => {
    if (_aborted(signal) || total >= _MAX_TOTAL) return;
    try {
      let buffer = await fs.readFile(absolute);
      if (buffer.length > _MAX_FILE) buffer = buffer.subarray(0, _MAX_FILE);
      const content = buffer.toString("utf-8");
      const size = Buffer.byteLength(content);
      if (total + size > _MAX_TOTAL) return;
      files[relative] = content;
      total += size;
    } catch { /* unreadable file: retry on a later scan */ }
  }, signal);
  return files;
}

async function _skillSignature(skillDir, signal = null) {
  const entries = [];
  await _walkRegularFiles(skillDir, async (absolute, relative) => {
    try {
      const stat = await fs.stat(absolute);
      entries.push(`${relative}\0${stat.size}\0${stat.mtimeMs}`);
    } catch { /* atomically replaced file: retry next scan */ }
  }, signal);
  return crypto.createHash("sha256").update(entries.join("\n")).digest("hex");
}

async function _skillSnapshot(api, signal = null) {
  const roots = [];
  for (const candidate of _candidateDirs(api)) {
    if (_aborted(signal)) break;
    if (await _isDirectory(candidate)) roots.push(candidate);
  }
  const skills = new Map();
  for (const root of roots) {
    if (_aborted(signal)) break;
    const followPublishedLinks = path.basename(root) === "plugin-skills";
    for (const skillDir of await _discoverSkillDirs(root, followPublishedLinks, signal)) {
      if (_aborted(signal)) break;
      const name = await _skillName(skillDir);
      skills.set(name, { dir: skillDir, signature: await _skillSignature(skillDir, signal) });
    }
  }
  return { roots, skills };
}

function _send(ws, payload) {
  try {
    ws.send(JSON.stringify({ protocolVersion: 1, ...payload }));
    return true;
  } catch {
    return false;
  }
}

// Send added/changed Skills and removed deployment facts. The returned Map is
// metadata-only; unchanged scans do not reread full file contents.
export async function sendSkillSync(api, ws, previous = null, options = {}) {
  const signal = options.signal || null;
  const { roots, skills } = await _skillSnapshot(api, signal);
  if (_aborted(signal)) return previous || new Map();
  if (!skills.size && !previous) {
    api.logger.info(`[pointer] skill_sync: 未发现 Skill（已检查 ${roots.length} 个有效目录）`);
  }

  let changed = 0;
  for (const [name, current] of [...skills.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    if (_aborted(signal)) return previous || new Map();
    const before = previous?.get(name);
    if (before?.dir === current.dir && before?.signature === current.signature) continue;
    const files = await _readSkillFiles(current.dir, signal);
    if (_aborted(signal)) return previous || new Map();
    if (Object.keys(files).length === 0) continue;
    if (_send(ws, { type: "skill_sync", skill: name, files })) changed += 1;
    else api.logger.warn(`[pointer] skill_sync: 发送 ${name} 失败`);
  }

  if (previous) {
    for (const name of previous.keys()) {
      if (_aborted(signal)) return previous;
      if (skills.has(name)) continue;
      if (_send(ws, { type: "skill_removed", skill: name })) changed += 1;
      else api.logger.warn(`[pointer] skill_sync: 发送 ${name} 删除状态失败`);
    }
  }

  if (!previous) {
    api.logger.info(`[pointer] skill_sync: 从 ${roots.length} 个目录同步 ${skills.size} 个 Skill`);
  } else if (changed) {
    api.logger.info(`[pointer] skill_sync: 检测并同步 ${changed} 个 Skill 变化`);
  }
  return skills;
}

// Recursive fs.watch is inconsistent on bind mounts. Use a non-overlapping,
// abortable metadata poll; promise-based traversal keeps approvals responsive.
export function startSkillSync(api, ws, options = {}) {
  const configured = Number(options.intervalMs ?? api.pluginConfig?.skillSyncIntervalMs);
  const intervalMs = Number.isFinite(configured)
    ? Math.max(1_000, Math.min(60_000, configured))
    : _DEFAULT_SYNC_INTERVAL_MS;
  const controller = new AbortController();
  let snapshot = null;
  let stopped = false;
  let timer = null;

  const poll = async () => {
    if (stopped) return;
    try {
      snapshot = await sendSkillSync(api, ws, snapshot, { signal: controller.signal });
    } catch (error) {
      if (!stopped) api.logger.warn(`[pointer] skill_sync 轮询异常: ${error?.message || error}`);
    } finally {
      if (!stopped) {
        timer = setTimeout(poll, intervalMs);
        timer.unref?.();
      }
    }
  };

  void poll();
  return () => {
    stopped = true;
    controller.abort();
    if (timer) clearTimeout(timer);
  };
}
