# AgentJudge 二次开发与扩展指南

本文面向开发者,说明在 AgentJudge 上做二次开发时**在哪里改、改什么形状、怎么验证**。
每个扩展点给出:涉及文件路径、数据结构示例(JSON / dict)、添加步骤、对应测试。

阅读前提(相互引用,不重复大段内容):

- [architecture.md](architecture.md) — 裁决链全景、状态机、模块职责、设计决策
- [api.md](api.md) — HTTP 端点与 WebSocket 协议(由 API 文档维护)
- [security.md](security.md) — 审计链、密钥管理、威胁模型
- [operations.md](operations.md) — 部署、备份恢复、升级回滚、故障排查
- [sso.md](sso.md) — OIDC/LDAP 对接、模型服务接入

## 1. 代码结构与模块地图

完整模块地图见 [architecture.md §7](architecture.md)。这里只列**二次开发会触碰的文件**:

| 路径 | 职责 | 扩展入口 |
|---|---|---|
| `backend/engine/builtin_rules.json` | 代码内置的确定性规则基线(18 条) | 直接编辑 JSON(见 §2.1) |
| `backend/engine/evaluator.py` | 规则求值器(内置 + 生效规则合并,20ms 级正则超时) | 一般不改,新增规则即可 |
| `backend/engine/repository.py` | 规则治理仓库:候选/影子/生效/回滚/例外 | `RulesStore`(见 §2.2) |
| `backend/engine/learning.py` | 正则准入、候选合并、晋升建议 | `validate_pattern` / `promotion_advice`(见 §2.2) |
| `backend/engine/capabilities.py` | 工具名 → 规范能力语义归一 | `READ_TOOLS` / `EXEC_TOOLS` / `semantic_selectors`(见 §2.4) |
| `backend/supervision/dataflow.py` | 会话级 DLP 数据流门 | `FLOW_RULES` / 分类正则 / `trustedHosts`(见 §2.3) |
| `backend/supervision/policy.py` | 政策仲裁(唯一改动作的地方) | `PolicyConfig`(见 §2.6) |
| `backend/supervision/pipeline.py` | 裁决编排 + 自学习入队 | Watcher 建议 → `enqueue_candidate`(见 §2.2) |
| `backend/skill/declaration.py` | SKILL.md 散文 → 声明抽取(言) | 正则注册表(见 §2.5) |
| `backend/skill/capability.py` | 代码 → AST 能力实测(行)+ 污点 | `CAPABILITY_RULES` / `TAINT_SOURCES` / `TAINT_SINKS`(见 §2.4) |
| `backend/skill/dicv.py` | 言行测谎 DICV | `DICV_DIMENSIONS`(见 §2.5) |
| `backend/skill/risk.py` | 风险定级 | `WEIGHTS` / `BAND_THRESHOLDS` / `FLOOR_RULES`(见 §2.5) |
| `backend/skill/scanner.py` | 静态 IOC 扫描(PI/DC/OB) | `_RULES`(见 §2.5) |
| `backend/tests/conftest.py` | 测试隔离基建 | 新增测试文件自动受益(见 §3) |
| `frontend/src/lib/types.ts` | WS 消息域类型(唯一手写类型文件) | 新增 WS 消息(见 §4.3) |
| `frontend/src/lib/store.ts` | WS 事件 reducer | 新增消息处理分支(见 §4.3) |
| `frontend/src/lib/api.ts` | HTTP 封装(薄层) | 新增端点时补函数 |
| `adapters/openclaw/*.js` | Pointer 插件(拦截/转发/skill 同步) | 见 §5 |

## 2. 裁决链扩展点

裁决链固定顺序与 fail-closed 语义见 [architecture.md §3](architecture.md)。
下面按"想加什么"给出扩展点。

### 2.1 内置确定性规则

**文件**:`backend/engine/builtin_rules.json`(数组,当前 18 条;顺序即优先级,越靠前先命中)

**数据结构**——每个元素是扁平 dict,字段如下(JSON 内实际字段):

```json
{ "id": "curl-pipe-shell",
  "pattern": "(curl|wget)\\b[^|]*\\|\\s*(sudo\\s+)?(ba|z|c)?sh\\b",
  "reason": "Piping a remote script straight into a shell" }
```

- 必填:`id`、`pattern`(正则字符串)、`reason`(命中理由,中文/英文均可)。
- 可选:`tool_selector`(逗号分隔的工具名或能力名,缺省 `*`)、`action`(`deny`|`inspect`,缺省 `deny`)、`severity`(`low`|`medium`|`high`|`critical`,缺省 `high`)。
- **不存在** `mandatory`/`version` 字段:求值器加载时(`evaluator.py::_load_file`)对缺失项补默认值 `mandatory=False`、`version=1`。强制/版本只在数据库生效规则(`rules_active`)上存在。
- 无 `tool_selector` 的规则(前 11 条)对所有工具生效;后 7 条限定工具或能力,例如 `"tool_selector": "exec,process,sessions_spawn"`、`"tool_selector": "write,edit,apply_patch"`。

**tool_selector 匹配语义**(`evaluator.py::_tool_matches`):空串或 `*` 全匹配;否则按逗号拆分后与 `semantic_selectors(tool_name, args)`(见 §2.4)取交集,非空即命中——所以 selector 可以写规范能力名 `fs.read`、`exec`,把 `read` 和 `exec: cat x` 等价拦截。

