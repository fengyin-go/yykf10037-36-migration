import { request, fetchJson } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  extra: { applicant?: Record<string, unknown>; operator?: string } = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, ...extra }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// 跨模块协同接口

export interface EventImpactResult {
  灾害事件: string
  事件状态: string
  发生地点: string
  影响范围: string
  关联模块: Array<{
    module: string
    count: number
    entries: Array<{
      id: number
      模块: string
      标识: string
      状态: string
      待处理: boolean
      异常: boolean
    }>
  }>
  总关联记录数: number
}

export async function getEventImpact(eventId: number): Promise<EventImpactResult> {
  const response = await request(`/api/cross-module/event-impact/${eventId}`)
  if (!response.ok) throw new Error('灾害影响链查询失败')
  return await response.json()
}

export interface StockCheckResult {
  请求数量: number
  可用储量: number
  是否充足: boolean
  匹配站点: Array<{
    站点名称: string
    现存数量: number
  }>
  短缺数量: number
}

export async function checkStock(material: string, quantity: number): Promise<StockCheckResult> {
  const response = await request(`/api/cross-module/stock-check?material_name=${encodeURIComponent(material)}&quantity=${quantity}`)
  if (!response.ok) throw new Error('储量查询失败')
  return await response.json()
}
// 避难场所状态协议与名额核验

export interface ShelterProtocolStatus {
  current: string
  legacy: string
  shelters: number
  migrated: number
  verified: number
  unverified: number
  items: Array<{
    id: number
    场所名称: string
    场所状态: string
    status: string
    status_code: string | null
    协议核验状态: string
  }>
}

export interface ShelterMigrationResult {
  protocol: string
  legacy_protocol: string
  migration: string
  version: string
  shelters: number
  changed: number
  verified: number
  unverified: number
  duplicates_skipped: number
  results: Array<{
    id: number
    场所名称: string
    changed: boolean
    verified: boolean
    status: string | null
    verification: string
    status_code: string | null
    duplicate_records_skipped: number
    unresolved: string[]
    conflicts: string[]
    basis: string
  }>
}

export async function loadShelterProtocol(): Promise<ShelterProtocolStatus> {
  return await fetchJson<ShelterProtocolStatus>('/api/shelter-protocol/status')
}

export async function migrateShelters(): Promise<ShelterMigrationResult> {
  const response = await request('/api/shelter-protocol/migrate', { method: 'POST' })
  if (!response.ok) throw new Error('状态协议迁移失败')
  return await response.json()
}

export interface ShelterLedger {
  ok: boolean
  场所: EntryRow
  状态协议: {
    status_code: string | null
    protocol: string
    中文状态: string | null
    核验: string
    依据: string
    说明: string | null
    去重跳过: number
    原文: Array<{
      原文: { status: string; 场所状态: string }
      来源: string
      记录时间: string | null
      归一状态: string | null
      核验: string
      说明: string | null
    }>
  }
  床位: {
    容纳人数: number
    已入住家庭数: number
    已入住人数: number
    已占用床位数: number
    已用床位: number
    实际空床: number
    超员: boolean
  }
  有效入住家庭: Array<{ id: number; 家庭名称: string; 人数: number; 来源: string }>
}

export async function loadShelterLedger(id: number): Promise<ShelterLedger> {
  return await fetchJson<ShelterLedger>(`/api/shelter-protocol/ledger/${id}`)
}

export async function reverifyShelter(
  id: number,
  status: string,
  basis: string,
  operator: string,
): Promise<{ ok: boolean; message: string }> {
  const response = await request(`/api/shelter-protocol/reverify/${id}`, {
    method: 'POST',
    body: JSON.stringify({ status, basis, operator }),
  })
  return await response.json()
}

export async function admitFamily(payload: {
  shelter_id: number
  family_name: string
  people: number
  operator: string
  source?: string
}): Promise<{ ok: boolean; message: string; duplicate?: boolean }> {
  const response = await request('/api/shelter-protocol/admit', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}
