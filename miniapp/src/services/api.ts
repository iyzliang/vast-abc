import Taro from '@tarojs/taro'

interface Auth {
  token: string
  user_no: string
  data_version: number
}

interface Failure {
  code: string
  message: string
  details?: { id?: string; version?: number; active_session_id?: string; level?: number }
}

export interface PageData<T> {
  items: T[]
  next_cursor: string | null
  total?: number
}

export class ApiError extends Error {
  constructor(
    readonly code: string,
    message: string,
    readonly details?: Failure['details'],
  ) {
    super(message)
  }
}

let identity: Auth | undefined
let login: Promise<Auth> | undefined
// 仅在未知写入结果时短暂保留原请求键。练习另有持久队列。
const uncertain = new Map<string, string>()
const signedOut = 'vast:signed-out'
const scopeKey = 'vast:owner'
export const queueKey = 'vast:pending'
export const clearKey = 'vast:clearing'

export function forgetAccount(deactivated = false) {
  identity = undefined
  uncertain.clear()
  Taro.removeStorageSync(queueKey)
  Taro.removeStorageSync(scopeKey)
  Taro.removeStorageSync(clearKey)
  if (deactivated) Taro.setStorageSync(signedOut, true)
}

export async function recordClearing(job: { id: string; data_version: number }) {
  const auth = await account()
  auth.data_version = job.data_version
  Taro.removeStorageSync(queueKey)
  Taro.setStorageSync(scopeKey, scope(auth))
  Taro.setStorageSync(clearKey, job.id)
}

export function allowLogin() {
  Taro.removeStorageSync(signedOut)
}

export function idempotencyKey() {
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (mark) => {
    const n = Math.floor(Math.random() * 16)
    return (mark === 'x' ? n : (n & 3) | 8).toString(16)
  })
}

function unwrap<T>(status: number, data: unknown) {
  if (status >= 200 && status < 300) return data as T
  const error = data as Failure | undefined
  throw new ApiError(
    error?.code || 'HTTP_' + status,
    error?.message || '服务暂不可用，请稍后再试',
    error?.details,
  )
}

async function online<T>(action: () => Promise<T>) {
  try {
    return await action()
  } catch {
    throw new ApiError('OFFLINE', '网络连接异常，请检查网络后重试')
  }
}

function scope(auth: Auth) {
  return [API_ROOT, auth.user_no, auth.data_version].join('|')
}

async function signIn() {
  const data = DEV_LOGIN ? { identity: 'demo' } : { code: (await online(() => Taro.login())).code }
  const response = await online(() =>
    Taro.request({
      url: API_ROOT + (DEV_LOGIN ? '/auth/dev' : '/auth/wechat'),
      method: 'POST',
      data,
      timeout: 12000,
    }),
  )
  const auth = unwrap<Auth>(response.statusCode, response.data)
  if (Taro.getStorageSync(scopeKey) !== scope(auth)) forgetAccount()
  Taro.setStorageSync(scopeKey, scope(auth))
  identity = auth
  return auth
}

export async function account() {
  if (Taro.getStorageSync(signedOut))
    throw new ApiError('SIGNED_OUT', '账号已注销，重新登录会创建新账号')
  if (identity) return identity
  login ??= signIn().finally(() => {
    login = undefined
  })
  return login
}

export async function owner() {
  return scope(await account())
}

interface Options {
  method?: 'POST' | 'PUT' | 'DELETE'
  key?: string
  file?: string
  download?: boolean
}

async function request<T>(path: string, data?: unknown, options: Options = {}): Promise<T> {
  const first = await owner()
  const { method, key = idempotencyKey(), file, download } = options
  for (let attempt = 0; ; attempt++) {
    const auth = await account()
    if (scope(auth) !== first)
      throw new ApiError('ACCOUNT_CHANGED', '账号或数据已更改，请重新打开页面')
    const header = {
      Authorization: 'Bearer ' + auth.token,
      'X-Data-Version': String(auth.data_version),
      ...(method ? { 'Idempotency-Key': key } : {}),
      ...(method === 'DELETE' ? { 'X-Confirm-Action': 'deactivate' } : {}),
    }
    const url = API_ROOT + path
    try {
      if (download) {
        const res = await online(() => Taro.downloadFile({ url, header }))
        if (res.statusCode === 410) throw new ApiError('FILE_EXPIRED', '文件已过期，请重新导出')
        return unwrap<T>(res.statusCode, res.tempFilePath)
      }
      if (file) {
        const res = await online(() =>
          Taro.uploadFile({ url, header, filePath: file, name: 'file' }),
        )
        return unwrap<T>(res.statusCode, JSON.parse(res.data))
      }
      const res = await online(() =>
        Taro.request({
          url,
          header,
          method: method || 'GET',
          timeout: 12000,
          data: data === undefined ? undefined : JSON.stringify(data),
        }),
      )
      return unwrap<T>(res.statusCode, res.data)
    } catch (error) {
      if (!(error instanceof ApiError)) throw error
      if (error.code === 'DATA_VERSION_EXPIRED') forgetAccount()
      if (attempt === 0 && ['SESSION_EXPIRED', 'HTTP_401'].includes(error.code)) {
        if (identity === auth) identity = undefined
        continue
      }
      throw error
    }
  }
}

export function get<T>(
  path: string,
  query: Record<string, string | number | boolean | undefined> = {},
) {
  const params = Object.entries(query)
    .filter(([, value]) => value !== undefined && value !== '')
    .map(([k, v]) => k + '=' + encodeURIComponent(String(v)))
    .join('&')
  return request<T>(path + (params ? '?' + params : ''))
}
export async function write<T>(path: string, data?: unknown, options: Options = {}) {
  const method = options.method || 'POST'
  if (options.key) return request<T>(path, data, { method, ...options })
  const signature = JSON.stringify([await owner(), method, path, data, options.file])
  const key = uncertain.get(signature) || idempotencyKey()
  try {
    const result = await request<T>(path, data, { method, ...options, key })
    uncertain.delete(signature)
    return result
  } catch (error) {
    if (error instanceof ApiError && error.code === 'OFFLINE') uncertain.set(signature, key)
    else uncertain.delete(signature)
    throw error
  }
}

export async function openWorkbook(path: string) {
  const filePath = await request<string>(path, undefined, { download: true })
  await Taro.openDocument({ filePath, fileType: 'xlsx', showMenu: true })
}

export function reason(error: unknown) {
  return error instanceof Error ? error.message : '操作失败，请重试'
}

export function toast(title: string) {
  Taro.showToast({ title, icon: 'none', duration: 2300 })
}