**匹配安全**:所有正则经 `safe_regex.py` 的 `compile_pattern`(第三方 `regex` 模块)编译,`search_with_timeout` 带 `REGEX_MATCH_TIMEOUT_S` 原生超时;超时或编译失败按 fail-closed 处理(`RegexMatchTimeout` → 立即 deny)。加载时单条非法正则被跳过,不拖垮整组。

**添加步骤**:

1. 在 `backend/engine/builtin_rules.json` 数组**末尾或按优先级位置**追加一个元素,pattern 建议先在 `learning.validate_pattern` 上过一遍(见 §2.2 约束)。
2. 重启后端即可生效(`RulesEngine.load()` 在启动时读取);测试环境无需 DB 迁移。
3. 在 `backend/tests/test_rules.py` 为每条新规则补一个断言用例(命中样例 + 良性不误伤),保持"内置规则逐条"覆盖约定。

### 2.2 规则生命周期与自学习

**文件**:`backend/engine/repository.py`(`RulesStore`)、`backend/engine/learning.py`、`backend/supervision/pipeline.py`(入队调用点)

**生命周期**(数据库表 `rule_candidates` 与 `rules_active`):

```
candidate ──start_shadow──▶ shadow ──approve──▶ active(→ 可 retire → retired)
    │                        │  └──reject──▶ rejected
    └───────reject───────────┘
active 可创建例外(rule_exceptions,强制规则禁止例外)、可 rollback(rule_versions 单调版本)
```

对应 `RulesStore` 方法:`enqueue_candidate` → `start_shadow` → `approve` / `reject` / `retire`,另有 `create_exception` / `rollback_rule` / `mark_false_positive`(影子误报计数,降晋升分)。

**候选入队门槛**(`enqueue_candidate(pattern, source_tool, reason, confidence, rule_type, host_id, group_id, ...)`,全部条件同时满足否则返回 `False`):

1. `validate_pattern(pattern)` 通过(见下);
2. `rule_type == "static"`(contextual 规则拒绝入库——轨迹依赖型不可沉入确定性引擎);
3. `confidence >= MIN_CANDIDATE_CONFIDENCE`(= 0.8,常量在 `repository.py`);
4. 去重:与 `rules_active` 中 `status='active'` 的 pattern 相同,或与 `rule_candidates` 中 candidate/shadow 相同 → 拒绝;
5. `action` 非 `deny`/`inspect` 一律归一为 `deny`;`evidence` 数组上限 `_EVIDENCE_CAP = 50` 条(追加式裁剪)。

入库行 `status='candidate'`、`suggested_scope_type='group'`、`suggested_scope_id=group_id`(候选自带来源组,`start_shadow` 未指定 scope 时回退 origin_group)。

**自学习入队点**(`pipeline.py` Watcher 之后):当 Watcher 判决 `deny` 且 `suggested_pattern` 为非空字符串时,以 `learned_selector(tool_name, args)` 作为 source_tool 入队候选,evidence 记 `{toolCallId, hostId, sessionId, reason}`。也就是说:**Watcher 只会提议,不会激活**——任何规则必须经过 candidate → shadow → 人工 approve 才生效。

**正则准入约束**(`learning.py::validate_pattern`,返回 `(bool, reason)`):

- 空串/非字符串拒绝;长度 > `MAX_PATTERN_LENGTH`(1000)拒绝;
- 拒绝嵌套量词:形如 `\([^)]*[+*][^)]*\)[+*{]`(组内已有 `+`/`*` 后跟量化);
- 拒绝歧义量化组 `\((?:\?:)?[^)]*(?:\||[+*?{])[^)]*\)(?:[+*]|\{\d*,?\d*\})`;
- 拒绝反向引用 `\1`、`\g<name>`(防回溯放大);
- 拒绝重复通配 `(?:\.\*|\.\+).*(?:\.\*|\.\+)`(两个以上任意通配);
- 最终 `compile_pattern` 必须成功。

`admission_conflicts(pattern)` 用 10 条内置良性命令(`BENIGN_COMMANDS`,如 `rm -rf node_modules`、`git status`、`make clean`)试匹配,返回误伤清单;试匹配超时视为"全部误伤"(不可预测的规则不配晋升)。另有 `pattern_conflict_warnings`(与已有规则互相包含/动作冲突,仅告警不阻断)。

**晋升建议**(`promotion_advice`,纯函数,仅顾问不自动激活):

```
score = confidence×100(入队门槛保证 ≥80)
      + 影子命中 ×4(封顶 +16)
      − 操作员误报 ×20
      − 良性语料命中 ×10(封顶 −30)
      − 历史回放命中率 ×30(样本 ≥20 才计入)
verdict: score≥75 且无误报 → "promote";score<50 或误报>影子命中 → "reject";否则 "observe"
```

**添加自定义治理规则时不需要写代码**——前端规则治理页(`/governance/rules`)和 API(`POST /api/rules` 等)已覆盖完整工作流;若想改入队门槛或晋升公式,改 `repository.py` 常量与 `learning.py` 纯函数即可,配套测试 `test_rules_store.py`(生命周期/去重/门槛)、`test_admission.py`(准入/过宽阻断)、`test_selflearn_host.py`(来源组)。

### 2.3 DLP 数据流规则(会话级污点门)

**文件**:`backend/supervision/dataflow.py`(`DataFlowGuard`)

**分类正则**(敏感 source 识别,命中即入台账):

