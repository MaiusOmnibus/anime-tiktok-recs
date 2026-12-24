import React, { useEffect, useRef, useState } from 'react'
import { api, mins, useApi } from './lib.jsx'

export function RightsFields({ v, set, rights, credit }) {
  return <>
    <label>Your right to reuse it<select value={v.rights} onChange={e => set({ ...v, rights: e.target.value })}><option value="unverified">Not confirmed yet</option>{Object.entries(rights || {}).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
    <label>Where the permission comes from<input value={v.note} onChange={e => set({ ...v, note: e.target.value })} placeholder="Email from the creator, licence link…" /></label>
    {credit && <label>Credit line<input value={v.credit} onChange={e => set({ ...v, credit: e.target.value })} /></label>}</>
}

// A link shared to the app from another app on the phone. It survives signing in first.
const shared = new URLSearchParams(location.search)
if (shared.has('url') || shared.has('text')) {
  const text = `${shared.get('url') || ''} ${shared.get('text') || ''}`.trim()
  sessionStorage.setItem('shared', text.match(/https?:\/\/\S+/)?.[0] || text)
  history.replaceState(null, '', '/#home')
}

const blank = { url: '', title: '', rights: 'unverified', note: '', credit: '', from: '', to: '', service: '', agree: false }
const WAY = { original: 'Clipper fetches the original file and does everything itself. Free.', twitch_clip: 'A Twitch clip. Twitch gives out the file for clips of your own channel. Free.' }

export function AddLink({ act, conf, reload }) {
  const [f, set] = useState(() => ({ ...blank, url: sessionStorage.getItem('shared') || '' })), [info, setInfo] = useState(null), [err, setErr] = useState(''), [busy, setBusy] = useState(false), [n, setN] = useState('')
  const count = +n || conf?.settings.clips_per_video || 3
  useEffect(() => {
    setInfo(null); setErr('')
    if (!f.url.trim()) return
    let live = true
    const t = setTimeout(() => api('links', 'POST', { url: f.url, count }).then(d => live && setInfo(d)).catch(e => live && setErr(e.message)), 350)
    return () => { live = false; clearTimeout(t) }
  }, [f.url, count, conf?.services?.map(s => s.connected).join()])
  const ready = info?.services?.filter(s => s.connected) || [], pick = ready.find(s => s.id === f.service) || ready[0]
  const service = info?.way === 'service', possible = info && (service ? !!pick : info.way !== 'twitch_clip' || info.twitch)
  const paste = () => navigator.clipboard.readText().then(t => set({ ...f, url: t })).catch(() => {})
  const go = async () => {
    setBusy(true)
    const sec = x => x === '' ? null : +x * 60
    await act(() => api('imports', 'POST', { url: f.url, title: f.title, rights: f.rights, note: f.note, credit: f.credit, ...(service && { service: pick.id, count, start: sec(f.from), end: sec(f.to), accept_cost: f.agree ? pick.price : null }) }),
      'Started. You can close this page.', () => { sessionStorage.removeItem('shared'); set({ ...blank, rights: f.rights, note: f.note, credit: f.credit }); reload() })
    setBusy(false)
  }
  return <div className="card"><h2>Paste a video link</h2>
    <div className="paste"><input aria-label="Video link" value={f.url} onChange={e => set({ ...f, url: e.target.value, agree: false })} type="text" inputMode="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} placeholder="YouTube, Twitch, Google Drive, Dropbox, file link…" />{navigator.clipboard?.readText && !f.url && <button onClick={paste}>Paste</button>}{f.url && <button onClick={() => { sessionStorage.removeItem('shared'); set({ ...f, url: '' }) }}>Clear</button>}</div>
    {err && <p className="badc small gap" role="alert">✕ {err}</p>}
    {f.url && !info && !err && <p className="dim small gap">Looking at the link…</p>}
    {info && <div className="gap"><p><strong>{info.title || info.name}</strong>{info.title && <span className="dim">, {info.name}</span>}{info.seconds && <span className="dim">, {mins(info.seconds)}</span>}</p>
      {info.video?.clips > 0 && <p className="small warn">! This video already has {info.video.clips} {info.video.clips === 1 ? 'clip' : 'clips'}.</p>}
      {info.video?.footage && service && <p className="small">You already added the file of this video. “Find more” under Videos makes clips from it for free.</p>}
      {WAY[info.way] && <p className="small dim">{WAY[info.way]}</p>}
      {info.way === 'twitch_clip' && !info.twitch && <p className="small"><a href="#settings">Sign in with Twitch in Settings</a> first, or upload the clip under <a href="#videos">Videos</a>.</p>}
      {service && ready.length > 0 && <div className="form two"><label className="wide">Made by<select value={pick.id} onChange={e => set({ ...f, service: e.target.value, agree: false })}>{ready.map(s => <option key={s.id} value={s.id}>{s.name}{s.price ? `, up to $${s.price.toFixed(2)}` : s.free ? ', free plan possible' : ''}</option>)}</select></label>
        <label>Number of clips<input type="number" min="1" max="20" value={n} placeholder={count} onChange={e => { setN(e.target.value); set({ ...f, agree: false }) }} /></label>
        {pick.trim && <><label>Use from minute<input type="number" min="0" step="any" value={f.from} placeholder="Start" onChange={e => set({ ...f, from: e.target.value })} /></label><label>to minute<input type="number" min="1" step="any" value={f.to} placeholder="End" onChange={e => set({ ...f, to: e.target.value })} /></label></>}</div>}
      {service && pick && <p className="small dim gap">{info.name} does not allow downloading, so {pick.name} opens the link with your account and returns the best moments. Clipper then adds subtitles, a hook and the quality checks. {pick.cost}.{pick.id === 'opusclip' && ' OpusClip asks you to know: “Using video you don’t own may violate copyright laws. By continuing, you confirm this is your own original content.”'}</p>}
      {service && !pick && <Ways list={info.instead} kind={info.name} />}
      {possible && <><div className="form gap"><RightsFields v={f} set={set} rights={conf?.rights} credit={f.rights === 'cc_by' || f.rights === 'licensed'} /></div>
        {pick?.price && service && <label className="check gap"><input type="checkbox" checked={f.agree} onChange={e => set({ ...f, agree: e.target.checked })} />{pick.name} may charge my account up to ${pick.price.toFixed(2)}</label>}
        <div className="row gap"><button className="main" disabled={busy || f.rights === 'unverified' || (service && pick.price && !f.agree)} onClick={go}>{busy ? 'Starting…' : 'Make clips'}</button>{f.rights === 'unverified' && <span className="small dim">First choose why you may reuse it</span>}</div></>}
    </div>}</div>
}

// Everything else that can be done with the same video
function Ways({ list, kind }) {
  const off = list.filter(w => w.do === 'service' && !w.connected), open = list.filter(w => w.do === 'open')
  return <div className="small ways">{kind && <p>{kind} does not allow downloading. {off.length ? 'A clipping service that you have an account with can open the link for you.' : 'None of the supported services can open this link.'}</p>}
    <ul>{off.map(s => <li key={s.id}><a href="#settings" onClick={() => sessionStorage.setItem('to', 'services')}>Connect {s.name}</a>{s.free && <strong> (free plan)</strong>}<div className="dim">{s.cost}</div></li>)}
      {open.map(w => <li key={w.url}>{w.text}. <a href={w.url} target="_blank" rel="noreferrer">Open</a></li>)}
      {list.filter(w => w.do === 'paste').map(w => <li key="p">{w.text}</li>)}
      <li><a href="#videos">Upload the video file from this device</a></li></ul></div>
}

export function Imports({ act, tick }) {
  const [list, load] = useApi('imports', 3000), now = Date.now() / 1000
  useEffect(() => { load() }, [tick])
  const show = (list || []).filter(i => !['done', 'failed'].includes(i.status) || now - (i.finished || 0) < 86400)
  if (!show.length) return null
  const again = (i, s) => {
    const price = s ? s.price : i.paid ? null : i.price, name = s ? s.name : i.name
    if (price && !confirm(`${name} may charge your account up to $${price.toFixed(2)}. Continue?`)) return
    act(() => api(`imports/${i.id}/retry`, 'POST', { ...(s && { service: s.id }), accept_cost: price }), 'Trying again', load)
  }
  return <div className="card"><h2>Imports</h2>{show.map(i => <div className="job" key={i.id}>
    <div className="row"><span style={{ flex: 1, minWidth: 0, overflowWrap: 'anywhere' }}><strong>{i.title || i.url}</strong><div className="small dim">{i.source}{!['original', 'twitch_clip'].includes(i.service) && ` through ${i.name}`}</div></span>
      {i.status === 'failed' ? <button onClick={() => act(() => api(`imports/${i.id}/remove`, 'POST'), 'Removed', load)}>Remove</button> : i.status !== 'done' && <button onClick={() => act(() => api(`imports/${i.id}/stop`, 'POST'), 'Stopped', load)}>Stop</button>}</div>
    {i.status === 'done' ? <div className="small"><span className="good">✓ Finished.</span> {i.clips > 0 ? <a href="#clips">{i.clips} {i.clips === 1 ? 'clip' : 'clips'}</a> : 'Clipper is looking for the best moments.'}{i.note && <div className="warn">! {i.note}</div>}</div>
      : i.status === 'failed' ? <><p className="small badc" role="alert">✕ {i.error}</p><div className="row"><button className="main" onClick={() => again(i)}>Try again</button>{i.instead.filter(s => s.do === 'service' && s.connected).map(s => <button key={s.id} onClick={() => again(i, s)}>Use {s.name}</button>)}</div><p className="small gap">Other ways:</p><Ways list={i.instead} /></>
      : <><div className="small dim">{i.note || 'Waiting'}{i.sent && `, ${mins(Math.max(0, now - i.sent))} so far`}</div>{i.status === 'processing' && <div className="small dim">This usually takes 10 to 30 minutes. You can close this page.</div>}</>}</div>)}</div>
}

export function Services({ act, conf, reload }) {
  const [k, set] = useState({}), put = (id, f, v) => set({ ...k, [id]: { ...k[id], [f]: v } }), box = useRef()
  useEffect(() => { if (sessionStorage.getItem('to') === 'services') { sessionStorage.removeItem('to'); setTimeout(() => box.current?.scrollIntoView(), 60) } }, [])
  return <div className="card" id="services" ref={box}><h2>Clipping services</h2><p className="dim">Needed only for links from YouTube and other video sites. Drive, Dropbox, file links and uploads work without one. Clipper never signs you up or buys anything.</p>{conf.services.map(s => <div key={s.id} style={{ borderTop: '1px solid var(--line)', padding: '14px 0' }}>
    <div className="row"><strong>{s.name}</strong><span className={s.connected ? 'good small' : 'dim small'}>{s.connected ? '✓ Connected' : s.free ? 'Free plan available' : 'Paid'}</span></div>
    <p className="small dim">{s.cost}. Opens {s.sources.join(', ')}. <a href={s.site} target="_blank" rel="noreferrer">Prices</a></p>
    <div className="form"><label>API key<input type="password" autoComplete="off" value={k[s.id]?.api_key || ''} onChange={e => put(s.id, 'api_key', e.target.value)} /></label>
      {s.id === 'opusclip' && <><label>Organisation id (only with several)<input value={k[s.id]?.org_id || ''} onChange={e => put(s.id, 'org_id', e.target.value)} /></label><label>Brand template id (optional)<input value={k[s.id]?.template_id || ''} onChange={e => put(s.id, 'template_id', e.target.value)} /></label></>}
      <div className="row"><button onClick={() => act(() => api('keys/' + s.id, 'PUT', k[s.id] || {}), r => `${s.name}: ${r.said}`, () => { set({ ...k, [s.id]: {} }); reload() })}>Check and save</button><a className="btn" href={s.key_page} target="_blank" rel="noreferrer">Get a key</a>{s.connected && <button className="bad" onClick={() => confirm(`Remove the ${s.name} key?`) && act(() => api('keys/' + s.id, 'DELETE'), 'Removed', reload)}>Remove</button>}</div></div></div>)}</div>
}
