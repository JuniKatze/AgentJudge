/**
 * HostSettings — per-host inherit/override configuration editor
 *
 * Data:  getHostConfig(id) → { global, override, effective }
 *
 * For each field, a badge shows:
 *   • 继承全局: <value>  — field not in override, using global value
 *   • 已覆盖: <value>    — field is explicitly overridden
 */

import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { getConfig, getHostConfig, getHosts, putHostConfig, updateHost } from '../lib/api'
import { Btn, Field, MStripe, Panel, Switch, inputCls } from '../components/bmw'

// ── badge components ─────────────────────────────────────────────────────────
function InheritBadge({ value }: { value: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-md border border-line bg-surf2 px-2 py-0.5" aria-label="继承全局">
      <span className="text-[10px] font-medium uppercase tracking-eyebrow text-low">继承全局</span>
      <span className="text-[12px] font-medium text-mid">{value}</span>
    </span>
  )
}

function OverrideBadge({ value }: { value: string }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accent/5 px-2 py-0.5" aria-label="已覆盖">
      <span className="text-[10px] font-medium uppercase tracking-eyebrow text-accent">已覆盖</span>
      <span className="text-[12px] font-medium text-ink">{value}</span>
    </span>
  )
}

function OverrideRow({
  label, hint, inheritValue, overrideValue, isOverridden, onToggle, children,
}: {
  label: string; hint?: string; inheritValue: string; overrideValue: string
  isOverridden: boolean; onToggle: () => void; children: React.ReactNode
}) {
  return (
    <div className="flex flex-col gap-2">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-[13px] font-medium text-ink">{label}</div>
          {hint && <div className="mt-0.5 text-[11px] font-light text-low">{hint}</div>}
        </div>
        <div className="flex items-center gap-2">
          {isOverridden ? <OverrideBadge value={overrideValue} /> : <InheritBadge value={inheritValue} />}
          <button onClick={onToggle} className="text-[11px] font-medium text-mid transition-colors hover:text-ink">
            {isOverridden ? '恢复继承' : '覆盖'}
          </button>
        </div>
      </div>
      <div className={isOverridden ? '' : 'pointer-events-none opacity-40'}>
        {children}
      </div>
    </div>
  )
}

function SaveBar({ onSave, busy, saved, testId }: { onSave: () => void; busy: boolean; saved: boolean; testId?: string }) {
  return (
    <div className="mt-5 flex items-center gap-3 border-t border-line pt-4">
      <Btn onClick={onSave} disabled={busy} data-testid={testId}>保存</Btn>
      {saved && <span className="text-[11px] font-semibold uppercase tracking-label text-sgreen">已保存</span>}
    </div>
  )
}

function boolStr(v: boolean) { return v ? '开' : '关' }

