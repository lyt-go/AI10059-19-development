/** 批注复核子系统接口封装；角色经 X-Role 传递（reviewer / agent）。 */
import { request } from '@/api/client'
import type { AstNode, RuleVersion } from './markup'

export type { AstNode }
export type Role = 'reviewer' | 'agent'

async function send<T>(path: string, method: string, body?: unknown, role: Role = 'reviewer'): Promise<T> {
  const resp = await request(path, {
    method,
    headers: { 'Content-Type': 'application/json', 'X-Role': role },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const payload = await resp.json()
  if (!resp.ok) {
    const detail = typeof payload.detail === 'object' && payload.detail !== null
      ? (payload.detail as { message?: string }).message ?? '校验未通过'
      : String(payload.detail ?? resp.status)
    throw new Error(detail)
  }
  return payload as T
}

export const annotationApi = {
  checklist: (role: Role = 'reviewer') =>
    send<{ items: ChecklistRow[]; total: number }>('/api/annotation/checklist', 'GET', undefined, role),
  create: (title: string, sourceText: string) =>
    send<{ id: number }>('/api/annotation/annotations', 'POST', { title, source_text: sourceText }),
  detail: (id: number, role: Role = 'reviewer') =>
    send<AnnotationDetail>(`/api/annotation/annotations/${id}`, 'GET', undefined, role),
  save: (id: number, markup: string, expectedRevision: number | null) =>
    send<SaveResult>(`/api/annotation/annotations/${id}/save`, 'POST', { markup, expected_revision: expectedRevision }),
  preview: (id: number, markup: string, rule: 'v1' | 'v2', previewKey: string) =>
    send<SaveResult>(`/api/annotation/annotations/${id}/preview`, 'POST', { markup, rule, preview_key: previewKey }),
  publish: (id: number, versionNo: number, expectedRevision: number | null) =>
    send(`/api/annotation/annotations/${id}/publish`, 'POST', { version_no: versionNo, expected_revision: expectedRevision }),
  withdraw: (id: number, versionNo: number, segmentTexts: string[], expectedRevision: number | null) =>
    send(`/api/annotation/annotations/${id}/withdraw`, 'POST', {
      version_no: versionNo, segment_texts: segmentTexts, expected_revision: expectedRevision,
    }),
  deliver: (id: number, body: DeliverBody) =>
    send(`/api/annotation/annotations/${id}/deliver`, 'POST', body),
  evidence: (id: number, deliveryId: number) =>
    send(`/api/annotation/annotations/${id}/deliveries/${deliveryId}/evidence`, 'POST'),
  offlineUse: (id: number, body: Record<string, unknown>) =>
    send(`/api/annotation/annotations/${id}/offline-uses`, 'POST', body),
  trainingHandover: (id: number, versionNo: number, seatId: string) =>
    send(`/api/annotation/annotations/${id}/training-handover`, 'POST', { version_no: versionNo, seat_id: seatId }),
  replay: (id: number, markup: string, rule: 'v1' | 'v2') =>
    send<{ parse: ParseResult; persisted_as_annotation: boolean }>(
      `/api/annotation/annotations/${id}/replay`, 'POST', { markup, rule }),
  reconnect: (id: number, body: Record<string, unknown>) =>
    send(`/api/annotation/annotations/${id}/reconnect`, 'POST', body),
  reconnectReport: (id: number) =>
    send<ReconnectReport>(`/api/annotation/annotations/${id}/reconnect-report`, 'GET'),
  realInput: (text: string, asAnnotation = false) =>
    send<{ ok: boolean }>('/api/annotation/real-input', 'POST', { text, as_annotation: asAnnotation }),
}

export interface ChecklistRow {
  id: number
  title: string
  status: string
  revision: number
  published_version: number | null
  public_version: number | null
  version_count: number
  withdrawn: number
  deliveries: number
  pending_evidence_stores: string[]
}

export interface VersionRow {
  version_no: number
  source_markup: string
  ast: AstNode[]
  plain_text: string
  canonical: string
  rule: 'v1' | 'v2'
  origin: 'saved' | 'preview'
  preview_key: string | null
  previewed: number
  status: string
  created_by: string
  created_at: string
  withdrawn_segments?: string[]
}

export interface DeliveryRow {
  id: number
  version_no: number
  store_id: string
  device_id: string | null
  rule: string
  markup: string
  ast: AstNode[]
  evidence_status: 'shown' | 'evidence_received'
  delivered_at: string
  evidence_at: string | null
}

export interface AnnotationDetail {
  annotation: {
    id: number
    title: string
    source_text: string
    status: string
    published_version: number | null
    public_version: number | null
    current_revision: number
  }
  versions: VersionRow[]
  deliveries: DeliveryRow[]
  offline_uses: Array<Record<string, unknown>>
  training_handovers: Array<Record<string, unknown>>
  withdrawn_segments: Array<{ version_no: number; segment_text: string }>
  events: Array<{ id: number; action: string; actor: string; role: string; detail: string; created_at: string }>
  stores: Array<{ store_id: string; name: string }>
}

export interface SaveResult {
  version_no: number
  origin: string
  parse: ParseResult
}

export interface ParseResult {
  ok: boolean
  rule: string
  ast: AstNode[]
  text: string
  canonical: string
  errors: string[]
}

export interface DeliverBody {
  version_no: number
  store_id: string
  device_id?: string
  markup: string
  rule: 'v1' | 'v2'
  evidence: boolean
}

export interface ReconnectReport {
  annotation_id: number
  consultations_to_review: Array<{
    consultation_id: string
    seat_id: string
    store_id: string | null
    segment_text: string
    closed: boolean
    owner: string
    action: string
  }>
  delivery_evidence: Record<string, string>
  stores_without_evidence: string[]
  public_version: number | null
  status: string
}
