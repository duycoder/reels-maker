const $ = s => document.querySelector(s)
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids.filter(k => k != null)); return n }
const STEPS = ['style', 'direction', 'story', 'images', 'video'], SITES = ['gemini', 'chatgpt']
const SITE_FIELDS = { path: 'browser_path', port: 'cdp_port', data: 'user_data_dir', profile: 'profile' }
let rvNews = null   // what the last fix or review changed: {id, from, to, changed, fix}
let drafting = false   // ChatGPT is drafting directions (a story job too)
let reel, set, styles = [], step = 'style', editing = null, errors = {}, working = {}, batch = null, target = null, waiting = null, filmlog = []

async function api(path, method = 'GET', body) {
  const form = body instanceof FormData
  let r
  try {
    r = await fetch('/api/' + path, { method, headers: { 'X-Reel-Desk': '1', ...(body && !form ? { 'Content-Type': 'application/json' } : {}) }, body: form ? body : body && JSON.stringify(body) })
  } catch { throw Error('Reel desk isn’t running. Start it again and reload this page.') }
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw Error(d.error || 'That didn’t work. Reload the page and try again.')
  return d
}
let toastTimer
function toast(t) { $('#toast').textContent = t; $('#toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => $('#toast').hidden = true, 7000) }
const safely = f => async (...a) => { try { return await f(...a) } catch (e) { toast(e.message) } }
const R = () => 'reels/' + reel.id
const missing = () => reel.lines.map((_, i) => i).filter(i => !reel.lines[i].has)
const marked = () => reel.lines.map((_, i) => i).filter(i => reel.lines[i].marked)
const sleep = ms => new Promise(r => setTimeout(r, ms))
const plural = (n, one, many = one + 's') => `${n} ${n === 1 ? one : many}`

// wait for background work; `show` gets each update
async function follow(job, show = () => { }) {
  for (; ;) {
    const j = await api('jobs/' + job)
    if (j.state === 'done') return
    if (j.state === 'failed') throw Object.assign(Error(j.text), { blocked: j.blocked })
    show(j); await sleep(1000)
  }
}
const began = t => { const s = Math.round(Date.now() / 1000 - t); return s < 60 ? s + ' s' : Math.floor(s / 60) + ' min ' + s % 60 + ' s' }

// ---------- steps ----------
function done(s) {
  if (s === 'style') return !!reel.style
  if (s === 'direction') return reel.lines.length > 0 && !dirsOpen()
  if (s === 'story') return reel.approved && reel.lines.length > 0
  if (s === 'images') return done('story') && !missing().length && !marked().length
  return !!reel.video
}
const firstOpen = () => STEPS.find(s => !done(s)) || 'video'
const styleOf = () => styles.find(s => s.id === reel.style)
function sub(s) {
  if (s === 'style') return styleOf()?.name || 'Not chosen'
  if (s === 'direction') {
    if (!reel.quote.trim()) return 'No quote yet'
    if (drafting) return 'ChatGPT is drafting'
    if (dirsOpen()) return `Pick 1 of ${reel.directions.items.length}`
    const d = picked(); return d ? d.vi_title || d.title : reel.lines.length ? 'Written' : 'Not drafted yet'
  }
  if (s === 'story') return !reel.lines.length ? 'Pick a direction first' : reel.approved ? plural(reel.lines.length, 'line') : 'Needs your OK'
  if (s === 'images') {
    if (!reel.lines.length) return 'Waiting for the story'
    const m = missing().length, k = marked().length
    return m ? `${reel.lines.length - m} of ${reel.lines.length} drawn` : k ? `${k} with marker` : 'All ready'
  }
  return reel.video ? 'Ready' : waiting === 'film' ? 'Claude is working' : 'Not made yet'
}
function go(s) {
  step = s; history.replaceState(null, '', '#' + reel.id + '/' + s)
  draw(); scrollTo({ top: 0 })
}
document.querySelectorAll('#steps button').forEach(b => b.onclick = safely(async () => { await flush(); go(b.dataset.step) }))

// ---------- loading ----------
async function list(id, s) {
  const all = await api('reels')
  $('#reels').replaceChildren(...all.map(r => el('option', { value: r.id, textContent: r.title })))
  if (!all.length) {
    reel = null; $('#main').hidden = $('#steps').hidden = $('#remove').hidden = true; $('#bar').hidden = false
    $('#say').textContent = 'No reels yet.'; $('#acts').replaceChildren(el('button', { className: 'main', textContent: 'Make your first reel', onclick: () => $('#new').click() }))
    return
  }
  await open(all.some(r => r.id === id) ? id : all[0].id, s)
}
async function open(id, s) {
  reel = await api('reels/' + id); errors = {}; working = {}; editing = null; filmlog = []
  $('#reels').value = id
  step = STEPS.includes(s) ? s : firstOpen()
  history.replaceState(null, '', '#' + id + '/' + step)
  draw()
  for (const [what, job] of Object.entries(reel.busy)) {           // pick up work that was running before a reload
    if (what === 'story') writeStory(null, job)
    else if (what === 'film') makeFilm(job)
    else if (what === 'translate') translate(job)
    else lineJob(+what.slice(4), null, 'Working', job)
  }
}
async function refresh(id = reel.id) { const r = await api('reels/' + id); if (reel.id === id) { if (!r.review?.stale) showOld = false; reel = r; draw() } }
const loadStyles = async () => { styles = await api('styles') }

// ---------- saving as you type ----------
let pending = {}, saver
function change(patch) {
  const { lines, ...rest } = patch
  Object.assign(pending, rest)
  for (const i in lines || {}) { pending.lines ??= {}; pending.lines[i] = { ...pending.lines[i], ...lines[i] }; Object.assign(reel.lines[i], lines[i]) }
  Object.assign(reel, rest); clearTimeout(saver); saver = setTimeout(safely(flush), 700)
}
async function flush() {
  clearTimeout(saver)
  if (!Object.keys(pending).length) return
  const p = pending; pending = {}
  const r = await api(R(), 'PUT', p)
  reel.seconds = r.seconds; facts(); steps()
  if (r.vi?.stale && reel.vi && !reel.vi.stale) { reel.vi = r.vi; drawVi(false) }   // you changed the text: the translation no longer matches
  if (r.review?.stale && reel.review && !reel.review.stale) {       // the edit made the review out of date: say so now, without touching the text boxes
    reel.review = r.review; rvNews = null
    if (step === 'story') { drawReview(); document.querySelectorAll('.storyline.flagged').forEach(e => e.classList.remove('flagged')) }
  }
  for (const i in p.lines || {}) if ('text' in p.lines[i]) picture(+i)
}

// ---------- drawing the screen ----------
function steps() {
  document.querySelectorAll('#steps button').forEach(b => {
    const s = b.dataset.step
    b.classList.toggle('on', s === step); b.classList.toggle('done', done(s))
    b.classList.toggle('busy', (s === 'direction' && drafting) || (s === 'story' && waiting === 'story' && !drafting) || (s === 'images' && !!batch) || (s === 'video' && waiting === 'film'))
    if (s === step) b.setAttribute('aria-current', 'step'); else b.removeAttribute('aria-current')
    b.querySelector('.s').textContent = sub(s)
  })
}
function draw() {
  $('#main').hidden = $('#bar').hidden = $('#steps').hidden = $('#remove').hidden = false
  steps()
  for (const s of STEPS) $('#p-' + s).hidden = s !== step
  ;({ style: drawStyles, direction: drawDirection, story: drawStory, images: drawImages, video: drawVideo })[step]()
  bar()
}
function facts() {
  $('#facts').textContent = reel.lines.length ? `${plural(reel.lines.length, 'picture')}, about ${Math.round(reel.seconds)} seconds` : ''
}
const keep = (sel, v) => { if (document.activeElement !== $(sel)) $(sel).value = v }

// 1. art style
function drawStyles() {
  $('#stylegrid').replaceChildren(...styles.map(st => {
    const chosen = st.id === reel.style
    return el('li', { className: 'stylecard' + (chosen ? ' chosen' : '') + (st.id === editing ? ' editing' : '') },
      el('div', { className: 'thumbs' }, ...st.samples.length ? st.samples.slice(0, 3).map(n => el('img', { src: `/api/styles/${st.id}/samples/${n}`, alt: '' })) : [el('span', { textContent: 'No samples' })]),
      el('h3', { textContent: st.name }),
      el('p', { className: 'hint', textContent: st.prompt.trim() ? st.prompt.trim().split('\n')[0].slice(0, 120) : 'No style prompt yet' }),
      el('div', { className: 'row' },
        chosen ? el('span', { className: 'badge', textContent: '✓ This reel' }) : el('button', { textContent: 'Use this style', disabled: !st.prompt.trim(), title: st.prompt.trim() ? '' : 'Write or analyse a style prompt first', onclick: () => useStyle(st.id) }),
        el('button', { className: 'quiet', textContent: st.id === editing ? 'Close' : 'Edit', onclick: safely(async () => { await flushStyle(); editing = editing === st.id ? null : st.id; drawStyles() }) })))
  }), el('li', { className: 'stylecard add' }, el('button', { textContent: '+ New style', onclick: newStyle })))
  drawEditor()
}
function drawEditor() {
  const st = styles.find(s => s.id === editing)
  $('#styleedit').hidden = !st
  if (!st) return
  $('#sttitle').textContent = st.name || 'New style'
  keep('#stname', st.name); keep('#stprompt', st.prompt); keep('#stnotes', st.notes)
  $('#stcolour').checked = st.colour_last
  $('#stsamples').replaceChildren(...st.samples.map(n => el('figure', {}, el('img', { src: `/api/styles/${st.id}/samples/${n}`, alt: 'Sample' }),
    el('button', { className: 'x', textContent: '×', ariaLabel: 'Remove this sample', onclick: safely(async () => { replaceStyle(await api(`styles/${st.id}/samples/${n}`, 'DELETE')) }) }))),
    ...st.samples.length < 6 ? [el('button', { className: 'addsample', textContent: st.samples.length ? '+ Add' : '+ Add sample pictures', onclick: () => $('#stfile').click() }),
      el('button', { className: 'addsample', textContent: 'Paste', title: 'Paste a copied picture (or press Ctrl+V)', onclick: pasteSamples })] : [])
  const busy = waiting === 'analyze'
  $('#stanalyze').disabled = busy || !st.samples.length
  $('#stanalyze').textContent = busy ? 'Gemini is studying the samples…' : 'Analyse the samples with Gemini'
  if (!busy) $('#stsay').textContent = st.samples.length ? 'Gemini looks at the samples and writes the style prompt below.' : 'Add sample pictures first, or type the prompt yourself.'
  $('#stuse').hidden = st.id === reel.style
  $('#stuse').disabled = !st.prompt.trim()
}
function replaceStyle(st) { styles = styles.map(s => s.id === st.id ? st : s); drawStyles(); steps() }
let stylePending = null, styleSaver
function styleChange(patch) {
  const st = styles.find(s => s.id === editing); Object.assign(st, patch)
  stylePending = { id: st.id, patch: { ...stylePending?.id === st.id ? stylePending.patch : {}, ...patch } }
  clearTimeout(styleSaver); styleSaver = setTimeout(safely(flushStyle), 600)
  $('#stuse').disabled = !st.prompt.trim()
}
async function flushStyle() {
  clearTimeout(styleSaver)
  if (!stylePending) return
  const p = stylePending; stylePending = null
  await api('styles/' + p.id, 'PUT', p.patch)            // the list already holds what was typed
  if (step === 'style') drawStyles()
}
const newStyle = safely(async () => {
  await flushStyle()
  const st = await api('styles', 'POST', { name: 'New style' }); styles.push(st); editing = st.id; drawStyles()
  $('#stname').focus(); $('#stname').select()
})
const useStyle = safely(async id => {
  await flushStyle(); await flush()
  const drawn = reel.lines.filter(l => l.has).length
  reel = await api(R(), 'PUT', { style: id }); draw()
  toast(drawn ? `New pictures use this style. The ${plural(drawn, 'picture')} already drawn stay until you draw them again.` : 'Style chosen. Next: the story.')
})
const addSamples = safely(async files => {
  const st = styles.find(s => s.id === editing); if (!st || !files.length) return
  await flushStyle()
  const f = new FormData(); for (const x of files) f.append('file', x, x.name || 'pasted.png')
  replaceStyle(await api(`styles/${st.id}/samples`, 'POST', f))
})
async function analyze() {
  const st = styles.find(s => s.id === editing); if (!st || waiting) return
  waiting = 'analyze'; drawEditor()
  try {
    await flushStyle()
    await follow((await api(`styles/${st.id}/analyze`, 'POST', {})).job, j => { $('#stsay').textContent = (j.text || 'Gemini is studying the samples') + ', ' + began(j.began) })
    await loadStyles(); $('#stsay').textContent = 'Done. Read the prompt and change anything you like.'
    for (const s of ['#stname', '#stprompt', '#stnotes']) $(s).blur()
  } catch (e) { toast(e.message); $('#stsay').textContent = e.message } finally { waiting = null }
  if (step === 'style') drawStyles(); bar()
}

// 2. direction
const dirsOpen = () => !!reel.directions?.open && reel.directions.quote === reel.quote
const picked = () => reel.directions?.picked != null && reel.directions.quote === reel.quote ? reel.directions.items[reel.directions.picked] : null
function drawDirection() {
  keep('#quote', reel.quote); keep('#idea', reel.idea)
  if (!reel.quote.trim() && ideasShownFor !== reel.id) { ideasShownFor = reel.id; safely(() => openIdeas(true))() }      // no quote yet: today's ideas open by themselves
  drawIdeas(); drawDirections()
}

// quote ideas for today: quotes from free quote sites, scored by Claude for how good a story each can become
let ideas = null, ideasShownFor = null, ideasOpen = false, ideasJob = null, ideasText = '', ideasError = '', ideasAll = false
const SCORE_NAMES = [['story', 'Truyện', 'Story potential'], ['surprise', 'Bất ngờ', 'Surprise room'], ['emotion', 'Cảm xúc', 'Emotion and share'], ['today', 'Hôm nay', 'Today’s mood'], ['channel', 'Kênh', 'Channel fit']]
async function openIdeas(auto = false) {
  ideasOpen = auto || !ideasOpen || !!ideasJob
  if (ideasOpen && !ideas) ideas = await api('quotes')
  drawIdeas()
  if (ideasOpen && !auto && !ideas.items && !ideasJob && !ideasError) findIdeas()       // opening by itself never starts Claude
}
async function findIdeas() {
  ideasError = ''; ideasText = 'Looking for today’s quotes'; ideasJob = (await api('quotes', 'POST', {})).job; drawIdeas()
  try {
    await follow(ideasJob, j => { ideasText = j.text + ' · ' + began(j.began); if (step === 'direction') drawIdeas() })
    ideas = await api('quotes'); ideasAll = false
  } catch (e) { ideasError = e.message } finally { ideasJob = null; if (step === 'direction') drawIdeas() }
}
async function useQuote(q) {
  if (reel.lines.length && reel.quote.trim() !== q.text && !confirm('This reel already has a story for another quote. Use this quote anyway? The story stays until you draft new directions.')) return
  change({ quote: q.text }); $('#quote').value = q.text; await flush()
  ideasOpen = false; drawIdeas(); steps(); bar()
  $('#quote').scrollIntoView({ block: 'center' }); toast('Quote set. Next: draft 4 directions.')
}
function drawIdeas() {
  const box = $('#quoteideas')
  $('#ideasbtn').textContent = ideasOpen ? 'Ẩn gợi ý · Hide ideas' : '✦ Xem gợi ý · Show ideas'
  $('#ideasbtn').className = ideasOpen ? '' : 'main'
  box.hidden = !ideasOpen
  if (!ideasOpen) return
  const items = ideas?.items || [], good = items.filter(q => !q.drop), shown = ideasAll ? items : good.slice(0, 8)
  const again = el('button', { textContent: items.length ? 'Tìm lại · Find again' : 'Tìm · Find', disabled: !!ideasJob, title: 'Looks at the quote sites again and scores everything anew (a few minutes of Claude)', onclick: safely(findIdeas) })
  const head = el('div', { className: 'row' },
    el('div', {}, el('h2', { textContent: 'Câu hay nhất hôm nay · Today’s best quotes' }),
      el('p', { className: 'hint', textContent: ideasJob ? '● ' + ideasText : ideasError ? '' : items.length ? `${good.length} quotes scored for ${ideas.day}${ideas.notes?.length ? ' (' + ideas.notes.join(', ') + ')' : ''}. Điểm = truyện 30% · bất ngờ 25% · cảm xúc 20% · hôm nay 15% · kênh 10%.` : 'Claude scores each quote by how good a story it can become.' })),
    el('span', { className: 'grow' }), again)
  if (ideasError) return box.replaceChildren(head, el('p', { className: 'bad', textContent: ideasError }))
  box.classList.toggle('dim', !!ideasJob)
  box.replaceChildren(head,
    el('ol', { className: 'dirs ideas' }, ...shown.map(q => el('li', { className: q.drop ? 'dropped' : '' },
      el('div', { className: 'row' }, el('b', { className: 'big', textContent: q.score.toFixed(1) }), el('span', { className: 'soft', textContent: (q.author || 'Unknown') + ' · ' + q.source })),
      el('h3', { lang: 'en', textContent: '“' + q.text + '”' }),
      q.quote_vi ? el('p', { lang: 'vi', className: 'soft', textContent: q.quote_vi }) : null,
      q.drop ? el('p', { className: 'bad', textContent: 'Bỏ qua · Left out: ' + q.drop }) : null,
      q.hook_vi ? el('p', { lang: 'vi', className: 'twist' }, el('b', { textContent: 'Ý tưởng: ' }), q.hook_vi) : null,
      q.why_vi ? el('p', { lang: 'vi', className: 'hint' }, q.why_vi) : null,
      el('p', { className: 'scores' }, ...SCORE_NAMES.map(([k, vi, en]) => el('span', { title: en, textContent: `${vi} ${q[k]}` }))),
      q.hook ? el('details', {}, el('summary', { textContent: 'English' }), el('p', {}, q.hook)) : null,
      el('button', { className: q.drop ? '' : 'main', textContent: 'Dùng câu này · Use this quote', disabled: !!ideasJob, onclick: safely(() => useQuote(q)) })))),
    items.length > shown.length || ideasAll ? el('button', { className: 'quiet', textContent: ideasAll ? 'Chỉ hiện 8 câu tốt nhất · Show the best 8' : `Xem tất cả ${items.length} câu · Show all ${items.length}`, onclick: () => { ideasAll = !ideasAll; drawIdeas() } }) : null)
}

// 3. story
function drawStory() {
  $('#storyquote').textContent = reel.quote || '—'
  const d = picked(); $('#storydir').textContent = d ? 'Hướng: ' + (d.vi_title || d.title) : ''
  $('#title').textContent = reel.title || (reel.lines.length ? '' : 'No story yet')
  $('#storyidea').textContent = reel.lines.length ? reel.summary ?? reel.idea : waiting === 'story' ? 'ChatGPT is writing the story from the direction you picked.' : 'Pick a direction first. ChatGPT then writes short lines that lead up to the quote and checks the facts.'
  facts()
  keep('#characters', reel.characters)
  $('#storyunder').hidden = !reel.lines.length
  drawReview()
  $('#lines').replaceChildren(...reel.lines.map((_, i) => row(i)))
  const word = { true: 'True.', false: 'Not true.', unsure: 'Not sure.' }
  $('#checks').replaceChildren(...reel.checks.length ? [el('h2', { textContent: 'Facts ChatGPT checked' }), el('ul', {}, ...reel.checks.map(c => {
    const link = /^https?:\/\//.test(c.url) ? el('a', { href: c.url, target: '_blank', rel: 'noopener', textContent: 'Source' }) : null
    return el('li', {}, el('b', { className: c.verdict === 'true' ? '' : 'no', textContent: word[c.verdict] + ' ' }), c.claim + (/[.!?”"]$/.test(c.claim) ? ' ' : '. ') + c.note + ' ', link)
  }))] : [])
  drawVi()
}
// the directions: short ideas to pick from before the whole story is written
const draftDirections = () => writeStory('', null, false, { path: '/directions', label: 'ChatGPT is drafting four directions for the story' })
function drawDirections() {
  const ds = reel.directions, box = $('#directions'), on = dirsOpen()
  box.hidden = !on
  if (!on) return
  const busy = waiting === 'story'
  box.classList.toggle('dim', busy)
  box.replaceChildren(
    el('div', { className: 'row' }, el('div', {}, el('h2', { textContent: 'Chọn một hướng · Pick a direction' }), ds.claim ? el('p', { className: 'hint', textContent: ds.claim }) : null), el('span', { className: 'grow' }),
      el('button', { textContent: 'Hướng khác · Other directions', disabled: busy, onclick: draftDirections }),
      ...reel.lines.length ? [el('button', { className: 'quiet', textContent: 'Keep the current story', disabled: busy, onclick: safely(async () => { reel = await api(R() + '/directions/close', 'POST', {}); draw() }) })] : []),
    el('ol', { className: 'dirs' }, ...ds.items.map((d, i) => el('li', {},
      el('h3', { lang: 'vi', textContent: d.vi_title || d.title }),
      el('p', { lang: 'vi', textContent: d.vi_premise }),
      d.vi_twist ? el('p', { lang: 'vi', className: 'twist' }, el('b', { textContent: 'Điểm bất ngờ: ' }), d.vi_twist) : null,
      el('details', {}, el('summary', { textContent: 'English' }), el('p', {}, el('b', { textContent: d.title + '. ' }), d.premise), el('p', { className: 'twist' }, d.twist)),
      el('button', { className: 'main', textContent: 'Viết hướng này · Write this one', disabled: busy, onclick: () => { writeStory('', null, false, { body: { direction: i }, label: `ChatGPT is writing “${d.title}”` }); go('story') } })))))
}
const CRITERIA = { causality: 'Cause and effect', turn: 'Turning point', proof: 'Proves the quote', escalation: 'Every picture new', quote: 'Earns the quote', natural: 'Natural', hook: 'Hook', surprise: 'Surprise' }
const ready = rv => rv && !rv.error && rv.score >= 8
function drawReview() {
  const rv = reel.review, box = $('#review')
  box.hidden = !reel.lines.length
  if (!reel.lines.length) return
  const busy = waiting === 'story'
  const again = el('button', { textContent: rv ? 'Review again' : 'Review the story', disabled: busy, onclick: () => reviewStory() })
  const nb = newsBox(), top = nb ? [nb] : []
  const prev = reel.previous, pscore = prev?.review && !prev.review.error ? prev.review.score : null
  const back = prev ? [el('button', { className: pscore != null && rv && !rv.error && pscore > rv.score ? 'main' : '', disabled: busy, title: 'The story as it was before the last rewrite. Press again to come back.',
    textContent: '↶ Earlier version' + (pscore != null ? ` (${pscore}/10)` : ''), onclick: () => goBack() })] : []
  if (!rv) return box.replaceChildren(...top, el('div', { className: 'rvhead' }, el('h2', { textContent: 'Editor’s review' }), el('span', { className: 'grow' }), ...back, again), el('p', { className: 'hint', textContent: 'A second AI reads the story as a strict editor: cause and effect, turning point, repeats, the quote, how natural it feels.' }))
  if (rv.error) return box.replaceChildren(...top, el('div', { className: 'rvhead' }, el('h2', { textContent: 'Editor’s review' }), el('span', { className: 'grow' }), ...back, again), el('p', { className: 'bad', textContent: rv.error }))
  if (rv.stale && !showOld) {                       // the story changed since: the old review no longer applies
    again.className = 'main'; again.textContent = 'Review the new version'
    return box.replaceChildren(...top, el('div', { className: 'rvhead' },
      el('div', {}, el('h2', { textContent: 'Editor’s review' }), el('p', { className: 'hint', textContent: `You changed the story, so the last review (${rv.score}/10${rv.by ? ', ' + rv.by : ''}) no longer applies.` })),
      el('span', { className: 'grow' }), el('button', { textContent: 'Show the old review', onclick: () => { showOld = true; drawReview() } }), ...back, again))
  }
  const fix = el('button', { className: ready(rv) ? '' : 'main', textContent: 'Fix these with ChatGPT', disabled: busy || rv.stale || (!rv.problems.length && rv.criteria.every(c => c.ok)), title: rv.stale ? 'This review is of an older version: review the new one first.' : '', onclick: () => writeStory('', null, true) })
  box.classList.toggle('dim', busy)
  box.replaceChildren(...top,
    el('div', { className: 'rvhead' },
      el('span', { className: 'score ' + (ready(rv) ? 'good' : rv.score >= 6 ? 'mid' : 'low'), textContent: rv.score + '/10' }),
      el('div', {}, el('h2', { textContent: 'Editor’s review' + (rv.by ? ' · ' + rv.by : '') + (rv.stale ? ' (of an older version)' : '') }), el('p', { textContent: rv.summary })),
      el('span', { className: 'grow' }), ...back, again, fix),
    ...rv.earlier?.length ? [el('details', { className: 'earlier' },
      el('summary', { textContent: `Problems from the last review (${rv.earlier_score ?? '?'}/10): ${rv.earlier.filter(x => x.solved).length} of ${rv.earlier.length} solved` }),
      el('ul', {}, ...rv.earlier.map(x => el('li', { className: x.solved ? 'ok' : 'no' }, el('b', { textContent: x.solved ? '✓ ' : '✗ ' }), x.problem + ' ', el('i', { textContent: x.note })))))] : [],
    el('ul', { className: 'criteria' }, ...rv.criteria.map(c => el('li', { className: c.ok ? 'ok' : 'no', title: c.note }, el('b', { textContent: (c.ok ? '✓ ' : '✗ ') + CRITERIA[c.name] }), el('span', { textContent: c.note })))),
    ...rv.problems.length ? [el('ol', { className: 'problems' }, ...rv.problems.map(x => el('li', {}, el('b', { textContent: x.line ? `Line ${x.line}: ` : 'Whole story: ' }), x.problem + ' ', el('i', { textContent: '→ ' + x.fix }))))] : [])
}
function selects(i, l) {
  const choose = (name, label, options) => el('label', { className: 'mini' }, label + ' ', el('select', { onchange: e => change({ lines: { [i]: { [name]: e.target.value } } }) }, ...options.map(o => new Option(o, o, o === l[name], o === l[name]))))
  const long = el('label', { className: 'mini' }, 'Length ', el('select', { onchange: e => change({ lines: { [i]: { seconds: +e.target.value } } }) },
    ...[0, 4, 6, 8].map(s => new Option(s ? s + ' s' : 'Auto', s, s === (l.seconds || 0), s === (l.seconds || 0)))))
  return el('div', { className: 'row minis' }, long, choose('motion', 'Movement', set.motions), choose('mood', 'Music', set.moods), choose('sound', 'Sound', set.sounds))
}
function row(i) {
  const l = reel.lines[i], flags = (reel.review?.problems || []).filter(x => x.line === i + 1)
  const fresh = rvNews?.id === reel.id && rvNews.changed.includes(i)
  return el('li', { className: 'storyline' + (flags.length && !reel.review.stale ? ' flagged' : '') + (fresh ? ' fresh' : ''), title: flags.map(x => x.problem).join('\n') },
    el('span', { className: 'num', textContent: i + 1 }),
    el('textarea', { className: 'cap', value: l.text, rows: 2, ariaLabel: `Line ${i + 1}`, oninput: e => change({ lines: { [i]: { text: e.target.value } } }) }),
    el('div', {}, el('textarea', { className: 'scene', value: l.picture, rows: 3, ariaLabel: `What to draw for line ${i + 1}`, oninput: e => change({ lines: { [i]: { picture: e.target.value } } }) }), selects(i, l)),
    el('div', { className: 'vi viline', lang: 'vi', hidden: true }))
}

// the story in Vietnamese, under each line (Claude translates it; it's kept with the reel until the story changes)
let viOn = localStorage.getItem('vi') === '1'
const viJob = {}, viError = {}                                     // by reel id
// A translation of another version of the story is never shown: it would not match the pictures.
// auto: translate a new or rewritten story by itself (not while you type: then it waits for "Dịch lại")
function drawVi(auto = true) {
  const has = reel.lines.length > 0, vi = reel.vi, busy = !!viJob[reel.id], err = viError[reel.id], on = viOn && has
  const fresh = !!vi && !vi.stale && vi.lines?.length === reel.lines.length
  if (on && auto && !fresh && !busy && !err && waiting !== 'story' && (step === 'story' || step === 'images')) return translate()
  const again = (main = true) => el('button', { className: main ? 'main' : 'quiet', textContent: busy ? 'Đang dịch…' : 'Dịch lại', disabled: busy || waiting === 'story', onclick: () => translate() })
  const note = () => busy ? [el('span', { className: 'hint', textContent: '● Claude đang dịch câu chuyện mới, khoảng 30 giây…' })]
    : err ? [el('span', { className: 'bad', textContent: err.message + ' ' }), again()]
    : [el('span', { className: 'hint', textContent: (vi ? 'Câu chuyện đã thay đổi. ' : 'Chưa có bản dịch. ') }), again()]
  const fill = (box, kids) => { if (!box) return; box.hidden = !on; box.classList.toggle('wait', !fresh); if (on) box.replaceChildren(...fresh ? kids() : note()) }
  if (step === 'images') return [...$('#strip').children].forEach((li, i) => fill(li.querySelector('.viline'), () => [vi.lines[i].text]))
  if (step !== 'story') return
  const btn = $('#vitoggle')
  btn.hidden = !has; btn.classList.toggle('on', viOn); btn.setAttribute('aria-pressed', String(viOn))
  $('#vititle').hidden = $('#vicast').hidden = !on || !fresh
  if (on && fresh) { $('#vititle').textContent = vi.title; $('#vicast').textContent = vi.characters }
  ;[...$('#lines').children].forEach((li, i) => fill(li.querySelector('.viline'), () => [el('b', { textContent: vi.lines[i].text }), el('span', { textContent: vi.lines[i].picture })]))
  const box = $('#vibox'); box.hidden = !on
  if (!on) return
  box.replaceChildren(el('div', { className: 'row' }, el('h2', { textContent: 'Câu chuyện bằng tiếng Việt' }), el('span', { className: 'grow' }), ...fresh ? [again(false)] : []),
    ...fresh ? [el('p', { className: 'viquote' }, el('b', { textContent: 'Câu trích dẫn: ' }), vi.quote), el('p', {}, el('b', { textContent: 'Ý câu chuyện: ' }), vi.meaning)] : [el('p', {}, ...note())])
}
async function translate(job) {
  const id = reel.id
  if (viJob[id]) return
  delete viError[id]; viJob[id] = job || 'starting'; drawVi()
  try {
    if (!job) { await flush(); job = viJob[id] = (await api(R() + '/translate', 'POST', {})).job }
    await follow(job)
  } catch (e) { viError[id] = e } finally { delete viJob[id] }
  if (reel.id === id) { reel.vi = (await api('reels/' + id)).vi; drawVi() }
}
$('#vitoggle').onclick = () => { viOn = !viOn; localStorage.setItem('vi', viOn ? '1' : '0'); drawVi() }

// 3. images
function drawImages() {
  const note = !reel.lines.length ? 'Write the story first.' : !reel.approved ? 'Read the story and press “The text is good” before drawing.' : ''
  $('#imgnote').hidden = !note; $('#imgnote').textContent = note
  $('#strip').replaceChildren(...reel.lines.map((_, i) => card(i)))
  drawVi()
}
function card(i) {
  const l = reel.lines[i], li = el('li', { className: 'line' })
  const text = el('textarea', { className: 'text', value: l.text, rows: 2, ariaLabel: `Text for picture ${i + 1}`, oninput: () => { change({ lines: { [i]: { text: text.value } } }); const c = li.querySelector('.cap'); if (c) c.textContent = text.value } })
  const scene = el('textarea', { id: 'p' + i, value: l.picture, rows: 6, oninput: () => change({ lines: { [i]: { picture: scene.value } } }) })
  li.append(el('div', { className: 'sheet', tabIndex: 0, ariaLabel: `Picture ${i + 1}` }), text, el('p', { className: 'vi viline', lang: 'vi', hidden: true }), el('div', { className: 'row tools' }), el('p', { className: 'bad', hidden: true }),
    el('details', {}, el('summary', { textContent: 'Scene, movement and sound' }), el('label', { htmlFor: 'p' + i, textContent: 'What to draw' }), scene,
      el('label', { htmlFor: 'a' + i, textContent: 'What happens in the clip (for Flow)' }), el('textarea', { id: 'a' + i, value: l.action || '', rows: 4, placeholder: 'Empty: Claude decides', oninput: e => change({ lines: { [i]: { action: e.target.value } } }) }), selects(i, l)))
  const s = li.firstChild
  const aim = () => { target = i; document.querySelectorAll('#strip .line.aim').forEach(x => x !== li && x.classList.remove('aim')); li.classList.add('aim') }
  s.onfocus = aim; li.onmouseenter = aim; li.addEventListener('focusin', aim)
  s.onclick = () => s.focus()
  s.ondragover = e => { e.preventDefault(); s.classList.add('drop') }
  s.ondragleave = () => s.classList.remove('drop')
  s.ondrop = e => { e.preventDefault(); s.classList.remove('drop'); if (e.dataTransfer.files[0]) addFile(i, e.dataTransfer.files[0]) }
  picture(i, li)
  return li
}
function picture(i, li = step === 'images' && $('#strip').children[i]) {
  if (!li) return
  const l = reel.lines[i], s = li.firstChild, busy = working[i]
  s.classList.toggle('bare', !l.has)
  const v = [l.has, l.text, reel.page_name].join('|'); let h = 0; for (const c of v) h = Math.imul(h, 31) + c.codePointAt(0) | 0
  s.replaceChildren(...l.has ? [el('img', { src: `/api/${R()}/lines/${i}/frame.jpg?v=${h}`, alt: l.text })] : [el('div', { className: 'cap', textContent: l.text }), el('div', { className: 'scene', textContent: l.picture }), el('div', { className: 'pastehint', textContent: 'Ctrl+V to paste a picture here' })],
    ...l.clip ? [el('span', { className: 'tag', textContent: 'Clip', title: 'This line is a moving clip' })] : [],
    ...l.marked ? [el('span', { className: 'tag', textContent: 'Gemini marker', title: 'This picture still has Gemini’s sparkle in the corner' })] : [],
    ...busy ? [el('div', { className: 'busy', textContent: busy })] : [])
  const e = errors[i], bad = li.querySelector('.bad')
  bad.hidden = !e; bad.textContent = e ? e.message : ''
  li.querySelector('.tools').replaceChildren(
    ...reel.approved ? [el('button', { textContent: l.has ? 'Draw again' : 'Draw', disabled: !!busy, onclick: () => drawLine(i) })] : [],
    ...l.has && !l.clip ? [el('button', { className: l.marked ? '' : 'quiet', textContent: 'Remove marker', disabled: !!busy, title: (set.clean_now === 'codex' ? 'Codex' : 'ChatGPT') + ' makes a copy without Gemini’s sparkle', onclick: () => cleanLine(i) })] : [],
    ...l.still ? [el('button', { className: 'quiet', textContent: l.clip ? 'Animate again' : 'Animate with Flow', disabled: !!busy, title: 'Google Flow turns the picture into a moving clip (5 credits). What happens is under “Scene, movement and sound”; Claude writes it if it’s empty.', onclick: () => animateLine(i) })] : [],
    ...l.clip ? [el('a', { className: 'button quiet', textContent: 'Play', target: '_blank', href: `/api/${R()}/lines/${i}/clip.mp4?v=${l.clip}` })] : [],
    ...l.clip && l.still ? [el('button', { className: 'quiet', textContent: 'Use the picture', disabled: !!busy, title: 'Put the clip aside and use the still picture again', onclick: safely(async () => { await flush(); const r = await api(`${R()}/lines/${i}/still`, 'POST', {}); reel.lines[i] = r.lines[i]; picture(i); bar() }) })] : [],
    ...e?.blocked ? [el('button', { textContent: 'Reword the scene', disabled: !!busy, onclick: () => rewordLine(i) })] : [],
    el('button', { className: 'quiet', textContent: 'Copy prompt', onclick: safely(() => copyPrompt(i)) }),
    el('button', { className: 'quiet', textContent: 'Paste', title: 'Put the picture on the clipboard here (or point at this card and press Ctrl+V)', disabled: !!busy, onclick: () => pasteLine(i) }),
    el('button', { className: 'quiet', textContent: 'Add picture', title: 'Choose a file. You can also drop a picture on the sheet', onclick: () => { target = i; $('#file').click() } }),
    ...l.clip_note ? [el('p', { className: 'hint clipnote', textContent: l.clip_note })] : [])
}

// 4. video
function drawVideo() {
  $('#vtitle').textContent = reel.title || reel.quote
  const src = `/api/${R()}/reel.mp4?v=${reel.video}`
  $('#video').hidden = $('#download').hidden = !reel.video; $('#novideo').hidden = !!reel.video
  if (reel.video && $('#video').getAttribute('src') !== src) $('#video').src = src
  $('#download').href = src + '&download'
  keep('#post', reel.post)
  showLog(); drawMusic()
}
// the music: written for the story, a file of your own, or the simple tune. Under a finished video it can change without drawing again
function drawMusic() {
  const m = reel.music, box = $('#music'), busy = !!waiting
  if (box.contains(document.activeElement) && document.activeElement.matches('textarea')) return
  const set = patch => safely(async () => { await flush(); reel = await api(R(), 'PUT', { music: patch }); drawMusic(); bar() })()
  const how = el('select', { ariaLabel: 'Music', disabled: busy, onchange: () => set({ mode: how.value }) },
    new Option('Theo câu chuyện, Claude soạn · Written for the story', 'story', false, m.mode === 'story'),
    new Option('File nhạc của tôi · My own file', 'file', false, m.mode === 'file'),
    new Option('Nhạc đơn giản · Simple tune', 'tune', false, m.mode === 'tune'))
  const parts = [how]
  let wish = null
  const label = () => m.mode === 'story' && wish?.value.trim() ? 'Soạn lại theo góp ý · Remake with my comment' : m.mode === 'story' ? 'Soạn nhạc mới · New music' : 'Dùng nhạc này · Use this music'
  const go = el('button', { title: 'Only the music changes. The pictures are not drawn again.', onclick: safely(async () => { if (m.mode === 'story') await api(R(), 'PUT', { music: { wish: wish.value } }); makeFilm(null, '/music') }) })
  const relabel = () => { go.textContent = label(); go.className = m.mode === 'story' && wish?.value.trim() ? 'main' : '' }
  if (m.mode === 'story') {
    wish = el('textarea', { id: 'musicwish', rows: 2, value: m.wish, disabled: busy, placeholder: 'Ví dụ: buồn hơn, chỉ piano, im lặng ở chữ Sorry · e.g. sadder, only piano', oninput: relabel,
      onkeydown: e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !go.disabled) go.click() },
      onchange: () => { m.wish = wish.value; safely(() => api(R(), 'PUT', { music: { wish: wish.value } }))() } })
    parts.push(el('label', { htmlFor: 'musicwish', textContent: 'Góp ý cho Claude · Your comment for the music' }), wish,
      el('p', { className: 'hint', textContent: 'Nút bên dưới gửi góp ý này cho Claude khi soạn lại. The button below sends this comment to Claude.' }))
    if (reel.score?.wish) parts.push(el('p', { className: 'hint lastwish' }, el('b', { textContent: 'Góp ý lần trước · Last comment: ' }), '“' + reel.score.wish + '”'))
    if (reel.score?.about) parts.push(el('p', { className: 'hint about', lang: 'vi', textContent: reel.score.about }))
    if (reel.score) parts.push(el('label', { className: 'keep', title: 'Make it again then draws the video anew but keeps this music. If a scene got longer or shorter, Claude only fits the music to it.' },
      el('input', { type: 'checkbox', checked: !!m.keep, disabled: busy, onchange: e => set({ keep: e.target.checked }) }), ' Giữ nhạc này khi làm lại video · Keep this music when making the video again'))
  }
  if (m.mode === 'file') {
    const pick = el('input', { type: 'file', accept: 'audio/*', hidden: true, onchange: safely(async () => { const f = new FormData(); f.append('file', pick.files[0]); reel = await api(R() + '/music/file', 'POST', f); drawMusic() }) })
    const from = el('input', { type: 'number', min: 0, step: 1, value: m.start, ariaLabel: 'Start at second', style: 'width:90px', onchange: () => set({ start: +from.value }) })
    parts.push(el('div', { className: 'row' }, pick, el('button', { textContent: m.file ? 'Đổi file · Change file' : 'Chọn file · Choose file', disabled: busy, onclick: () => pick.click() }), el('span', { className: 'soft', textContent: m.file || '' })),
      el('div', { className: 'row' }, el('span', { textContent: 'Bắt đầu từ giây · Start at second' }), from), el('p', { className: 'hint', textContent: 'Chỉ dùng nhạc bạn có quyền đăng. Use only music you may post.' }))
  }
  const ready = reel.video && (m.mode !== 'file' || m.file)
  parts.push(el('div', { className: 'row' },
    Object.assign(go, { disabled: busy || !ready }),
    ...reel.video_before ? [el('button', { className: 'quiet', textContent: '↶ Nhạc trước đó · Earlier music', disabled: busy, onclick: safely(async () => { reel = await api(R() + '/music/back', 'POST', {}); drawVideo() }) })] : []))
  relabel()
  box.replaceChildren(...parts)
}
function showLog() {
  $('#filmlog').hidden = !filmlog.length
  $('#filmlog').replaceChildren(...filmlog.slice(-8).map(t => el('li', { textContent: t })))
}

// ---------- the bar at the bottom: what to do next ----------
function bar() {
  const say = (t, ...acts) => { $('#say').textContent = t; $('#acts').replaceChildren(...acts) }
  const main = (textContent, onclick) => el('button', { className: 'main', textContent, onclick })
  const next = s => main('Next: ' + { direction: 'Direction', story: 'Story', images: 'Images', video: 'Video' }[s] + ' →', () => go(s))
  $('#progress').hidden = true
  if (waiting === 'story' || waiting === 'film') return
  if (step === 'style') {
    if (!reel.style) return say('Pick the art style for this reel, or make a new one.')
    return say(`This reel is drawn in “${styleOf()?.name || reel.style}”.`, next('direction'))
  }
  if (step === 'direction') {
    const err = errors.story?.message, others = el('button', { textContent: 'Other directions', title: 'ChatGPT proposes four new directions, unlike the ones turned down', onclick: draftDirections })
    if (!reel.quote.trim()) return say('Type the quote, or pick one of today’s quote ideas.', main('✦ Quote ideas for today', safely(async () => { if (!ideasOpen) await openIdeas(); $('#quoteideas').scrollIntoView({ block: 'start', behavior: 'smooth' }) })))
    if (dirsOpen()) return say(err || (reel.lines.length ? 'Pick a direction to replace the current story, or keep it.' : 'Pick a direction. ChatGPT then writes the whole story.'), others)
    if (!reel.lines.length) return say(err || 'Next: ChatGPT proposes four directions for the story. You pick one, then it writes it in full.', main('Draft 4 directions', draftDirections))
    return say(err || `The story is written${picked() ? ' from “' + (picked().vi_title || picked().title) + '”' : ''}.`, el('button', { textContent: 'New directions', title: 'Four new directions, unlike the ones turned down. The current story stays until you pick one.', onclick: draftDirections }), next('story'))
  }
  if (step === 'story') {
    if (!reel.lines.length) return say(errors.story?.message || 'Pick a direction first.', main('Go to Direction', () => go('direction')))
    const others = el('button', { className: 'quiet', textContent: 'Other directions', title: 'Go back to the Direction step for four new directions', onclick: () => { go('direction'); if (!dirsOpen()) draftDirections() } })
    if (!reel.approved) {
      const note = el('input', { placeholder: 'What feels off? For example: line 4 is strange', ariaLabel: 'What feels off?', onkeydown: e => { if (e.key === 'Enter') writeStory(note.value) } })
      const rv = reel.review, low = rv && !rv.error && !rv.stale && rv.score < 8
      const text = errors.story?.message || (low ? `The editor gave it ${rv.score}/10. Fix what it found, or say what feels off.` : `Read it from 1 to ${reel.lines.length}. Does it make sense?`)
      return say(text, note, el('button', { textContent: 'Rewrite', onclick: () => writeStory(note.value) }), others,
        low ? el('button', { textContent: 'The text is good', onclick: approve }) : main('The text is good', approve),
        ...low ? [main('Fix with ChatGPT', () => writeStory(note.value, null, true))] : [])
    }
    return say('The story is approved.', el('button', { className: 'quiet', textContent: 'Change the story', onclick: unapprove }), next('images'))
  }
  if (step === 'images') {
    if (!reel.approved) return say('Approve the story before drawing.', main('Go to the story', () => go('story')))
    if (batch) {
      const what = batch.kind === 'animate' ? `Google Flow is animating in its own browser window (don’t click in it). ${plural(stills().length, 'picture')} left, about 2 minutes each.` : batch.kind === 'draw' ? `Drawing. ${reel.lines.length - missing().length} of ${reel.lines.length} pictures are ready.` : `Removing markers. ${plural(marked().length, 'picture')} left.`
      return say(batch.stop ? 'Stopping when the current picture is done.' : what, el('button', { textContent: 'Stop after this one', disabled: batch.stop, onclick: () => { batch.stop = true; bar() } }))
    }
    const m = missing(), k = marked()
    if (m.length) {
      const who = el('select', { ariaLabel: 'Draw with', onchange: safely(async () => { set = await api('settings', 'PUT', { draw_with: who.value }); bar() }) },
        new Option('with Gemini web', 'web', false, set.draw_with === 'web'), new Option('with Gemini key', 'gemini', false, set.draw_with === 'gemini'), new Option('with Codex', 'codex', false, set.draw_with === 'codex'))
      const why = { web: `Gemini web draws them one by one in its own browser window (${set.web_mode || 'Gemini’s default'} model). Don’t click in that window.`, gemini: 'Google charges for each picture.', codex: 'Codex uses your ChatGPT plan.' }[set.draw_with]
      return say(`${plural(m.length, 'picture')} to draw. ${why}`, who, main(m.length === 1 ? 'Draw 1 picture' : `Draw ${m.length} pictures`, drawAll))
    }
    if (k.length) return say(`All drawn. ${plural(k.length, 'picture')} still ${k.length === 1 ? 'has' : 'have'} Gemini’s marker in the corner.`, el('button', { className: 'quiet', textContent: 'Keep the markers', onclick: () => go('video') }), main(`Remove ${k.length === 1 ? 'the marker' : k.length + ' markers'} with ${set.clean_now === 'codex' ? 'Codex' : 'ChatGPT'}`, cleanAll))
    const a = stills()
    if (a.length) return say(`All pictures are ready. Claude can move their parts for free in the next step, or Google Flow can turn them into real animation (5 credits and about 2 minutes each).`, el('button', { textContent: a.length === 1 ? 'Animate 1 with Flow' : `Animate ${a.length === reel.lines.length ? 'all' : 'the other'} ${a.length} with Flow`, onclick: animateAll }), next('video'))
    return say('All pictures are animated clips.', next('video'))
  }
  // video
  if (missing().length) return say(`${plural(missing().length, 'picture')} still to draw.`, main('Go to the images', () => go('images')))
  if (errors.film) return say(errors.film.message, main('Try again', () => makeFilm()))
  const k = marked().length, warn = k ? ` ${plural(k, 'picture')} still ${k === 1 ? 'has' : 'have'} Gemini’s marker.` : ''
  if (!reel.video) return say('Claude plans how the characters and the words move, then the app renders the video. It usually takes 5 to 15 minutes.' + warn, main('Make the video with Claude', () => makeFilm()))
  const again = `Runs everything again: Claude plans the movement${reel.music.mode === 'story' && reel.music.keep && reel.score ? ', your music stays' : reel.music.mode === 'story' ? ' and writes new music' : ''}, then the video is drawn. Your story and pictures stay.`
  say('Your video is ready.' + warn, ...reel.music.mode !== 'tune' ? [] : [el('button', { textContent: 'Try another tune', onclick: safely(async () => { change({ seed: Math.floor(Math.random() * 9973) }); makeFilm() }) })], Object.assign(main('Make it again', () => makeFilm()), { title: again }))
}
function progress(text, done, total) {
  $('#say').textContent = text; $('#acts').replaceChildren(); $('#progress').hidden = false
  const live = $('#review .rvbusy span'); if (live) live.textContent = text
  if (total) { $('#progress').max = total; $('#progress').value = done } else $('#progress').removeAttribute('value')
}

// ---------- the work ----------
async function writeStory(note = '', job, fix = false, how = {}) {
  const id = reel.id
  if (waiting) return
  if (!job && !reel.quote.trim()) { if (step !== 'direction') go('direction'); $('#quote').focus(); return toast('Type the quote first.') }
  waiting = 'story'; drafting = !!how.path; delete errors.story; rvNews = null; steps()
  const before = snapshot()
  try {
    const what = how.label || `ChatGPT is ${fix ? 'fixing the story' : 'writing and checking the facts'}`
    progress(how.label ? how.label + '.' : fix ? 'ChatGPT is fixing the story from the review.' : 'ChatGPT is writing. This usually takes a few minutes.')
    if (!job) { await flush(); job = (await api(R() + (how.path || '/story'), 'POST', { note, fix, ...how.body })).job }
    drawStoryBusy()
    await follow(job, j => progress(/review/i.test(j.text || '') ? `${j.text}. ${began(j.began)} so far.`
      : `${what}${set.write_with === 'web' ? ' in its browser window (don’t click in it)' : ''}. ${began(j.began)} so far; it usually takes a few minutes.`))
  } catch (e) { errors.story = e } finally { waiting = null; drafting = false }
  if (reel.id === id) { const e = errors.story; await refresh(id); if (e) { errors.story = e; bar() } else if (fix || note) news(before, true) }
  const o = [...$('#reels').options].find(o => o.value === id); if (o && reel.title) o.textContent = reel.title
}
const snapshot = () => ({ id: reel.id, score: reel.review && !reel.review.error ? reel.review.score : null, lines: reel.lines.map(l => l.text + '\n' + l.picture) })
function news(before, fix) {
  if (reel.id !== before.id) return
  const changed = reel.lines.map((l, i) => l.text + '\n' + l.picture !== before.lines[i] ? i : -1).filter(i => i >= 0)
  rvNews = { id: reel.id, from: before.score, to: reel.review && !reel.review.error ? reel.review.score : null, changed, fix, removed: Math.max(0, before.lines.length - reel.lines.length) }
  if (step === 'story') { drawStory(); $('#review').scrollIntoView({ behavior: 'smooth', block: 'start' }) }
  toast(fix ? 'The story is fixed and reviewed again.' : 'Reviewed again.')
}
function newsBox() {
  if (waiting === 'story') return el('div', { className: 'rvbusy' }, el('b', { textContent: '● Working: ' }), el('span', { textContent: $('#say').textContent || 'Starting' }))
  const n = rvNews
  if (!n || n.id !== reel.id) return null
  const score = n.from == null || n.to == null ? (n.to == null ? '' : `New score ${n.to}/10.`) : n.to === n.from ? `Score still ${n.to}/10.` : `Score ${n.from} → ${n.to}/10.`
  const what = !n.fix ? '' : n.changed.length ? ` Changed: line${n.changed.length > 1 ? 's' : ''} ${n.changed.map(i => i + 1).join(', ')} (marked green below).` : ' No line changed.'
  return el('div', { className: 'rvdone' }, el('b', { textContent: '✓ ' + (n.fix ? 'Fixed and reviewed again. ' : 'Reviewed again. ') }),
    el('span', { textContent: score + what + (n.removed ? ` ${n.removed} line${n.removed > 1 ? 's' : ''} removed.` : '') +
      (n.fix && n.from != null && n.to != null && n.to < n.from ? ' The earlier version scored higher: press “Earlier version” to go back to it.' : '') }),
    el('button', { className: 'x', textContent: '×', title: 'Hide', onclick: () => { rvNews = null; drawStory() } }))
}
let showOld = false   // show a review of an older version anyway
const goBack = safely(async () => {
  if (waiting) return
  await flush(); rvNews = null
  reel = await api(R() + '/previous', 'POST', {}); drawStory(); steps()
  toast('Back to the earlier version. Press “Earlier version” again to return.')
})
function drawStoryBusy() { if (step === 'story') drawReview() }
async function reviewStory() {
  const id = reel.id
  if (waiting) return
  waiting = 'story'; delete errors.story; rvNews = null; steps(); drawStoryBusy()
  const before = snapshot()
  try {
    await flush()
    progress('The editor is reading the story')
    await follow((await api(R() + '/review', 'POST', {})).job, j => progress(`${j.text || 'The editor is reading the story'}. ${began(j.began)} so far.`))
  } catch (e) { errors.story = e } finally { waiting = null }
  if (reel.id === id) { const e = errors.story; await refresh(id); if (e) { errors.story = e; bar() } else news(before, false) }
}
const approve = safely(async () => { await flush(); reel = await api(R(), 'PUT', { approved: true }); go('images') })
const unapprove = safely(async () => { await flush(); reel = await api(R(), 'PUT', { approved: false }); go('story') })

// one picture's background work: drawing it, or removing its marker
async function lineJob(i, path, label, job, body = {}) {
  const id = reel.id
  if (working[i]) return
  delete errors[i]; working[i] = label; picture(i)
  try {
    if (!job) { await flush(); job = (await api(`${R()}/lines/${i}/${path}`, 'POST', body)).job }
    await follow(job, j => { if (reel.id === id) { working[i] = (j.text || label) + ', ' + began(j.began); const b = step === 'images' && $('#strip').children[i]?.querySelector('.busy'); if (b) b.textContent = working[i] } })
    const r = await api('reels/' + id); if (reel.id === id) reel.lines[i] = r.lines[i]
  } catch (e) { if (reel.id === id) errors[i] = e }
  if (reel.id === id) { delete working[i]; picture(i); steps(); bar() }
}
const drawLine = i => lineJob(i, 'draw', 'Drawing')
const animateLine = async i => {
  await lineJob(i, 'animate', 'Animating')
  const box = $('#a' + i); if (box && document.activeElement !== box && reel.lines[i]) box.value = reel.lines[i].action || ''
}
const stills = () => reel.lines.map((_, i) => i).filter(i => reel.lines[i].still && !reel.lines[i].clip)
const animateAll = () => run('animate', stills(), animateLine, 1)
const cleanLine = i => lineJob(i, 'clean', 'Removing marker')
async function run(kind, queue, each, hands) {
  const b = batch = { kind, stop: false }, id = reel.id; bar(); steps()
  const fatal = i => errors[i] && !errors[i].blocked                // a sign-in problem or a limit would fail every time
  if (kind === 'draw' && queue[0] === 0) { await each(queue.shift()); if (fatal(0)) b.stop = true }   // the first picture sets the characters
  const hand = async () => { while (queue.length && !b.stop && reel.id === id) { const i = queue.shift(); await each(i); if (fatal(i)) b.stop = true } }
  await Promise.all(Array.from({ length: hands }, hand))
  batch = null; if (reel.id === id) { steps(); bar() }
}
const drawAll = () => run('draw', missing(), drawLine, set.draw_with === 'web' ? 1 : 2)
const cleanAll = () => run('clean', marked(), cleanLine, set.clean_now === 'codex' ? 2 : 1)
async function rewordLine(i) {
  const id = reel.id; delete errors[i]; working[i] = 'ChatGPT is rewording'; picture(i)
  try { await follow((await api(`${R()}/lines/${i}/reword`, 'POST', {})).job); const r = await api('reels/' + id); if (reel.id === id) reel.lines[i] = r.lines[i] } catch (e) { errors[i] = e }
  delete working[i]; if (reel.id !== id) return
  if (step === 'images') $('#strip').children[i].replaceWith(card(i))
  if (!errors[i]) drawLine(i)
}
async function makeFilm(job, path = '/film') {
  const id = reel.id
  if (waiting) return
  waiting = 'film'; delete errors.film; filmlog = []; let failed
  if (step !== 'video') go('video'); else { steps(); drawMusic() }
  try {
    progress('Starting')
    if (!job) { await flush(); job = (await api(R() + path, 'POST', {})).job }
    await follow(job, j => {
      const t = j.text || 'Starting'
      if (filmlog.at(-1) !== t) { filmlog.push(t); if (step === 'video' && reel.id === id) showLog() }
      progress(`${t} (${began(j.began)})`)
    })
  } catch (e) { failed = e } finally { waiting = null }
  if (reel.id === id) { await refresh(id); if (failed) { errors.film = failed; bar() } }
}
const addFile = safely(async (i, file) => { const f = new FormData(); f.append('file', file, file.name || 'pasted.png'); await flush(); reel = await api(`${R()}/lines/${i}/file`, 'POST', f); delete errors[i]; picture(i); steps(); bar(); toast(`Picture ${i + 1} added.`) })
async function copyPrompt(i) {
  await flush(); const p = await api(`${R()}/lines/${i}/prompt`)
  await navigator.clipboard.writeText(p.text)
  toast('Prompt copied.' + (p.attach.length ? ' Attach, in this order: ' + p.attach.join(', ') + '.' : ''))
}

// ---------- buttons ----------
$('#reels').onchange = safely(async e => { await flush(); await flushStyle(); batch && (batch.stop = true); await open(e.target.value) })
$('#new').onclick = safely(async () => { if (reel) await flush(); const r = await api('reels', 'POST', {}); await list(r.id, 'style') })
document.querySelectorAll('[data-close]').forEach(b => b.onclick = () => b.closest('dialog').close())
$('#ideasbtn').onclick = safely(openIdeas)
$('#quote').oninput = e => { change({ quote: e.target.value }); steps(); if (!reel.lines.length) bar() }
$('#idea').oninput = e => change({ idea: e.target.value })
$('#post').oninput = e => change({ post: e.target.value })
$('#characters').oninput = e => change({ characters: e.target.value })
$('#copypost').onclick = safely(async () => { await navigator.clipboard.writeText($('#post').value); toast('Text copied.') })
$('#remove').onclick = safely(async () => { if (confirm(`Delete “${reel.title || reel.quote || reel.id}”, with its pictures and video? You can’t undo this.`)) { pending = {}; clearTimeout(saver); await api(R(), 'DELETE'); await list() } })
$('#file').onchange = e => { if (e.target.files[0]) addFile(target, e.target.files[0]); e.target.value = '' }
$('#stfile').onchange = e => { addSamples([...e.target.files]); e.target.value = '' }
$('#stname').oninput = e => { styleChange({ name: e.target.value }); $('#sttitle').textContent = e.target.value }
$('#stprompt').oninput = e => styleChange({ prompt: e.target.value })
$('#stnotes').oninput = e => styleChange({ notes: e.target.value })
$('#stcolour').onchange = e => styleChange({ colour_last: e.target.checked })
$('#stanalyze').onclick = analyze
$('#stclose').onclick = safely(async () => { await flushStyle(); editing = null; drawStyles() })
$('#stuse').onclick = () => useStyle(editing)
$('#stdelete').onclick = safely(async () => {
  const st = styles.find(s => s.id === editing)
  if (!confirm(`Delete the style “${st.name}” and its samples? Reels that use it switch to the first style.`)) return
  stylePending = null; clearTimeout(styleSaver)
  await api('styles/' + st.id, 'DELETE'); editing = null; await loadStyles(); await refresh()
})
const zone = $('#stsamples')
zone.ondragover = e => { e.preventDefault(); zone.classList.add('drop') }
zone.ondragleave = () => zone.classList.remove('drop')
zone.ondrop = e => { e.preventDefault(); zone.classList.remove('drop'); addSamples([...e.dataTransfer.files].filter(f => f.type.startsWith('image/'))) }
// pictures on the clipboard: some apps fill `files`, others only `items`
function clipFiles(dt) {
  const files = [...dt.files]
  if (!files.length) for (const it of dt.items || []) if (it.kind === 'file') { const f = it.getAsFile(); if (f) files.push(f) }
  return files.filter(f => /^(image|video)\//.test(f.type))
}
// the Paste button: reads the clipboard directly (the browser may ask once for permission)
async function clipboardPictures(where) {
  let items
  try { items = await navigator.clipboard.read() } catch { toast(`The browser didn’t allow reading the clipboard. Click ${where} and press Ctrl+V instead.`); return [] }
  const files = []
  for (const it of items) {
    const type = it.types.find(t => t.startsWith('image/'))
    if (type) { const b = await it.getType(type); files.push(new File([b], 'pasted.' + type.split('/')[1], { type })) }
  }
  if (!files.length) toast('There’s no picture on the clipboard. Copy one first (for example right-click a picture, Copy image).')
  return files
}
const pasteSamples = safely(async () => { const files = await clipboardPictures('in the samples box'); if (files.length) addSamples(files) })
const pasteLine = safely(async i => { const [f] = await clipboardPictures('the picture'); if (f) addFile(i, f) })
document.onpaste = e => {
  const files = clipFiles(e.clipboardData)
  if (!files.length || !reel || document.querySelector('dialog[open]')) return
  e.preventDefault()
  if (step === 'style') return editing ? addSamples(files.filter(f => f.type.startsWith('image/'))) : toast('Open a style with Edit, then paste its sample pictures.')
  if (step !== 'images' || target == null || !reel.lines[target]) return toast('Go to Images, point at the picture you want to replace, then paste.')
  if (working[target]) return toast(`Picture ${target + 1} is busy. Wait for it to finish, then paste.`)
  addFile(target, files[0])
}

// ---------- settings ----------
$('#settings').onclick = safely(async () => {
  set = await api('settings')
  $('#skey').value = ''; $('#skey').placeholder = set.has_key ? 'Saved, ends in ' + set.key_end : 'Paste your key'
  $('#sforget').hidden = !set.has_key
  $('#sdraw').value = set.draw_with; $('#swrite').value = set.write_with; $('#sreview').value = set.review_with; $('#sclaude-model').value = set.claude_model; $('#sclean').value = set.clean_with; $('#smode').value = set.web_mode
  for (const k of SITES) for (const [f, key] of Object.entries(SITE_FIELDS)) { $(`#s${k}-${f}`).value = set[`${k}_${key}`]; if (f === 'port') $(`#s${k}-port`).placeholder = set.ports[k] }
  $('#ssize').value = set.picture_size; $('#sname').value = set.page_name; $('#svideo').value = set.video_prompt; $('#sflowdir').value = set.flow_dir
  $('#smodel').replaceChildren(new Option('Best one for this key', ''), ...set.gemini_model ? [new Option(set.gemini_model, set.gemini_model, true, true)] : [])
  const rows = { '#sweb-gemini': 'the Gemini browser', '#sweb-chatgpt': 'the ChatGPT browser', '#scodex': 'Codex', '#sclaude': 'Claude Code', '#sflow': 'Google Flow', '#sgemini': 'the Gemini key' }
  for (const [s, n] of Object.entries(rows)) { $(s).className = 'state'; $(s).textContent = 'Checking ' + n }
  $('#setbox').showModal()
  const c = await api('check')
  const show = (s, ok, text) => { $(s).className = 'state ' + (ok ? 'ok' : 'no'); $(s).textContent = text }
  for (const k of SITES) show('#sweb-' + k, c.web[k].ok, c.web[k].text)
  show('#scodex', c.codex.ok, 'Codex (optional): ' + c.codex.text)
  show('#sclaude', c.claude.ok, 'Claude Code, for the video: ' + c.claude.text)
  show('#sflow', c.flow.ok, 'Google Flow (optional): ' + c.flow.text)
  show('#sgemini', c.gemini.ok, 'Gemini key (optional): ' + (c.gemini.ok ? 'Ready' : c.gemini.text))
  if (!set.has_key) $('#sgemini').className = 'state'
  $('#smodel').replaceChildren(new Option('Best one for this key' + (c.gemini.models[0] ? ` (${c.gemini.models[0]})` : ''), ''), ...c.gemini.models.map(m => new Option(m, m, false, m === set.gemini_model)))
})
document.querySelectorAll('[data-signin]').forEach(b => b.onclick = safely(async () => {
  const k = b.dataset.signin, name = k === 'gemini' ? 'Gemini' : 'ChatGPT'
  await saveSettings()          // so a changed browser or profile is the one that opens
  b.disabled = true; try { await api('browser/' + k, 'POST', {}); toast(`${name} is open in its browser. Sign in there once, then come back.`) } finally { b.disabled = false }
}))
$('#sforget').onclick = safely(async () => { set = await api('settings', 'PUT', { forget_key: true }); $('#skey').placeholder = 'Paste your key'; $('#sforget').hidden = true; toast('Key removed.') })
$('#sreset').onclick = () => $('#svideo').value = set.default_video_prompt
async function saveSettings() {
  const b = { gemini_key: $('#skey').value, gemini_model: $('#smodel').value, picture_size: $('#ssize').value, page_name: $('#sname').value, draw_with: $('#sdraw').value,
    write_with: $('#swrite').value, review_with: $('#sreview').value, claude_model: $('#sclaude-model').value, clean_with: $('#sclean').value, web_mode: $('#smode').value, video_prompt: $('#svideo').value, flow_dir: $('#sflowdir').value }
  for (const k of SITES) for (const [f, key] of Object.entries(SITE_FIELDS)) b[`${k}_${key}`] = $(`#s${k}-${f}`).value
  set = await api('settings', 'PUT', b)
}
$('#setbox form').onsubmit = safely(async e => {
  e.preventDefault(); const name = $('#sname').value
  await saveSettings()
  $('#setbox').close(); if (reel) { if (reel.page_name !== name) { await flush(); await api(R(), 'PUT', { page_name: name }) } await refresh() } toast('Settings saved.')
})
addEventListener('beforeunload', () => { if (reel && Object.keys(pending).length) fetch('/api/' + R(), { method: 'PUT', keepalive: true, headers: { 'X-Reel-Desk': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(pending) }) })
safely(async () => { [set] = await Promise.all([api('settings'), loadStyles()]); const [id, s] = location.hash.slice(1).split('/'); await list(id, s) })()
