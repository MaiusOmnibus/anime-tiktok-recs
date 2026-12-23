import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'

const PLATFORM = { youtube: 'YouTube Shorts', tiktok: 'TikTok', instagram: 'Instagram Reels', facebook: 'Facebook Reels', export: 'Ready-to-post folder', twitch: 'Twitch', kick: 'Kick', file: 'Your file' }
const STATUS = { review: 'Ready for review', approved: 'Approved', rejected: 'Rejected', rendering: 'Rendering', draft: 'Draft', published: 'Published', failed_qc: 'Failed checks', error: 'Error',
  needs_footage: 'Needs footage', ready: 'Ready to clip', processing: 'Processing', processed: 'Clipped', live: 'Live now', discovered: 'Found', scheduled: 'Scheduled', publishing: 'Publishing', failed: 'Failed', unknown: 'Check platform' }
const date = t => t ? new Date(typeof t === 'number' ? t * 1000 : t).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : ''
const num = n => n == null ? '–' : Intl.NumberFormat(undefined, { notation: n > 9999 ? 'compact' : 'standard', maximumFractionDigits: 1 }).format(n)
const mins = s => s == null ? '–' : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round(s % 3600 / 60)} min` : s >= 90 ? `${Math.round(s / 60)} min` : `${Math.round(s)} s`
const safe = u => /^https?:/.test(u || '') ? u : undefined

async function api(path, method = 'GET', body) {
  const r = await fetch('/api/' + path, { method, headers: body && !(body instanceof FormData) ? { 'Content-Type': 'application/json' } : {}, body: body instanceof FormData ? body : body && JSON.stringify(body) })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : 'Something in the form is not valid')
  return d
}
function useApi(path, every = 5000) {
  const [d, set] = useState(null)
  const load = useCallback(() => api(path).then(set).catch(() => {}), [path])
  useEffect(() => { load(); const t = setInterval(load, every); return () => clearInterval(t) }, [load, every])
  return [d, load]
}
const Tone = ({ s }) => <span className={'tag ' + ({ error: 'badc', failed: 'badc', failed_qc: 'badc', unknown: 'warn', approved: 'good', published: 'good', pass: 'good', warn: 'warn', fail: 'badc' }[s] || 'dim')}>
  {{ pass: '✓ Checks passed', warn: '! Passed with notes', fail: '✕ Failed checks' }[s] || STATUS[s] || s}</span>

function RightsFields({ v, set, rights, credit }) {
  return <>
    <label>Your right to reuse it<select value={v.rights} onChange={e => set({ ...v, rights: e.target.value })}><option value="unverified">Not confirmed yet</option>{Object.entries(rights || {}).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
    <label>Where the permission comes from<input value={v.note} onChange={e => set({ ...v, note: e.target.value })} placeholder="Email from the creator, licence link…" /></label>
    {credit && <label>Credit line<input value={v.credit} onChange={e => set({ ...v, credit: e.target.value })} /></label>}</>
}

function Clips({ act, conf }) {
  const [clips, load] = useApi('clips', 4000), [filter, setFilter] = useState('open'), [open, setOpen] = useState(null)
  if (!clips) return <p className="dim">Loading…</p>
  const show = clips.filter(c => filter === 'all' || (filter === 'open' ? ['review', 'rendering', 'failed_qc', 'error', 'draft'].includes(c.status) : c.status === filter)).sort((a, b) => b.score - a.score)
  const cur = clips.find(c => c.id === open)
  return <>
    <div className="head"><h1>Clips</h1><label><span hidden>Show</span><select aria-label="Show" value={filter} onChange={e => setFilter(e.target.value)}><option value="open">Waiting for you</option><option value="approved">Approved</option><option value="published">Published</option><option value="rejected">Rejected</option><option value="all">All clips</option></select></label></div>
    {!show.length && <div className="card">No clips here. Add footage under Videos and the best moments show up on this page.</div>}
    <div className="clips">{show.map(c => <article className="clip" key={c.id}>
      {c.file && c.status !== 'rendering' ? <video controls preload="none" playsInline poster={`/api/clips/${c.id}/thumb?v=${c.updated}`} src={`/api/clips/${c.id}/video?v=${c.updated}`} /> : <div className="blank">{c.status === 'rendering' ? 'Rendering…' : c.error || 'No video yet'}</div>}
      <div className="body"><div className="row"><span className="score" title="Estimated viral potential, 0 to 100">{Math.round(c.score)}</span><span className="dim small">{mins(c.duration)}</span><Tone s={c.status === 'review' ? c.qc?.status : c.status} /></div>
        <h3>{c.title}</h3>
        <div className="row">{c.status === 'review' && <><button className="main" onClick={() => act(() => api(`clips/${c.id}/approve`, 'POST'), 'Approved', load)}>Approve</button><button onClick={() => act(() => api(`clips/${c.id}/reject`, 'POST'), 'Rejected', load)}>Reject</button></>}
          <button onClick={() => setOpen(c.id)}>{c.status === 'approved' ? 'Publish' : 'Details'}</button></div></div></article>)}</div>
    {cur && <Drawer key={cur.id + ':' + cur.updated} c={cur} close={() => setOpen(null)} act={act} load={load} conf={conf} />}</>
}

function Drawer({ c, close, act, load, conf }) {
  const [f, set] = useState({ title: c.title || '', description: c.description || '', hashtags: (c.hashtags || []).join(' '), hook: c.hook || '', style: c.style, captions: c.captions, trim_start: 0, trim_end: 0 })
  const [to, setTo] = useState(['export']), [when, setWhen] = useState('')
  const locked = ['rendering', 'published'].includes(c.status), ref = useRef()
  useEffect(() => { ref.current?.focus(); const k = e => e.key === 'Escape' && close(); addEventListener('keydown', k); return () => removeEventListener('keydown', k) }, [])
  const field = k => ({ value: f[k] ?? '', onChange: e => set({ ...f, [k]: e.target.value }), disabled: locked })
  const save = () => {
    const b = {}
    if (f.title !== c.title) b.title = f.title
    if (f.description !== c.description) b.description = f.description
    if (f.hashtags !== (c.hashtags || []).join(' ')) b.hashtags = f.hashtags.split(/[\s,#]+/).filter(Boolean)
    for (const k of ['hook', 'style', 'captions']) if (f[k] !== (c[k] || '')) b[k] = f[k]
    for (const k of ['trim_start', 'trim_end']) if (+f[k]) b[k] = +f[k]
    if (Object.keys(b).length) act(() => api('clips/' + c.id, 'PATCH', b), r => r.job ? 'Saved. Rendering again.' : 'Saved', load)
  }
  return <div className="back" onClick={e => e.target === e.currentTarget && close()}><section className="drawer" role="dialog" aria-label="Clip details" tabIndex={-1} ref={ref}>
    <div className="head"><h1>Clip {c.id}</h1><button onClick={close}>Close</button></div>
    <div className="split">{c.file ? <video controls playsInline poster={`/api/clips/${c.id}/thumb?v=${c.updated}`} src={`/api/clips/${c.id}/video?v=${c.updated}`} /> : <div className="blank">No video yet</div>}
      <div><p><span className="score">{c.score}</span> <Tone s={c.status} /></p><p className="small dim">From {c.video}, {mins(c.start)} in</p>
        {Object.entries(c.features || {}).map(([k, v]) => <div className="bar" key={k} style={{ gridTemplateColumns: '84px 1fr 38px' }}><span>{k[0].toUpperCase() + k.slice(1)}</span><i style={{ width: v * 100 + '%' }} /><span className="v">{Math.round(v * 100)}</span></div>)}
        <p className="small dim">The score estimates potential. It does not predict views.</p></div></div>
    {c.status === 'approved' && <div className="card"><h2>Publish</h2><div className="row" style={{ marginBottom: 12 }}>{Object.entries(conf?.platforms || {}).map(([p, s]) => <label className="check" key={p}><input type="checkbox" disabled={!s.connected} checked={to.includes(p)} onChange={e => setTo(e.target.checked ? [...to, p] : to.filter(x => x !== p))} />{PLATFORM[p]}{!s.connected && ' (not connected)'}</label>)}</div>
      <div className="form"><label>Time (empty: next free slot)<input type="datetime-local" value={when} onChange={e => setWhen(e.target.value)} /></label><button className="main" disabled={!to.length} onClick={() => act(() => api(`clips/${c.id}/schedule`, 'POST', { platforms: to, due: when ? new Date(when).getTime() / 1000 : null }), 'Scheduled', load)}>Schedule</button></div>
      <p className="small dim" style={{ marginTop: 10 }}>Uploads are currently set to {conf?.settings.privacy}. Change this in Settings.</p></div>}
    <div className="card"><h2>Edit</h2><div className="form">
      <label className="wide">Hook on screen<input {...field('hook')} maxLength={90} /></label>
      <label>Style<select {...field('style')}>{(conf?.styles || [c.style]).map(s => <option key={s}>{s}</option>)}</select></label>
      <label>Cut from start (seconds)<input type="number" min="0" step="0.1" {...field('trim_start')} /></label><label>Cut from end (seconds)<input type="number" min="0" step="0.1" {...field('trim_end')} /></label>
      <label className="wide">Subtitles<textarea rows={6} {...field('captions')} /></label>
      <label className="wide">Title<input {...field('title')} /></label><label className="wide">Description<textarea rows={4} {...field('description')} /></label><label className="wide">Hashtags<input {...field('hashtags')} /></label></div>
      <div className="row" style={{ marginTop: 14 }}><button className="main" disabled={locked} onClick={save}>Save changes</button><button disabled={locked} onClick={() => act(() => api(`clips/${c.id}/regenerate`, 'POST'), 'Rendering again', load)}>Regenerate</button>
        {c.file && <a className="btn" href={`/api/clips/${c.id}/video?download=true`}>Download</a>}
        {c.status === 'rejected' ? <button onClick={() => act(() => api(`clips/${c.id}/restore`, 'POST'), 'Restored', load)}>Restore</button> : c.status !== 'published' && <button className="bad" onClick={() => act(() => api(`clips/${c.id}/reject`, 'POST'), 'Rejected', () => { load(); close() })}>Reject</button>}</div></div>
    {c.qc && <div className="card"><h2>Quality checks</h2><table><tbody>{c.qc.checks.map(q => <tr key={q.name}><td>{q.name[0].toUpperCase() + q.name.slice(1)}</td><td className={{ pass: 'good', warn: 'warn', fail: 'badc' }[q.status]}>{{ pass: '✓ Pass', warn: '! Note', fail: '✕ Fail' }[q.status]}</td><td className="dim">{q.detail}</td></tr>)}</tbody></table></div>}
  </section></div>
}

function Queue({ act }) {
  const [posts, load] = useApi('posts')
  const waiting = (posts || []).filter(p => p.status !== 'published').sort((a, b) => a.due - b.due), done = (posts || []).filter(p => p.status === 'published')
  return <><div className="head"><h1>Publishing</h1></div>
    <div className="card scroll"><h2>Queue</h2>{!waiting.length ? <p className="dim">Nothing is scheduled. Approve a clip, then choose where and when it goes out.</p> : <table><thead><tr><th>When</th><th>Clip</th><th>Where</th><th>Status</th><th /></tr></thead><tbody>{waiting.map(p => <tr key={p.id}><td>{date(p.due)}</td><td>{p.title}</td><td>{PLATFORM[p.platform]}</td><td><Tone s={p.status} />{p.error && <div className="small dim">{p.error}</div>}</td><td><div className="row">
      {p.status === 'unknown' && <button onClick={() => act(() => api('posts/' + p.id, 'PATCH', { status: 'published' }), 'Marked as published', load)}>It is online</button>}
      {p.status !== 'publishing' && <button onClick={() => act(() => api('posts/' + p.id, 'PATCH', { due: Date.now() / 1000 }), 'Posting shortly', load)}>{p.status === 'scheduled' ? 'Post now' : 'Try again'}</button>}
      {['scheduled', 'failed'].includes(p.status) && <button onClick={() => act(() => api('posts/' + p.id, 'DELETE'), 'Removed', load)}>Remove</button>}</div></td></tr>)}</tbody></table>}</div>
    <div className="card scroll"><h2>Published</h2>{!done.length ? <p className="dim">Nothing is published yet.</p> : <table><thead><tr><th>When</th><th>Clip</th><th>Where</th><th className="n">Views</th></tr></thead><tbody>{done.map(p => <tr key={p.id}><td>{date(p.published)}</td><td>{safe(p.url) ? <a href={p.url} target="_blank" rel="noreferrer">{p.title}</a> : p.title}{p.platform === 'export' && <div className="small dim">{p.url}</div>}</td><td>{PLATFORM[p.platform]}</td><td className="n">{num(p.views)}</td></tr>)}</tbody></table>}</div></>
}

function Videos({ act, conf }) {
  const [videos, load] = useApi('videos'), blank = { rights: 'unverified', note: '', credit: '' }
  const [add, setAdd] = useState({ ...blank, title: '', url: '' }), [busy, setBusy] = useState(false), [edit, setEdit] = useState(null), file = useRef()
  const send = async (f, id) => {
    setBusy(true)
    const d = new FormData(); d.append('file', f)
    const q = id ? { video_id: id } : { title: add.title, basis: add.rights, note: add.note, credit: add.credit }
    await act(() => api('videos/upload?' + new URLSearchParams(q), 'POST', d), 'Footage added', load); setBusy(false)
  }
  return <><div className="head"><h1>Videos</h1><button onClick={() => act(() => api('discover', 'POST'), 'Checking creators, trending lists and the inbox', load)}>Check now</button></div>
    <div className="card"><h2>Add footage</h2><div className="form"><label>Title<input value={add.title} onChange={e => setAdd({ ...add, title: e.target.value })} /></label><RightsFields v={add} set={setAdd} rights={conf?.rights} credit />
      <label className="wide">Direct link to a video file (or choose a file below)<input value={add.url} onChange={e => setAdd({ ...add, url: e.target.value })} placeholder="https://archive.org/download/…/video.mp4" /></label></div>
      <div className="row" style={{ marginTop: 12 }}><input ref={file} type="file" accept="video/*,.mkv,.mxf,.ts" hidden onChange={e => { const f = e.target.files[0]; if (f) send(f); e.target.value = '' }} /><button className="main" disabled={busy} onClick={() => file.current.click()}>{busy ? 'Uploading…' : 'Choose file'}</button><button disabled={!add.url} onClick={() => act(() => api('videos/link', 'POST', add), 'Downloading', load)}>Import link</button></div>
      <p className="small dim" style={{ margin: '12px 0 0' }}>You can also drop files into {conf?.inbox}. Name a file after a video's id to attach it to that video.</p></div>
    <div className="card scroll">{!videos?.length ? <p className="dim">No videos yet.</p> : <table><thead><tr><th>Video</th><th>Source</th><th className="n">Views</th><th className="n">Per hour</th><th>Reuse right</th><th>Status</th><th /></tr></thead><tbody>{videos.map(v => <tr key={v.id}>
      <td>{safe(v.url) ? <a href={v.url} target="_blank" rel="noreferrer">{v.title}</a> : v.title}<div className="small dim">{mins(v.duration)}{!v.file && `, id ${v.external_id}`}</div></td><td>{PLATFORM[v.platform]}{v.creator && <div className="small dim">{v.creator}</div>}</td><td className="n">{num(v.views)}</td><td className="n">{v.platform === 'file' ? '–' : num(v.trending)}</td>
      <td className={v.rights === 'unverified' ? 'warn' : ''}>{v.rights === 'unverified' ? '! Not confirmed' : conf?.rights[v.rights]}<div className="small dim">{v.rights_note}</div></td><td><Tone s={v.status} />{v.error && <div className="small badc">{v.error}</div>}{v.clips > 0 && <div className="small dim">{v.clips} {v.clips === 1 ? 'clip' : 'clips'}</div>}</td>
      <td><div className="row">{v.file && v.rights !== 'unverified' && v.status !== 'processing' && <button onClick={() => act(() => api(`videos/${v.id}/clip`, 'POST', {}), 'Looking for moments', load)}>{v.clips ? 'Find more' : 'Make clips'}</button>}<button onClick={() => setEdit({ id: v.id, rights: v.rights, note: v.rights_note || '', credit: v.credit || '' })}>Rights</button>
        {!v.file && v.status !== 'live' && <label className="btn">Attach<input type="file" accept="video/*,.mkv,.mxf,.ts" hidden onChange={e => { const f = e.target.files[0]; if (f) send(f, v.id); e.target.value = '' }} /></label>}</div>
        {edit?.id === v.id && <div className="form" style={{ marginTop: 10, minWidth: 260 }}><RightsFields v={edit} set={setEdit} rights={conf?.rights} credit /><button className="main" onClick={() => act(() => api('videos/' + v.id, 'PATCH', { rights: edit.rights, rights_note: edit.note, credit: edit.credit }), 'Saved', () => { load(); setEdit(null) })}>Save</button></div>}</td></tr>)}</tbody></table>}</div></>
}

function Creators({ act, conf }) {
  const [list, load] = useApi('creators'), blank = { platform: 'youtube', handle: '', rights: 'unverified', note: '' }, [f, set] = useState(blank)
  return <><div className="head"><h1>Creators</h1></div>
    <div className="card"><h2>Track a creator</h2><form className="form" onSubmit={e => { e.preventDefault(); act(() => api('creators', 'POST', { ...f, rights_note: f.note }), 'Creator added', () => { load(); set(blank) }) }}>
      <label>Platform<select value={f.platform} onChange={e => set({ ...f, platform: e.target.value })}><option value="youtube">YouTube</option><option value="twitch">Twitch</option><option value="kick">Kick</option></select></label>
      <label>Channel name or link<input required value={f.handle} onChange={e => set({ ...f, handle: e.target.value })} placeholder="@channel" /></label><RightsFields v={f} set={set} rights={conf?.rights} /><button className="main">Track</button></form></div>
    <div className="card scroll">{!list?.length ? <p className="dim">You are not tracking anyone yet.</p> : <table><thead><tr><th>Creator</th><th>Platform</th><th>Reuse right</th><th className="n">Videos</th><th>Last check</th><th /></tr></thead><tbody>{list.map(c => <tr key={c.id}><td>{c.name || c.handle}{!c.external_id && <div className="small warn">! Not looked up yet. Add the API key in Settings.</div>}</td><td>{PLATFORM[c.platform]}</td><td>{c.rights === 'unverified' ? <span className="warn">! Not confirmed</span> : conf?.rights[c.rights]}<div className="small dim">{c.rights_note}</div></td><td className="n">{c.videos}</td><td>{date(c.last_checked) || 'Never'}</td>
      <td><div className="row"><button onClick={() => act(() => api('creators/' + c.id, 'PATCH', { active: c.active ? 0 : 1 }), c.active ? 'Paused' : 'Tracking again', load)}>{c.active ? 'Pause' : 'Resume'}</button><button className="bad" onClick={() => confirm(`Stop tracking ${c.name}? Videos and clips stay.`) && act(() => api('creators/' + c.id, 'DELETE'), 'Removed', load)}>Remove</button></div></td></tr>)}</tbody></table>}</div></>
}

function Results({ act }) {
  const [posts, load] = useApi('posts'), [a, reload] = useApi('analytics', 15000), [ov] = useApi('overview', 15000), [f, set] = useState(null)
  const done = (posts || []).filter(p => p.status === 'published' && p.platform !== 'export'), rated = done.filter(p => p.views != null).sort((x, y) => y.views - x.views), max = Math.max(1, ...rated.map(p => p.views))
  const sum = k => rated.reduce((s, p) => s + (p[k] || 0), 0), l = a?.learned
  const manual = (posts || []).filter(p => p.status === 'published')
  return <><div className="head"><h1>Results</h1></div>
    <div className="tiles"><div><strong>{num(sum('views'))}</strong><span>Views</span></div><div><strong>{num(sum('likes'))}</strong><span>Likes</span></div><div><strong>{num(sum('comments'))}</strong><span>Comments</span></div><div><strong>{num(sum('shares'))}</strong><span>Shares</span></div><div><strong>{num(sum('followers'))}</strong><span>New followers</span></div><div><strong>{ov?.cost ? ov.cost.toFixed(2) : '0'}</strong><span>Cost, last 30 days</span></div><div><strong>{ov?.compute_hours ?? '–'} h</strong><span>Computing, last 30 days</span></div></div>
    {rated.length > 0 && <div className="card"><h2>Views by clip</h2>{rated.slice(0, 10).map(p => <div className="bar" key={p.id} title={`${p.title}\n${PLATFORM[p.platform]}: ${p.views} views, ${p.likes ?? '–'} likes`}><span className="name">{p.title}</span><i style={{ width: p.views / max * 100 + '%' }} /><span className="v">{num(p.views)}</span></div>)}</div>}
    <div className="card scroll"><h2>All published clips</h2>{!manual.length ? <p className="dim">Numbers appear here after your first post.</p> : <table><thead><tr><th>Clip</th><th>Where</th><th className="n">Score</th>{['Views', 'Watch time', 'Retention', 'Likes', 'Comments', 'Shares', 'Followers'].map(h => <th className="n" key={h}>{h}</th>)}<th /></tr></thead><tbody>{manual.map(p => <tr key={p.id}><td>{p.title}</td><td>{PLATFORM[p.platform]}</td><td className="n">{Math.round(p.score)}</td><td className="n">{num(p.views)}</td><td className="n">{p.watch_s == null ? '–' : p.watch_s.toFixed(1) + ' s'}</td><td className="n">{p.retention == null ? '–' : Math.round(p.retention * 100) + '%'}</td><td className="n">{num(p.likes)}</td><td className="n">{num(p.comments)}</td><td className="n">{num(p.shares)}</td><td className="n">{num(p.followers)}</td><td><button onClick={() => set({ id: p.id, title: p.title })}>Enter numbers</button></td></tr>)}</tbody></table>}</div>
    {f && <form className="card" onSubmit={e => { e.preventDefault(); const { id, title, pct, ...n } = f; act(() => api(`posts/${id}/metrics`, 'POST', { ...n, retention: pct ? pct / 100 : null }), 'Saved', () => { load(); reload(); set(null) }) }}><h2>Numbers for “{f.title}”</h2><div className="form">{[['views', 'Views'], ['likes', 'Likes'], ['comments', 'Comments'], ['shares', 'Shares'], ['watch_s', 'Average watch time (s)'], ['pct', 'Average retention (%)'], ['followers', 'New followers']].map(([k, t]) => <label key={k}>{t}<input type="number" min="0" step="any" required={k === 'views'} value={f[k] ?? ''} onChange={e => set({ ...f, [k]: e.target.value })} /></label>)}<div className="row"><button className="main">Save</button><button type="button" onClick={() => set(null)}>Cancel</button></div></div></form>}
    <div className="card"><h2>What the system has learned</h2>{l?.ready ? <><p>Based on {l.posts} posts. Best style: {l.style || 'no clear winner yet'}. Best length: {l.length ? l.length + ' seconds' : 'no clear winner yet'}. Posting hours: {l.hours ? l.hours.join(', ') : 'unchanged'}.</p><table><tbody>{Object.entries(l.weights).map(([k, v]) => <tr key={k}><td>{k[0].toUpperCase() + k.slice(1)}</td><td className="n">{Math.round(v * 100)}% of the score</td></tr>)}</tbody></table></> : <p className="dim">Learning starts after {a?.needed ?? 8} posts have been online for 48 hours. So far: {a?.ready_posts ?? 0}.</p>}
      <div className="row" style={{ marginTop: 10 }}><button onClick={() => act(() => api('learn', 'POST'), r => r.ready ? 'Updated' : `Not enough posts yet (${r.posts} of ${r.needed})`, reload)}>Update now</button>{l?.ready && <button onClick={() => act(() => api('learn', 'DELETE'), 'Back to the defaults', reload)}>Undo learning</button>}</div></div></>
}

function Logs() {
  const [logs] = useApi('logs', 4000), [lv, set] = useState('')
  return <><div className="head"><h1>Activity</h1><select aria-label="Level" style={{ width: 'auto' }} value={lv} onChange={e => set(e.target.value)}><option value="">Everything</option><option value="warn">Warnings</option><option value="error">Errors</option></select></div>
    <div className="card scroll"><table><tbody>{(logs || []).filter(l => !lv || l.level === lv).map(l => <tr key={l.id}><td className="dim" style={{ whiteSpace: 'nowrap' }}>{date(l.at)}</td><td>{l.area}</td><td className={{ error: 'badc', warn: 'warn' }[l.level]}>{l.level !== 'info' && (l.level === 'error' ? '✕ ' : '! ')}{l.message}</td></tr>)}</tbody></table></div></>
}

const KEYS = { youtube: ['api_key', 'client_id', 'client_secret'], tiktok: ['client_id', 'client_secret'], meta: ['client_id', 'client_secret'], twitch: ['client_id', 'client_secret'], kick: ['client_id', 'client_secret'] }
const KEYNAME = { api_key: 'API key (finding videos)', client_id: 'Client id', client_secret: 'Client secret' }
function Settings({ act, conf, reload }) {
  const [s, set] = useState(null), [keys, setKeys] = useState({})
  useEffect(() => { if (conf && !s) set({ ...conf.settings, post_hours: conf.settings.post_hours.join(', '), replacements: Object.entries(conf.settings.replacements).map(([a, b]) => `${a} = ${b}`).join('\n') }) }, [conf])
  if (!s) return <p className="dim">Loading…</p>
  const f = (k, t, type = 'number', extra = {}) => type === 'check' ? <label className="check"><input type="checkbox" checked={s[k]} onChange={e => set({ ...s, [k]: e.target.checked })} />{t}</label> : <label>{t}<input type={type} value={s[k]} {...extra} onChange={e => set({ ...s, [k]: type === 'number' ? (e.target.value === '' ? '' : +e.target.value) : e.target.value })} /></label>
  const pick = (k, t, o) => <label>{t}<select value={s[k]} onChange={e => set({ ...s, [k]: e.target.value })}>{o.map(([v, n]) => <option key={v} value={v}>{n}</option>)}</select></label>
  const save = () => {
    if (conf.settings.approval_mode && !s.approval_mode && !confirm('Turn approval mode off? Clips that pass every check and reach the automatic score are then published without asking you.')) return
    const { learned, ...v } = s
    v.post_hours = String(s.post_hours).split(/[,\s]+/).filter(Boolean).map(Number)
    v.replacements = Object.fromEntries(s.replacements.split('\n').map(l => l.split('=').map(x => x.trim())).filter(x => x.length === 2 && x[0]))
    act(() => api('settings', 'PUT', v), 'Settings saved', reload)
  }
  return <><div className="head"><h1>Settings</h1><button className="main" onClick={save}>Save settings</button></div>
    <div className="card"><h2>Publishing</h2><div className="form">{f('approval_mode', 'Ask me before anything is published', 'check')}{f('auto_process', 'Cut new authorized footage automatically', 'check')}{f('auto_publish_min_score', 'Lowest score for automatic posts')}{f('daily_post_limit', 'Posts per platform per day')}{f('post_hours', 'Posting hours', 'text')}{f('timezone', 'Timezone', 'text')}
      {pick('privacy', 'Who can see new uploads', [['private', 'Only me'], ['unlisted', 'Unlisted (YouTube)'], ['public', 'Everyone']])}{pick('tiktok_mode', 'TikTok', [['inbox', 'Send a draft to my TikTok inbox'], ['direct', 'Post directly']])}{f('export_dir', 'Ready-to-post folder (empty: default)', 'text')}</div></div>
    <div className="card"><h2>Clips</h2><div className="form">{f('clip_min_s', 'Shortest (seconds)')}{f('clip_max_s', 'Longest (seconds)')}{f('clips_per_video', 'Clips per video')}{f('min_score', 'Lowest score to keep')}{pick('style', 'Style', [['auto', 'Choose for each clip'], ...conf.styles.map(x => [x, x])])}{f('silence_max_gap_s', 'Tighten pauses longer than (s)', 'number', { step: .05 })}{f('hook_seconds', 'Show the hook for (s)', 'number', { step: .5 })}{f('watermark_text', 'Watermark', 'text')}
      {f('hook_text', 'Show a hook at the start', 'check')}{f('dynamic_zoom', 'Zoom on cuts and key words', 'check')}{f('remove_fillers', 'Remove “um” and “uh”', 'check')}<label className="wide">Subtitle corrections, one per line (heard = correct)<textarea rows={3} value={s.replacements} onChange={e => set({ ...s, replacements: e.target.value })} /></label></div></div>
    <div className="card"><h2>Local AI</h2><div className="form">{f('use_ollama', 'Use Ollama for scores and titles when it is running', 'check')}{f('ollama_model', 'Model', 'text')}{f('ollama_url', 'Address', 'text')}{f('monitor_interval_min', 'Check creators every (minutes)')}{f('hourly_compute_cost', 'Cost of one computing hour', 'number', { step: .01 })}{f('use_learning', 'Learn from results', 'check')}</div></div>
    <div className="card"><h2>Accounts</h2><p className="dim">Keys are stored in a private file on this computer and are never shown again.</p>{Object.entries(KEYS).map(([p, ks]) => { const on = conf.platforms[p === 'meta' ? 'facebook' : p]?.connected; return <div key={p} style={{ borderTop: '1px solid var(--line)', padding: '14px 0' }}><div className="row" style={{ marginBottom: 8 }}><strong>{p === 'meta' ? 'Instagram and Facebook' : p === 'youtube' ? 'YouTube' : PLATFORM[p]}</strong><span className={conf.keys[p] ? 'good small' : 'dim small'}>{on ? '✓ Connected for posting' : conf.keys[p] ? '✓ Keys saved' : 'No keys'}</span></div>
      <div className="form">{ks.map(k => <label key={k}>{KEYNAME[k]}<input type="password" autoComplete="off" value={keys[p]?.[k] || ''} onChange={e => setKeys({ ...keys, [p]: { ...keys[p], [k]: e.target.value } })} /></label>)}<div className="row"><button onClick={() => act(() => api('keys/' + p, 'PUT', keys[p] || {}), 'Keys saved', () => { setKeys({ ...keys, [p]: {} }); reload() })}>Save keys</button>{conf.keys[p] && ['youtube', 'tiktok', 'meta'].includes(p) && <a className="btn" href={'/oauth/start/' + p}>{on ? 'Connect again' : 'Sign in'}</a>}{conf.keys[p] && <button className="bad" onClick={() => confirm('Remove the saved keys and disconnect?') && act(() => api('keys/' + p, 'DELETE'), 'Disconnected', reload)}>Disconnect</button>}</div></div></div> })}</div></>
}

const PAGES = { clips: ['Clips', Clips], publishing: ['Publishing', Queue], videos: ['Videos', Videos], creators: ['Creators', Creators], results: ['Results', Results], activity: ['Activity', Logs], settings: ['Settings', Settings] }
function App() {
  const read = () => PAGES[location.hash.slice(1)] ? location.hash.slice(1) : 'clips'
  const [page, setPage] = useState(read), [toast, setToast] = useState(''), [ov, reOv] = useApi('overview', 4000), [conf, reConf] = useApi('settings', 20000), timer = useRef()
  useEffect(() => { const h = () => setPage(read()); addEventListener('hashchange', h); return () => removeEventListener('hashchange', h) }, [])
  const act = async (fn, msg, then) => {
    let m
    try { const r = await fn(); m = typeof msg === 'function' ? msg(r) : msg; then?.(); reOv() } catch (e) { m = e.message[0].toUpperCase() + e.message.slice(1) }
    setToast(m); clearTimeout(timer.current); timer.current = setTimeout(() => setToast(''), 5000)
  }
  const Page = PAGES[page][1], badge = { clips: ov?.review, publishing: ov?.scheduled }, job = ov?.jobs?.find(j => j.status === 'running')
  return <div className="app"><nav aria-label="Main"><b>Clipper</b>{Object.entries(PAGES).map(([k, [n]]) => <a key={k} href={'#' + k} className={k === page ? 'on' : ''} aria-current={k === page ? 'page' : undefined}>{n}{badge[k] > 0 && <span>{badge[k]}</span>}</a>)}
    <small role="status">{job ? { clip: 'Making clips…', render: 'Rendering…', discover: 'Checking sources…', creator: 'Checking creator…', link: 'Downloading…' }[job.kind] : 'Idle'}{ov?.jobs?.length > 1 && ` (${ov.jobs.length - 1} waiting)`}<br />{ov && (ov.approval_mode ? 'Approval mode is on' : 'Automatic publishing is on')}</small></nav>
    <main>{page === 'clips' && ov && <div className="tiles">{[['review', 'To review'], ['approved', 'Approved'], ['scheduled', 'Scheduled'], ['published', 'Published'], ['attention', 'Need attention'], ['videos', 'Videos'], ['creators', 'Creators']].map(([k, t]) => <div key={k}><strong>{ov[k]}</strong><span>{t}</span></div>)}</div>}<Page act={act} conf={conf} reload={reConf} /></main>{toast && <div className="toast" role="status">{toast}</div>}</div>
}
createRoot(document.getElementById('root')).render(<App />)
