import type { Host, ClusterStats } from './types'

const BASE = ''

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${url}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  })
  if (!res.ok) {
    const text = await res.text()
    throw new Error(`${res.status}: ${text}`)
  }
  return res.json()
}

// ── Hosts ──

export function getHosts(): Promise<Host[]> {
  return request('/hosts')
}

export function addHost(name: string, address: string, token: string): Promise<Host> {
  return request('/hosts', {
    method: 'POST',
    body: JSON.stringify({ name, address, token }),
  })
}

export function updateHost(id: string, patch: Partial<Host>): Promise<Host> {
  return request(`/hosts/${id}`, {
    method: 'PUT',
    body: JSON.stringify(patch),
  })
}

export function deleteHost(id: string): Promise<void> {
  return request(`/hosts/${id}`, { method: 'DELETE' })
}

export function connectHost(id: string): Promise<{ status: string }> {
  return request(`/hosts/${id}/connect`, { method: 'POST' })
}

export function disconnectHost(id: string): Promise<{ status: string }> {
  return request(`/hosts/${id}/disconnect`, { method: 'POST' })
}

// ── Stats ──

export function getStats(): Promise<ClusterStats> {
  return request('/api/stats')
}
