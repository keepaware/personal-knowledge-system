export type Kind = 'text' | 'image' | 'video' | 'other';
export type Completeness = 'complete' | 'partial' | 'unavailable';

export const kindLabels: Record<Kind, string> = {
  text: '文字',
  image: '图文',
  video: '视频',
  other: '其他',
};

export const completenessLabels: Record<Completeness, string> = {
  complete: '完整保存',
  partial: '部分保存',
  unavailable: '无法获取',
};

export const batchLabels: Record<string, string> = {
  pending: '待处理',
  running: '处理中',
  complete: '已完成',
  partial: '部分失败',
  failed: '失败',
};

export interface Album {
  id: number;
  name: string;
  note_count?: number;
  source_id?: string;
}

export interface Asset {
  sha256: string | null;
  name: string;
  mime: string;
  kind: string;
  source_url?: string;
}

export interface Version {
  id: number;
  snapshot_id?: number;
  title?: string;
  body?: string;
  author?: string;
  source_url?: string;
  created_at?: string;
}

export interface Note {
  id: number;
  title: string;
  body: string;
  author: string;
  platform: string;
  source_id?: string;
  source_url?: string;
  kind: Kind;
  status: Completeness;
  status_reason?: string;
  albums: Album[];
  albums_known: boolean;
  assets: Asset[];
  cover_asset?: Asset | null;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  versions?: Version[];
  imports?: { batch_id: number; filename?: string; created_at?: string; outcome?: string }[];
}

export interface Batch {
  id: number;
  filename: string;
  status: string;
  expected_count: number;
  imported_count: number;
  updated_count: number;
  duplicate_count: number;
  failed_count: number;
  error?: string;
  created_at: string;
  items?: { position: number; note_id?: number; outcome: string; error?: string }[];
}

export interface Stats {
  notes: number;
  albums: number;
  batches: number;
  complete: number;
  partial: number;
  unavailable: number;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  limit: number;
}

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, { cache: 'no-store', ...options });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = typeof body?.detail === 'string' ? body.detail : null;
    throw new Error(detail || `请求未完成（${response.status}）。`);
  }
  return response.json() as Promise<T>;
}

export function assetPath(asset: Asset) {
  return asset.sha256 ? `/api/assets/${encodeURIComponent(asset.sha256)}` : null;
}

export function safeUrl(value: string | undefined) {
  if (!value) return null;
  try {
    const parsed = new URL(value);
    return ['https:', 'http:'].includes(parsed.protocol) ? parsed.href : null;
  } catch {
    return null;
  }
}

export function formatDate(value?: string) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString('zh-CN', { year: 'numeric', month: 'long', day: 'numeric' });
}

export function message(error: unknown) {
  return error instanceof Error ? error.message : '操作未完成，请重试。';
}
