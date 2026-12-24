import { Button, Image, Text, View } from '@tarojs/components'
import Taro, { useDidShow } from '@tarojs/taro'
import type { PropsWithChildren } from 'react'
import { useRef, useState } from 'react'

import meadow from '../assets/meadow.png'
import { reason, toast } from '../services/api'

export function navigate(
  page: 'settings' | 'word' | 'session' | 'jobs',
  id?: string,
  replace = false,
) {
  const url = '/pages/' + page + '/index' + (id ? '?id=' + encodeURIComponent(id) : '')
  return replace ? Taro.redirectTo({ url }) : Taro.navigateTo({ url })
}
export function home() {
  return Taro.switchTab({ url: '/pages/home/index' })
}

export function duration(seconds: number) {
  return seconds < 60 ? seconds + ' 秒' : Math.floor(seconds / 60) + ' 分 ' + (seconds % 60) + ' 秒'
}
export function percent(rate: number | null) {
  return rate === null ? '—' : Math.round(100 * rate) + '%'
}

export async function confirm(
  title: string,
  content: string,
  confirmText = '确定',
  danger = false,
) {
  return (
    await Taro.showModal({
      title,
      content,
      confirmColor: danger ? '#b3261e' : '#177641',
      confirmText,
    })
  ).confirm
}

export async function choose(itemList: string[], alertText?: string) {
  try {
    return (await Taro.showActionSheet({ itemList, alertText })).tapIndex
  } catch {
    return -1
  }
}

export function useAction() {
  const [busy, setBusy] = useState(false)
  const pending = useRef(false)
  async function run(action: () => Promise<unknown>) {
    if (pending.current) return
    pending.current = true
    setBusy(true)
    try {
      await action()
    } catch (error) {
      toast(reason(error))
    } finally {
      pending.current = false
      setBusy(false)
    }
  }
  return { busy, run }
}

export function usePageData<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T>()
  const [error, setError] = useState('')
  const latest = useRef(0)
  async function refresh() {
    const request = ++latest.current
    setError('')
    try {
      const value = await load()
      if (request === latest.current) setData(value)
    } catch (e) {
      if (request === latest.current) {
        setError(reason(e))
        setData(undefined)
      }
    }
  }
  useDidShow(() => {
    void refresh()
  })
  return { data, setData, error, refresh }
}

interface ActionProps extends PropsWithChildren {
  variant?: 'main' | 'outline' | 'text' | 'danger' | 'link'
  busy?: boolean
  disabled?: boolean
  onClick: () => unknown
}
export function Action({ variant = 'main', children, busy, disabled, onClick }: ActionProps) {
  return (
    <Button
      className={'btn ' + variant}
      hoverClass="pressed"
      hoverStayTime={90}
      disabled={disabled || busy}
      loading={busy}
      onClick={() => {
        if (!busy && !disabled) onClick()
      }}
    >
      {children}
    </Button>
  )
}

export function Status({
  error,
  retry,
  label = '重新加载',
}: {
  error: string
  retry: () => unknown
  label?: string
}) {
  return (
    <View className="screen center">
      <Image src={meadow} mode="widthFix" className="landscape" />
      {error ? (
        <View className="stack block">
          <View className="heading">{error}</View>
          <Action onClick={retry}>{label}</Action>
        </View>
      ) : (
        <View className="stack block">
          <View className="skeleton" />
          <View className="skeleton short" />
        </View>
      )}
    </View>
  )
}
export function Meter({ done, total }: { done: number; total: number }) {
  return (
    <View className="meter">
      <View
        className="meter-fill"
        style={{ width: (total ? Math.min(done / total, 1) * 100 : 0) + '%' }}
      />
    </View>
  )
}

export function Arrow() {
  return <Text className="arrow" />
}
