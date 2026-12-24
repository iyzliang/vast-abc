import { Button, Input, Textarea, Text, View } from '@tarojs/components'
import Taro, { useRouter } from '@tarojs/taro'
import { useEffect, useRef, useState } from 'react'

import {
  Action,
  choose,
  confirm,
  navigate,
  Status,
  useAction,
  usePageData,
} from '../../components/ui'
import { ApiError, get, toast, write } from '../../services/api'
import type { PageData } from '../../services/api'
import { results, statuses } from '../../services/types'
import type { Entry, Profile, Result, Word } from '../../services/types'
import { aiNotice, deleteWords, mergeCandidate, missingFields, preview } from '../../services/words'

interface Attempt {
  id: string
  business_on: string
  spelling: string
  answer: string | null
  result: Result
  level_before: number
  level_after: number
  round_no: number
}
const blank: Entry = {
  spelling: '',
  ipa: '',
  senses: [{ pos: '', zh: '' }],
  note: '',
  example_en: '',
  example_zh: '',
}
const normalize = (s: string) =>
  s
    .trim()
    .replace(/\s+/g, ' ')
    .replace(/[‘’＇]/g, "'")
    .toLowerCase()
const aiLabels: Record<string, string> = {
  ipa: '音标',
  senses: '释义',
  example_en: '英文例句',
  example_zh: '例句翻译',
}
const fields = { note: '个人备注或谐音', example_en: '英文例句', example_zh: '例句翻译' } as const

