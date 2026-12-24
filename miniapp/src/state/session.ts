import Taro from '@tarojs/taro'

import { choose, confirm, navigate } from '../components/ui'
import { ApiError, get, idempotencyKey, owner, queueKey, toast, write } from '../services/api'
import type { Mode, Session } from '../services/types'

interface Pending {
  owner: string
  session: string
  key: string
  path: string
  data: Record<string, unknown> & { revision: number }
}

function entries(): Pending[] {
  return Taro.getStorageSync(queueKey) || []
}

export function pendingSync() {
  const queue = entries()
  return { id: queue[0]?.session, count: queue.length }
}

async function replay() {
  const identity = await owner()
  let updated: Session | undefined
  // 每次读取最新队列，允许在等待响应时追加新的浏览事件。
  while (true) {
    const [first] = entries()
    if (!first) return updated
    if (first.owner !== identity) {
      Taro.removeStorageSync(queueKey)
      throw new ApiError('ACCOUNT_CHANGED', '账号已更改，请重新打开练习')
    }
    try {
      updated = await write<Session>('/sessions/' + first.session + '/' + first.path, first.data, {
        key: first.key,
      })
    } catch (error) {
      if (
        error instanceof ApiError &&
        [
          'SESSION_ACTIVE',
          'ALREADY_ANSWERED',
          'ITEM_STALE',
          'VERSION_CONFLICT',
          'NOT_FOUND',
          'INVALID_INPUT',
          'IDEMPOTENCY_CONFLICT',
          'SESSION_ENDED',
          'HINT_UNAVAILABLE',
          'NO_ELIGIBLE_WORDS',
        ].includes(error.code)
      ) {
        Taro.removeStorageSync(queueKey)
      }
      throw error
    }
    Taro.setStorageSync(
      queueKey,
      entries().filter((item) => item.key !== first.key),
    )
  }
}

let running: Promise<Session | undefined> | undefined
export function sync() {
  running ??= replay().finally(() => {
    running = undefined
  })
  return running
}

export async function send(
  session: Session,
  path: string,
  body: Record<string, unknown>,
  activity: unknown[] = [],
) {
  const identity = await owner()
  const queue = entries()
  const last = queue[queue.length - 1]
  if (last && last.session !== session.id) throw new Error('请先同步上一次练习')
  let revision = last ? last.data.revision + 1 : session.revision
  // 计时和答题一并写入，再按请求顺序同步。断网期间答题无需等待计时响应。
  if (activity.length) {
    queue.push({
      owner: identity,
      session: session.id,
      key: idempotencyKey(),
      path: 'events',
      data: { events: activity, revision },
    })
    revision++
  }
  queue.push({
    owner: identity,
    session: session.id,
    key: idempotencyKey(),
    path,
    data: { ...body, revision },
  })
  Taro.setStorageSync(queueKey, queue)
  return sync()
}

interface Start {
  mode: Mode
  scope?: 'new' | 'review' | 'all' | 'selected'
  count?: number
  word_ids?: string[]
  from_session_id?: string
}
export async function start(options: Start, replace = false) {
  if (pendingSync().count) {
    await sync()
  }
  const create = () => write<Session>('/sessions', { scope: 'all', ...options })
  try {
    const session = await create()
    await navigate('session', session.id, replace)
  } catch (error) {
    if (!(error instanceof ApiError)) throw error
    const id = error.details?.active_session_id
    if (error.code === 'SESSION_ACTIVE' && id) {
      const choice = await choose(['继续上次', '结束并新建'], '还有一场未结束的练习')
      if (choice === 0) await navigate('session', id, replace)
      if (choice === 1) {
        const previous = await get<Session>('/sessions/' + id)
        await send(previous, 'state', { action: 'end' })
        const session = await create()
        await navigate('session', session.id, replace)
      }
      return
    }
    if (['NO_WORDS', 'NO_TASKS', 'EMPTY_SESSION', 'NO_ELIGIBLE_WORDS'].includes(error.code)) {
      if (await confirm('暂时没有合适的单词', error.message, '去词库')) await library()
      return
    }
    throw error
  }
}

let libraryIntent: string | undefined
export function library(intent?: string) {
  libraryIntent = intent
  return Taro.switchTab({ url: '/pages/library/index' })
}
export function takeLibraryIntent() {
  const intent = libraryIntent
  libraryIntent = undefined
  return intent
}

export async function freePractice(mode: 'study' | 'quiz' | 'mistakes', available: number) {
  if (!available) {
    toast(mode === 'mistakes' ? '目前没有错词' : '请先添加有中文释义的单词')
    return
  }
  const sizes = [5, 10, 20, 50].filter((count) => count < available)
  const choices = [...sizes.map((n) => n + ' 个'), '全部 ' + available + ' 个']
  if (mode !== 'mistakes') choices.push('去词库选词')
  const i = await choose(choices, '选择练习词数')
  if (i < 0) return
  if (i > sizes.length) return library(mode)
  return start({ mode, count: sizes[i] ?? available })
}
