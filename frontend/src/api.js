const API = '/api'

export async function checkConnection({ baseUrl, apiKey, model }) {
  const fd = new FormData()
  fd.append('base_url', baseUrl)
  fd.append('api_key', apiKey)
  fd.append('model', model)
  const r = await fetch(API + '/check', { method: 'POST', body: fd })
  return r.json()
}

export async function ocrStatus() {
  const r = await fetch(API + '/ocr-status')
  return r.json()
}

export async function gradeBatch({ config, batch, jobId }) {
  const fd = new FormData()
  fd.append('base_url', config.baseUrl)
  fd.append('api_key', config.apiKey)
  fd.append('model', config.model)
  fd.append('subject', batch.subject)
  fd.append('total_score', batch.totalScore)
  fd.append('extra_req', batch.extraReq || '')
  fd.append('batch_name', batch.name)
  fd.append('class_name', batch.className || '')
  fd.append('student_name', batch.studentName || '')
  fd.append('mode', batch.mode || 'smart')
  if (jobId) fd.append('job_id', jobId) // 切题批改中断用：与 /api/grade/cancel 配对
  for (const p of batch.photos) fd.append('files', p.file, p.file.name)
  const r = await fetch(API + '/grade', { method: 'POST', body: fd })
  if (!r.ok) {
    const e = await r.json().catch(() => ({}))
    throw new Error(typeof e.detail === 'string' ? e.detail : ('HTTP ' + r.status))
  }
  const data = await r.json()
  data.batchId = batch.id // 用批次ID关联标注与照片，避免同名批次串数据
  data.totalScore = batch.totalScore
  return data
}

// 整页直读流式批改（SSE）：onEvent 收进度事件（page_nos/page_group/overall/done）
export async function gradeFullpageStream({ config, batch, onEvent }) {
  const fd = new FormData()
  fd.append('base_url', config.baseUrl)
  fd.append('api_key', config.apiKey)
  fd.append('model', config.model)
  fd.append('subject', batch.subject)
  fd.append('total_score', batch.totalScore)
  fd.append('extra_req', batch.extraReq || '')
  fd.append('batch_name', batch.name)
  fd.append('class_name', batch.className || '')
  fd.append('student_name', batch.studentName || '')
  for (const p of batch.photos) fd.append('files', p.file, p.file.name)
  const r = await fetch(API + '/grade/stream', { method: 'POST', body: fd })
  if (!r.ok || !r.body) {
    const e = await r.json().catch(() => ({}))
    throw new Error(typeof e.detail === 'string' ? e.detail : ('HTTP ' + r.status))
  }
  const reader = r.body.getReader()
  const dec = new TextDecoder()
  let buf = ''
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buf += dec.decode(value, { stream: true })
    let idx
    while ((idx = buf.indexOf('\n\n')) >= 0) {
      const chunk = buf.slice(0, idx).trim()
      buf = buf.slice(idx + 2)
      if (chunk.startsWith('data: ')) {
        try { onEvent(JSON.parse(chunk.slice(6))) } catch { /* 跳过坏帧 */ }
      }
    }
  }
}

// 中断整页直读批改（已读出的题目保留算分入库）
export async function gradeCancel(jobId) {
  const r = await fetch(API + '/grade/cancel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id: jobId }),
  })
  return r.json()
}

// ---------------- 学习档案 ----------------

export async function archiveClasses() {
  const r = await fetch(API + '/archive/classes')
  return r.json()
}

export async function archiveSubjects() {
  const r = await fetch(API + '/archive/subjects')
  return r.json()
}

export async function archiveStudents(classId) {
  const r = await fetch(API + '/archive/students?class_id=' + encodeURIComponent(classId))
  return r.json()
}

export async function archiveOverview() {
  const r = await fetch(API + '/archive/overview')
  return r.json()
}

export async function archiveStudent(studentId, subject) {
  const q = subject ? ('&subject=' + encodeURIComponent(subject)) : ''
  const r = await fetch(API + '/archive/student/' + studentId + '?_=1' + q)
  return r.json()
}