function progressChoice(title: string) {
  return choose(['保留原进度', '重新学习'], title)
}
export default function WordPage() {
  const { id } = useRouter().params
  const [draft, setDraft] = useState<Entry>(blank)
  const [history, setHistory] = useState<PageData<Attempt>>()
  const [candidate, setCandidate] = useState('')
  const [remaining, setRemaining] = useState(0)
  const generation = useRef(0)
  const original = useRef<Word>()
  const generated = useRef<{ before: Entry; after: Entry }>()
  const ai = useAction()
  const { busy, run } = useAction()
  const { data, error, refresh } = usePageData(async () => {
    const [profile, word, attempts] = await Promise.all([
      get<Profile>('/me'),
      id ? get<Word>('/words/' + id) : undefined,
      id ? get<PageData<Attempt>>('/words/' + id + '/attempts') : undefined,
    ])
    setRemaining(profile.ai.remaining)
    setHistory(attempts)
    if (word && !original.current) {
      original.current = word
      Taro.setNavigationBarTitle({ title: '单词详情' })
      const { spelling, ipa, senses, note, example_en, example_zh } = word
      setDraft({
        spelling,
        ipa,
        senses: senses.length ? senses : blank.senses,
        note,
        example_en,
        example_zh,
      })
    }
    return { profile, word: original.current }
  })
  useEffect(
    () => () => {
      generation.current++
    },
    [],
  )
  if (!data) return <Status error={error} retry={refresh} />
  const { word, profile } = data
  const missing = missingFields(draft)
  function change(field: keyof Entry, value: string) {
    if (field === 'spelling') {
      generation.current++
      setCandidate('')
      const snapshot = generated.current
      generated.current = undefined
      if (snapshot) {
        const { before, after } = snapshot
        setDraft((prev) => ({
          ...prev,
          spelling: value,
          ipa: prev.ipa === after.ipa ? before.ipa : prev.ipa,
          senses: prev.senses === after.senses ? before.senses : prev.senses,
          example_en: prev.example_en === after.example_en ? before.example_en : prev.example_en,
          example_zh: prev.example_zh === after.example_zh ? before.example_zh : prev.example_zh,
        }))
        return
      }
    }
    setDraft((prev) => ({ ...prev, [field]: value }))
  }
  async function generate() {
    if (
      !(await confirm(
        '补全' + missing.join('、') + '？',
        aiNotice(1, remaining) + ' 结果可能有误，核对后再保存。',
        '生成候选',
      ))
    )
      return
    const version = ++generation.current
    const result = await preview(
      draft.spelling.trim().replace(/\s+/g, ' '),
      () => version !== generation.current,
    )
    if (result && version === generation.current) {
      setCandidate(result.id)
      setDraft((prev) => {
        const after = mergeCandidate(prev, result.candidate)
        generated.current = { before: prev, after }
        return after
      })
      if (!result.cache) setRemaining((n) => Math.max(0, n - 1))
    }
  }
  async function save() {
    const spelling = draft.spelling.trim()
    if (!spelling) return toast('请填写英文')
    if (draft.senses.some((s) => s.pos?.trim() && !s.zh.trim()))
      return toast('请为已填写的词性补充释义')
    let action
    if (word && normalize(word.spelling) !== normalize(spelling)) {
      const option = await progressChoice('拼写已改变，如何处理原进度？')
      if (option < 0) return
      action = option === 0 ? 'keep' : 'reset'
    }
    const payload = {
      ...draft,
      spelling,
      senses: draft.senses.filter((s) => s.zh.trim()),
      candidate_job_id: candidate || undefined,
    }
    try {
      if (word)
        await write(
          '/words/' + id,
          { ...payload, version: word.version, progress_action: action },
          { method: 'PUT' },
        )
      else await write('/words', payload)
      await Taro.navigateBack()
      toast('已保存')
    } catch (e) {
      if (!(e instanceof ApiError)) throw e
      if (e.code === 'AI_NOT_ALLOWED' || e.code === 'ITEM_STALE') {
        setCandidate('')
        toast('候选已失效，请核对内容后手动保存')
        return
      }
      if (e.code === 'VERSION_CONFLICT') {
        if (await confirm('单词已更新', '重新加载将放弃本页未保存的修改。', '重新加载')) {
          original.current = undefined
          generated.current = undefined
          setCandidate('')
          await refresh()
        }
        return
      }
      const duplicate = e.details
      if (!duplicate?.id) throw e
      if (e.code === 'WORD_EXISTS') {
        if (await confirm('词库已存在', '打开原词条编辑？', '去编辑'))
          await navigate('word', duplicate.id, true)
        return
      }
      if (e.code === 'WORD_DELETED') {
        const option = await progressChoice(
          '该词曾被删除' +
            (duplicate.level !== undefined ? ' · Lv.' + duplicate.level : '') +
            '，恢复原词条？',
        )
        if (option < 0) return
        await write('/words/' + duplicate.id + '/restore', {
          version: duplicate.version,
          progress_action: option === 0 ? 'keep' : 'reset',
        })
        await navigate('word', duplicate.id, true)
        return
      }
      throw e
    }
  }
  return (
    <View className="screen stack">
      {word && (
        <View className="wash">
          <View className="spread">
            <Text className="bold green">
              {statuses[word.status]} · Lv.{word.level}
            </Text>
            <Text className="muted">考查 {word.attempt_count} 次</Text>
          </View>
          <View className="muted">下次复习 {word.due_on || '待安排'}</View>
          {!!word.wrong_spellings?.length && (
            <View className="red wrap">曾写成 {word.wrong_spellings.join('、')}</View>
          )}
        </View>
      )}
      <View className="bold">
        英文 <Text className="muted">必填</Text>
      </View>
      <Input
        className="field"
        maxlength={-1}
        placeholder="输入单词或短语"
        value={draft.spelling}
        onInput={(e) => change('spelling', e.detail.value)}
      />
      {profile.ai.enabled && (
        <View>
          <Action
            variant="outline"
            busy={ai.busy}
            disabled={!draft.spelling.trim() || !missing.length}
            onClick={() => ai.run(generate)}
          >
            AI 自动补全 · 剩余 {remaining} 次
          </Action>
          <View className="muted">
            {ai.busy ? '正在生成，仍可手动填写' : '仅补充缺失内容，保存后入库'}
          </View>
        </View>
      )}
      {(candidate || !!word?.ai_fields?.length) && (
        <View className="notice">
          部分内容由 AI 生成，请核对
          {word?.ai_fields?.length
            ? '（' + word.ai_fields.map((k) => aiLabels[k] || k).join('、') + '）'
            : ''}
        </View>
      )}
      <Input
        className="field"
        maxlength={-1}
        placeholder="音标（选填）"
        value={draft.ipa || ''}
        onInput={(e) => change('ipa', e.detail.value)}
      />
      <View className="spread">
        <Text className="bold">中文释义</Text>
        <Action
          variant="text"
          onClick={() => setDraft({ ...draft, senses: [...draft.senses, { pos: '', zh: '' }] })}
        >
          ＋ 添加义项
        </Action>
      </View>
      {draft.senses.map((sense, i) => (
        <View className="row" key={i}>
          <Input
            className="field"
            style={{ width: '23%' }}
            value={sense.pos || ''}
            placeholder="词性"
            onInput={(e) =>
              setDraft({
                ...draft,
                senses: draft.senses.map((s, n) => (i === n ? { ...s, pos: e.detail.value } : s)),
              })
            }
          />
          <Input
            className="field grow"
            maxlength={-1}
            value={sense.zh}
            placeholder="中文释义"
            onInput={(e) =>
              setDraft({
                ...draft,
                senses: draft.senses.map((s, n) => (i === n ? { ...s, zh: e.detail.value } : s)),
              })
            }
          />
          <Button
            className="red"
            style={{ minWidth: '44px' }}
            ariaLabel="删除义项"
            onClick={() =>
              setDraft({
                ...draft,
                senses:
                  draft.senses.length > 1 ? draft.senses.filter((_, n) => n !== i) : blank.senses,
              })
            }
          >
            −
          </Button>
        </View>
      ))}
      <View className="muted">没有中文释义的词会存入「待补全」，暂不参加练习。</View>
      {(Object.keys(fields) as (keyof typeof fields)[]).map((key) => (
        <Textarea
          key={key}
          className="field area"
          maxlength={-1}
          autoHeight
          placeholder={fields[key]}
          value={draft[key] || ''}
          onInput={(e) => change(key, e.detail.value)}
        />
      ))}
      <Action busy={busy} disabled={!draft.spelling.trim()} onClick={() => run(save)}>
        保存单词
      </Action>
      {word && (
        <Action
          variant="danger"
          onClick={() =>
            run(async () => {
              if (await deleteWords([word])) await Taro.navigateBack()
            })
          }
        >
          删除单词
        </Action>
      )}
      {history && (
        <>
          <Text className="heading">考查记录</Text>
          {!history.items.length && <Text className="muted">还没有答题记录</Text>}
          {history.items.map((item) => (
            <View key={item.id} className="line">
              <View className="grow">
                <View className="bold wrap">
                  {item.spelling} · {results[item.result]}
                </View>
                <View className="muted wrap">
                  {item.business_on} {item.round_no ? '强化' : '首答'} {item.answer}
                </View>
              </View>
              <Text className="tag">
                Lv.{item.level_before} → {item.level_after}
              </Text>
            </View>
          ))}
          {history.next_cursor && (
            <Action
              variant="text"
              onClick={() =>
                run(async () => {
                  const next = await get<PageData<Attempt>>('/words/' + id + '/attempts', {
                    cursor: history.next_cursor || undefined,
                  })
                  setHistory({ ...next, items: [...history.items, ...next.items] })
                })
              }
            >
              更多记录
            </Action>
          )}
        </>
      )}
    </View>
  )
}
