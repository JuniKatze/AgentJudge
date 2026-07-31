import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { sendSkillSync, startSkillSync } from "../skill-sync.js";

function makeSkill(root, relativeDir, name) {
  const dir = path.join(root, relativeDir);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(
    path.join(dir, "SKILL.md"),
    `---\nname: ${name}\ndescription: test\n---\nTest Skill.\n`,
  );
  return dir;
}

async function waitFor(predicate, timeoutMs = 2500) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return;
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  assert.fail("timed out waiting for Skill sync event");
}

test("discovers bundled and configured Skill roots with configured precedence", () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "pointer-skills-"));
  const oldBundled = process.env.OPENCLAW_BUNDLED_SKILLS_DIR;
  const oldConfigDir = process.env.OPENCLAW_CONFIG_DIR;
  try {
    const bundled = path.join(temp, "skills");
    const explicit = path.join(temp, "explicit");
    const configDir = path.join(temp, "config");
    makeSkill(bundled, "weather", "weather");
    makeSkill(bundled, "group/nested", "nested-skill");
    makeSkill(bundled, "same", "same");
    const override = makeSkill(explicit, "same", "same");
    fs.writeFileSync(path.join(override, "override.txt"), "configured wins");
    const pluginTarget = makeSkill(temp, "plugin-target", "browser-automation");
    fs.mkdirSync(path.join(configDir, "plugin-skills"), { recursive: true });
    fs.symlinkSync(pluginTarget, path.join(configDir, "plugin-skills", "browser-automation"));
    process.env.OPENCLAW_BUNDLED_SKILLS_DIR = bundled;
    process.env.OPENCLAW_CONFIG_DIR = configDir;

    const sent = [];
    const logs = [];
    sendSkillSync({
      config: {},
      pluginConfig: { skillsDir: explicit },
      logger: { info: (message) => logs.push(message), warn() {} },
    }, { send: (payload) => sent.push(JSON.parse(payload)) });

    const names = sent.map((item) => item.skill);
    assert.ok(names.includes("nested-skill"));
    assert.ok(names.includes("same"));
    assert.ok(names.includes("weather"));
    assert.ok(names.includes("browser-automation"));
    assert.equal(sent.find((item) => item.skill === "same").files["override.txt"], "configured wins");
    assert.ok(logs.some((message) => message.includes("个 Skill")));
  } finally {
    if (oldBundled === undefined) delete process.env.OPENCLAW_BUNDLED_SKILLS_DIR;
    else process.env.OPENCLAW_BUNDLED_SKILLS_DIR = oldBundled;
    if (oldConfigDir === undefined) delete process.env.OPENCLAW_CONFIG_DIR;
    else process.env.OPENCLAW_CONFIG_DIR = oldConfigDir;
    fs.rmSync(temp, { recursive: true, force: true });
  }
});

test("polling sync detects Skill additions, edits and removals", async () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "pointer-live-skills-"));
  const root = path.join(temp, "skills");
  fs.mkdirSync(root, { recursive: true });
  const sent = [];
  const api = {
    config: {},
    pluginConfig: { skillsDir: root },
    logger: { info() {}, warn() {} },
  };
  const stop = startSkillSync(
    api,
    { send: (payload) => sent.push(JSON.parse(payload)) },
    { intervalMs: 1000 },
  );

  try {
    const skillDir = makeSkill(root, "live-skill", "live-skill");
    await waitFor(() => sent.some((item) => item.type === "skill_sync" && item.skill === "live-skill"));

    const initialSyncs = sent.filter((item) => item.type === "skill_sync" && item.skill === "live-skill").length;
    fs.appendFileSync(path.join(skillDir, "SKILL.md"), "Changed.\n");
    await waitFor(() => sent.filter((item) => item.type === "skill_sync" && item.skill === "live-skill").length > initialSyncs);

    fs.rmSync(skillDir, { recursive: true, force: true });
    await waitFor(() => sent.some((item) => item.type === "skill_removed" && item.skill === "live-skill"));
  } finally {
    stop();
    fs.rmSync(temp, { recursive: true, force: true });
  }
});
