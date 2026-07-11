import { NavLink } from 'react-router-dom'
import { useState } from 'react'
import type { ReactNode } from 'react'

const sections = [
  {
    label: '工作区',
    items: [
      { to: '/', label: '集群总览', icon: '◉' },
      { to: '/hosts', label: '主机列表', icon: '☷' },
      { to: '/traffic', label: '实时流量', icon: '↯' },
    ],
  },
  {
    label: '安全治理',
    items: [
      { to: '/skills', label: '技能体检', icon: '⚕' },
      { to: '/audit', label: '审计追溯', icon: '◈' },
      { to: '/rules', label: '安全策略', icon: '⚙' },
    ],
  },
]

export default function Layout({ children }: { children: ReactNode }) {
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({})
  const toggle = (label: string) =>
    setCollapsed(prev => ({ ...prev, [label]: !prev[label] }))

  return (
    <div className="flex h-screen">
      {/* Sidebar — outer shell padding exactly matches OpenClaw: 14px 10px 12px */}
      <aside className="w-56 bg-card border-r border-border flex flex-col shrink-0 pt-3.5 px-2.5 pb-3">
        {/* Brand — padding 0 8px 18px */}
        <div className="flex items-center justify-between pb-[18px] px-2 min-h-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <img src="/brand-logo.jpg" alt="" className="w-8 h-8 shrink-0 rounded-lg shadow-md" />
            <div className="flex flex-col gap-0.5 min-w-0">
              <span className="text-[10px] uppercase tracking-wider text-muted font-semibold leading-none">
                集群管理
              </span>
              <span className="text-[15px] font-bold tracking-tight leading-tight truncate text-text">
                AgentJudge
              </span>
            </div>
          </div>
        </div>

        {/* New Agent — gap 10px, padding 0 8px */}
        <div className="pb-4 px-2">
          <NavLink
            to="/hosts"
            className="flex items-center justify-center gap-2 w-full h-[38px] rounded-lg
                       bg-primary/[0.09] border border-primary/25 text-primary
                       hover:bg-primary/[0.15] hover:border-primary/35 hover:-translate-y-px
                       active:translate-y-0 font-bold text-[13px] transition-all duration-150"
          >
            <span className="text-sm leading-none">＋</span>
            <span>新 Agent</span>
          </NavLink>
        </div>

        {/* Nav — flex-1, padding 0 */}
        <nav className="flex-1 overflow-y-auto">
          {sections.map(section => (
            <div key={section.label} className="mb-4 last:mb-0">
              {/* Section label — padding 0 10px, min-height 28px */}
              <button
                onClick={() => toggle(section.label)}
                className="w-full min-h-[28px] flex items-center justify-between px-2.5
                           text-muted hover:text-text hover:bg-black/[0.04]
                           rounded-lg transition-colors duration-150 cursor-pointer
                           bg-transparent border-none text-left"
              >
                <span className="text-xs font-bold uppercase tracking-wider">{section.label}</span>
                <span className={`text-[10px] transition-transform duration-150 ${collapsed[section.label] ? '' : 'rotate-90'}`}>
                  ▸
                </span>
              </button>

              {/* Items — gap 4px */}
              {!collapsed[section.label] && (
                <div className="flex flex-col gap-1 mt-1.5">
                  {section.items.map(item => (
                    <NavLink
                      key={item.to}
                      to={item.to}
                      end={item.to === '/'}
                      className={({ isActive }) =>
                        `nav-item relative flex items-center gap-2 px-2.5 py-2.5 rounded-lg
                         text-sm font-semibold transition-all duration-150 min-h-[40px]
                         border border-transparent
                         ${
                           isActive
                             ? 'text-text bg-gradient-to-b from-primary/[0.08] to-primary/[0.03] border-primary/15 shadow-[inset_0_1px_0_rgba(255,255,255,0.6),0_4px_12px_rgba(22,119,255,0.08)]'
                             : 'text-muted hover:text-text hover:bg-[#f5f5f7] hover:border-[#e0e0e4] hover:-translate-y-px'
                         }`
                      }
                    >
                      {({ isActive }) => (
                        <>
                          {isActive && (
                            <span className="absolute left-1.5 top-2.5 bottom-2.5 w-0.5 rounded-full bg-primary shadow-[0_0_10px_rgba(22,119,255,0.35)]" />
                          )}
                          <span className={`text-base leading-none shrink-0 transition-opacity duration-150 ${isActive ? 'opacity-100' : 'opacity-50'}`}>
                            {item.icon}
                          </span>
                          <span className="truncate">{item.label}</span>
                        </>
                      )}
                    </NavLink>
                  ))}
                </div>
              )}
            </div>
          ))}
        </nav>

        {/* Footer — padding 12px 0 0, border-top */}
        <div className="pt-3 border-t border-border text-[11px] text-muted leading-relaxed">
          旧前端 :5173 · 审计·体检·治理
        </div>
      </aside>

      {/* Main */}
      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-14 bg-white border-b border-border flex items-center px-6 shrink-0">
          <span className="text-sm text-muted">Agent Judge · 集群管理控制台</span>
        </header>
        <main className="flex-1 overflow-auto p-6">{children}</main>
      </div>
    </div>
  )
}
