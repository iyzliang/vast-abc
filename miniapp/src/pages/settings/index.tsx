import { Picker, Switch, Text, View } from '@tarojs/components'
import Taro from '@tarojs/taro'
import { useState } from 'react'

import { Action, Arrow, confirm, Status, useAction, usePageData } from '../../components/ui'
import { forgetAccount, get, recordClearing, write } from '../../services/api'
import type { Job, Preferences, Profile } from '../../services/types'

const orders = { random: '随机', oldest: '录入顺序', newest: '最新优先' }
const groups = [5, 10, 15, 20]
const limits = [20, 50, 100, null]
const daily = Array.from({ length: 101 }, (_, i) => i)
const switches = {
  reinforce: '当组错词强化',
  show_note: '显示个人备注',
  show_example: '显示例句和翻译',
}
interface SelectProps<T> {
  label: string
  options: T[]
  value: T
  change: (value: T) => void
  format?: (value: T) => string
}
function Select<T>({
  label,
  options,
  value,
  change,
  format = (v) => (v == null ? '不限' : v + ' 个'),
}: SelectProps<T>) {
  return (
    <Picker
      mode="selector"
      range={options.map(format)}
      value={options.indexOf(value)}
      onChange={(e) => change(options[Number(e.detail.value)])}
    >
      <View className="line">
        <Text>{label}</Text>
        <View className="row">
          <Text className="green bold">{format(value)}</Text>
          <Arrow />
        </View>
      </View>
    </Picker>
  )
}

export default function Settings() {
  const [draft, setDraft] = useState<Preferences>()
  const { busy, run } = useAction()
  const {
    data: user,
    error,
    refresh,
  } = usePageData(async () => {
    const profile = await get<Profile>('/me')
    setDraft((current) => current || profile.preferences)
    return profile
  })
  async function remove(close: boolean) {
    const action = close ? '注销账号' : '清空学习数据'
    const scope =
      '词库、练习、统计和后台任务都将永久删除。' +
      (close ? '账号信息和 AI 权限将一并删除。' : '保留账号、偏好、权限和当天已用额度。')
    if (!(await confirm(action + '？', scope, '继续', true))) return
    if (
      !(await confirm(
        '再次确认' + action,
        '此操作无法撤销，已下载的表格不受影响。',
        close ? '确认注销' : '确认清空',
        true,
      ))
    )
      return
    if (close) {
      await write('/me', undefined, { method: 'DELETE' })
      forgetAccount(true)
    } else {
      const job = await write<Job & { data_version: number }>('/me/clear', {
        confirm: 'clear_learning_data',
      })
      await recordClearing(job)
    }
    await Taro.reLaunch({ url: '/pages/home/index' })
  }
  if (!draft || !user) return <Status error={error} retry={refresh} />
  return (
    <View className="screen stack">
      <View className="spread wash">
        <View className="grow">
          <View className="muted">用户编号</View>
          <View className="bold wrap">{user.user_no}</View>
        </View>
        <Action variant="link" onClick={() => Taro.setClipboardData({ data: user.user_no })}>
          复制
        </Action>
      </View>
      <View className="heading">每日计划</View>
      <View>
        <Select
          label="每日新词"
          value={draft.daily_new}
          options={daily}
          change={(daily_new) => setDraft({ ...draft, daily_new })}
        />
        <Select
          label="每组词数"
          value={draft.group_size}
          options={groups}
          change={(group_size) => setDraft({ ...draft, group_size })}
        />
        <Select
          label="复习上限"
          value={draft.review_limit}
          options={limits}
          change={(review_limit) => setDraft({ ...draft, review_limit })}
        />
        <Select
          label="新词顺序"
          value={draft.new_order}
          options={Object.keys(orders) as (keyof typeof orders)[]}
          format={(key) => orders[key]}
          change={(new_order) => setDraft({ ...draft, new_order })}
        />
        {(Object.keys(switches) as (keyof typeof switches)[]).map((key) => (
          <View className="line" key={key}>
            <Text>{switches[key]}</Text>
            <Switch
              checked={draft[key]}
              color="#177641"
              onChange={(e) => setDraft({ ...draft, [key]: e.detail.value })}
            />
          </View>
        ))}
      </View>
      <Text className="muted">设置从下一组开始生效。关闭强化后，答错的单词仍会进入错词本。</Text>
      <Action
        busy={busy}
        onClick={() =>
          run(async () => {
            setDraft(await write<Preferences>('/me/preferences', draft, { method: 'PUT' }))
            Taro.showToast({ title: '设置已保存' })
          })
        }
      >
        保存设置
      </Action>
      <View className="spread">
        <Text className="heading">AI 补全</Text>
        <Text className="tag">{user.ai.enabled ? '已开通' : '未开通'}</Text>
      </View>
      {user.ai.enabled && (
        <Text className="muted">
          今日剩余 {user.ai.remaining} / {user.ai.daily_limit} 次，处理中 {user.ai.reserved}{' '}
          次。缓存命中不扣次数。
        </Text>
      )}
      <View className="heading">数据管理</View>
      <Action variant="danger" onClick={() => run(() => remove(false))}>
        清空学习数据
      </Action>
      <Action variant="danger" onClick={() => run(() => remove(true))}>
        注销账号
      </Action>
    </View>
  )
}
