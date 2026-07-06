import type { Config } from 'tailwindcss'

// Apple 设计语言 token — 用角色名映射苹果值，旧组件自动翻转到浅色主题
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // ── 核心语义 token ──
        canvas: '#ffffff',
        surf1: '#fafafc',
        surf2: '#f5f5f7',
        surf3: '#ececef',
        line: '#e3e3e6',
        ink: '#1d1d1f',
        mid: '#6e6e73',
        low: '#86868b',

        // ── 交互色 Action Blue ──
        mblue: '#0066cc',
        accent: '#0066cc',
        'accent-focus': '#0071e3',

        // ── 功能色（安静版） ──
        sgreen: '#1e7d4f',   // 放行
        samber: '#b0670a',   // 待处理
        sred: '#c2362f',     // 拦截
        mred: '#c2362f',     // 规则芯片
        mviolet: '#5a4ad1',  // 数据流芯片

        // ── 遗留别名 → 苹果中性色（保持旧 class 可读） ──
        base: '#ffffff',
        surface: '#fafafc',
        surface2: '#f5f5f7',
        elevated: '#ffffff',
        inset: '#f5f5f7',
        hairline: '#e3e3e6',
        spotify: '#0066cc',
        'spotify-bright': '#0071e3',
        silver: '#6e6e73',
        faint: '#86868b',
        danger: '#c2362f',
        warn: '#b0670a',
        info: '#0066cc',
        violet: '#5a4ad1',
      },
      fontFamily: {
        sans: ['"Hanken Grotesk"', '"Noto Sans SC"', 'system-ui', 'sans-serif'],
        mono: ['"Geist Mono"', 'ui-monospace', 'monospace'],
      },
      // Apple 圆角语言 — 小卡片 11px，大卡片 18px，胶囊 9999px
      borderRadius: {
        DEFAULT: '11px',
        none: '0',
        sm: '8px',
        md: '11px',
        lg: '18px',
        xl: '22px',
        '2xl': '22px',
        '3xl': '28px',
        pill: '9999px',
        full: '9999px',
      },
      boxShadow: {
        card: '0 1px 2px rgba(0,0,0,0.04), 0 10px 30px rgba(0,0,0,0.06)',
        hover: '0 2px 6px rgba(0,0,0,0.06), 0 16px 40px rgba(0,0,0,0.08)',
      },
      letterSpacing: {
        eyebrow: '0.22em',
        label: '0.14em',
      },
      keyframes: {
        'fade-up': {
          '0%': { opacity: '0', transform: 'translateY(8px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        'bar-grow': {
          '0%': { transform: 'scaleX(0)' },
          '100%': { transform: 'scaleX(1)' },
        },
        'dot-pulse': {
          '0%, 100%': { opacity: '1' },
          '50%': { opacity: '0.45' },
        },
      },
      animation: {
        'fade-up': 'fade-up 0.42s cubic-bezier(0.16,1,0.3,1) both',
        'bar-grow': 'bar-grow 0.6s cubic-bezier(0.16,1,0.3,1) both',
        'dot-pulse': 'dot-pulse 2.4s ease-in-out infinite',
        reveal: 'fade-up 0.5s cubic-bezier(0.16,1,0.3,1) both',
      },
    },
  },
  plugins: [],
} satisfies Config