export function HostSettings() {
  const { id = '' } = useParams<{ id: string }>()
  const qc = useQueryClient()
  const { data } = useQuery({ queryKey: ['hostConfig', id], queryFn: () => getHostConfig(id) })
  const { data: hosts } = useQuery({ queryKey: ['hosts'], queryFn: getHosts })
  // ops 是全局 fail-closed 参数(不可按主机覆盖),单独从 /config 取,只读展示。
  const { data: globalCfg } = useQuery({ queryKey: ['config'], queryFn: getConfig })
  const graceSeconds = globalCfg?.ops?.noViewerGraceSeconds

  // ─ 改名 state ─
  const [hostName, setHostName] = useState('')
  const [nameBusy, setNameBusy] = useState(false)
  const [nameSaved, setNameSaved] = useState(false)

  // ─ watcher overrides ─
  type WatcherOvr = { enabled?: boolean; model?: string }
  const [watcherOvr, setWatcherOvr] = useState<WatcherOvr>({})
  const [watcherFields, setWatcherFields] = useState<{ enabled: boolean; model: boolean }>({ enabled: false, model: false })
  const [watcherBusy, setWatcherBusy] = useState(false)
  const [watcherSaved, setWatcherSaved] = useState(false)

  // ─ dlp overrides ─
  type DlpOvr = { enabled?: boolean; trustedHosts?: string }
  const [dlpOvr, setDlpOvr] = useState<DlpOvr>({})
  const [dlpFields, setDlpFields] = useState<{ enabled: boolean; trustedHosts: boolean }>({ enabled: false, trustedHosts: false })
  const [dlpBusy, setDlpBusy] = useState(false)
  const [dlpSaved, setDlpSaved] = useState(false)

// override 是稀疏 dict;各 section 可能缺失或为部分字段。窄化为可索引对象再做 `in` 判断。
function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' ? v as Record<string, unknown> : {}
}

  useEffect(() => {
    if (!data) return
    const ovr = data.override ?? {}
    const wo = asRecord(ovr.watcher)
    setWatcherFields({ enabled: 'enabled' in wo, model: 'model' in wo })
    setWatcherOvr({ enabled: data.effective?.watcher?.enabled, model: data.effective?.watcher?.model ?? '' })
    const do_ = asRecord(ovr.dlp)
    setDlpFields({ enabled: 'enabled' in do_, trustedHosts: 'trustedHosts' in do_ })
    const effDlp = data.effective?.dlp ?? { enabled: false, trustedHosts: [] }
    const thRaw = effDlp.trustedHosts
    setDlpOvr({ enabled: effDlp.enabled ?? false, trustedHosts: Array.isArray(thRaw) ? thRaw.join('\n') : (thRaw ?? '') })
  }, [data])

  useEffect(() => {
    if (!hosts || hostName !== '') return
    const host = hosts.find((h) => h.id === id)
    if (host) setHostName(host.name)
  }, [hosts, id])

  const globalWatcher = data?.global?.watcher ?? { enabled: false, baseUrl: '', apiKey: '', apiFormat: 'openai', model: '', concurrency: 5 }
  const globalDlp = data?.global?.dlp ?? { enabled: false, trustedHosts: [] }

  function buildWatcherOverride() {
    const out: Record<string, unknown> = {}
    if (watcherFields.enabled) out.enabled = watcherOvr.enabled
    if (watcherFields.model) out.model = watcherOvr.model
    return Object.keys(out).length ? out : null
  }
  function buildDlpOverride() {
    const out: Record<string, unknown> = {}
    if (dlpFields.enabled) out.enabled = dlpOvr.enabled
    if (dlpFields.trustedHosts) out.trustedHosts = (dlpOvr.trustedHosts ?? '').split('\n').map((s) => s.trim()).filter(Boolean)
    return Object.keys(out).length ? out : null
  }

  const saveName = async () => {
    setNameBusy(true)
    try { await updateHost(id, { name: hostName.trim() }); await qc.invalidateQueries({ queryKey: ['hosts'] }); setNameSaved(true); setTimeout(() => setNameSaved(false), 2000) }
    catch (e) { alert('改名失败: ' + (e instanceof Error ? e.message : e)) } finally { setNameBusy(false) }
  }
  const saveWatcher = async () => {
    setWatcherBusy(true)
    try { await putHostConfig(id, { watcher: buildWatcherOverride() }); await qc.invalidateQueries({ queryKey: ['hostConfig', id] }); setWatcherSaved(true); setTimeout(() => setWatcherSaved(false), 2000) }
    catch (e) { alert('保存失败: ' + (e instanceof Error ? e.message : e)) } finally { setWatcherBusy(false) }
  }
  const saveDlp = async () => {
    setDlpBusy(true)
    try { await putHostConfig(id, { dlp: buildDlpOverride() }); await qc.invalidateQueries({ queryKey: ['hostConfig', id] }); setDlpSaved(true); setTimeout(() => setDlpSaved(false), 2000) }
    catch (e) { alert('保存失败: ' + (e instanceof Error ? e.message : e)) } finally { setDlpBusy(false) }
  }

  const toggleWatcherField = (k: keyof typeof watcherFields) => setWatcherFields((prev) => ({ ...prev, [k]: !prev[k] }))
  const toggleDlpField = (k: keyof typeof dlpFields) => setDlpFields((prev) => ({ ...prev, [k]: !prev[k] }))

  const effWatcher = watcherOvr
  const effDlp = dlpOvr

  return (
    <div data-testid="page-settings" className="flex flex-col gap-6">
      <div className="flex items-center gap-3 pb-2">
        <MStripe className="h-[3px] w-8" />
        <div>
          <div className="text-[13px] font-semibold uppercase tracking-label text-ink">Host Settings</div>
          <div className="mt-0.5 text-[11px] font-light text-low">继承全局配置 · 按需覆盖</div>
        </div>
      </div>

      <Panel n={1} en="Identity" cn="主机身份" accent="tricolor">
        <div className="flex flex-col gap-4">
          <Field label="主机自定义名称" hint="改名不影响连接地址,仅用于界面显示">
            <div className="flex items-end gap-2.5">
              <input className={inputCls} value={hostName} onChange={(e) => setHostName(e.target.value)} placeholder="输入新名称…" spellCheck={false} />
              <Btn onClick={saveName} disabled={nameBusy || !hostName.trim()} className="shrink-0">改名</Btn>
            </div>
          </Field>
          {nameSaved && <span className="text-[11px] font-semibold uppercase tracking-label text-sgreen">已保存</span>}
        </div>
      </Panel>

      <Panel n={2} en="Watcher" cn="研判引擎覆盖" accent="tricolor">
        <div className="flex flex-col gap-5">
          <OverrideRow label="启用 LLM Watcher" inheritValue={boolStr(globalWatcher.enabled ?? false)} overrideValue={boolStr(effWatcher.enabled ?? false)} isOverridden={watcherFields.enabled} onToggle={() => toggleWatcherField('enabled')}>
            <Switch on={effWatcher.enabled ?? false} onClick={() => setWatcherOvr((p) => ({ ...p, enabled: !(p.enabled ?? false) }))} label="启用 Watcher" />
          </OverrideRow>
          <OverrideRow label="模型" inheritValue={String(globalWatcher.model ?? '—')} overrideValue={String(effWatcher.model ?? '—')} isOverridden={watcherFields.model} onToggle={() => toggleWatcherField('model')}>
            <input className={inputCls} value={effWatcher.model ?? ''} onChange={(e) => setWatcherOvr((p) => ({ ...p, model: e.target.value }))} placeholder="e.g. gpt-4o" spellCheck={false} />
          </OverrideRow>
        </div>
        <SaveBar onSave={saveWatcher} busy={watcherBusy} saved={watcherSaved} testId="save-watcher" />
      </Panel>

      <Panel n={3} en="DLP" cn="数据防泄漏覆盖" accent="tricolor">
        <div className="flex flex-col gap-5">
          <OverrideRow label="启用 DLP" inheritValue={boolStr(globalDlp.enabled ?? false)} overrideValue={boolStr(effDlp.enabled ?? false)} isOverridden={dlpFields.enabled} onToggle={() => toggleDlpField('enabled')}>
            <Switch on={effDlp.enabled ?? false} onClick={() => setDlpOvr((p) => ({ ...p, enabled: !(p.enabled ?? false) }))} label="启用 DLP" />
          </OverrideRow>
          <OverrideRow label="可信主机列表" inheritValue={Array.isArray(globalDlp.trustedHosts) && globalDlp.trustedHosts.length > 0 ? `${globalDlp.trustedHosts.length} 条` : '空'} overrideValue={(effDlp.trustedHosts ?? '').trim() ? `${(effDlp.trustedHosts ?? '').split('\n').filter((s) => s.trim()).length} 条` : '空'} isOverridden={dlpFields.trustedHosts} onToggle={() => toggleDlpField('trustedHosts')} hint="每行一个主机名或 IP">
            <textarea className={`${inputCls} min-h-[80px] resize-y font-mono text-[12px]`} value={effDlp.trustedHosts ?? ''} onChange={(e) => setDlpOvr((p) => ({ ...p, trustedHosts: e.target.value }))} placeholder="example.com&#10;192.168.1.1" spellCheck={false} />
          </OverrideRow>
        </div>
        <SaveBar onSave={saveDlp} busy={dlpBusy} saved={dlpSaved} />
      </Panel>

      <Panel n={4} en="Ops · Fail-Closed" cn="运维参数 · 全局只读">
        <div className="flex items-start justify-between gap-4">
          <div>
            <div className="text-[12px] font-semibold text-ink">无人值守宽限期</div>
            <p className="mt-1 text-[11px] font-light leading-5 text-mid">
              最后一个看板断开后,待人工裁决的调用宽限此时长再 fail-closed 拒绝。全局参数,不可按主机覆盖。
            </p>
          </div>
          <span className="shrink-0 border border-line bg-surf2 px-3 py-1.5 font-mono text-[14px] font-bold text-ink tnum">
            {graceSeconds == null ? '—' : `${graceSeconds}s`}
          </span>
        </div>
      </Panel>
    </div>
  )
}
