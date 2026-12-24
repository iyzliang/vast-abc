import type { ITouchEvent } from '@tarojs/components'
import { Input, ScrollView, Swiper, SwiperItem, Text, View } from '@tarojs/components'
import { useRef, useState } from 'react'

import { results } from '../services/types'
import type { Card, Entry, Feedback, Question, Result, Session, Summary } from '../services/types'
import { start } from '../state/session'
import { Action, duration, home, navigate, percent, useAction } from './ui'

type Command = (path: string, body: Record<string, unknown>) => void
type Browse = (item: string, kind: 'view' | 'reveal') => void
interface PracticeProps {
  session: Session
  busy: boolean
  run: Command
}

function Definition({ word, session }: { word: Entry; session: Session }) {
  const [expanded, setExpanded] = useState(false)
  const note = word.note && (session.show_note || expanded)
  const example = (word.example_en || word.example_zh) && (session.show_example || expanded)
  return (
    <View className="stack wrap">
      <View className="spelling">{word.spelling}</View>
      {word.ipa && <View className="muted">{word.ipa}</View>}
      {word.senses.map(({ pos, zh }, index) => (
        <View className="heading" key={index}>
          <Text className="muted">{pos ? pos + ' ' : ''}</Text>
          {zh}
        </View>
      ))}
      {note && (
        <View className="notice">
          <Text className="bold">备注　</Text>
          {word.note}
        </View>
      )}
      {example && (
        <View className="stack wash">
          <Text>{word.example_en}</Text>
          <Text className="muted">{word.example_zh}</Text>
        </View>
      )}
      {((word.note && !note) || ((word.example_en || word.example_zh) && !example)) && (
        <Action variant="text" onClick={() => setExpanded(true)}>
          展开辅助信息
        </Action>
      )}
    </View>
  )
}

function Flashcard({
  card,
  session,
  onBrowse,
}: {
  card: Card
  session: Session
  onBrowse: Browse
}) {
  const [revealed, setRevealed] = useState(card.is_new)
  function reveal() {
    if (revealed) return
    setRevealed(true)
    onBrowse(card.item_id, 'reveal')
  }
  return (
    <ScrollView scrollY enhanced bounces={false} className="flash-scroll">
      <View className="flash-content center" onClick={reveal}>
        {revealed ? (
          <Definition word={card} session={session} />
        ) : (
          <View className="stack">
            <View className="spelling wrap">{card.spelling}</View>
            {card.ipa && <View className="muted">{card.ipa}</View>}
            <View className="green bold block">轻点查看释义</View>
          </View>
        )}
      </View>
    </ScrollView>
  )
}

export function Deck({ session, busy, run, onBrowse }: { onBrowse: Browse } & PracticeProps) {
  const cards = session.cards || []
  const initial = Math.max(
    0,
    cards.findIndex((c) => c.item_id === session.cursor_item_id),
  )
  const [index, setIndex] = useState(initial)
  const [settled, setSettled] = useState(initial)
  const last = index === cards.length - 1
  const changing = index !== settled
  const card = cards[index]
  return (
    <View className="deck stack">
      <View className="muted center">
        {session.mode === 'study' ? '自由学习' : '新词学习'} · {index + 1} / {cards.length}
      </View>
      <Swiper
        vertical
        current={index}
        duration={230}
        className="flash panel"
        onChange={(e) => setIndex(e.detail.current)}
        onAnimationFinish={(e) => {
          const next = e.detail.current
          setIndex(next)
          setSettled(next)
          if (next !== settled && cards[next]) onBrowse(cards[next].item_id, 'view')
        }}
      >
        {cards.map((c, i) => (
          <SwiperItem key={c.item_id}>
            {Math.abs(index - i) <= 1 && (
              <Flashcard card={c} session={session} onBrowse={onBrowse} />
            )}
          </SwiperItem>
        ))}
      </Swiper>
      <Text className="center muted">{last ? '本组最后一词' : '上滑看下一个单词'}</Text>
      <View className="pair">
        <Action variant="outline" disabled={!index || changing} onClick={() => setIndex(index - 1)}>
          上一词
        </Action>
        {last ? (
          <Action
            disabled={changing || !card?.viewed}
            busy={busy}
            onClick={() => run('advance', { item_id: card.item_id })}
          >
            {session.mode === 'study' ? '结束浏览' : '开始本组考试'}
          </Action>
        ) : (
          <Action disabled={changing} onClick={() => setIndex(index + 1)}>
            下一词
          </Action>
        )}
      </View>
    </View>
  )
}

