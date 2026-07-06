import { useState } from 'react'
import { Rules } from './Rules'
import { HostConfig } from './HostConfig'

const SUB_TABS = [
  { key: 'rules', label: '规则' },
  { key: 'config', label: '主机配置' },
] as const

type SubKey = (typeof SUB_TABS)[number]['key']

export function Govern() {
  const [tab, setTab] = useState<SubKey>('rules')
  return (
    <div data-testid="page-govern">
      <div className="mb-4 flex gap-5 border-b border-line">
        {SUB_TABS.map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`relative py-2 text-[13px] font-medium tracking-wide transition-colors ${
              tab === t.key ? 'text-ink' : 'text-mid hover:text-ink'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === 'rules' && <Rules />}
      {tab === 'config' && <HostConfig />}
    </div>
  )
}
