import fs from "node:fs";
import path from "node:path";
import os from "node:os";

// ── Skill 同步 ──────────────────────────────────────────────────────────────
// dashboard 一连上,本插件就把主机上的 skill 目录(SKILL.md + 附带脚本)读出来
// 推给 dashboard,由 dashboard 做静态体检 + 抽契约,从而武装运行时门。
// 这样静态体检的数据来源就是 agent 主机本身,无需在 dashboard 本地放 skill。

const _TEXT_EXT = new Set([
  ".md", ".txt", ".sh", ".js", ".mjs", ".cjs", ".ts", ".py", ".json",
  ".yaml", ".yml", ".toml", ".cfg", ".ini", ".rb", ".go", ".rs", ".java", ".php", ".pl",
]);
const _SKIP_DIRS = new Set([".git", "node_modules", "__pycache__", ".venv"]);
const _MAX_FILE = 200 * 1024;          // 单文件 200KB 上限
const _MAX_TOTAL = 1_500_000;          // 单个 skill 文本总量上限(防超大 payload)

// 候选 skill 目录:配置 > 环境变量 > home > /root
function _candidateDirs(api) {
  const dirs = [];
  const cfg = api.pluginConfig?.skillsDir;
  if (cfg) dirs.push(cfg);
  if (process.env.OPENCLAW_WORKSPACE) dirs.push(path.join(process.env.OPENCLAW_WORKSPACE, "skills"));
  dirs.push(path.join(os.homedir(), ".openclaw", "workspace", "skills"));
  dirs.push("/root/.openclaw/workspace/skills");
  return [...new Set(dirs)];
}

function _findSkillsDir(api) {
  for (const d of _candidateDirs(api)) {
    try { if (fs.statSync(d).isDirectory()) return d; } catch { /* 不存在则跳过 */ }
  }
  return null;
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
      const ext = path.extname(e.name).toLowerCase();
      if (e.name !== "SKILL.md" && !_TEXT_EXT.has(ext)) continue;
      try {
        const st = fs.statSync(abs);
        if (st.size > _MAX_FILE || total + st.size > _MAX_TOTAL) continue;
        files[r] = fs.readFileSync(abs, "utf-8");
        total += st.size;
      } catch { /* 读不了就跳过 */ }
    }
  };
  walk(skillDir, "");
  return files;
}

// 发送本机所有 skill 给一个刚连上的 dashboard(逐个 skill 一条消息,避免巨包)。
export function sendSkillSync(api, ws) {
  const dir = _findSkillsDir(api);
  if (!dir) { api.logger.info("[pointer] skill_sync: 未找到 skills 目录"); return; }
  let names;
  try {
    names = fs.readdirSync(dir, { withFileTypes: true }).filter((e) => e.isDirectory()).map((e) => e.name);
  } catch (e) { api.logger.warn(`[pointer] skill_sync: 读取 ${dir} 失败`); return; }

  api.logger.info(`[pointer] skill_sync: 从 ${dir} 同步 ${names.length} 个 skill`);
  for (const name of names) {
    const files = _readSkillFiles(path.join(dir, name));
    if (Object.keys(files).length === 0) continue;
    try {
      ws.send(JSON.stringify({ type: "skill_sync", skill: name, files }));
    } catch { api.logger.warn(`[pointer] skill_sync: 发送 ${name} 失败`); }
  }
}
