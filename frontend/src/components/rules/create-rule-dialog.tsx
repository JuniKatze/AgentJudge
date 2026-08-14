import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AnimatePresence, motion } from 'motion/react'
import Btn from '../Btn'
import Icon from '../Icon'
import { useDialogFocus } from '../../lib/dialog'
import type { Severity } from '../../lib/types'
import type { ManualRule as ManualRuleInput } from '../../lib/api-generated'
import { actionLabel } from './constants'

const emptyRule: ManualRuleInput = {
  pattern: '',
  source_tool: '*',
  reason: '',
  group_id: '',
  action: 'deny',
  severity: 'high',
}

export function CreateRuleDialog({
  open,
  groups,
  saving,
  onClose,
  onCreate,
}: {
  open: boolean
  groups: Array<{ id: string; name: string }>
  saving: boolean
  onClose: () => void
  onCreate: (input: ManualRuleInput) => void
}) {
  const [form, setForm] = useState<ManualRuleInput>(emptyRule)
  const dialogRef = useRef<HTMLDivElement>(null)
  useDialogFocus(dialogRef, open, onClose, saving)

  useEffect(() => {
    if (!open) {
      setForm(emptyRule)
      return
    }
  }, [open])

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!form.pattern.trim() || !form.reason.trim() || !form.group_id) return
    onCreate({ ...form, source_tool: (form.source_tool || '').trim() || '*' })
  }

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-50 flex items-center justify-center bg-[#0d1b32]/35 p-4 backdrop-blur-[2px]"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onMouseDown={(event) => event.target === event.currentTarget && !saving && onClose()}
        >
          <motion.div
            ref={dialogRef}
            role="dialog"
            aria-modal="true"
            tabIndex={-1}
            aria-labelledby="create-rule-title"
            className="relative w-full max-w-2xl overflow-hidden rounded-xl border border-border-strong bg-surface-1 shadow-[0_28px_80px_rgba(20,45,84,0.22)]"
            initial={{ opacity: 0, y: 14, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.99 }}
            transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-accent to-transparent" />
            <div className="flex items-start justify-between border-b border-border px-6 py-5">
              <div>
                <div className="mb-2 flex items-center gap-2 font-mono text-[14px] font-semibold uppercase tracking-[0.22em] text-accent">
                  <span className="h-px w-6 bg-accent" /> Custom rule
                </div>
                <h2 id="create-rule-title" className="text-lg font-semibold tracking-[-0.02em] text-text">新建自定义规则</h2>
                <p className="mt-1 text-xs leading-5 text-text-secondary">保存后进入待审核阶段，不会立即影响工具调用。</p>
              </div>
              <button
                type="button"
                onClick={onClose}
                disabled={saving}
                aria-label="关闭"
                className="rounded-md p-2 text-text-muted transition-colors hover:bg-surface-2 hover:text-text disabled:opacity-40"
              >
                <Icon name="close" size={15} />
              </button>
            </div>

            <form onSubmit={submit} className="space-y-5 px-6 py-5">
              <div className="grid gap-4 sm:grid-cols-2">
                <label className="space-y-1.5 text-xs font-medium text-text-secondary">
                  <span>验证主机组 <b className="text-signal-red">*</b></span>
                  <select
                    required
                    value={form.group_id}
                    onChange={(event) => setForm({ ...form, group_id: event.target.value })}
                    className="field"
                  >
                    <option value="">请选择主机组</option>
                    {groups.map((group) => <option key={group.id} value={group.id}>{group.name}</option>)}
                  </select>
                </label>
                <label className="space-y-1.5 text-xs font-medium text-text-secondary">
                  <span>适用工具</span>
                  <input
                    value={form.source_tool}
                    maxLength={100}
                    onChange={(event) => setForm({ ...form, source_tool: event.target.value })}
                    placeholder="例如 bash；* 表示全部工具"
                    className="field font-mono"
                  />
                </label>
              </div>

              <label className="block space-y-1.5 text-xs font-medium text-text-secondary">
                <span>正则表达式 <b className="text-signal-red">*</b></span>
                <textarea
                  required
                  value={form.pattern}
                  maxLength={1000}
                  rows={4}
                  spellCheck={false}
                  onChange={(event) => setForm({ ...form, pattern: event.target.value })}
                  placeholder={String.raw`例如：curl\s+.+--data`}
                  className="field resize-y font-mono text-xs leading-5"
                />
                <span className="block font-normal text-text-muted">系统会检查表达式语法，并提示与现有规则的范围重叠。</span>
              </label>

              <label className="block space-y-1.5 text-xs font-medium text-text-secondary">
                <span>规则说明 <b className="text-signal-red">*</b></span>
                <input
                  required
                  value={form.reason}
                  maxLength={500}
                  onChange={(event) => setForm({ ...form, reason: event.target.value })}
                  placeholder="说明该模式要识别的操作和风险"
                  className="field"
                />
              </label>

              <div className="grid gap-4 sm:grid-cols-2">
                <label className="space-y-1.5 text-xs font-medium text-text-secondary">
                  <span>风险等级</span>
                  <select
                    value={form.severity}
                    onChange={(event) => setForm({ ...form, severity: event.target.value as Severity })}
                    className="field"
                  >
                    <option value="critical">严重</option>
                    <option value="high">高危</option>
                    <option value="medium">中危</option>
                    <option value="low">低危</option>
                  </select>
                </label>
                <fieldset className="space-y-1.5">
                  <legend className="text-xs font-medium text-text-secondary">生效后的处置</legend>
                  <div className="grid grid-cols-2 gap-2">
                    {(['deny', 'inspect'] as const).map((action) => (
                      <button
                        key={action}
                        type="button"
                        onClick={() => setForm({ ...form, action })}
                        className={`rounded-md border px-3 py-2.5 text-xs font-medium transition-all ${
                          form.action === action
                            ? 'border-accent bg-accent-soft text-accent shadow-[inset_0_0_0_1px_rgba(36,107,253,0.08)]'
                            : 'border-border bg-surface-1 text-text-secondary hover:border-border-strong'
                        }`}
                      >{actionLabel[action]}</button>
                    ))}
                  </div>
                </fieldset>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
                <div className="flex items-center gap-2 text-[14px] text-text-muted">
                  <Icon name="shield" size={14} className="text-accent" />
                  候选 → 影子验证 → 人工确认生效
                </div>
                <div className="flex gap-2">
                  <Btn onClick={onClose} variant="ghost" disabled={saving}>取消</Btn>
                  <button
                    type="submit"
                    disabled={saving || !form.pattern.trim() || !form.reason.trim() || !form.group_id}
                    className="inline-flex min-h-[38px] items-center justify-center gap-2 rounded-md border border-accent bg-accent px-4 py-2 text-[16px] font-medium text-white transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <Icon name={saving ? 'clock' : 'plus'} size={15} />
                    {saving ? '正在保存' : '保存为候选规则'}
                  </button>
                </div>
              </div>
            </form>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
