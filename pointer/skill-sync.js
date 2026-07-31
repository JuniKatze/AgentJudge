import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import crypto from "node:crypto";

// ── Skill 同步 ──────────────────────────────────────────────────────────────
// dashboard 一连上,本插件就把主机上的 skill 目录(SKILL.md + 附带脚本)读出来
// 推给 dashboard,由 dashboard 做静态体检 + 抽契约,从而武装运行时门。
// 这样静态体检的数据来源就是 agent 主机本身,无需在 dashboard 本地放 skill。

const _SKIP_DIRS = new Set([
  ".git", "node_modules", "dist", "build", ".venv", "venv", "__pycache__",
]);
const _MAX_FILE = 200 * 1024;          // 单文件 200KB 上限(与后端一致:截断而非跳过)
const _MAX_TOTAL = 1_500_000;          // 单个 skill 文本总量上限(防超大 payload)
const _MAX_DISCOVERY_DEPTH = 6;
const _MAX_DISCOVERED_SKILLS = 1000;
const _DEFAULT_SYNC_INTERVAL_MS = 2_000;

function _resolveUserPath(value) {
  if (typeof value !== "string" || !value.trim()) return null;
  const raw = value.trim();
  if (raw === "~") return os.homedir();
  if (raw.startsWith("~/")) return path.join(os.homedir(), raw.slice(2));
  return path.resolve(raw);
}

// 与 OpenClaw 的来源层级保持一致：extra < bundled < managed < personal
// < project < workspace；越靠后的同名 Skill 覆盖越靠前的版本。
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
    // 官方 Docker 镜像的 bundled root；前一项覆盖源码/包安装场景。
    "/app/skills",
  ].filter(Boolean);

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

function _discoverSkillDirs(root, followPublishedLinks = false) {
  const found = [];
  const queue = [{ dir: root, depth: 0 }];
  const visited = new Set();
  while (queue.length && found.length < _MAX_DISCOVERED_SKILLS) {
    const current = queue.shift();
    let real;
    try { real = fs.realpathSync(current.dir); } catch { continue; }
    if (visited.has(real)) continue;
    visited.add(real);
    if (current.depth > 0 && fs.existsSync(path.join(current.dir, "SKILL.md"))) {
      found.push(current.dir);
      continue;
    }
    if (current.depth >= _MAX_DISCOVERY_DEPTH) continue;
    let entries;
    try { entries = fs.readdirSync(current.dir, { withFileTypes: true }); } catch { continue; }
    for (const entry of entries.sort((a, b) => a.name.localeCompare(b.name))) {
      if (entry.name.startsWith(".") || _SKIP_DIRS.has(entry.name)) continue;
      const child = path.join(current.dir, entry.name);
      let isDirectory = entry.isDirectory();
      // OpenClaw 将已验证的插件 Skill 发布为 ~/.openclaw/plugin-skills 下的
      // 符号链接。仅对这个由 OpenClaw 管理的根跟随链接，避免普通工作区链接
      // 越界读取任意目录。
      if (!isDirectory && followPublishedLinks && entry.isSymbolicLink()) {
        try { isDirectory = fs.statSync(child).isDirectory(); } catch { isDirectory = false; }
      }
      if (isDirectory) queue.push({ dir: child, depth: current.depth + 1 });
    }
  }
  return found;
}

function _skillName(skillDir) {
  try {
    const text = fs.readFileSync(path.join(skillDir, "SKILL.md"), "utf-8").slice(0, 32 * 1024);
    const match = text.match(/^---\s*\n[\s\S]*?^name:\s*["']?([^\n"']+)["']?\s*$[\s\S]*?^---\s*$/m);
    if (match?.[1]?.trim()) return match[1].trim();
  } catch { /* 回退目录名 */ }
  return path.basename(skillDir);
}

