import { Button, Image, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import { useEffect } from 'react'

import meadow from '../../assets/meadow.png'
import mistakes from '../../assets/mistakes.png'
import quiz from '../../assets/quiz.png'
import settings from '../../assets/settings.png'
import study from '../../assets/study.png'
import { Action, Arrow, Meter, navigate, Status, useAction, usePageData } from '../../components/ui'
import { account, allowLogin, clearKey, get } from '../../services/api'
import type { Job, Plan, Session } from '../../services/types'
import { freePractice, library, pendingSync, start, sync } from '../../state/session'
import './index.css'

const modes = {
  plan: '今日计划',
  study: '自由学习',
  quiz: '自由考试',
  mistakes: '错词强化',
  retry: '薄弱词再练',
}
const kinds = {
  pending: '待首考',
  new: '新词学习',
  review: '到期复习',
  overflow: '额外复习',
  resume: '继续练习',
}
const actions = [
  { mode: 'study', title: '学一学', icon: study },
  { mode: 'quiz', title: '考一考', icon: quiz },
  { mode: 'mistakes', title: '错词强化', icon: mistakes },
] as const

export default function Home() {
  const { busy, run } = useAction()
  const { data, error, refresh } = usePageData(async () => {
    await account()
    const clearing = Taro.getStorageSync<string>(clearKey)
    if (clearing) {
      const task = await get<Job>('/jobs/' + clearing)
      if (task.state !== 'succeeded') return { clearing: true } as const
      Taro.removeStorageSync(clearKey)
    }
    const plan = await get<Plan>('/plans/today')
    const active = plan.active_session_id
      ? await get<Session>('/sessions/' + plan.active_session_id)
      : undefined
    return { plan, active, pending: pendingSync() }
  })
  useEffect(() => {
    if (!data?.clearing) return
    const timer = setTimeout(() => void refresh(), 2000)
    return () => clearTimeout(timer)
  }, [data])
  if (data?.clearing)
    return (
      <View className="screen center stack">
        <Image src={meadow} mode="widthFix" className="landscape" />
        <View className="heading">正在清空学习数据</View>
        <Text className="muted">清理完成后会自动刷新首页。</Text>
      </View>
    )
  if (!data)
    return (
      <Status
        error={error}
        retry={() => {
          allowLogin()
          void refresh()
        }}
        label={error.includes('注销') ? '重新登录' : '重试登录'}
      />
    )
  const { plan: p, active, pending } = data
  const done = p.new.done + p.review.done
  const total = p.new.target + p.review.target
  const empty = !p.word_count || !p.eligible_count
  const label = pending.count
    ? '继续同步'
    : active
      ? '继续学习'
      : !p.word_count
        ? '新增单词'
        : !p.eligible_count
          ? '去补充释义'
          : p.next_kind === 'overflow'
            ? '继续复习'
            : p.next_kind
              ? '开始学习'
              : '今日已完成'
  function go() {
    if (pending.count)
      return run(async () => {
        try {
          await sync()
          await navigate('session', pending.id)
        } finally {
          void refresh()
        }
      })
    if (active) return navigate('session', active.id)
    if (!p.word_count) return navigate('word')
    if (!p.eligible_count) return library('incomplete')
    return run(() => start({ mode: 'plan', scope: p.next_kind === 'overflow' ? 'review' : 'all' }))
  }
  const progress =
    active?.phase === 'study' ? active.cards?.filter((c) => c.viewed).length : active?.primary_done
  return (
    <View className="screen stack">
      <View className="spread">
        <View className="row">
          <Text className="title">今日计划</Text>
          <Text className="muted">{p.business_on.slice(5).replace('-', ' / ')}</Text>
        </View>
        <Button className="settings-icon" ariaLabel="打开设置" onClick={() => navigate('settings')}>
          <Image src={settings} />
        </Button>
      </View>
      <View className="panel hero">
        <Image src={meadow} mode="widthFix" className="landscape" />
        <View className="hero-body stack">
          {empty ? (
            <View className="center">
              <View className="heading">{p.word_count ? '给单词加上释义' : '记下第一个单词'}</View>
              <View className="muted">
                {p.word_count ? '补充中文释义后就能开始练习' : '存下遇到的生词，随时练习拼写'}
              </View>
            </View>
          ) : (
            <>
              <View className="spread">
                <View className="heading">
                  {total ? '已完成 ' + done + ' / ' + total : '今天暂无新任务'}
                </View>
                {total > 0 && (
                  <Text className="green bold">{Math.round((done / total) * 100)}%</Text>
                )}
              </View>
              {total > 0 && <Meter done={done} total={total} />}
              <View className="spread muted">
                <Text>
                  新学 {p.new.done} / {p.new.target}
                </Text>
                <Text>
                  到期复习 {p.review.done} / {p.review.target}
                </Text>
              </View>
              {p.pending_count > 0 && (
                <View className="notice">另有 {p.pending_count} 个词待首次考试</View>
              )}
            </>
          )}
          {pending.count > 0 ? (
            <View className="notice">本机有 {pending.count} 条记录待同步</View>
          ) : active ? (
            <View className="muted center">
              {modes[active.mode]} · {progress} / {active.primary_total}
            </View>
          ) : (
            p.next_kind && (
              <View className="muted center">
                下一组 · {kinds[p.next_kind]} {p.next_count} 个
              </View>
            )
          )}
          {empty || p.next_kind || active || pending.count ? (
            <Action onClick={go} busy={busy}>
              {label}
            </Action>
          ) : (
            <View className="wash center green bold">✓ 今日已完成</View>
          )}
          {empty ? (
            <Action variant="outline" onClick={() => navigate('jobs')}>
              导入 Excel
            </Action>
          ) : (
            <View className="pair">
              <Action
                variant="outline"
                onClick={() => run(() => start({ mode: 'plan', scope: 'new' }))}
              >
                仅学新词
              </Action>
              <Action
                variant="outline"
                onClick={() => run(() => start({ mode: 'plan', scope: 'review' }))}
              >
                仅复习
              </Action>
            </View>
          )}
        </View>
      </View>
      {p.deferred_word_ids.length > 0 && (
        <Button className="notice" onClick={() => navigate('word', p.deferred_word_ids[0])}>
          {p.deferred_word_ids.length} 个词的释义需区分，去修改
        </Button>
      )}
      {!empty && (
        <>
          <View className="heading">自由练习</View>
          <View className="row">
            {actions.map(({ mode, title, icon }) => (
              <Button
                key={mode}
                className={'practice ' + mode}
                onClick={() =>
                  run(() =>
                    freePractice(mode, mode === 'mistakes' ? p.mistake_count : p.eligible_count),
                  )
                }
              >
                <Image src={icon} />
                {title}
              </Button>
            ))}
          </View>
          {p.mistake_count > 0 && (
            <Button className="spread muted" onClick={() => library('mistake')}>
              <Text>错词本 · {p.mistake_count} 个</Text>
              <Arrow />
            </Button>
          )}
        </>
      )}
    </View>
  )
}