export async function archiveClass(classId, subject) {
  const q = subject ? ('&subject=' + encodeURIComponent(subject)) : ''
  const r = await fetch(API + '/archive/class/' + classId + '?_=1' + q)
  return r.json()
}

export async function archiveAiAnalysis({ scope, id, subject, baseUrl, apiKey, model }) {
  const q = new URLSearchParams({
    scope,
    id: String(id),
    subject: subject || '',
    base_url: baseUrl || '',
    api_key: apiKey || '',
    model: model || '',
  })
  const r = await fetch(API + '/archive/ai-analysis?' + q.toString())
  return r.json()
}

export async function archiveDeleteClass(classId) {
  const r = await fetch(API + '/archive/class/' + classId, { method: 'DELETE' })
  return r.json()
}

export async function archiveDeleteStudent(studentId) {
  const r = await fetch(API + '/archive/student/' + studentId, { method: 'DELETE' })
  return r.json()
}

// ---------------- 教案生成 ----------------

export async function lessonGenerate(payload) {
  const r = await fetch(API + '/lesson/generate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return r.json()
}

export async function lessonList() {
  const r = await fetch(API + '/lesson/list')
  return r.json()
}

export async function lessonGet(id) {
  const r = await fetch(API + '/lesson/' + id)
  return r.json()
}

export async function lessonDelete(id) {
  const r = await fetch(API + '/lesson/' + id, { method: 'DELETE' })
  return r.json()
}

/** 导出 PPT：返回 { blob, filename }，失败抛错（后端返回 JSON error 时） */
export async function lessonPptx(payload) {
  const r = await fetch(API + '/lesson/pptx', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  const ct = r.headers.get('content-type') || ''
  if (ct.includes('application/json')) {
    const j = await r.json()
    throw new Error(j.error || '导出失败')
  }
  const disp = r.headers.get('content-disposition') || ''
  const m = /filename\*=UTF-8''([^;]+)/.exec(disp)
  const filename = m ? decodeURIComponent(m[1]) : '教案.pptx'
  return { blob: await r.blob(), filename }
}

// ---------------- 掌握评估 ----------------

export async function masterySave(payload) {
  const r = await fetch(API + '/mastery', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return r.json()
}

export async function masteryStudent(studentId, subject) {
  const q = subject ? ('&subject=' + encodeURIComponent(subject)) : ''
  const r = await fetch(API + '/mastery/student/' + studentId + '?_=1' + q)
  return r.json()
}

export async function masteryDelete(id) {
  const r = await fetch(API + '/mastery/' + id, { method: 'DELETE' })
  return r.json()
}

export async function masteryConfirm(id) {
  const r = await fetch(API + '/mastery/' + id + '/confirm', { method: 'POST' })
  return r.json()
}

export async function masteryClass(classId, subject) {
  const q = subject ? ('&subject=' + encodeURIComponent(subject)) : ''
  const r = await fetch(API + '/mastery/class/' + classId + '?_=1' + q)
  return r.json()
}

// ---------------- 知识库 ----------------

export async function kbUpload({ file, title, subject, grade }) {
  const fd = new FormData()
  fd.append('file', file)
  fd.append('title', title || '')
  fd.append('subject', subject || '')
  fd.append('grade', grade || '')
  const r = await fetch(API + '/kb/upload', { method: 'POST', body: fd })
  return r.json()
}

export async function kbDocs() {
  const r = await fetch(API + '/kb/docs')
  return r.json()
}

export async function kbDelete(id) {
  const r = await fetch(API + '/kb/' + id, { method: 'DELETE' })
  return r.json()
}

export async function kbReingest(id) {
  const r = await fetch(API + '/kb/reingest/' + id, { method: 'POST' })
  return r.json()
}

export async function kbSearch(q, subject, topK) {
  const p = new URLSearchParams({ q, subject: subject || '', top_k: String(topK || 4) })
  const r = await fetch(API + '/kb/search?' + p.toString())
  return r.json()
}

// ---------------- 错题本 + 举一反三 ----------------

export async function mistakesList({ studentId, classId, subject, tag, limit } = {}) {
  const p = new URLSearchParams()
  if (studentId) p.set('student_id', String(studentId))
  if (classId) p.set('class_id', String(classId))
  if (subject) p.set('subject', subject)
  if (tag) p.set('tag', tag)
  p.set('limit', String(limit || 100))
  const r = await fetch(API + '/mistakes?' + p.toString())
  return r.json()
}

export function mistakeImgUrl(itemId) {
  return API + '/mistakes/img/' + itemId
}

export async function mistakeRestore(itemId, { baseUrl, apiKey, model }) {
  const r = await fetch(API + '/mistakes/' + itemId + '/restore', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ base_url: baseUrl, api_key: apiKey, model }),
  })
  return r.json()
}

