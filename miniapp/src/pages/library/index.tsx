import { Button, Input, ScrollView, Text, View } from '@tarojs/components'
import { useDidShow, useReachBottom } from '@tarojs/taro'
import { useEffect, useRef, useState } from 'react'

import { Action, Arrow, confirm, navigate, Status, useAction } from '../../components/ui'
import { get, reason, toast, write } from '../../services/api'
import type { PageData } from '../../services/api'
import { statuses } from '../../services/types'
import type { Job, Profile, Word } from '../../services/types'
import { aiNotice, deleteWords, missingFields } from '../../services/words'
import { start, takeLibraryIntent } from '../../state/session'
import './index.css'

const filters = { all: '全部', ...statuses, due: '今日待复习', mistake: '错词' }

export default function Library() {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState('all')
  const [page, setPage] = useState<PageData<Word>>()
  const [profile, setProfile] = useState<Profile>()
  const [selection, setSelection] = useState<Word[]>([])
  const [selecting, setSelecting] = useState(false)
  const [error, setError] = useState('')
  const [refresh, setRefresh] = useState(0)
  const { busy, run } = useAction()
  const latest = useRef(0)

  useDidShow(() => {
    const intent = takeLibraryIntent()
    if (intent) {
      const pick = intent === 'study' || intent === 'quiz'
      setSelecting(pick)
      setSelection([])
      setFilter(pick ? 'all' : intent)
      setQuery('')
    }
    setRefresh((n) => n + 1)
  })

  async function load(more = false) {
    const id = ++latest.current
    setError('')
    try {
      const [res, user] = await Promise.all([
        get<PageData<Word>>('/words', {
          q: query.trim(),
          status: filter in statuses ? filter : undefined,
          due: filter === 'due' || undefined,
          mistake: filter === 'mistake' || undefined,
          cursor: more ? (page?.next_cursor ?? undefined) : undefined,
          limit: more ? 50 : Math.min(Math.max(page?.items.length || 0, 50), 100),
        }),
        more ? profile : get<Profile>('/me'),
      ])
      if (id !== latest.current) return
      setPage(more ? { ...res, items: [...(page?.items || []), ...res.items] } : res)
      setProfile(user)
    } catch (e) {
      if (id !== latest.current) return
      if (more) toast(reason(e))
      else setError(reason(e))
    }
  }
  useEffect(() => {
    ++latest.current
    const timer = setTimeout(() => void load(), query ? 260 : 0)
    return () => clearTimeout(timer)
  }, [query, filter, refresh])
  useReachBottom(() => {
    if (page?.next_cursor) void run(() => load(true))
  })
  function reset() {
    setSelection([])
    setSelecting(false)
    void load()
  }
  async function complete() {
    const ids = selection.filter((w) => missingFields(w).length).map((w) => w.id)
    if (!ids.length) return toast('选中的词没有缺项')
    if (
      !profile?.ai.enabled ||
      !(await confirm('确认 AI 补全？', aiNotice(ids.length, profile.ai.remaining), '开始补全'))
    )
      return
    const job = await write<Job>('/ai/batches', { word_ids: ids })
    reset()
    await navigate('jobs', job.id)
  }
  if (error || !page) return <Status error={error} retry={() => load()} />
  return (
    <View className="screen stack">
      <View className="spread">
        <Text className="heading">{page.total ?? page.items.length} 个单词</Text>
        <View className="row">
          <Action variant="link" onClick={() => navigate('jobs')}>
            表格与任务
          </Action>
          <Action variant="text" onClick={() => navigate('word')}>
            ＋ 新增
          </Action>
        </View>
      </View>
      <Input
        className="field"
        placeholder="搜索英文或中文释义"
        value={query}
        onInput={(e) => setQuery(e.detail.value)}
        confirmType="search"
      />
      <ScrollView className="filters" scrollX enhanced showScrollbar={false}>
        {Object.entries(filters).map(([key, text]) => (
          <Button
            key={key}
            className={'filter ' + (filter === key ? 'selected' : '')}
            onClick={() => setFilter(key)}
          >
            {text}
          </Button>
        ))}
      </ScrollView>
      <View className="spread">
        <Text className="muted">
          {selecting ? '已选 ' + selection.length + ' 个' : '最新录入优先'}
        </Text>
        <Action
          variant="text"
          onClick={() => {
            setSelecting(!selecting)
            setSelection([])
          }}
        >
          {selecting ? '取消选择' : '批量选择'}
        </Action>
      </View>
      <View>
        {!page.items.length && (
          <View className="wash center stack">
            <View>{query || filter !== 'all' ? '没有符合条件的单词' : '词库还是空的'}</View>
            <Action variant="outline" onClick={() => navigate('word')}>
              新增单词
            </Action>
          </View>
        )}
        {page.items.map((word) => {
          const chosen = selection.some((w) => w.id === word.id)
          const first = word.senses[0]
          return (
            <View
              key={word.id}
              className="line word-row"
              hoverClass="wash"
              onClick={() => {
                if (!selecting) return navigate('word', word.id)
                setSelection(
                  chosen ? selection.filter((w) => w.id !== word.id) : [...selection, word],
                )
              }}
            >
              {selecting && (
                <Text className={'checkbox ' + (chosen ? 'checked' : '')}>{chosen ? '✓' : ''}</Text>
              )}
              <View className="grow">
                <View className="heading wrap">{word.spelling}</View>
                <View className="muted truncate">
                  {first ? [first.pos, first.zh].join(' ') : '添加中文释义后即可学习'}
                </View>
              </View>
              <Text className={'tag ' + (word.is_mistake || !first ? 'warn' : '')}>
                {word.is_mistake ? '错词 · ' : ''}
                {statuses[word.status]}
              </Text>
              {!selecting && <Arrow />}
            </View>
          )
        })}
        {page.next_cursor && (
          <Action variant="text" busy={busy} onClick={() => run(() => load(true))}>
            加载更多
          </Action>
        )}
      </View>
      {selecting && selection.length > 0 && (
        <View className="selection-bar">
          <View className="spread">
            <Text className="bold">已选 {selection.length}</Text>
            {(['study', 'quiz'] as const).map((mode) => (
              <Action
                key={mode}
                variant="text"
                onClick={() =>
                  run(() =>
                    start({ mode, scope: 'selected', word_ids: selection.map((w) => w.id) }),
                  )
                }
              >
                {mode === 'study' ? '学一学' : '考一考'}
              </Action>
            ))}
            {profile?.ai.enabled && (
              <Action variant="link" onClick={() => run(complete)}>
                AI 补全
              </Action>
            )}
            <Button
              className="red"
              onClick={() =>
                run(async () => {
                  if (await deleteWords(selection)) reset()
                })
              }
            >
              删除
            </Button>
          </View>
        </View>
      )}
    </View>
  )
}
