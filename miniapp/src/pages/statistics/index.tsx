import { Button, Picker, Text, View } from '@tarojs/components'
import { useState } from 'react'

import {
  Action,
  duration,
  navigate,
  percent,
  Status,
  useAction,
  usePageData,
} from '../../components/ui'
import { get } from '../../services/api'
import type { PageData } from '../../services/api'
import { results, statuses } from '../../services/types'
import type { Result } from '../../services/types'
import './index.css'

interface Overview {
  distribution: Record<keyof typeof statuses, number>
  today_new: number
  today_review: number
  today_active_seconds: number
  active_seconds: number
  mistake_count: number
  streak_days: number
}
interface TrendRow extends Record<Result, number> {
  date: string
  new: number
  review: number
  independent_rate: number | null
  active_seconds: number
}
interface Trend {
  items: TrendRow[]
  independent_rate: number | null
}
interface Calendar {
  items: { date: string; studied: boolean }[]
}
interface RecordWord {
  word_id: string
  spelling: string
  deleted: boolean
}
interface Day extends PageData<
  RecordWord & { kind: 'answer' | 'view'; answer?: string; result?: Result; round_no?: number }
> {
  active_seconds: number
}
interface Mistake extends RecordWord {
  primary_failures: number
  wrong: number
  unknown: number
  wrong_spellings: string[]
  last_wrong_on: string
  clean_days: number
}
const calendar = (month: string) => get<Calendar>('/statistics/calendar', { month })
const trend = (days: number) => get<Trend>('/statistics/trend', { days })
const mistakes = (scope: string, cursor?: string) =>
  get<PageData<Mistake>>('/statistics/mistakes', { scope, cursor })

