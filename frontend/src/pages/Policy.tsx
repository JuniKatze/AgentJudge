import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getHostConfig, putHostConfig } from '../lib/api'
import type { PolicyAction, PolicyConfig, Severity } from '../lib/types'
import { Btn, Field, Panel, Segmented, Switch, selectCls } from '../components/bmw'

const SEVERITIES: Severity[] = ['low', 'medium', 'high', 'critical']
const DEFAULTS: PolicyConfig = {
  maxAutoAllowSeverity: 'low', minAllowConfidence: 0.6, fallbackAction: 'ask', denyDowngrade: false, denyDowngradeBelow: 0.4,
}

function Slider({ label, value, onChange }: { label: string; value: number; onChange: (v: number) => void }) {
  return (
    <Field label={label}>
      <input type="range" min={0} max={1} step={0.05} value={value} onChange={(e) => onChange(Number(e.target.value))} className="h-1 w-full cursor-pointer appearance-none bg-surf3" />
    </Field>
  )
}

export function PolicyForm() {
  const { id = '' } = useParams<{ id: string }>()
  const { data } = useQuery({ queryKey: ['hostConfig', id], queryFn: () => getHostConfig(id) })
  const [p, setP] = useState<PolicyConfig>(DEFAULTS)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)

  // Seed form from effective.policy whenever the host config loads or switches
  useEffect(() => {
    if (data?.effective?.policy) setP({ ...DEFAULTS, ...data.effective.policy })
  }, [data])

  const patch = (x: Partial<PolicyConfig>) => setP((prev) => ({ ...prev, ...x }))

  const save = async () => {
    setBusy(true)
    try {
      // Build a sparse override: only include fields that differ from global.policy.
      // Fields matching global are left to inherit — this prevents accidentally
      // pinning fields the operator never changed and blocking future global updates.
      const globalPolicy = data?.global?.policy
      const POLICY_KEYS: (keyof PolicyConfig)[] = [
        'maxAutoAllowSeverity', 'minAllowConfidence', 'fallbackAction', 'denyDowngrade', 'denyDowngradeBelow',
      ]
      const sparse: Partial<PolicyConfig> = {}
      for (const k of POLICY_KEYS) {
        if (!globalPolicy || p[k] !== globalPolicy[k]) {
          ;(sparse as Record<string, unknown>)[k] = p[k]
        }
      }
      const policyPayload = Object.keys(sparse).length > 0 ? sparse : null
      await putHostConfig(id, { policy: policyPayload })
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch (e) {
      alert('保存失败: ' + (e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }

  const effective = `严重度 ≤ ${p.maxAutoAllowSeverity} 且 置信 ≥ ${p.minAllowConfidence.toFixed(2)} 方可自动放行`

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      <Panel n={1} en="Auto-Allow Threshold" cn="自动放行门槛" accent="tricolor">
        <div className="flex flex-col gap-6">
          <Field label="最高自动放行严重度" hint="Watcher 判放行但严重度高于此级别时,强制升级人工复核">
            <select className={selectCls} value={p.maxAutoAllowSeverity} onChange={(e) => patch({ maxAutoAllowSeverity: e.target.value as Severity })}>
              {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </Field>
          <Slider label={`放行最低置信度 · ${p.minAllowConfidence.toFixed(2)}`} value={p.minAllowConfidence} onChange={(v) => patch({ minAllowConfidence: v })} />
        </div>
      </Panel>

      <Panel n={2} en="Watcher Fallback" cn="Watcher 不可用回退">
        <Field label="兜底动作" hint="LLM Watcher 未配置 / 调用失败 / 输出无法解析时采用(默认人工复核,fail-safe)">
          <Segmented<PolicyAction>
            value={p.fallbackAction}
            onChange={(v) => patch({ fallbackAction: v })}
            options={[{ v: 'allow', label: '放行' }, { v: 'ask', label: '人工复核' }, { v: 'deny', label: '拒绝' }]}
          />
        </Field>
      </Panel>

      <Panel n={3} en="Low-Confidence Deny Downgrade" cn="低置信拒绝降级">
        <div className="mb-5 flex items-start justify-between gap-4 border-b border-line pb-5">
          <p className="text-[12px] font-light leading-6 text-mid">开启后,置信度过低的拒绝会降级为人工复核,防止误杀(唯一允许放宽拒绝的途径)。</p>
          <Switch on={p.denyDowngrade} onClick={() => patch({ denyDowngrade: !p.denyDowngrade })} label="低置信拒绝降级" />
        </div>
        <div className={p.denyDowngrade ? '' : 'pointer-events-none opacity-40'}>
          <Slider label={`降级阈值 · ${p.denyDowngradeBelow.toFixed(2)}`} value={p.denyDowngradeBelow} onChange={(v) => patch({ denyDowngradeBelow: v })} />
        </div>
      </Panel>

      <Panel n={4} en="Effective Policy" cn="当前生效策略">
        <p className="text-[13px] font-light leading-7 text-mid">{effective}</p>
        <p className="mt-2 text-[13px] font-light leading-7 text-mid">不可达回退 → <span className="font-semibold text-ink">{p.fallbackAction}</span></p>
        <div className="mt-6 flex items-center gap-3 border-t border-line pt-5">
          <Btn variant="solid" onClick={save} disabled={busy} tick>保存策略</Btn>
          {saved && <span className="text-[11px] font-semibold uppercase tracking-label text-sgreen">已保存并热更新</span>}
        </div>
      </Panel>
    </div>
  )
}
