import type {
  RuleRow as ActiveRule,
  RuleRow as BuiltinRule,
  RuleCandidateRow as RuleCandidate,
} from '../../lib/api-generated'

export type RuleRow = BuiltinRule | RuleCandidate | ActiveRule

export function pick(rule: RuleRow, key: string): unknown {
  // 生成契约带 extra=allow 索引签名，in 收窄后仍是 unknown；统一按运行时取值。
  return key in rule ? (rule as Record<string, unknown>)[key] : undefined
}
