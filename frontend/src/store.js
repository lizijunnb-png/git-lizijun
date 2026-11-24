import { reactive } from 'vue'
import { ElMessage } from 'element-plus'
import * as api from './api.js'
import { compressImage, rotateBlob } from './utils/image.js'

const LS_KEY = 'hwg-config'

function loadConfig() {
  const def = {
    baseUrl: 'http://192.168.2.121:8001', apiKey: 'sk-aaaa222333', model: 'omniedu-27b',
    // 教案生成独立 API：留空则跟随上方批改服务配置
    lessonBaseUrl: '', lessonApiKey: '', lessonModel: '',
    subject: '数学', totalScore: 100, extraReq: '',
  }
  try {
    return { ...def, ...JSON.parse(localStorage.getItem(LS_KEY) || '{}') }
  } catch {
    return def
  }
}

/** 教案生成实际使用的 API 配置：独立配置优先，否则跟随批改服务。 */
export function lessonApi() {
  const c = state.config
  if (c.lessonBaseUrl && c.lessonModel) {
    return { baseUrl: c.lessonBaseUrl, apiKey: c.lessonApiKey || '', model: c.lessonModel }
  }
  return { baseUrl: c.baseUrl, apiKey: c.apiKey || '', model: c.model }
}

export const state = reactive({
  config: loadConfig(),
  server: { ok: false, models: [], hint: '' },
  ocr: { available: false, error: '' },
  batches: [],
  results: [],
  grading: false,
  statusText: '',
  showConfig: false,
  view: 'grade', // 'grade' 批改 | 'archive' 学习档案
  markResult: null, // 正在标注视图查看的 result
})

let _bid = 0
let _pid = 0

export function newBatch(name) {
  const seq = state.batches.length + 1
  // 返回 reactive 对象：调用方（拖拽/点击建批）持有原始引用也能触发视图更新
  return reactive({
    id: 'b' + ++_bid,
    name: name || `批次 ${seq}`,
    subject: state.config.subject,
    totalScore: state.config.totalScore,
    extraReq: '',
    className: '',   // 学习档案：班级（可选，填了才入班级/学生档案）
    studentName: '', // 学习档案：学生（可选，需先选班级）
    mode: 'smart',   // smart=OCR切题+圈注；fullpage=整页直读（多模态转写，无圈注）
    photos: [],
  })
}

export function defaultName() {
  return `批次 ${state.batches.length + 1}`
}

export function saveConfig() {
  localStorage.setItem(LS_KEY, JSON.stringify(state.config))
}

export async function testServer() {
  const { baseUrl, apiKey, model } = state.config
  if (!baseUrl || !model) {
    state.server = { ok: false, models: [], hint: '请先填写服务地址与模型名' }
    return
  }
  const r = await api.checkConnection({ baseUrl, apiKey, model })
  state.server = {
    ok: !!r.reachable,
    models: r.models || [],
    hint: r.hint || (r.reachable ? '连接成功' : '无法连接'),
  }
}

export async function testOcr() {
  const r = await api.ocrStatus().catch(() => ({ available: false, error: '请求失败' }))
  state.ocr = { available: !!r.available, error: r.error || '' }
}

export async function addPhotos(batch, fileList) {
  for (const f of fileList) {
    if (!f.type.startsWith('image/')) continue
    // 先用原图立即占位显示，后台压缩完成后无缝替换（避免拖拽后缩略图迟迟不出）
    const p = reactive({ id: 'p' + ++_pid, file: f, url: URL.createObjectURL(f) })
    batch.photos.push(p)
    const compressed = await compressImage(f)
    if (compressed && compressed !== f) {
      URL.revokeObjectURL(p.url)
      p.file = compressed
      p.url = URL.createObjectURL(compressed)
    }
  }
}

export function removePhoto(batch, photo) {
  const i = batch.photos.indexOf(photo)
  if (i > -1) {
    URL.revokeObjectURL(photo.url)
    batch.photos.splice(i, 1)
  }
}

export async function rotatePhoto(batch, photo, deg = 90) {
  const rotated = await rotateBlob(photo.file, deg)
  if (!rotated || rotated === photo.file) return
  URL.revokeObjectURL(photo.url)
  photo.file = rotated
  photo.url = URL.createObjectURL(rotated)
}