export async function mistakeVariants(itemId, { baseUrl, apiKey, model, count }) {
  const r = await fetch(API + '/mistakes/' + itemId + '/variants', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ base_url: baseUrl, api_key: apiKey, model, count }),
  })
  return r.json()
}

export async function mistakeVariantsList(itemId) {
  const r = await fetch(API + '/mistakes/' + itemId + '/variants')
  return r.json()
}

export async function mistakeDelete(itemId) {
  const r = await fetch(API + '/mistakes/' + itemId, { method: 'DELETE' })
  return r.json()
}

export async function mistakeBatchDelete(ids) {
  const r = await fetch(API + '/mistakes/batch_delete', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ids }),
  })
  return r.json()
}

export async function mistakeManual(payload) {
  const r = await fetch(API + '/mistakes/manual', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return r.json()
}

// ---------------- 作文批改 ----------------

export async function essayGrade({ files, text, baseUrl, apiKey, model, subject,
  totalScore, gradeLevel, title, className, studentName }) {
  const fd = new FormData()
  fd.append('base_url', baseUrl)
  fd.append('api_key', apiKey)
  fd.append('model', model)
  fd.append('subject', subject || '语文')
  fd.append('total_score', String(totalScore || 100))
  fd.append('grade_level', gradeLevel || '')
  fd.append('title', title || '')
  fd.append('class_name', className || '')
  fd.append('student_name', studentName || '')
  if (text) fd.append('text', text)
  for (const f of files || []) fd.append('files', f, f.name)
  const r = await fetch(API + '/essay/grade', { method: 'POST', body: fd })
  return r.json()
}

export async function essayList({ studentId, classId, limit } = {}) {
  const p = new URLSearchParams()
  if (studentId) p.set('student_id', String(studentId))
  if (classId) p.set('class_id', String(classId))
  p.set('limit', String(limit || 20))
  const r = await fetch(API + '/essay/list?' + p.toString())
  return r.json()
}

export async function essayGet(id) {
  const r = await fetch(API + '/essay/' + id)
  return r.json()
}

export async function essayDelete(id) {
  const r = await fetch(API + '/essay/' + id, { method: 'DELETE' })
  return r.json()
}

// ---------------- 教师助手 ----------------

export async function copilotScenarios() {
  const r = await fetch(API + '/copilot/scenarios')
  return r.json()
}

export async function copilotGenerate(payload) {
  const r = await fetch(API + '/copilot/generate', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  return r.json()
}

export async function copilotHistory(scenario) {
  const q = scenario ? ('?scenario=' + encodeURIComponent(scenario)) : ''
  const r = await fetch(API + '/copilot/history' + q)
  return r.json()
}

export async function copilotHistoryGet(id) {
  const r = await fetch(API + '/copilot/history/' + id)
  return r.json()
}

export async function copilotHistoryDelete(id) {
  const r = await fetch(API + '/copilot/history/' + id, { method: 'DELETE' })
  return r.json()
}
