import { Text, View } from '@tarojs/components'
import Taro, { useDidHide, useDidShow, useRouter, useUnload } from '@tarojs/taro'
import { useEffect, useRef, useState } from 'react'

import { Deck, FeedbackPanel, Quiz, Report } from '../../components/practice'
import { Action, choose, home, Meter, navigate, Status } from '../../components/ui'
import { ApiError, get, idempotencyKey, reason, toast } from '../../services/api'
import type { Session } from '../../services/types'
import { pendingSync, send, sync } from '../../state/session'
import './index.css'

const iso = (time: number) => new Date(time).toISOString()

export default function Practice() {
  const { id } = useRouter().params
  const [session, setSession] = useState<Session>()
  const latest = useRef<Session>()
  const [error, setError] = useState('')
  const [offline, setOffline] = useState(false)
  const [busy, setBusy] = useState(false)
  const locked = useRef(false)
  const visible = useRef(false)
  const clock = useRef<{ item: string; from: number }>()
  const initialTimer = useRef<ReturnType<typeof setTimeout>>()
  const [reset, setReset] = useState(0)

  function display(value?: Session) {
    if (!value || value.id !== id) return
    latest.current = value
    setSession(value)
    setOffline(false)
    if (visible.current && value.state === 'active' && value.cursor_item_id && !clock.current) {
      clock.current = { item: value.cursor_item_id, from: Date.now() }
    }
  }

  function interval() {
    const active = clock.current
    clock.current = undefined
    if (!active) return []
    const end = Math.min(Date.now(), active.from + 60000)
    if (end <= active.from) return []
    return [
      {
        kind: 'active',
        event_id: idempotencyKey(),
        item_id: active.item,
        started_at: iso(active.from),
        ended_at: iso(end),
      },
    ]
  }

  async function recover(e: unknown) {
    if (pendingSync().count) {
      setOffline(true)
      if (!latest.current) setError('进度等待同步，请联网重试')
      return
    }
    toast(reason(e))
    try {
      display(await get<Session>('/sessions/' + id))
      setReset((n) => n + 1)
    } catch (loadError) {
      setError(reason(loadError))
    }
  }

  async function browse(item: string, kind: 'view' | 'reveal') {
    const current = latest.current
    if (!current || !visible.current || current.phase !== 'study' || locked.current) return
    const started = Date.now()
    const event = { event_id: idempotencyKey(), kind, item_id: item, started_at: iso(started) }
    const events = [...interval(), event]
    if (kind === 'reveal' && !current.cards?.find((card) => card.item_id === item)?.viewed) {
      // 初次渲染后立即点按，也要先登记实际展示的卡片。
      events.unshift({ ...event, kind: 'view', event_id: idempotencyKey() })
    }
    clock.current = { item, from: started }
    try {
      display(await send(current, 'events', { events }))
    } catch (e) {
      await recover(e)
    }
  }

  async function load() {
    if (locked.current) return
    locked.current = true
    setBusy(true)
    setError('')
    try {
      if (pendingSync().count) await sync()
      let current = await get<Session>('/sessions/' + id)
      if (current.state === 'paused')
        current = (await send(current, 'state', { action: 'resume' })) || current
      display(current)
      setReset((n) => n + 1)
      if (current.phase === 'study' && current.cursor_item_id) {
        const item = current.cursor_item_id
        clearTimeout(initialTimer.current)
        initialTimer.current = setTimeout(() => {
          if (
            latest.current?.cursor_item_id === item &&
            !latest.current.cards?.find((c) => c.item_id === item)?.viewed
          )
            void browse(item, 'view')
        }, 160)
      }
    } catch (e) {
      if (latest.current && e instanceof ApiError && e.code === 'OFFLINE') setOffline(true)
      else setError(reason(e))
    } finally {
      locked.current = false
      setBusy(false)
    }
  }
  useDidShow(() => {
    visible.current = true
    void load()
  })

  function hide() {
    visible.current = false
    clearTimeout(initialTimer.current)
    const current = latest.current
    const events = interval()
    if (current && events.length && !locked.current)
      void send(current, 'events', { events }).catch((e) => {
        if (!pendingSync().count) toast(reason(e))
      })
  }
  useDidHide(hide)
  useUnload(hide)
  useEffect(() => {
    const reconnect = ({ isConnected }: { isConnected: boolean }) => {
      if (visible.current && isConnected && pendingSync().count) void load()
    }
    Taro.onNetworkStatusChange(reconnect)
    return () => Taro.offNetworkStatusChange(reconnect)
  }, [])

  async function run(path: string, body: Record<string, unknown>) {
    const current = latest.current
    if (locked.current || offline || !current) return
    locked.current = true
    setBusy(true)
    try {
      const result = await send(current, path, body, interval())
      display(result)
      if (body.action === 'pause') await home()
      if (body.action === 'next_group' && result?.phase === 'study' && result.cursor_item_id) {
        const item = result.cursor_item_id
        initialTimer.current = setTimeout(() => void browse(item, 'view'), 160)
      }
    } catch (e) {
      await recover(e)
    } finally {
      locked.current = false
      setBusy(false)
    }
  }

  async function exit() {
    const option = await choose(['暂停并返回首页', '提前结束，查看总结'])
    if (option >= 0) await run('state', { action: option === 0 ? 'pause' : 'end' })
  }

  if (error || !session) return <Status error={error} retry={load} />
  const { phase, question, feedback, summary, primary_done: done, primary_total: total } = session
  const round = question?.round_no || feedback?.round_no
  const label =
    phase === 'study'
      ? '第 ' + session.group_no + ' 组'
      : round
        ? (done === total ? '错词回顾' : '再练') + ' ' + round + '/2'
        : '本组考试 · ' + Math.min(total, done + (question ? 1 : 0)) + '/' + total

  return (
    <View className={'screen stack ' + (phase === 'study' ? 'study-screen' : '')}>
      {phase !== 'summary' && (
        <>
          <View className="spread">
            <Action variant="text" disabled={busy || offline} onClick={exit}>
              退出
            </Action>
            <Text className="bold">{label}</Text>
            <Action variant="text" disabled={busy} onClick={() => navigate('settings')}>
              设置
            </Action>
          </View>
          <Meter done={session.cards?.filter((c) => c.viewed).length ?? done} total={total} />
        </>
      )}
      {offline && (
        <View className="notice spread">
          <Text className="grow">
            {question ? '答案或进度已暂存，联网后继续' : '进度已暂存，联网后继续'}
          </Text>
          <Action variant="link" onClick={load}>
            重试同步
          </Action>
        </View>
      )}
      {phase === 'study' && (
        <Deck
          key={session.group_no + '-' + reset}
          session={session}
          onBrowse={browse}
          busy={busy || offline}
          run={run}
        />
      )}
      {question && (
        <Quiz key={question.item_id} question={question} busy={busy || offline} run={run} />
      )}
      {feedback && (
        <FeedbackPanel
          key={feedback.item_id}
          session={session}
          feedback={feedback}
          run={run}
          busy={busy || offline}
        />
      )}
      {summary && <Report summary={summary} session={session} run={run} busy={busy || offline} />}
    </View>
  )
}