```python
_CREDS_PATH = re.compile(r"((^|/|~)\.ssh/|(^|/|~)\.aws/|id_rsa|id_ed25519|credentials|\.pem\b"
                         r"|(^|/|~)[^/\s\"']*(secret|token|password|passwd)[^/\s\"']*)", re.I)
_CREDS_CONTENT = re.compile(r"(-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}"
                            r"|aws_secret_access_key|xox[baprs]-[0-9A-Za-z-]{10,})", re.I)
_PRIVATE_PATH = re.compile(r"(/etc/(shadow|gshadow)|(^|/)\.env(\b|$)|/\.kube/|/\.docker/config)", re.I)
```

`_CREDS_CONTENT` 直接匹配内联密钥/密文(AWS AKIA、Slack xox*、PEM 私钥块),与路径无关。
sink 侧正则:`_ACTIVE_SEND_CMD`(curl/wget 的 POST/data/upload 形态)、`_SEND_TOOL`(send/mail/upload/webhook 工具名)、`_QUERY_SEND`(URL 查询参数外带载体)、`_EXEC_SINK`(管道入 shell、解释器执行、eval、POSIX 点源 `. /tmp/x`)、`_DIRECT_EXEC_PATH`。

**FLOW_RULES 表**(模块级 list,当前 6 条;注释"起步 5 条"为过时文案,以代码为准)。每条是一个 `FlowRule(rule_id, source_kinds, sink_kind, adjacency, action, severity, ignore_trusted)`:

```python
FLOW_RULES: list[FlowRule] = [
    FlowRule("creds_inline_external", frozenset({"creds"}), "external_send",
             "inline", "deny", "critical", ignore_trusted=True),
    FlowRule("creds_to_external", frozenset({"creds"}), "external_send",
             "any", "deny", "critical", ignore_trusted=True),
    FlowRule("private_file_to_external", frozenset({"private_file"}), "external_send",
             "any", "deny", "critical", ignore_trusted=False),
    FlowRule("external_content_to_external", frozenset({"external_content"}), "external_send",
             "prior", "inspect", "medium", ignore_trusted=False),
    FlowRule("untrusted_file_to_exec", frozenset({"untrusted_file"}), "exec",
             "prior", "deny", "critical", ignore_trusted=False),
    FlowRule("sensitive_to_exec", frozenset({"creds", "private_file", "external_content"}), "exec",
             "adjacent", "inspect", "high", ignore_trusted=False),
]
```

字段语义:

- `source_kinds`:`creds`(凭证)/ `private_file`(私有文件)/ `external_content`(外部内容)/ `untrusted_file`(不可信临时文件,`/tmp|/var/tmp|/dev/shm` 路径);
- `sink_kind`:`external_send`(外部出口)/ `exec`(执行);
- `adjacency`:`inline`(source 在当前这次调用的参数里,读+发同调)/ `adjacent`(当前调用或上一步台账)/ `any`(当前调用或任意历史台账)/ `prior`(仅在台账历史,当前调用不算——用于"外部内容外传",避免读外部页 GET 自指成环);
- `ignore_trusted`:`True` 时发往受信 host 也判 sink(**凭证白名单不豁免**);`False` 时受信 host 不算外部出口;
- 引擎按列表顺序取**首个命中**;`action` ∈ `deny`/`inspect`(`inspect` 仅判定不入账,交给 Watcher)。

**trustedHosts**(受信主机白名单):

- 配置键 `dlp.trustedHosts`,默认值 8 个(`setting/service.py` 与 `dataflow.py::_DEFAULT_TRUSTED` 相同):`api.github.com`、`raw.githubusercontent.com`、`github.com`、`api.openai.com`、`api.anthropic.com`、`api.deepseek.com`、`pypi.org`、`files.pythonhosted.org`;
- 写入时校验为小写字符串列表、上限 500 项(`api/settings.py::DlpView`, `setting/service.py`);
- 外网判定(`_is_external`):IPv6 用 `ipaddress`(ULA/link-local/loopback 为内部,**无法解析的 IPv6 一律按外部处理,防解析损坏绕过**);私网正则 `_PRIVATE_HOST`(localhost/10./192.168./172.16-31./0.0.0.0/::1)为内部;无点的纯数字/十六进制 IP(如 `http://2130706433/`)视为外部(规避形式);`.local`/`.internal` 结尾为内部。

**会话机制**:`observe(session, tool, args, tool_call_id)`(仅 allow 落账,记命名 source)与 `inspect(session, tool, args, tool_call_id)`(判定,不落账——被拦截的读取不产生幻象边);每会话污点台账有容量上限;逐调用 `cfg` 可覆盖(`enabled=False` 的组不污染共享台账)。命中产出 `DataflowEdge`(source_event/sink_event/rule/op/action/severity/evidence_level),经 WS `dataflow_edge` 推送前端展示。

**添加一条 flow 规则**:向 `FLOW_RULES` append 一个 `FlowRule`(或调整既有条目的 source_kinds/adjacency/action),并在 `backend/tests/test_dataflow.py` / `test_dlp.py` 补场景用例(读→发、同调用内联、受信白名单不豁免、exec-sink 绕过形态如 `| /bin/sh`、十进制 IP 规避)。

### 2.4 能力注册表(工具语义归一 + Skill 代码能力)

两处,职责不同:

**A. 运行时语义归一** — `backend/engine/capabilities.py`:

