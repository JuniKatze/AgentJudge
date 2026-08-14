import { Fragment, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import Btn from '../../components/Btn'
import Icon from '../../components/Icon'
import PageHeader from '../../components/PageHeader'
import QueryError from '../../components/QueryError'
import {
  createModelProvider,
  deleteModelProvider,
  fetchProviderModels,
  listModelProviders,
  testModelProvider,
  updateModelProvider,
} from '../../lib/api'
import type { ProviderView as ModelProvider } from '../../lib/api-generated'
import { useDialogFocus } from '../../lib/dialog'
import { toast } from '../../lib/toast-store'

// 常见服务快捷填充（只填地址与格式，密钥仍需自己填写）。
const PRESETS: Array<{ label: string; apiFormat: Form['apiFormat']; baseUrl: string }> = [
  { label: 'DeepSeek', apiFormat: 'openai', baseUrl: 'https://api.deepseek.com' },
  { label: 'OpenAI', apiFormat: 'openai', baseUrl: 'https://api.openai.com/v1' },
  { label: 'Anthropic', apiFormat: 'anthropic', baseUrl: 'https://api.anthropic.com' },
  { label: 'Moonshot', apiFormat: 'openai', baseUrl: 'https://api.moonshot.cn/v1' },
  { label: 'Ollama 本地', apiFormat: 'openai', baseUrl: 'http://localhost:11434/v1' },
]

interface Form {
  name: string
  apiFormat: 'openai' | 'anthropic'
  baseUrl: string
  apiKey: string
}

const emptyForm: Form = { name: '', apiFormat: 'openai', baseUrl: '', apiKey: '' }

export default function ModelProviders() {
  const queryClient = useQueryClient()
  const { data, isError, refetch } = useQuery({
    queryKey: ['model-providers'],
    queryFn: listModelProviders,
    staleTime: 30_000,
  })
  const providers = data?.providers || []

  const [modal, setModal] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editingVersion, setEditingVersion] = useState<number | null>(null)
  const [editConfigured, setEditConfigured] = useState(false)
  const [form, setForm] = useState<Form>(emptyForm)
  const [formError, setFormError] = useState('')
  const [saving, setSaving] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<ModelProvider | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [testing, setTesting] = useState<Record<string, boolean>>({})
  const [fetching, setFetching] = useState<Record<string, boolean>>({})
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const modalRef = useRef<HTMLDivElement>(null)
  const deleteRef = useRef<HTMLDivElement>(null)
  useDialogFocus(modalRef, modal, () => setModal(false), saving)
  useDialogFocus(deleteRef, Boolean(deleteTarget), () => setDeleteTarget(null), deleting)

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['model-providers'] })

  const openAdd = () => {
    setEditingId(null)
    setEditingVersion(null)
    setEditConfigured(false)
    setForm(emptyForm)
    setFormError('')
    setModal(true)
  }

  const openEdit = (provider: ModelProvider) => {
    setEditingId(provider.id)
    setEditingVersion(provider.version)
    setEditConfigured(provider.credential_configured)
    setForm({
      name: provider.name,
      apiFormat: provider.api_format,
      baseUrl: provider.base_url,
      apiKey: '',
    })
    setFormError('')
    setModal(true)
  }

  const save = async () => {
    setFormError('')
    setSaving(true)
    try {
      if (editingId) {
        await updateModelProvider(editingId, {
          version: editingVersion ?? 1,
          name: form.name,
          apiFormat: form.apiFormat,
          baseUrl: form.baseUrl,
          apiKey: form.apiKey || undefined,
        })
        toast(`模型服务「${form.name}」已更新`, 'ok')
      } else {
        await createModelProvider(form)
        toast(`模型服务「${form.name}」已创建`, 'ok')
      }
      setModal(false)
      await invalidate()
    } catch (error) {
      setFormError(error instanceof Error ? error.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const toggleEnabled = async (provider: ModelProvider) => {
    try {
      await updateModelProvider(provider.id, {
        version: provider.version,
        enabled: !provider.enabled,
      })
      await invalidate()
    } catch (error) {
      toast(error instanceof Error ? error.message : '操作失败', 'error')
    }
  }

  const runTest = async (provider: ModelProvider) => {
    setTesting((current) => ({ ...current, [provider.id]: true }))
    try {
      const result = await testModelProvider(provider.id)
      if (result.ok) toast(`「${provider.name}」连接正常`, 'ok')
      else toast(`「${provider.name}」连接失败：${result.error || ''}`, 'error')
    } catch (error) {
      toast(`「${provider.name}」连接失败：${error instanceof Error ? error.message : ''}`, 'error')
    } finally {
      setTesting((current) => ({ ...current, [provider.id]: false }))
    }
  }

  const refreshModels = async (provider: ModelProvider) => {
    setFetching((current) => ({ ...current, [provider.id]: true }))
    try {
      const result = await fetchProviderModels(provider.id)
      if (result.ok) toast(`已拉取 ${result.models?.length || 0} 个模型`, 'ok')
      else toast(`模型拉取失败：${result.error || ''}`, 'error')
      await invalidate()
    } catch (error) {
      toast(`模型拉取失败：${error instanceof Error ? error.message : ''}`, 'error')
    } finally {
      setFetching((current) => ({ ...current, [provider.id]: false }))
    }
  }

  const remove = async (provider: ModelProvider) => {
    setDeleting(true)
    try {
      await deleteModelProvider(provider.id)
      toast(`模型服务「${provider.name}」已删除`, 'ok')
      setDeleteTarget(null)
      await invalidate()
    } catch (error) {
      toast(error instanceof Error ? error.message : '删除失败', 'error')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <div className="min-h-full p-6 md:p-8" data-testid="page-model-providers">
      <PageHeader title="模型服务">
        维护 LLM 服务地址、API 密钥与可用模型集合；Watcher 与主机组可从中选择模型。
      </PageHeader>
      {isError && <QueryError message="模型服务加载失败，当前列表不代表真实配置。" retry={() => void refetch()} />}

      {/* Toolbar */}
      <div className="mb-3 flex min-h-9 flex-wrap items-center gap-2">
        <button
          onClick={openAdd}
          className="ml-auto flex h-10 items-center gap-1.5 rounded-md bg-primary px-4 text-sm font-medium text-root transition-all duration-200 hover:bg-primary-hover"
        >
          <Icon name="plus" size={14} />
          新增模型服务
        </button>
      </div>

      {/* Table */}
      <div className="overflow-x-auto rounded-md border border-border bg-surface-1">
        <table className="w-full min-w-[820px] text-xs">
          <thead>
            <tr className="border-b border-border bg-surface-2">
              <th className="px-3 py-2.5 text-left font-medium text-text-secondary">名称</th>
              <th className="px-3 py-2.5 text-left font-medium text-text-secondary">格式</th>
              <th className="px-3 py-2.5 text-left font-medium text-text-secondary">API 地址</th>
              <th className="px-3 py-2.5 text-left font-medium text-text-secondary">模型</th>
              <th className="px-3 py-2.5 text-left font-medium text-text-secondary">状态</th>
              <th className="px-3 py-2.5 text-right font-medium text-text-secondary">操作</th>
            </tr>
          </thead>
          <tbody>
            {providers.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-3 py-12 text-center">
                  <div className="mx-auto mb-2.5 flex h-10 w-10 items-center justify-center rounded-lg bg-accent-soft text-primary">
                    <Icon name="database" size={20} />
                  </div>
                  <p className="text-xs text-text-secondary">暂无模型服务，点击右上角「新增模型服务」创建</p>
                </td>
              </tr>
            ) : providers.map((provider) => (
              <Fragment key={provider.id}>
                <tr className="border-b border-border last:border-0 transition-colors hover:bg-surface-2">
                  <td className="px-3 py-2.5">
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setExpanded((current) => ({ ...current, [provider.id]: !current[provider.id] }))}
                        className="flex items-center gap-1.5 text-left"
                        aria-expanded={expanded[provider.id]}
                      >
                        <Icon name="chevron-down" size={11} className={`text-text-muted transition-transform ${expanded[provider.id] ? 'rotate-180' : ''}`} />
                        <span className="font-medium text-text">{provider.name}</span>
                      </button>
                    </div>
                  </td>
                  <td className="px-3 py-2.5">
                    <span className={`rounded px-1.5 py-0.5 text-[14px] font-semibold ${provider.api_format === 'anthropic' ? 'bg-warning-light text-signal-amber' : 'bg-primary-pale text-primary'}`}>
                      {provider.api_format === 'anthropic' ? 'Anthropic' : 'OpenAI'}
                    </span>
                  </td>
                  <td className="px-3 py-2.5 font-mono text-[14px] text-text-secondary">{provider.base_url}</td>
                  <td className="px-3 py-2.5 text-text-secondary">
                    {provider.models.length > 0 ? (
                      <button
                        type="button"
                        onClick={() => setExpanded((current) => ({ ...current, [provider.id]: !current[provider.id] }))}
                        className="text-primary hover:underline"
                      >
                        {provider.models.length} 个模型
                      </button>
                    ) : (
                      <span className="text-text-muted">未拉取</span>
                    )}
                    {provider.models_fetched_at && (
                      <span className="ml-1.5 text-[14px] text-text-muted">
                        拉取于 {provider.models_fetched_at.replace('T', ' ').slice(0, 19)}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2.5">
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        role="switch"
                        aria-checked={provider.enabled}
                        aria-label={`${provider.enabled ? '停用' : '启用'}模型服务`}
                        onClick={() => void toggleEnabled(provider)}
                        className={`relative h-5 w-9 overflow-hidden rounded-full transition-colors ${provider.enabled ? 'bg-primary' : 'bg-border-strong'}`}
                      >
                        <span
                          className={`absolute top-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-[left] duration-150 ease-in-out ${provider.enabled ? 'left-[18px]' : 'left-0.5'}`}
                        />
                      </button>
                      <span className={`text-[14px] ${provider.enabled ? 'text-signal-green' : 'text-text-muted'}`}>
                        {provider.enabled ? '已启用' : '已停用'}
                      </span>
                      {!provider.credential_configured && (
                        <span className="rounded bg-surface-2 px-1.5 py-0.5 text-[14px] text-text-muted" title="未配置密钥，仅适合本地无鉴权服务">
                          无密钥
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-2.5 text-right">
                    <div className="flex items-center justify-end gap-1.5">
                      <button
                        onClick={() => void runTest(provider)}
                        disabled={testing[provider.id]}
                        className="rounded-md border border-border px-2.5 py-1.5 text-sm font-medium text-text-secondary transition-all duration-200 hover:border-border-strong hover:text-text disabled:opacity-50"
                      >
                        {testing[provider.id] ? '测试中…' : '测试'}
                      </button>
                      <button
                        onClick={() => void refreshModels(provider)}
                        disabled={fetching[provider.id]}
                        className="rounded-md border border-border px-2.5 py-1.5 text-sm font-medium text-text-secondary transition-all duration-200 hover:border-border-strong hover:text-text disabled:opacity-50"
                      >
                        {fetching[provider.id] ? '刷新中…' : '刷新模型'}
                      </button>
                      <button
                        onClick={() => openEdit(provider)}
                        className="rounded-md border border-border px-2.5 py-1.5 text-sm font-medium text-text-secondary transition-all duration-200 hover:border-border-strong hover:text-text"
                      >
                        编辑
                      </button>
                      <button
                        onClick={() => setDeleteTarget(provider)}
                        className="rounded-md border border-danger/30 px-2.5 py-1.5 text-sm font-medium text-signal-red transition-all duration-200 hover:bg-signal-red/10"
                      >
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
                {expanded[provider.id] && (
                  <tr className="border-b border-border bg-bg-subtle last:border-0">
                    <td colSpan={6} className="px-4 py-3">
                      {provider.models.length === 0 ? (
                        <p className="text-[14px] text-text-muted">尚未拉取模型列表——点击「刷新模型」拉取。</p>
                      ) : (
                        <div className="flex flex-wrap items-center gap-1.5">
                          {provider.models.map((model) => (
                            <span key={model.id} className="rounded bg-surface-1 px-2 py-0.5 font-mono text-[14px] text-text-secondary">
                              {model.id}
                            </span>
                          ))}
                        </div>
                      )}
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>

      {/* Add/Edit Modal */}
      {modal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 glass" onClick={() => { if (!saving) setModal(false) }}>
          <div
            ref={modalRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="provider-dialog-title"
            tabIndex={-1}
            className="w-full max-w-md animate-slide-up rounded-lg border border-border bg-surface-1 p-5 shadow-xl"
            onClick={(event) => event.stopPropagation()}
          >
            <h3 id="provider-dialog-title" className="mb-4 text-base font-semibold text-text">{editingId ? '编辑模型服务' : '新增模型服务'}</h3>
            <div className="space-y-3.5">
              <label className="block text-xs font-medium text-text-secondary">
                <span className="mb-1.5 block">服务名称</span>
                <input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} className="field" placeholder="如 DeepSeek / OpenAI / 本地 Ollama" />
              </label>
              <label className="block text-xs font-medium text-text-secondary">
                <span className="mb-1.5 block">API 格式</span>
                <select value={form.apiFormat} onChange={(event) => setForm({ ...form, apiFormat: event.target.value === 'anthropic' ? 'anthropic' : 'openai' })} className="field">
                  <option value="openai">OpenAI compatible</option>
                  <option value="anthropic">Anthropic</option>
                </select>
              </label>
              <label className="block text-xs font-medium text-text-secondary">
                <span className="mb-1.5 block">API 地址（BaseURL）</span>
                <input value={form.baseUrl} onChange={(event) => setForm({ ...form, baseUrl: event.target.value })} className="field font-mono" placeholder="https://api.example.com/v1" />
              </label>
              <label className="block text-xs font-medium text-text-secondary">
                <span className="mb-1.5 block">API 密钥</span>
                <input
                  type={form.apiKey.includes('*') ? 'text' : 'password'}
                  value={form.apiKey}
                  onChange={(event) => setForm({ ...form, apiKey: event.target.value })}
                  className="field font-mono"
                  placeholder={editingId ? (editConfigured ? '已配置，留空保持不变' : '未配置密钥，输入后保存') : '留空表示本地无鉴权服务（如 Ollama）'}
                  autoComplete="new-password"
                />
              </label>
              {!editingId && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[14px] text-text-muted">快捷填充：</span>
                  {PRESETS.map((preset) => (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => setForm((current) => ({ ...current, apiFormat: preset.apiFormat, baseUrl: preset.baseUrl }))}
                      className="rounded-md border border-border px-2.5 py-1.5 text-sm text-text-secondary transition-colors hover:border-primary hover:text-primary"
                    >
                      {preset.label}
                    </button>
                  ))}
                </div>
              )}
              {formError && <p className="text-xs text-danger">{formError}</p>}
              <div className="flex items-center gap-2 pt-1">
                <Btn variant="solid" onClick={() => void save()} disabled={saving || !form.name.trim() || !form.baseUrl.trim()}>
                  {saving ? '保存中…' : editingId ? '保存修改' : '创建'}
                </Btn>
                <Btn onClick={() => setModal(false)} disabled={saving}>取消</Btn>
              </div>
            </div>
          </div>
        </div>
      )}

      {deleteTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 px-4 glass" onClick={() => { if (!deleting) setDeleteTarget(null) }}>
          <div
            ref={deleteRef}
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="delete-provider-title"
            aria-describedby="delete-provider-description"
            tabIndex={-1}
            className="w-full max-w-sm animate-slide-up rounded-lg border border-border bg-surface-1 p-5 shadow-xl"
            onClick={(event) => event.stopPropagation()}
          >
            <h3 id="delete-provider-title" className="text-sm font-semibold text-text">删除模型服务</h3>
            <p id="delete-provider-description" className="mt-2 text-xs leading-5 text-text-secondary">
              确认删除「{deleteTarget.name}」？若 Watcher 正在使用该服务，关联会被解除，删除后不可恢复。
            </p>
            <div className="mt-5 flex justify-end gap-2">
              <Btn onClick={() => setDeleteTarget(null)} disabled={deleting}>取消</Btn>
              <button type="button" autoFocus disabled={deleting} onClick={() => void remove(deleteTarget)} className="rounded-md bg-danger px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">
                {deleting ? '删除中…' : '确认删除'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
