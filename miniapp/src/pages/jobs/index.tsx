import { Button, Switch, Text, View } from '@tarojs/components'
import Taro, { useDidHide, useDidShow, useRouter } from '@tarojs/taro'
import { useEffect, useState } from 'react'

import {
  Action,
  Arrow,
  choose,
  confirm,
  navigate,
  Status,
  useAction,
  usePageData,
} from '../../components/ui'
import { get, openWorkbook, toast, write } from '../../services/api'
import type { PageData } from '../../services/api'
import type { Job, JobItem, Profile } from '../../services/types'
import { aiNotice } from '../../services/words'

const types = {
  preview: '导入预览',
  import: '导入词条',
  export: '导出词库',
  ai: 'AI 补全',
  clear: '清空数据',
}
const labels: Record<string, string> = {
  exported: '已导出',
  succeeded: '已完成',
  queued: '排队中',
  running: '处理中',
  partial: '部分完成',
  failed: '失败',
  new: '新增',
  duplicate: '重复',
  deleted: '已删除',
  invalid: '异常',
  created: '新增',
  updated: '更新',
  restored: '已恢复',
  skipped: '跳过',
  completed: '补全成功',
  cache_hits: '缓存命中',
  quota_exhausted: '额度不足',
  cancelled: '已取消',
}
const active = (job: Job) => ['queued', 'running'].includes(job.state)
const label = (key: string) => labels[key] || key
function TaskLink({ job }: { job: Job }) {
  return (
    <Button className="line" onClick={() => navigate('jobs', job.id)}>
      <Text>
        {types[job.kind]} #{job.id}
      </Text>
      <View className="row">
        <Text className="muted">{label(job.state)}</Text>
        <Arrow />
      </View>
    </Button>
  )
}