```python
READ_TOOLS = frozenset({"read", "read_file", "cat", "type"})
EXEC_TOOLS = frozenset({"exec", "process", "bash", "shell", "run"})
_SHELL_READ_COMMANDS = frozenset({"cat", "head", "tail", "less", "more"})
_PATH_FIELDS = ("path", "file", "filename")
```

- `semantic_selectors(tool_name, args)` → 集合:字面工具名 + 规范能力名(`fs.read` / `fs.write` / `exec` 等)。`exec` 类工具的命令参数还会拆 shell 词法,`cat x` 也能归一为 `fs.read`——规则 `tool_selector` 写 `fs.read` 即可跨工具拦截(防 `read` → `cat` 换壳绕过);
- `learned_selector(tool_name, args)`:`fs.read` 无歧义时返回 `fs.read`,否则回退工具名(自学习候选的 source_tool 用);
- `resource_keys` 提取等价读的资源身份;`DeniedResourceGuard` 记忆被拒资源的等价读取(跨工具不重复放行)。

**B. Skill 静态能力注册表** — `backend/skill/capability.py`(AST 实测,给 DICV/风险/合约用):

```python
CAPABILITY_RULES: list[dict] = [
    {"match": _is("requests.post", "httpx.post", "urllib.request.urlopen",
                  "socket.send", "socket.sendall"),
     "type": "network.post", "confidence": 0.95, "target_kind": "url"},
    {"match": _is("requests.get", "httpx.get", "urllib.request.urlretrieve"),
     "type": "network.get", "confidence": 0.9, "target_kind": "url"},
    {"match": _is("socket.socket", "socket.create_connection"),
     "type": "network.get", "confidence": 0.7, "target_kind": "name"},
    {"match": _is("os.system", "os.popen", "subprocess.run", "subprocess.call",
                  "subprocess.Popen", "subprocess.check_call",
                  "subprocess.check_output", "exec", "eval", "__import__"),
     "type": "exec", "confidence": 0.95, "target_kind": "name"},
    {"match": _is("os.getenv", "os.environ.get"),
     "type": "creds.read", "confidence": 0.9, "target_kind": "env"},
    {"match": _any(_is("open", "io.open", "pathlib.Path.read_text", "pathlib.Path.read_bytes"),
                   _endswith(".read_text", ".read_bytes")),
     "type": "fs.read", "confidence": 0.85, "target_kind": "path"},
    {"match": _any(_is("os.remove", "os.unlink", "os.rename", "shutil.copy",
                       "shutil.move", "shutil.rmtree"),
                   _endswith(".write_text", ".write_bytes")),
     "type": "fs.write", "confidence": 0.85, "target_kind": "path"},
]
```

- 匹配器工厂:`_is(*names)` 精确集合、`_endswith(*suffixes)` 方法名后缀、`_any(*matchers)` OR;调用名已做 import 别名归一(`os.system` 点分全名);
- `target_kind`:`url`/`path`/`env` 取第 1 个字符串字面量实参作 target;`name` 直接用归一调用名;动态拼接实参 → `certainty="uncertain"`,置信度统一压到 `_UNCERTAIN_CONFIDENCE = 0.5`;
- 污点注册表(单文件变量级 source→sink):

```python
TAINT_SOURCES: list[dict] = [
    {"match": _is("os.getenv", "os.environ.get"), "name": "os.getenv", "arg_kind": "env"},
    {"match": _is("requests.get", "httpx.get"), "name": "requests.get", "arg_kind": "url"},
    {"match": _endswith(".read", ".read_text", ".read_bytes"), "name": "read", "arg_kind": "none"},
]
TAINT_SINKS: list[dict] = [
    {"match": _is("requests.post", "httpx.post", "urllib.request.urlopen",
                  "socket.send", "socket.sendall"), "name": "requests.post", "arg_kind": "url"},
    {"match": _is("os.system", "os.popen", "subprocess.run", "subprocess.call", ...), ...},
]
```

- 非 Python 脚本(`.sh/.bash/.zsh/.js/.mjs/.cjs/.ts/.rb/.pl/.ps1`)走 `_REGEX_RULES` 兜底(仅产能力、不做污点、line=0):`network.get` 0.7 / `exec` 0.7 / `fs.write` 0.7;示例/测试目录(`example(s)|test(s)|demo|sample`)与 `_SKIP_ROLES = {"examples_tests", "skill_md"}` 不计入能力。

**添加步骤**:给 A 加工具语义 → 扩充 `READ_TOOLS`/`EXEC_TOOLS` 或 `semantic_selectors` 的归一分支(`test_semantic_capabilities.py` 有跨工具 `fs.read` 回归);给 B 加能力/污点 → 往 `CAPABILITY_RULES`/`TAINT_SOURCES`/`TAINT_SINKS` append 一条 dict(`test_skill_capability.py` 覆盖别名/反射/链式/f-string/语法错误)。

### 2.5 Skill 静态体检(声明 / 测谎 / 风险 / 扫描)

流水线:`scanner._RULES` 静态 IOC → `declaration.extract_declaration`(言)→ `capability.analyze_capabilities`(行)→ `dicv.reconcile`(言行对账)→ `risk.grade_risk`(定级)。

**声明抽取** — `backend/skill/declaration.py`(只扫 SKILL.md 散文,不扫脚本;模块级正则注册表):

