import { motion } from 'motion/react'
import type { ReactNode } from 'react'

// Reveal：带延迟的淡入上浮动效，支持交错排列
// 尊重 prefers-reduced-motion：动效由 Motion 自动跳过
interface RevealProps {
  children: ReactNode
  // 延迟秒数，用于多元素交错出现
  delay?: number
  className?: string
}

export function Reveal({ children, delay = 0, className }: RevealProps) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{
        duration: 0.5,
        delay,
        ease: [0.16, 1, 0.3, 1],
      }}
      className={className}
    >
      {children}
    </motion.div>
  )
}
