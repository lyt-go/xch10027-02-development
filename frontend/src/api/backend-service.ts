import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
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
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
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

/** 海洋数据总览看板 */
export async function loadDashboard(): Promise<any> {
  const response = await request('/api/analysis/dashboard')
  if (!response.ok) throw new Error('数据看板读取失败')
  return await response.json()
}

/** 站点地图数据 */
export async function loadStationMap(): Promise<any> {
  const response = await request('/api/analysis/station-map')
  if (!response.ok) throw new Error('站点地图读取失败')
  return await response.json()
}

/** 赤潮预警面板 */
export async function loadRedTidePanel(): Promise<any> {
  const response = await request('/api/analysis/red-tide-panel')
  if (!response.ok) throw new Error('赤潮预警数据读取失败')
  return await response.json()
}

/** 跨模块数据链路查询 */
export async function loadCrossChain(endpoint: string, param: string): Promise<any> {
  const response = await request(`/api/analysis/chain/${endpoint}?${param}`)
  if (!response.ok) throw new Error('数据链路查询失败')
  return await response.json()
}

/** 设备与校准状态 */
export async function loadEquipmentStatus(): Promise<any> {
  const response = await request('/api/analysis/equipment-status')
  if (!response.ok) throw new Error('设备状态读取失败')
  return await response.json()
}

/** 栖息地总览 */
export async function loadHabitatOverview(): Promise<any> {
  const response = await request('/api/analysis/habitat-overview')
  if (!response.ok) throw new Error('栖息地数据读取失败')
  return await response.json()
}

// ── 成对营养盐判据 · 赤潮跟进单 ──────────────────────────

/** 赤潮页判据看板：同站同采样组的成对氮磷判定 + 最新跟进单 */
export async function loadCriterionGroups(station = 'st_42', line = 20): Promise<any> {
  const query = new URLSearchParams({ station, line: String(line) })
  const response = await request(`/api/nutrient-criteria/groups?${query}`)
  if (!response.ok) throw new Error('成对营养盐判据读取失败')
  return await response.json()
}

/** 录入一组氮磷化验（允许缺一项，缺项按待补件处理） */
export async function registerAssay(payload: Record<string, unknown>): Promise<ActionResult & { assessment?: any }> {
  const response = await request('/api/nutrient-criteria/assays', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return await response.json()
}

/** 实验室更正化验浓度（保留更正历史） */
export async function correctAssay(
  assayId: number,
  payload: { field?: string; value?: unknown; nitrate?: unknown; phosphate?: unknown; reason?: string },
): Promise<ActionResult & { assessment?: any }> {
  const response = await request(`/api/nutrient-criteria/assays/${assayId}/correct`, {
    method: 'POST',
    body: JSON.stringify({ operator: '实验室', ...payload }),
  })
  return await response.json()
}

/** 提交赤潮跟进申请（原跟进；服务端冻结原判据快照） */
export async function createFollowup(payload: {
  station: string
  group: string
  line?: number
  applicant?: string
  remark?: string
}): Promise<{ ok: boolean; message: string; ticket?: any }> {
  const response = await request('/api/red-tide-followups', {
    method: 'POST',
    body: JSON.stringify({ line: 20, applicant: '预警员', ...payload }),
  })
  return await response.json()
}

/** 赤潮跟进单清单 */
export async function listFollowups(params: Record<string, string> = {}): Promise<{ items: any[]; total: number }> {
  const query = new URLSearchParams(params).toString()
  const response = await request(`/api/red-tide-followups${query ? `?${query}` : ''}`)
  if (!response.ok) throw new Error('赤潮跟进单读取失败')
  return await response.json()
}

/** 跟进单流转动作：受理/驳回/补全/执行复查/复查失败/重试复查 */
export async function followupAction(
  ticketId: number,
  action: string,
  extra: Record<string, string> = {},
): Promise<{ ok: boolean; message: string; ticket?: any; detail?: string }> {
  const response = await request(`/api/red-tide-followups/${ticketId}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, operator: '值班员', ...extra }),
  })
  return await response.json()
}

/** 赤潮上报入口引用跟进单办理上报 */
export async function reportFromFollowup(
  ticketId: number,
  values: Record<string, string>,
): Promise<{ ok: boolean; message: string; ticket?: any; red_tide?: any; reference_check?: any; detail?: string }> {
  const response = await request(`/api/red-tide-followups/${ticketId}/report`, {
    method: 'POST',
    body: JSON.stringify({ 记录人: '预警员', ...values }),
  })
  return await response.json()
}