function WordLink({ word }: { word: RecordWord }) {
  return word.deleted ? (
    <Text className="muted wrap">{word.spelling}（已删除）</Text>
  ) : (
    <Button className="green wrap" onClick={() => navigate('word', word.word_id)}>
      {word.spelling}
    </Button>
  )
}
export default function Statistics() {
  const [days, setDays] = useState(7)
  const [month, setMonth] = useState('')
  const [scope, setScope] = useState('current')
  const [detail, setDetail] = useState<{ date: string; day: Day }>()
  const { run } = useAction()
  const { data, error, refresh, setData } = usePageData(async () => {
    const [overview, series, errors] = await Promise.all([
      get<Overview>('/statistics/overview'),
      trend(days),
      mistakes(scope),
    ])
    const selected = month || series.items[series.items.length - 1].date.slice(0, 7)
    setMonth(selected)
    const cal = await calendar(selected)
    if (detail) await showDate(detail.date)
    return { overview, series, cal, errors }
  })
  async function showDate(date: string, cursor?: string) {
    const day = await get<Day>('/statistics/day', { date, cursor })
    setDetail({
      date,
      day: cursor && detail ? { ...day, items: [...detail.day.items, ...day.items] } : day,
    })
  }
  if (!data) return <Status error={error} retry={refresh} />
  const { overview: o, series, cal, errors } = data
  const peak = Math.max(1, ...series.items.map((t) => t.new + t.review))
  const offset = new Date(month + '-01T00:00:00Z').getUTCDay()
  const active = series.items.find((t) => t.date === detail?.date)
  return (
    <View className="screen stack">
      <View className="spread">
        <Text className="title">今天学了多少</Text>
        <Text className="tag">连续 {o.streak_days} 天</Text>
      </View>
      <View className="wash spread">
        <View>
          <View className="green big">{o.today_new}</View>
          <Text className="muted">新学</Text>
        </View>
        <View>
          <View className="big">{o.today_review}</View>
          <Text className="muted">复习</Text>
        </View>
        <View>
          <View className="heading">{duration(o.today_active_seconds)}</View>
          <Text className="muted">活跃时长</Text>
        </View>
      </View>
      <View className="spread">
        <Text className="heading">词库分布</Text>
        <Text className="muted">累计 {duration(o.active_seconds)}</Text>
      </View>
      <View className="spread">
        {(Object.keys(statuses) as (keyof typeof statuses)[]).map((key) => (
          <View className="center" key={key}>
            <View className="heading">{o.distribution[key]}</View>
            <Text className="muted small">{statuses[key]}</Text>
          </View>
        ))}
      </View>
      <View className="line">
        <Text className="heading">学习趋势</Text>
        <View className="tabstrip">
          {[7, 30].map((n) => (
            <Button
              key={n}
              className={days === n ? 'selected' : ''}
              onClick={() =>
                run(async () => {
                  const value = await trend(n)
                  setDays(n)
                  setData({ ...data, series: value })
                })
              }
            >
              {n} 天
            </Button>
          ))}
        </View>
      </View>
      <View className="spread muted">
        <Text>首次独立正确率 {percent(series.independent_rate)}</Text>
        <Text>
          <Text className="green">● 新学</Text>　<Text className="review-key">● 复习</Text>
        </Text>
      </View>
      <View className="chart">
        {series.items.map((t) => (
          <View key={t.date} className="column" onClick={() => run(() => showDate(t.date))}>
            <View className="bar">
              <View className="review-fill" style={{ height: (t.review / peak) * 100 + '%' }} />
              <View className="new-fill" style={{ height: (t.new / peak) * 100 + '%' }} />
            </View>
            {days === 7 && <Text className="small">{Number(t.date.slice(-2))}</Text>}
          </View>
        ))}
      </View>
      {days === 30 && (
        <View className="spread muted">
          <Text>{series.items[0].date}</Text>
          <Text>{series.items[29].date}</Text>
        </View>
      )}
      <View className="spread">
        <Text className="heading">学习日历</Text>
        <Picker
          mode="date"
          fields="month"
          value={month}
          onChange={(e) =>
            run(async () => {
              const selected = e.detail.value
              const value = await calendar(selected)
              setMonth(selected)
              setDetail(undefined)
              setData({ ...data, cal: value })
            })
          }
        >
          <View className="btn text">{month} ▾</View>
        </Picker>
      </View>
      <View className="calendar">
        {'日一二三四五六'.split('').map((d) => (
          <Text className="muted small" key={d}>
            {d}
          </Text>
        ))}
        {Array.from({ length: offset }, (_, i) => (
          <View key={i} />
        ))}
        {cal.items.map((d) => (
          <Button
            key={d.date}
            className={
              (d.studied ? 'studied ' : '') + (detail?.date === d.date ? 'day-active' : '')
            }
            onClick={() => run(() => showDate(d.date))}
          >
            {Number(d.date.slice(-2))}
            {d.studied ? '•' : ''}
          </Button>
        ))}
      </View>
      {detail && (
        <View className="wash">
          <View className="spread bold">
            <Text>{detail.date}</Text>
            <Text>{duration(detail.day.active_seconds)}</Text>
          </View>
          {active && (
            <View className="muted">
              新学 {active.new} · 复习 {active.review} · 独立正确率{' '}
              {percent(active.independent_rate)}
            </View>
          )}
          {!detail.day.items.length && <View className="muted">当天没有学习记录</View>}
          {detail.day.items.map((row, i) => (
            <View className="line" key={i}>
              <View className="grow">
                <WordLink word={row} />
              </View>
              <View className="grow muted wrap">
                {row.result ? (row.round_no ? '再练 · ' : '') + results[row.result] : '浏览'}{' '}
                {row.answer}
              </View>
            </View>
          ))}
          {detail.day.next_cursor && (
            <Action
              variant="text"
              onClick={() => run(() => showDate(detail.date, detail.day.next_cursor || undefined))}
            >
              更多记录
            </Action>
          )}
        </View>
      )}
      <View className="tabstrip">
        {['current', 'history'].map((k) => (
          <Button
            key={k}
            className={scope === k ? 'selected' : ''}
            onClick={() =>
              run(async () => {
                const value = await mistakes(k)
                setScope(k)
                setData({ ...data, errors: value })
              })
            }
          >
            {k === 'current' ? '当前错词 ' + o.mistake_count : '历史高频错词'}
          </Button>
        ))}
      </View>
      {!errors.items.length && <View className="wash muted center">暂无错词记录</View>}
      {errors.items.map((row) => (
        <View className="line" key={row.word_id}>
          <View className="grow">
            <WordLink word={row} />
            <View className="muted wrap">
              {row.last_wrong_on} · 错误 {row.wrong} 次 · 不会 {row.unknown} 次
            </View>
            <View className="red wrap">{row.wrong_spellings.join('、')}</View>
          </View>
          <Text className="tag">
            {scope === 'current'
              ? '已连续答对 ' + row.clean_days + ' 天'
              : '首答失误 ' + row.primary_failures + ' 次'}
          </Text>
        </View>
      ))}
      {errors.next_cursor && (
        <Action
          variant="text"
          onClick={() =>
            run(async () => {
              const next = await mistakes(scope, errors.next_cursor || undefined)
              setData({ ...data, errors: { ...next, items: [...errors.items, ...next.items] } })
            })
          }
        >
          更多错词
        </Action>
      )}
    </View>
  )
}
