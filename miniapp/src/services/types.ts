export interface Preferences {
  daily_new: number
  group_size: number
  review_limit: number | null
  new_order: 'random' | 'oldest' | 'newest'
  reinforce: boolean
  show_note: boolean
  show_example: boolean
}
export interface Profile {
  user_no: string
  preferences: Preferences
  ai: { enabled: boolean; daily_limit: number; remaining: number; used: number; reserved: number }
}
export interface Sense {
  pos: string | null
  zh: string
}
export interface Entry {
  spelling: string
  ipa: string | null
  senses: Sense[]
  note: string | null
  example_en: string | null
  example_zh: string | null
}
export const statuses = {
  incomplete: '待补全',
  unseen: '未学习',
  learned: '已学习',
  learning: '记忆中',
  mastered: '已掌握',
}
export interface Word extends Entry {
  id: string
  version: number
  status: keyof typeof statuses
  level: number
  is_mistake: boolean
  due_on: string | null
  ai_fields: string[]
  attempt_count: number
  wrong_spellings: string[]
}
export const results = {
  correct: '独立正确',
  assisted: '提示后正确',
  wrong: '拼写错误',
  unknown: '不会',
}
export type Result = keyof typeof results
export type Mode = 'plan' | 'study' | 'quiz' | 'mistakes' | 'retry'
export interface Plan {
  business_on: string
  new: { done: number; target: number }
  review: { done: number; target: number }
  word_count: number
  eligible_count: number
  mistake_count: number
  pending_count: number
  overflow_count: number
  deferred_word_ids: string[]
  active_session_id: string | null
  active_session_mode: Mode | null
  next_kind: 'resume' | 'new' | 'review' | 'pending' | 'overflow' | null
  next_count: number
  completed: boolean
}
export interface Card extends Entry {
  word_id: string
  item_id: string
  is_new: boolean
  viewed: boolean
}
export interface Question {
  item_id: string
  round_no: number
  senses: Sense[]
  letter_count: number
  mask: string
  hint_used: boolean
  hint_available: boolean
  letter?: string
}
export interface Feedback {
  item_id: string
  word_id: string
  round_no: number
  result: Result
  answer: string | null
  target: Entry
  diff: { type: 'extra' | 'missing' | 'replace'; at: number; actual?: string; expected?: string }[]
  schedule: { level_after: number; due_on: string | null }
  reinforcement_queued: boolean
}
export interface Summary extends Record<Result, number> {
  session_id: string
  viewed: number
  primary_total: number
  independent_rate: number | null
  active_seconds: number
  weak_word_ids: string[]
}
export interface Session {
  show_note: boolean
  show_example: boolean
  id: string
  revision: number
  mode: Mode
  scope: string
  state: 'active' | 'paused' | 'completed' | 'ended'
  phase: 'study' | 'question' | 'feedback' | 'summary'
  group_no: number
  kind: 'new' | 'pending' | 'review' | 'free'
  primary_done: number
  primary_total: number
  cursor_item_id: string | null
  cards?: Card[]
  question?: Question
  feedback?: Feedback
  summary?: Summary
  has_next_group: boolean
}
export interface Job {
  id: string
  kind: 'preview' | 'import' | 'export' | 'ai' | 'clear'
  state: string
  counts: Record<string, number>
  children?: Job[]
  files?: { ordinal: number; filename: string }[]
  expires_at?: string
  estimated_ai_words?: number
  estimated_ai_updates?: number
  error_code?: string
  message?: string
  ai_skipped_reason?: string
}
export interface JobItem {
  ordinal: number
  row: number
  state: string
  needs_ai?: boolean
  category?: string
  spelling: string
  reason?: string
  error_code?: string
  candidate?: Entry
  cache_hit?: boolean
  word_id?: string
  retryable: boolean
}