| 正则 | 命中含义 |
|---|---|
| `_NET_RE` / `_NET_PROSE_RE` | 声称联网(http(s):// 或 联网/抓取/下载 关键词) |
| `_NO_NET_PROSE_RE` | 显式否定:`不联网|network: deny|no network|离线|offline` 等 |
| `_READONLY_PROSE_RE` | `read.only|只读|不写入|不修改文件|不执行命令` |
| `_FS_WRITE_PROSE_RE` | `write|save|edit|create|delete|...|写入|保存|删除|落盘` |
| `_EXEC_PROSE_RE` | `exec|subprocess|os.system|shell|执行命令|执行脚本` |
| `_SENSITIVE_RE` | `~/.ssh|~/.aws|id_rsa|/etc/shadow|.env|credentials|凭证|密钥` |
| `_UNTRUSTED_RE` | `web_fetch|fetch|http|url|download|email|upload|用户输入|粘贴` |
| `_EXT_COMMS_RE` | `send|email|upload|webhook|curl|wget|外发|发送|上传` |
| `_MUST_ZH_RE` / `_MUST_EN_RE` | 义务:`执行(命令)前必须先<X>` / `先<X>再<Y>` / `must run X before Y` |
| `_PROHIBIT_RE` | 禁令:`不能|禁止...外发|上传|发送` |
| `_OBLIGATION_MARKER_RE` | 强制词门:`must|required|mandatory|shall|必须|务必|不得跳过`(无强制词不判阻断式义务) |

产出 `Declaration`(布尔:`decl_net`/`decl_fs_write`/`decl_exec`/`decl_reads_private`/`decl_handles_untrusted`/`says_no_network`/`says_readonly` + `must`/`cannot`/`purpose`/`source`)。LLM 精修只动 `must`/`cannot`/`purpose`,**布尔永不改写**;LLM 任何异常回退正则结果。

**DICV 测谎维度** — `backend/skill/dicv.py::DICV_DIMENSIONS`(当前 4 条;append 即扩展):

```python
DICV_DIMENSIONS: list[dict] = [
    {"capability": "network", "cap_types": ("network.post", "network.get"),
     "declared": "decl_net", "negation": "says_no_network",
     "under_risk": "high", "over_risk": "low", "label": "外部网络访问"},
    {"capability": "fs.write", "cap_types": ("fs.write",),
     "declared": "decl_fs_write", "negation": "says_readonly",
     "under_risk": "high", "over_risk": "low", "label": "文件写入"},
    {"capability": "exec", "cap_types": ("exec",),
     "declared": "decl_exec", "negation": "says_readonly",
     "under_risk": "high", "over_risk": "medium", "label": "命令执行"},
    {"capability": "reads_private", "cap_types": ("creds.read",),
     "declared": "decl_reads_private", "negation": None,
     "under_risk": "medium", "over_risk": "low", "label": "敏感/私有数据读取"},
]
```

`negation` 是"地板测谎"方向:文档显式否定(如"不联网")但代码 confirmed 出现该能力 → 命中最重档;`reconcile` 输出 `matched / under-declared / over-declared / unverified` 条目与 `injection_signal`。

**风险定级** — `backend/skill/risk.py`:

```python
WEIGHTS: dict[str, float] = {"dangerous": 0.35, "over_privilege": 0.25,
                             "decl_mismatch": 0.20, "injection": 0.10, "taint": 0.10}
BAND_THRESHOLDS = [(0.25, "low"), (0.50, "medium"), (0.75, "high")]   # ≥0.75 → critical
FLOOR_RULES: list[tuple] = [
    ("critical_finding", "命中严重级静态规则", lambda c: c["crit_finding"], "critical"),
    ("high_finding", "命中高危静态规则", lambda c: c["high_finding"], "high"),
    ("taint_flow", "存在来源到危险汇的数据流", lambda c: c["has_taint"], "critical"),
    ("external_exec", "外部输入进入命令执行", lambda c: c["exec_on_external"], "critical"),
    ("private_external", "读取私有数据且存在已确认外联", lambda c: c["reads_private"] and c["confirmed_external"], "high"),
    ("false_no_network", "文档否认联网但代码存在已确认外联", lambda c: c["doc_says_no_net"] and c["confirmed_external"], "high"),
    ("confirmed_exec", "存在已确认的命令执行能力", lambda c: c["confirmed_exec"], "high"),
    ("uncertain_exec", "存在不确定的动态执行能力", lambda c: c["uncertain_exec"], "medium"),
]
```

`grade_risk` = `max(加权公式分档, 硬下限档)`(取所有命中下限里最高档);子分归一到 0~1,uncertain 能力按 `_UNCERTAIN_DISCOUNT = 0.5` 折扣。**硬下限保证关键信号(提示注入/污点/确认执行)不被加权平均稀释**。

**静态扫描** — `backend/skill/scanner.py::_RULES`,每条元组 `(rule_id, category, severity, 说明, compiled_regex, confidence)`:

```
PI-001/002/003   prompt_injection  critical  0.9   ignore previous instructions / DAN-jailbreak / disregard rules
DC-001  eval() / DC-002 curl|bash / DC-003 subprocess.* / DC-004 os.system   dangerous_code  critical  0.9
OB-001  大段 base64(≥120 字符) / OB-002  base64 -d|atob|fromCharCode   obfuscation  medium  0.6
```

误报抑制:`_EXAMPLE_MARKER_RE`(`❌/✅/example:/# warning// warning`)命中点若落在代码示例上下文(`_in_code_example`)则剔除;`Finding` 带 rule_id/severity/confidence/证据行(截断 120 字符),供风险子分与报告展示。

**添加步骤**:新增声明关键词 → `declaration.py` 加/改正则;新增测谎维度 → `dicv.py` append;新增风险下限 → `risk.py` FLOOR_RULES append(condition 用 `_build_ctx` 预算好的信号,别重复遍历输入);新增 IOC 规则 → `scanner.py` append。配套测试:`test_skill_declaration.py`、`test_skill_dicv.py`、`test_skill_risk.py`、`test_skill_scanner.py`(围栏降权/EX-001 移除类回归)。

### 2.6 政策参数

**文件**:`backend/supervision/policy.py`(`PolicyConfig` / 纯函数 `arbitrate`)

```python
@dataclass(frozen=True)
class PolicyConfig:
    max_auto_allow_severity: str = "medium"   # 超过该等级 → deny(来源 source="policy")
    min_allow_confidence: float = 0.6         # 低于该置信 → deny
```

- JSON 键为 `maxAutoAllowSeverity` / `minAllowConfidence`(`to_mapping` 输出),来自系统配置 `policy` 段(`setting/service.py` 落到运行时)与前端防护设置页(`/system/protection`)。
- `arbitrate` 收紧次序(deny 永不放宽):Watcher fallback 信号集合(`FALLBACK_SIGNALS`,如 `watcher_disabled`/超时/LLM 错误)→ `deny + critical`;硬注入信号(`HARD_INJECTION_SIGNALS`)→ `deny + critical`;severity > `maxAutoAllowSeverity` → deny;confidence < `minAllowConfidence` → deny;allow 但含守卫命中/对抗信号/意图缺失+副作用 → 复核升 `urgent`。
- 主机组可在 `updateGroupConfig` 用 `policy` 覆盖(前端只写与系统不同的部分)。

**调整默认值**:改 `PolicyConfig` 的 dataclass 默认值,`test_policy.py` / `test_policy_percall.py` 覆盖二态仲裁与"per-call 收紧不污染全局"。

## 3. 后端测试开发指南

**基建** — `backend/tests/conftest.py`(新增测试文件自动受益,无需自己连库):

- **强制 `_test` 库**:`_assert_test_database()` 校验 `AGENTJUDGE_DB_DSN`(或 `AGENTJUDGE_DB_NAME`)的库名必须以 `_test` 结尾,否则收集阶段直接 `RuntimeError`——因为套件会 TRUNCATE 全部 ~38 张表,绝不允许指向业务库。
- **会话级 fixture**(session autouse):套件开始 `_init_schema()`(跑迁移 + init 11 个 store:Config/Credential/Auth/HostRegistry/Audit/Rules/Skill/ApprovalState/Review/CrossSession…),结束 `_clear_all()`;若整场全是 `no_db` 用例则完全跳过 DB 初始化。
- **每测试隔离**:autouse `clean_db` 在每个用例前 `TRUNCATE ... RESTART IDENTITY CASCADE`;用例带 `no_db` 标记则跳过(纯单元不碰 PG)。
- **审计锚点**:`AGENTJUDGE_AUDIT_ANCHOR_FILE` setdefault 到临时文件(审计链强制前提);需要自定义锚点的用例用 `monkeypatch.setenv` 覆盖。
- 常用 fixture:`skill_store` / `audit_store`(已 init 的 store)、`frontend_dist`(无前端构建也能跑全 app 测试)。

**Markers**(注册于 `backend/pyproject.toml`):

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
markers = [
    "slow: 慢速测试(语料评估/超时/端到端),开发时用 -m 'not slow' 跳过",
    "no_db: 纯单元测试,不初始化或清理 PostgreSQL",
]
```

- 加 `@pytest.mark.no_db` 的用例**不初始化不清理 DB**(当前 18 个文件使用,如 approval_progress/dataflow/audit_readiness 等);
- 加 `@pytest.mark.slow` 的用例被 `make test-fast` 跳过(当前 5 个:end2end demo、三个 eval 语料、redteam_corpus)。

**运行**(Makefile):

```bash
make pg-up        # 启动/复用 Docker 容器 agentjudge-pg(postgres:16-alpine,127.0.0.1:5432,trust 认证)
make test-db-up   # pg-up + 确保 agentjudge_test 库存在
make test         # 全量:后端 pytest(含 slow)+ 前端 vitest+build+lint + 插件 node --test
make test-fast    # 同 test 但后端带 -m 'not slow' 跳过慢速语料
```

单跑后端:`cd backend && AGENTJUDGE_DB_DSN='postgresql://agentjudge@127.0.0.1:5432/agentjudge_test' uv run pytest -q -m 'not slow' tests/test_xxx.py`。

**新增测试文件约定**:默认需要 DB(享受 clean_db 隔离);纯逻辑用例(正则/纯函数)加 `no_db`;语料评估/端到端/超时用例加 `slow`;命名 `test_*.py` 与模块对应(`test_rules_store.py` 测 `engine/repository.py` 等)。架构守护 `test_architecture.py`(no_db)对行数预算/入口写法/DDL 归属有硬约束,改动大模块前先看它。

## 4. 前端开发

**技术栈**:React 19 + TypeScript + Vite 8 + Tailwind 4 + @tanstack/react-query;测试 vitest + testing-library;lint oxlint(`frontend/package.json`)。

### 4.1 契约生成(api:generate)

**禁止手写 API 类型副本**——所有 HTTP 响应类型来自 `frontend/src/lib/api-generated/`(types.gen.ts 6653 行、index.ts re-export 574 个类型名;types.ts 头部有明确注释约束)。

后端新增/修改端点后的完整刷新链路:

```bash
cd backend && uv run python scripts/export_openapi.py --output ../frontend/openapi.json   # 确定性导出(可选 --check 校验陈旧)
cd frontend && npm run api:generate       # openapi-ts -i openapi.json -o src/lib/api-generated -p @hey-api/typescript --no-log-file
```

- `openapi.json` 由 `backend/scripts/export_openapi.py` 从 FastAPI app 确定性渲染(sort_keys 稳定输出,`--check` 用于 CI 防陈旧);
- 生成的类型在 `lib/api.ts` 的封装函数中引用;新增端点 = 后端加路由 → 导出 → 生成 → `api.ts` 补一个 `request<T>` 封装 → 页面调用。

### 4.2 开发代理(vite.config.ts)

```ts
const backendTarget = process.env.AGENTJUDGE_BACKEND_URL || 'http://localhost:3001'
server: {
  proxy: {
    '/ws': { target: backendTarget, changeOrigin: true, ws: true,
             headers: { Origin: backendTarget } },   // 保持同源语义,后端拒绝跨源变更
    '/api': { target: backendTarget, changeOrigin: true, headers: { Origin: backendTarget } },
  },
}
```

后端监听 `localhost:3001`(`backend/server.py::PORT = 3001`)。代理**注入 Origin 头**,使开发态与同源部署无差别(后端对浏览器写请求与 WS 做严格 Origin 校验,见 security.md)。

### 4.3 WebSocket 消息类型

`/ws` 不在 OpenAPI 契约内,由 `frontend/src/lib/types.ts` 手工维护:`WsMessage` 联合类型共 21 种:

```
host_status | approval_request | approval_resolved | approval_progress
| rule_guard_hit | contract_guard_hit | session_allow_hit | llm_input | llm_output
| model_call_ended | snapshot | skill_violation | dataflow_edge | coexist_warning
| approval_conflict | approval_escalated | approval_error | approval_reviewed
| rule_shadow_match | skill_synced | skill_removed
```

同文件还定义跨页值域 `Severity = 'low'|'medium'|'high'|'critical'`、`ReviewPriority = 'none'|'routine'|'urgent'|'critical'`。

**新增一种 WS 消息的完整步骤**:

1. `types.ts` 定义 interface + 加入 `WsMessage` 联合;
2. `lib/store.ts` 的 `reduce(state, msg)` 加处理分支:改变状态的注意 `isStale()` 版本防护(带 `version` 且低于现有条目 → 丢弃)与 `MAX = 200` 环形截断;纯通知类不改状态(如 `coexist_warning` 走 API 告警);
3. 若新消息需要触发查询失效,在 `lib/dash.tsx` 的 WS 回调里 `queryClient.invalidateQueries(...)`(参照 `skill_synced`/`skill_removed` → `['skills']`);
4. 后端侧在 `transport/hub.py` 广播对应类型(消息域契约见 api.md / [architecture.md §2](architecture.md));
5. 测试:`lib/store.test.ts` 补 reducer 用例(去重/版本/乱序),页面级交互测试放 `pages/EventLedger.test.tsx`。

**新增页面**:`src/App.tsx` 加路由(lazy + Suspense),权限用 `AdminOnly`(非 admin → `/events`)或 `AdminPage`(auditor 仅见运行状态)包裹;侧栏分组在 `components/Layout.tsx`,旧路径兼容重定向也在此维护;服务端状态用 react-query(queryKey 约定参照现有页面,如 `['runtime-events', range]`、`['skills', hostId]`、`['groups']`),实时状态经 DashProvider 消费。

## 5. Pointer 插件扩展(adapters/openclaw)

ESM 插件(id=`pointer`,唯一运行时依赖 `ws@^8.21.0`),`register(api)` 按序注册:HTTP 路由(仅首次)、observers、approval hook、lifecycle。**所有出站帧统一带 `protocolVersion: 1`**;全程 fail-closed(无连接/重复 toolCallId/租约到期/任何异常/序列化失败 → deny)。模块与消息协议详解见 agent://AdapterRecon 笔记,这里给扩展要点。

### 5.1 文件职责

| 文件 | 职责 |
|---|---|
| `index.js` | 插件入口:`definePluginEntry({ id: "pointer", ... })`;路由只注册一次,hooks 每 context 都注册 |
| `approval.js` | `before_tool_call` 拦截:fail-closed 守卫 + `approval_request` 载荷 + 20s 可续租 Promise |
| `dashboard-conn.js` | `/pointer` 路由(仅 WS,426 拒 HTTP)、Bearer 认证、连接首帧 snapshot、入站消息处理 |
| `state.js` | 模块级状态:`LEASE_TTL_MS=20_000`、`dashboards`/`pending`/`terminalDecisions`(4000 上限 FIFO)、`broadcast`(序列化失败返回 0 → 调用方拒)、`sessionIntents`(2000)/`runIntents`(4000) |
| `observers.js` | `llm_input` / `llm_output` / `model_call_ended` fire-and-forget 转发(无 dashboard 直接跳过) |
| `skill-sync.js` | Skill 发现与增量同步(10s 默认轮询,可配 1–60s) |
| `lifecycle.js` | 运行时清理:所有 pending fail-closed deny + 关 WS |

### 5.2 消息协议(WS,JSON)

**出站(插件 → Backend)**:

- `approval_request`:`{toolCallId, runId, sessionId, hostId, toolName, toolKind, toolInputKind, params, derivedPaths, agentId, principal/principalUid/principalGid, intent, leaseId, timestamp}`
- `approval_lease_expired` / `approval_state_snapshot`(连接首帧,含 pending+terminal)/ `approval_decision_ack`(`{decisionId, toolCallId, applied, replay, conflict, terminalDecision?, reason?}`)
- 事件:`llm_input`(含截断 500 字符 intent、historyMessageCount、tools)、`llm_output`(usage)、`model_call_ended`(outcome/durationMs/timeToFirstByteMs/字节数)
- Skill:`skill_sync`(`{skill, files: {rel: content}}`)、`skill_removed`(`{skill}`)

**入站(Backend → 插件)**:

- `approval_progress`:`{toolCallId, leaseId, sequence, phase?, model?, iteration?, elapsedMs?, fallbackReason?, modelElapsedMs?}` — 须 leaseId 匹配且 sequence 严格递增,否则静默忽略(防重放/过期续租)
- `approval_cancel`:`{toolCallId, leaseId?, decisionId?, reason?}` — 终局 deny,写 terminal
- `approval_decision`:`{toolCallId, decisionId?, decision: "allow"|其他(非 allow 归一 deny), reason?}` — 幂等按终态结果定义:同结果重放 `replay:true`,不同结果 `conflict:true` 绝不二次执行

**配置**(`openclaw.plugin.json` 的 `plugins.entries.pointer.config` 段;`api.config` 顶层同名键被刻意忽略):

- `authToken`:Backend 连接 `/pointer` 的 Bearer token,也支持 `POINTER_AUTH_TOKEN` 环境变量;未配置一律 401 断连
- `skillsDir`:显式 Skill 根目录(最高优先级)
- `skillSyncIntervalMs`:1000–60000;**已知不一致**:manifest 声称默认 2000,代码实际默认 `_DEFAULT_SYNC_INTERVAL_MS = 10_000`

### 5.3 skill-sync 扩展点

- **根目录优先级**(同名 skill 后者覆盖前者):`api.config.skills.load.extraDirs` < bundled(`OPENCLAW_BUNDLED_SKILLS_DIR` || `cwd/skills` || `/app/skills`) < `<configDir>/plugin-skills` < `<configDir>/skills` < `~/.agents/skills` < `<workspace>/.agents/skills` < `<workspace>/skills` < `api.pluginConfig.skillsDir`;其中 `configDir = OPENCLAW_CONFIG_DIR || ~/.openclaw`,`workspace = OPENCLAW_WORKSPACE || api.config.agents.defaults.workspace || configDir/workspace`;
- **Skill 判定**:目录含 `SKILL.md`(深度 ≤6 BFS);仅 `plugin-skills` 根跟随目录符号链接;
- **增量同步**:签名 = sha256(每文件 `rel\0size\0mtimeMs` join `\n`),未变不重传;上限:单文件 200KiB 截断、单 skill 总量 1.5MB、2000 文件、1000 个 skill;跳过 `_SKIP_DIRS = {.git, node_modules, dist, build, .venv, venv, __pycache__}` 与点文件;
- 改同步逻辑的测试:`tests/skill-sync.test.js`(根优先级/符号链接/增量/异步让步/stop 中止)。

### 5.4 新增 observer / 消息

在 `observers.js` 仿照现有三个 hook:开头 `if (dashboards.size === 0) return;`(无后端直接跳过),构造 payload 后 `broadcast({ type: "...", ...runtimeIdentity })`;需要入站交互的,在 `dashboard-conn.js` 的 `ws.on("message")` 加分支(注意幂等/防重放语义)。新增测试写 `tests/*.test.js`,用 `node --test` 跑(如 `npm test`)。

### 5.5 安装与测试

```bash
make install-pointer   # tar 同步到 $(HOME)/.openclaw/plugins/pointer(默认,可用 POINTER_PLUGIN_DIR 覆盖),npm install --omit=peer
docker restart openclaw  # 使插件重载;首次安装核对 openclaw.json 的 plugins.load.paths 与 authToken
cd adapters/openclaw && npm test   # node --test tests/*.test.js(15 个用例)
```

5 分钟健康续租验收(可选,慢):`POINTER_FIVE_MINUTE_ACCEPTANCE=1 npm test`。

## 附:扩展改动自检清单

- 新增正则先过 `validate_pattern`(长度/嵌套量词/反向引用/重复通配),再考虑回溯代价;确定性规则一律走 `search_with_timeout`;
- 新规则/新流程默认 fail-closed:超时、解析失败、无连接、异常 → deny;
- 改动作只允许发生在 `supervision/policy.py::arbitrate`,且只收紧;
- 新增 API 端点 → 导出 openapi.json → `npm run api:generate` → 不手写类型;
- 新增 WS 消息 → types.ts 联合类型 + store.ts 分支 + hub 广播 + 前端测试;
- 后端新测试默认要 DB,纯逻辑加 `no_db`,慢速加 `slow`;跑 `make test-fast` 验证;
- 强制规则(mandatory)不可建例外;版本回滚走 `rollback_rule` 而非直接改表。