export function photoUrls(batchId) {
  const b = state.batches.find((x) => x.id === batchId)
  return b ? b.photos.map((p) => p.url) : []
}

// 整页直读：流式批改，结果行先插入、题目随事件逐个出现
async function gradeFullpageLive(b) {
  const row = reactive({
    batch_name: b.name,
    batchId: b.id,
    photo_count: b.photos.length,
    totalScore: b.totalScore,
    subject: b.subject,
    score: null,
    comment: '',
    recognized: '正在读图列题号...',
    marks: [],
    mode: 'fullpage',
    questions: [],
    expected: 0,
    status: '批改中',
  })
  state.results.push(row)
  try {
    await api.gradeFullpageStream({
      config: state.config,
      batch: b,
      onEvent(ev) {
        if (ev.type === 'start') {
          row.jobId = ev.job_id
        } else if (ev.type === 'page_nos') {
          row.expected = (row.expected || 0) + ev.nos.length
          row.recognized = `第${ev.page}页识别到 ${ev.nos.length} 道题，正在逐题转写批改...`
        } else if (ev.type === 'page_group') {
          row.questions.push(...ev.questions)
          row.recognized = `已读出 ${row.questions.length} 道题...`
        } else if (ev.type === 'overall') {
          row.comment = ev.comment
        } else if (ev.type === 'done') {
          Object.assign(row, ev.result, { status: '', batchId: b.id, totalScore: b.totalScore })
          if (ev.result.interrupted) row.status = '已中断'
        }
      },
    })
  } catch (e) {
    Object.assign(row, { error: '请求失败：' + e.message, status: '' })
  } finally {
    if (row.status === '批改中') row.status = ''
  }
}

/** 中断整页直读批改（已读出的题目保留算分入库） */
export async function stopGrading(row) {
  if (!row.jobId) return
  try {
    const r = await api.gradeCancel(row.jobId)
    if (r.error) { ElMessage.error(r.error); return }
    row.recognized = '正在中断：等待已发出的请求结束...'
  } catch (e) {
    ElMessage.error('中断失败：' + e.message)
  }
}

export async function gradeAll() {
  const valid = state.batches.filter((b) => b.photos.length > 0)
  if (!valid.length || state.grading) return
  state.grading = true
  state.results = []
  state.statusText = `准备批改 ${valid.length} 个批次...`
  try {
    for (let i = 0; i < valid.length; i++) {
      const b = valid[i]
      state.statusText = `正在批改第 ${i + 1}/${valid.length} 批：${b.name}（${b.photos.length} 张，${b.subject}，满分 ${b.totalScore}）`
      if (b.mode === 'fullpage') {
        await gradeFullpageLive(b)
        continue
      }
      // 切题批改：也先插结果行（显示"批改中"和停止按钮），job_id 由前端生成随请求带上
      const row = reactive({
        batch_name: b.name,
        batchId: b.id,
        photo_count: b.photos.length,
        totalScore: b.totalScore,
        subject: b.subject,
        score: null,
        comment: '',
        recognized: '正在 OCR 定位与切题...',
        marks: [],
        mode: 'smart',
        status: '批改中',
        jobId: 'j' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8),
      })
      state.results.push(row)
      try {
        const data = await api.gradeBatch({ config: state.config, batch: b, jobId: row.jobId })
        Object.assign(row, data, { status: '' })
      } catch (e) {
        Object.assign(row, {
          error: '请求失败：' + e.message,
          status: '',
        })
      }
    }
  } finally {
    state.grading = false
    state.statusText = ''
  }
}

export function exportCsv() {
  if (!state.results.length) return
  const rows = [['批次', '学科', '满分', '照片数', '评分', '评语', '辨认摘要', '错误']]
  state.results.forEach((r) => {
    rows.push([
      r.batch_name,
      r.subject || '',
      r.totalScore || '',
      r.photo_count,
      r.score ?? '',
      r.comment || '',
      r.recognized || '',
      r.error || '',
    ])
  })
  const csv =
    '﻿' +
    rows
      .map((r) => r.map((c) => `"${String(c ?? '').replace(/"/g, '""')}"`).join(','))
      .join('\r\n')
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `批改结果_${new Date().toISOString().slice(0, 10)}.csv`
  a.click()
}
