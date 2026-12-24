import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'

export const PLATFORM = { youtube: 'YouTube Shorts', tiktok: 'TikTok', instagram: 'Instagram Reels', facebook: 'Facebook Reels', export: 'Ready-to-post folder', twitch: 'Twitch', kick: 'Kick', file: 'Your file',
  twitch_clip: 'Twitch clip', vimeo: 'Vimeo', x: 'X', linkedin: 'LinkedIn', loom: 'Loom', rumble: 'Rumble', streamyard: 'StreamYard' }
export const STATUS = { review: 'Ready for review', approved: 'Approved', rejected: 'Rejected', rendering: 'Rendering', draft: 'Draft', published: 'Published', failed_qc: 'Failed checks', error: 'Error',
  needs_footage: 'Needs footage', ready: 'Ready to clip', processing: 'Processing', processed: 'Clipped', live: 'Live now', discovered: 'Found', scheduled: 'Scheduled', publishing: 'Publishing', failed: 'Failed', unknown: 'Check platform', cancelled: 'Stopped' }
export const date = t => t ? new Date(typeof t === 'number' ? t * 1000 : t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : ''
export const num = n => n == null ? '–' : Intl.NumberFormat(undefined, { notation: n > 9999 ? 'compact' : 'standard', maximumFractionDigits: 1 }).format(n)
export const mins = s => s == null ? '–' : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round(s % 3600 / 60)} min` : s >= 90 ? `${Math.round(s / 60)} min` : `${Math.round(s)} s`
export const safe = u => /^https?:/.test(u || '') ? u : undefined

export async function api(path, method = 'GET', body) {
  const r = await fetch('/api/' + path, { method, headers: body && !(body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}, body: body instanceof FormData ? body : body && JSON.stringify(body) })
  const d = await r.json().catch(() => ({}))
  if (r.status === 401 && path !== 'login') dispatchEvent(new Event('signed-out'))
  if (!r.ok) throw Object.assign(Error(typeof d.detail === 'string' ? d.detail : 'Something in the form is not valid'), { status: r.status, data: d })
  return d
}
export function useApi(path, every = 5000) {
  const [d, set] = useState(null)
  const load = useCallback(() => api(path).then(set).catch(() => {}), [path])
  useEffect(() => {
    load()
    const t = setInterval(() => document.hidden || load(), every), back = () => document.hidden || load()      // no polling while the phone is locked
    document.addEventListener('visibilitychange', back)
    return () => { clearInterval(t); document.removeEventListener('visibilitychange', back) }
  }, [load, every])
  return [d, load]
}
export const Tone = ({ s }) => <span className={'tag ' + ({ error: 'badc', failed: 'badc', failed_qc: 'badc', unknown: 'warn', approved: 'good', published: 'good', pass: 'good', warn: 'warn', fail: 'badc' }[s] || 'dim')}>
  {{ pass: '✓ Checks passed', warn: '! Passed with notes', fail: '✕ Failed checks' }[s] || STATUS[s] || s}</span>


// A table that turns into cards on a phone: every cell learns its column name
export function Table({ children }) {
  const ref = useRef()
  useLayoutEffect(() => {
    const names = [...ref.current.querySelectorAll('thead th')].map(t => t.textContent)
    if (names.length) ref.current.querySelectorAll('tbody tr').forEach(r => [...r.children].forEach((c, i) => names[i] ? c.dataset.l = names[i] : delete c.dataset.l))
  })
  return <table ref={ref}>{children}</table>
}

const wait = ms => new Promise(r => setTimeout(r, ms))
export async function jobDone(id) {
  for (;;) {
    const j = await api('jobs').then(l => l.find(x => x.id === id)).catch(e => { if (e.status === 401) throw e; return { status: 'queued' } })
    if (!j || j.status === 'done') return
    if (j.status === 'failed' || j.status === 'cancelled') throw Error(j.error || 'Stopped')
    await wait(1500)
  }
}

// Sends a file in pieces and carries on after a lost connection or a locked screen, also after the page was closed
export async function sendFile(file, meta, onPart) {
  const key = `up:${file.name}:${file.size}:${file.lastModified}:${meta.video_id || ''}`, SIZE = 8 << 20
  let id = localStorage.getItem(key), at = 0, lock
  if (id) at = await api('uploads/' + id).then(d => d.offset).catch(() => { id = null; return 0 })
  if (!id) { id = (await api('uploads', 'POST', { ...meta, name: file.name, size: file.size })).id; localStorage.setItem(key, id) }
  const awake = () => navigator.wakeLock?.request('screen').then(l => { lock = l }).catch(() => {})
  await awake()
  try {
    for (let fails = 0; at < file.size;) {
      onPart(at / file.size)
      try {
        const r = await fetch(`/api/uploads/${id}?offset=${at}`, { method: 'PUT', body: file.slice(at, at + SIZE) }), d = await r.json().catch(() => ({}))
        if (r.status === 409 && d.offset != null) at = d.offset
        else if (r.ok) at = d.offset
        else if (r.status === 401) { dispatchEvent(new Event('signed-out')); throw Object.assign(Error('Sign in and choose the file again to continue the upload'), { stop: true }) }
        else if (r.status === 404) { localStorage.removeItem(key); throw Object.assign(Error('The upload expired. Choose the file again'), { stop: true }) }
        else throw Error(d.detail || 'The upload was interrupted')
        fails = 0
      } catch (e) {
        if (e.stop || ++fails > 20) throw e
        await wait(Math.min(15000, 1000 * fails))
        if (lock?.released) await awake()
      }
    }
    onPart(1)
    const { job } = await api(`uploads/${id}/finish`, 'POST')
    localStorage.removeItem(key)
    return job
  } finally { lock?.release().catch(() => {}) }
}

const IOS = /iP(hone|ad|od)/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
// iPhone: the share sheet offers "Save Video". It only opens straight from a tap, so the file is fetched first.
export function Save({ id, v, act }) {
  const [part, setPart] = useState(null), [file, setFile] = useState(null), href = `/api/clips/${id}/video?download=true`
  if (!IOS || !navigator.canShare) return <a className="btn" href={href} download={`clip_${id}.mp4`}>Download</a>
  const fetchIt = async () => {
    setPart(0)
    const r = await fetch(`/api/clips/${id}/video?v=${v}`)
    if (!r.ok) throw Error('The video could not be loaded')
    const total = +r.headers.get('Content-Length'), rd = r.body.getReader(), bits = []
    for (let got = 0; ;) { const { done, value } = await rd.read(); if (done) break; bits.push(value); got += value.length; if (total) setPart(got / total) }
    setFile(new File(bits, `clip_${id}.mp4`, { type: 'video/mp4' })); setPart(null)
  }
  if (file) return <button className="main" onClick={() => navigator.share({ files: [file] }).catch(e => { if (e.name !== 'AbortError') location.href = href })}>Save video</button>
  return <button disabled={part != null} onClick={() => act(() => fetchIt().catch(e => { setPart(null); throw e }), 'Ready. Tap “Save video”.')}>{part == null ? 'Download' : `${Math.round(part * 100)}%`}</button>
}