function _readSkillFiles(skillDir) {
  const files = {};
  let total = 0;
  const walk = (dir, rel) => {
    let entries;
    try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const e of entries) {
      if (_SKIP_DIRS.has(e.name)) continue;
      const abs = path.join(dir, e.name);
      const r = rel ? `${rel}/${e.name}` : e.name;
      if (e.isDirectory()) { walk(abs, r); continue; }
      if (!e.isFile()) continue;
      try {
        let buf = fs.readFileSync(abs);
        // 与后端一致:超过 200KB 截断(而非跳过),保证 package_hash 可比
        if (buf.length > _MAX_FILE) buf = buf.subarray(0, _MAX_FILE);
        const content = buf.toString("utf-8");
        // 与后端一致:尝试 UTF-8 解码,成功即收录(不按扩展名过滤)
        if (total + Buffer.byteLength(content) > _MAX_TOTAL) continue;
        files[r] = content;
        total += Buffer.byteLength(content);
      } catch { /* 读不了就跳过 */ }
    }
  };
  walk(skillDir, "");
  return files;
}

function _skillSignature(skillDir) {
  const entries = [];
  const walk = (dir, rel) => {
    let children;
    try { children = fs.readdirSync(dir, { withFileTypes: true }); } catch { return; }
    for (const child of children.sort((a, b) => a.name.localeCompare(b.name))) {
      if (_SKIP_DIRS.has(child.name)) continue;
      const abs = path.join(dir, child.name);
      const relative = rel ? `${rel}/${child.name}` : child.name;
      if (child.isDirectory()) { walk(abs, relative); continue; }
      if (!child.isFile()) continue;
      try {
        const stat = fs.statSync(abs);
        entries.push(`${relative}\0${stat.size}\0${stat.mtimeMs}`);
      } catch { /* 文件可能正在被原子替换，下一轮会重试 */ }
    }
  };
  walk(skillDir, "");
  return crypto.createHash("sha256").update(entries.join("\n")).digest("hex");
}

function _skillSnapshot(api) {
  const roots = _candidateDirs(api).filter((dir) => {
    try { return fs.statSync(dir).isDirectory(); } catch { return false; }
  });
  const skills = new Map();
  for (const root of roots) {
    const followPublishedLinks = path.basename(root) === "plugin-skills";
    for (const skillDir of _discoverSkillDirs(root, followPublishedLinks)) {
      const name = _skillName(skillDir);
      skills.set(name, {
        dir: skillDir,
        signature: _skillSignature(skillDir),
      });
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

// 发送本机 Skill。传入 previous 时只发送新增/修改，并报告删除。
// 返回的快照只含路径和元数据签名，轮询不会反复读取 Skill 全部内容。
export function sendSkillSync(api, ws, previous = null) {
  const { roots, skills } = _skillSnapshot(api);
  if (!skills.size && !previous) {
    api.logger.info(`[pointer] skill_sync: 未发现 Skill（已检查 ${roots.length} 个有效目录）`);
  }

  let changed = 0;
  for (const [name, current] of [...skills.entries()].sort(([a], [b]) => a.localeCompare(b))) {
    const before = previous?.get(name);
    if (before?.dir === current.dir && before?.signature === current.signature) continue;
    const files = _readSkillFiles(current.dir);
    if (Object.keys(files).length === 0) continue;
    if (_send(ws, { type: "skill_sync", skill: name, files })) changed += 1;
    else api.logger.warn(`[pointer] skill_sync: 发送 ${name} 失败`);
  }

  if (previous) {
    for (const name of previous.keys()) {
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

// Docker bind mount 上的递归 fs.watch 行为不一致，因此使用轻量元数据轮询；
// 只有清单签名变化时才读取并发送完整文件。
export function startSkillSync(api, ws, options = {}) {
  const configured = Number(options.intervalMs ?? api.pluginConfig?.skillSyncIntervalMs);
  const intervalMs = Number.isFinite(configured)
    ? Math.max(1_000, Math.min(60_000, configured))
    : _DEFAULT_SYNC_INTERVAL_MS;
  let snapshot = sendSkillSync(api, ws);
  let stopped = false;
  const timer = setInterval(() => {
    if (stopped) return;
    try {
      snapshot = sendSkillSync(api, ws, snapshot);
    } catch (error) {
      api.logger.warn(`[pointer] skill_sync 轮询异常: ${error?.message || error}`);
    }
  }, intervalMs);
  timer.unref?.();
  return () => {
    stopped = true;
    clearInterval(timer);
  };
}