export function Quiz({
  question: q,
  busy,
  run,
}: { question: Question } & Pick<PracticeProps, 'busy' | 'run'>) {
  const [answer, setAnswer] = useState('')
  function submit(unknown = false) {
    if (!busy && (unknown || answer.trim()))
      run('answers', {
        item_id: q.item_id,
        action: unknown ? 'unknown' : 'submit',
        answer: unknown ? null : answer,
      })
  }
  // 分隔符沿用题面，不占字母格。提示字母仍占原位，提交时保留输入原文。
  const letters = answer.match(/[\p{L}\p{N}]/gu) ?? []
  const groups = q.mask.match(/[_\p{L}\p{N}]+/gu) ?? []
  let position = 0
  return (
    <View className="stack center">
      <View className="panel quiz-card stack">
        {q.senses.map(({ pos, zh }, index) => (
          <View key={index} className="title wrap">
            <Text className="muted">{pos ? pos + ' ' : ''}</Text>
            {zh}
          </View>
        ))}
        <View className="muted">
          {letters.length} / {q.letter_count} 个字母
          {groups.length > 1 ? ' · ' + groups.map((s) => s.length).join(' + ') : ''}
          {letters.length > q.letter_count && (
            <Text className="red"> · 多了 {letters.length - q.letter_count} 个</Text>
          )}
        </View>
        <View className="mask">
          {Array.from(q.mask, (char, index) => {
            if (!/[_\p{L}\p{N}]/u.test(char))
              return (
                <Text key={index} className="mask-separator">
                  {char}
                </Text>
              )
            const typed = letters[position++]
            const hint = char === '_' ? '' : char
            return (
              <View key={index} className="mask-slot">
                {typed || <Text className="mask-hint">{hint}</Text>}
                {typed && hint && typed.toLowerCase() !== hint.toLowerCase() && (
                  <Text className="mask-hint mask-reminder">{hint}</Text>
                )}
              </View>
            )
          })}
        </View>
      </View>
      <Input
        className="field answer"
        value={answer}
        disabled={busy}
        onInput={(e) => setAnswer(e.detail.value)}
        placeholder="输入英文拼写"
        maxlength={500}
        cursorSpacing={150}
        confirmType="done"
        onConfirm={() => submit()}
      />
      <View className="pair">
        <Action
          variant="link"
          disabled={busy || !q.hint_available}
          onClick={() => run('hint', { item_id: q.item_id })}
        >
          {q.hint_used ? '已用提示' : '首字母提示'}
        </Action>
        <Action variant="link" disabled={busy} onClick={() => submit(true)}>
          不会
        </Action>
      </View>
      <Action busy={busy} disabled={!answer.trim()} onClick={() => submit()}>
        提交
      </Action>
    </View>
  )
}

const messages = {
  correct: '✓ 回答正确',
  assisted: '✓ 借助提示答对',
  wrong: '拼写有误',
  unknown: '再看一遍',
}
function Differences({ feedback }: { feedback: Feedback }) {
  const target = Array.from(feedback.target.spelling.trim().replace(/\s+/g, ' '))
  const cells: { expected: string; actual: string; changed: boolean }[] = []
  for (let i = 0; i <= target.length; i++) {
    const entries = feedback.diff.filter((d) => d.at === i + 1)
    for (const extra of entries.filter((d) => d.type === 'extra')) {
      cells.push({ expected: '·', actual: extra.actual || '', changed: true })
    }
    if (i === target.length) break
    const diff = entries.find((d) => d.type !== 'extra')
    cells.push({
      expected: target[i],
      actual: diff ? diff.actual || '·' : target[i],
      changed: !!diff,
    })
  }
  return (
    <View className="stack">
      <View className="muted wrap">你的拼写　{feedback.answer}</View>
      <View className="alignment">
        {cells.map((cell, i) => (
          <View className={'letter ' + (cell.changed ? 'changed' : '')} key={i}>
            <View>{cell.actual === ' ' ? '␣' : cell.actual}</View>
            <View>{cell.expected === ' ' ? '␣' : cell.expected}</View>
          </View>
        ))}
      </View>
      <View className="muted small">上行为你的拼写，下行为正确拼写。点表示缺位。</View>
    </View>
  )
}
export function FeedbackPanel({
  session,
  feedback: f,
  run,
  busy,
}: { feedback: Feedback } & PracticeProps) {
  const y = useRef(0)
  const advance = () => {
    if (!busy) run('advance', { item_id: f.item_id })
  }
  const positive = f.result === 'correct' || f.result === 'assisted'
  return (
    <View
      className="stack"
      onTouchStart={(e) => {
        y.current = (e as ITouchEvent).touches[0].pageY
      }}
      onTouchEnd={(e) => {
        if (y.current - (e as ITouchEvent).changedTouches[0].pageY > 90) advance()
      }}
    >
      <View className={'heading center ' + (positive ? 'green' : 'red')}>{messages[f.result]}</View>
      {f.result === 'wrong' && <Differences feedback={f} />}
      <View className="panel center">
        <Definition word={f.target} session={session} />
      </View>
      <View className="muted center">
        Lv.{f.schedule.level_after} · 下次复习 {f.schedule.due_on || '待安排'}
        {f.reinforcement_queued ? ' · 本组会再练' : ''}
      </View>
      <Action busy={busy} onClick={advance}>
        继续
      </Action>
      <Action variant="link" onClick={() => navigate('word', f.word_id)}>
        编辑释义
      </Action>
    </View>
  )
}

export function Report({ summary: s, session, busy, run }: { summary: Summary } & PracticeProps) {
  const retry = useAction()
  return (
    <View className="stack">
      <View className="center wash stack block">
        <Text className="heading">本次总结</Text>
        <Text className="big green">{percent(s.independent_rate)}</Text>
        <Text className="muted">首次独立正确率</Text>
      </View>
      <View className="spread">
        <Text>已浏览 {s.viewed}</Text>
        <Text>首答 {s.primary_total}</Text>
        <Text>{duration(s.active_seconds)}</Text>
      </View>
      <View>
        {(Object.keys(results) as Result[]).map((key) => (
          <View className="line" key={key}>
            <Text>{results[key]}</Text>
            <Text className="bold">{s[key]}</Text>
          </View>
        ))}
      </View>
      {session.has_next_group && (
        <Action busy={busy} onClick={() => run('state', { action: 'next_group' })}>
          下一组
        </Action>
      )}
      {!!s.weak_word_ids.length && (
        <Action
          variant="outline"
          busy={retry.busy}
          onClick={() =>
            retry.run(() => start({ mode: 'retry', from_session_id: s.session_id }, true))
          }
        >
          再练 {s.weak_word_ids.length} 个薄弱词
        </Action>
      )}
      <Action variant={session.has_next_group ? 'text' : 'main'} onClick={home}>
        完成
      </Action>
    </View>
  )
}