export default function Jobs() {
  const { id } = useRouter().params
  const { busy, run } = useAction()
  const [visible, setVisible] = useState(true)
  const [ai, setAi] = useState(false)
  const [update, setUpdate] = useState(false)
  const [restore, setRestore] = useState<Record<number, 'keep' | 'reset'>>({})
  const [missing, setMissing] = useState<Record<number, boolean>>({})
  const [filter, setFilter] = useState('')
  useDidShow(() => setVisible(true))
  useDidHide(() => setVisible(false))
  const rows = (cursor?: string) =>
    get<PageData<JobItem>>('/jobs/' + id + '/items', {
      cursor,
      limit: 50,
      state: filter === 'failed' ? 'failed' : undefined,
      category: filter === 'failed' ? undefined : filter,
    })
  const { data, error, refresh, setData } = usePageData(async () => {
    if (!id) return { list: await get<PageData<Job>>('/jobs') }
    const job = await get<Job>('/jobs/' + id)
    const profile = await get<Profile>('/me')
    const items =
      active(job) || (job.kind === 'ai' && !profile.ai.enabled) ? undefined : await rows()
    return { job, items, profile }
  })
  const job = data?.job
  const polling = job ? active(job) : data?.list?.items.some(active)
  useEffect(() => {
    if (!polling || !visible) return
    const timer = setTimeout(() => void refresh(), 2000)
    return () => clearTimeout(timer)
  }, [data, visible])
  useEffect(() => {
    if (data) void refresh()
  }, [filter])

  async function upload() {
    let file
    try {
      file = (await Taro.chooseMessageFile({ count: 1, type: 'file', extension: ['xlsx'] }))
        .tempFiles[0]
    } catch (e) {
      if (String((e as { errMsg?: string }).errMsg).includes('cancel')) return
      throw new Error('无法选择文件，请从微信聊天中选择 .xlsx 文件')
    }
    if (file.size > 5 * 1024 * 1024) return toast('文件超过 5 MiB，请拆分后导入')
    const task = await write<Job>('/imports/preview', undefined, { file: file.path })
    await navigate('jobs', task.id)
  }
  async function restoreRow({ row, needs_ai }: JobItem) {
    const choice = await choose(['跳过', '保留原进度', '重新学习'], '第 ' + row + ' 行')
    if (choice < 0) return
    const actions = { ...restore }
    if (!choice) delete actions[row]
    else actions[row] = choice === 1 ? 'keep' : 'reset'
    setRestore(actions)
    setMissing({ ...missing, [row]: !!needs_ai })
  }
  async function importWords() {
    if (!job) return
    const restore_rows = Object.entries(restore).map(([row, progress_action]) => ({
      row: Number(row),
      progress_action,
    }))
    if (
      !(await confirm(
        '确认导入？',
        (update ? '重复词用非空字段更新' : '跳过重复词') +
          '，恢复 ' +
          restore_rows.length +
          ' 行，跳过异常行。' +
          (ai ? '导入后将继续 AI 补全。' : ''),
        '确认导入',
      ))
    )
      return
    const task = await write<Job>('/imports/confirm', {
      preview_id: id,
      duplicate_policy: update ? 'update_nonempty' : 'skip',
      restore_rows,
      ai_fill: ai,
    })
    await navigate('jobs', task.id, true)
  }
  if (!data) return <Status error={error} retry={refresh} />
  const { list, items, profile } = data
  if (list)
    return (
      <View className="screen stack">
        <View className="heading">用 Excel 添加单词</View>
        <View className="muted">
          按七列模板填写，只填英文也可导入。每个文件最多 5 MiB、5,000 行，先预览再确认。
        </View>
        <Action busy={busy} onClick={() => run(upload)}>
          从微信聊天选择 .xlsx
        </Action>
        <Action variant="outline" onClick={() => run(() => openWorkbook('/imports/template'))}>
          下载空白模板
        </Action>
        <View className="line">
          <View className="grow">
            <View className="bold">导出整个词库</View>
            <View className="muted">包含备注和待补全项，不含答题记录</View>
          </View>
          <Action
            variant="link"
            onClick={() =>
              run(async () => {
                const task = await write<Job>('/exports')
                await navigate('jobs', task.id)
              })
            }
          >
            导出
          </Action>
        </View>
        <View className="spread">
          <Text className="heading">最近任务</Text>
          <Action variant="text" onClick={refresh}>
            刷新
          </Action>
        </View>
        {!list.items.length && <View className="wash center muted">暂时没有任务</View>}
        {list.items.map((j) => (
          <TaskLink job={j} key={j.id} />
        ))}
        {list.next_cursor && (
          <Action
            variant="text"
            onClick={() =>
              run(async () => {
                const next = await get<PageData<Job>>('/jobs', {
                  cursor: list.next_cursor || undefined,
                })
                setData({ ...data, list: { ...next, items: [...list.items, ...next.items] } })
              })
            }
          >
            更多任务
          </Action>
        )}
      </View>
    )
  if (!job || !profile) return null
  const aiCount =
    (job.estimated_ai_words || 0) +
    (update ? job.estimated_ai_updates || 0 : 0) +
    Object.keys(restore).filter((key) => missing[Number(key)]).length
  const expired =
    job.kind === 'preview' && job.expires_at && Date.parse(job.expires_at) <= Date.now()
  const canImport =
    !expired && job.kind === 'preview' && job.state === 'succeeded' && !job.children?.length
  return (
    <View className="screen stack">
      <View className="spread">
        <Text className="title">{types[job.kind]}</Text>
        <Text className="tag">{label(job.state)}</Text>
      </View>
      <View className="actions">
        {Object.entries(job.counts).map(([key, n]) => (
          <Text className="tag" key={key}>
            {label(key)} {n}
          </Text>
        ))}
      </View>
      {active(job) && <View className="muted">可先返回，任务将在后台继续。</View>}
      {job.message && <View className="notice">{job.message}</View>}
      {expired && <View className="notice">预览已过期，请重新上传文件。</View>}
      {job.ai_skipped_reason && <View className="notice">AI 权限已改变，保留基础导入。</View>}
      {job.children?.map((j) => (
        <TaskLink key={j.id} job={j} />
      ))}
      {job.files?.map((file) => (
        <Action
          key={file.ordinal}
          variant="outline"
          onClick={() => run(() => openWorkbook('/jobs/' + id + '/files/' + file.ordinal))}
        >
          打开 {file.filename}
        </Action>
      ))}
      {job.kind === 'export' && job.state === 'succeeded' && !job.files?.length && (
        <View className="notice">文件已过期，请重新导出。</View>
      )}
      {canImport && (
        <>
          <View className="line">
            <Text>重复词用非空字段更新</Text>
            <Switch color="#177641" checked={update} onChange={(e) => setUpdate(e.detail.value)} />
          </View>
          <Text className="muted">
            已删除的词默认跳过，可逐行选择是否恢复。已选 {Object.keys(restore).length} 行。
          </Text>
          {profile.ai.enabled && (
            <>
              <View className="line">
                <Text>导入后 AI 补全</Text>
                <Switch color="#177641" checked={ai} onChange={(e) => setAi(e.detail.value)} />
              </View>
              <Text className="muted">{aiNotice(aiCount, profile.ai.remaining)}</Text>
            </>
          )}
          <Action busy={busy} onClick={() => run(importWords)}>
            确认导入
          </Action>
        </>
      )}
      {items && job.kind !== 'export' && (
        <>
          <View className="spread">
            <Text className="heading">逐行结果</Text>
            <Action
              variant="link"
              onClick={() =>
                run(async () => {
                  const keys =
                    job.kind === 'preview'
                      ? ['', 'new', 'duplicate', 'deleted', 'invalid']
                      : ['', 'failed']
                  const i = await choose(keys.map((k) => (k ? label(k) : '全部')))
                  if (i >= 0) setFilter(keys[i])
                })
              }
            >
              {filter ? label(filter) : '全部'} ▾
            </Action>
          </View>
          {items.items.map((row) => (
            <View key={row.ordinal} className="line">
              <View className="grow block">
                <View className="bold wrap">
                  {row.row}　{row.spelling || '未填英文'}
                </View>
                <View className="muted">
                  {label(row.category || row.state)} {row.reason} {row.cache_hit ? '缓存命中' : ''}
                </View>
                {row.candidate && (
                  <View className="notice">
                    AI 生成，请核对　{row.candidate.senses.map((s) => s.zh).join('、')}
                  </View>
                )}
              </View>
              {canImport && row.category === 'deleted' && (
                <Action variant="text" onClick={() => restoreRow(row)}>
                  {restore[row.row] === 'keep'
                    ? '保留进度'
                    : restore[row.row] === 'reset'
                      ? '重新学习'
                      : '跳过'}{' '}
                  ▾
                </Action>
              )}
              {row.word_id && job.kind === 'ai' && (
                <Action variant="text" onClick={() => navigate('word', row.word_id)}>
                  编辑
                </Action>
              )}
            </View>
          ))}
          {items.next_cursor && (
            <Action
              variant="text"
              onClick={() =>
                run(async () => {
                  const next = await rows(items.next_cursor || undefined)
                  setData({ ...data, items: { ...next, items: [...items.items, ...next.items] } })
                })
              }
            >
              更多结果
            </Action>
          )}
        </>
      )}
      {(items?.items.some((r) => r.retryable) || job.error_code === 'WORKER_ERROR') && (
        <Action
          variant="outline"
          busy={busy}
          onClick={() =>
            run(async () => {
              if (
                job.kind === 'ai' &&
                !(await confirm(
                  '重试未完成项？',
                  aiNotice(job.counts.failed, profile.ai.remaining),
                  '重试',
                ))
              )
                return
              await write('/jobs/' + id + '/retry', {})
              await refresh()
            })
          }
        >
          重试可恢复的失败项
        </Action>
      )}
      <Action variant="text" onClick={refresh}>
        刷新进度
      </Action>
    </View>
  )
}
