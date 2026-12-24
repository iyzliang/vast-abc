import { confirm } from '../components/ui'
import { get, write } from './api'
import type { PageData } from './api'
import type { Entry, Job, JobItem, Word } from './types'

export async function deleteWords(words: Word[]) {
  if (
    !(await confirm(
      '删除 ' + words.length + ' 个单词？',
      '将从词库和待办移除，历史统计保留。重新录入时可以恢复。',
      '删除',
      true,
    ))
  )
    return false
  await write('/words/delete', {
    items: words.map(({ id, version }) => ({ id, version })),
    confirmed: true,
  })
  return true
}

export function aiNotice(count: number, remaining: number) {
  return (
    '预计补全 ' +
    count +
    ' 个词，今日剩余 ' +
    remaining +
    ' 次。只向第三方模型发送英文，公共候选可供其他授权用户复用。缓存命中不扣次数。请勿输入私密信息。'
  )
}

export function missingFields(word: Entry) {
  const missing = []
  if (!word.senses.some((s) => s.zh.trim())) missing.push('中文释义')
  else if (word.senses.some((s) => !s.pos)) missing.push('词性')
  if (!word.ipa) missing.push('音标')
  if (!word.example_en && !word.example_zh) missing.push('双语例句')
  return missing
}

export function mergeCandidate(draft: Entry, candidate: Entry): Entry {
  const current = draft.senses
  const senses = current.every((s) => !s.zh.trim() && !s.pos?.trim())
    ? candidate.senses
    : current.length === candidate.senses.length &&
        current.every((s, i) => s.zh === candidate.senses[i].zh)
      ? current.map((s, i) => ({ zh: s.zh, pos: s.pos || candidate.senses[i].pos }))
      : current
  return {
    ...draft,
    senses,
    ipa: draft.ipa || candidate.ipa,
    ...(!draft.example_en && !draft.example_zh
      ? { example_en: candidate.example_en, example_zh: candidate.example_zh }
      : {}),
  }
}

export async function preview(spelling: string, stale: () => boolean) {
  let job = await write<Job>('/ai/previews', { spelling })
  for (let i = 0; i < 60 && ['queued', 'running', 'pending'].includes(job.state); i++) {
    await new Promise((resolve) => setTimeout(resolve, 1500))
    if (stale()) return
    job = await get<Job>('/jobs/' + job.id)
  }
  const [item] = (await get<PageData<JobItem>>('/jobs/' + job.id + '/items')).items
  if (!item?.candidate)
    throw new Error(item?.reason || job.message || '暂未取得候选，请查看任务或手动填写')
  return { id: job.id, candidate: item.candidate, cache: item.cache_hit }
}
