<template>
  <div class="lesson-page layout layout-archive">
    <div class="lp-form card">
      <div class="lp-title">教案生成</div>

      <!-- 生成方式 -->
      <div class="mode-row">
        <el-radio-group v-model="mode" size="small">
          <el-radio-button value="prompt">提示词生成</el-radio-button>
          <el-radio-button value="weak">弱项分析生成</el-radio-button>
        </el-radio-group>
      </div>

      <template v-if="mode === 'weak'">
        <div class="weak-hint">基于学习档案的薄弱知识点统计（错误归因聚合）生成针对性教案，不依赖试卷扫描。</div>
        <label class="f-label">班级</label>
        <el-select v-model="clsId" placeholder="选择班级" filterable style="width: 100%" @change="onClassChange">
          <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <label class="f-label">学生（可选，不选则按全班薄弱点）</label>
        <el-select v-model="stuId" placeholder="全班" filterable clearable style="width: 100%">
          <el-option v-for="s in stuOptions" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
      </template>

      <label class="f-label">科目</label>
      <el-input v-model="subject" placeholder="化学" size="small" />

      <div class="row2">
        <div style="flex: 1">
          <label class="f-label">年级</label>
          <el-input v-model="grade" placeholder="九年级" size="small" />
        </div>
        <div style="flex: 1">
          <label class="f-label">课时（分钟）</label>
          <el-input-number v-model="duration" :min="20" :max="120" :step="5" size="small" style="width: 100%" />
        </div>
      </div>

      <label class="f-label">课题 / 知识点 {{ mode === 'weak' ? '（可留空，按薄弱点自动定）' : '' }}</label>
      <el-input v-model="topic" type="textarea" :rows="2" placeholder="如：分子与原子" size="small" />

      <label class="f-label">额外要求（可选）</label>
      <el-input v-model="extraReq" type="textarea" :rows="2" placeholder="如：面向基础较弱的班级，多用生活化例子" size="small" />

      <el-button type="primary" style="width: 100%; margin-top: 10px" :loading="generating" @click="generate">
        {{ generating ? '生成中（约 20~60 秒）…' : '生成教案与习题' }}
      </el-button>
      <div v-if="err" class="lp-err">{{ err }}</div>
    </div>

    <div class="lp-result">
      <template v-if="result">
        <div class="r-card">
          <div class="r-head">
            <div>
              <div class="r-title">{{ meta.topic || '教案' }} · {{ meta.subject }} {{ meta.grade }}</div>
              <div class="r-sub">
                {{ modeText }}
                <template v-if="result.weak_tags?.length">｜依据薄弱点：{{ result.weak_tags.join('、') }}</template>
              </div>
            </div>
            <div class="r-acts">
              <el-button size="small" @click="copyAll">复制全文</el-button>
              <el-button size="small" @click="printPlan">打印 / 导出</el-button>
              <el-button size="small" type="primary" :loading="pptxLoading" @click="exportPptx">导出 PPT</el-button>
            </div>
          </div>

          <div class="sec">
            <div class="sec-t">教材分析</div>
            <div class="sec-b">{{ result.plan.analysis }}</div>
          </div>
          <div class="sec">
            <div class="sec-t">教学目标</div>
            <div class="sec-b">
              <div>1. 知识与技能：{{ result.plan.goals.knowledge }}</div>
              <div>2. 过程与方法：{{ result.plan.goals.ability }}</div>
              <div>3. 情感态度与价值观：{{ result.plan.goals.emotion }}</div>
            </div>
          </div>
          <div class="sec cols">
            <div>
              <div class="sec-t">教学重点</div>
              <div class="sec-b"><div v-for="(k, i) in result.plan.key_points" :key="i">{{ i + 1 }}. {{ k }}</div></div>
            </div>
            <div>
              <div class="sec-t">教学难点</div>
              <div class="sec-b"><div v-for="(d, i) in result.plan.difficulties" :key="i">{{ i + 1 }}. {{ d }}</div></div>
            </div>
          </div>
          <div class="sec" v-if="result.plan.preparation?.length">
            <div class="sec-t">课前准备</div>
            <div class="sec-b">{{ result.plan.preparation.join('；') }}</div>
          </div>
          <div class="sec">
            <div class="sec-t">教学过程（共 {{ totalMin }} 分钟）</div>
            <div class="proc-item" v-for="(p, i) in result.plan.process" :key="i">
              <div class="proc-head">{{ i + 1 }}. {{ p.stage }}<el-tag size="small" type="info">{{ p.minutes }} 分钟</el-tag></div>
              <div class="proc-line"><b>教师活动：</b>{{ p.teacher }}</div>
              <div class="proc-line"><b>学生活动：</b>{{ p.students }}</div>
              <div class="proc-line"><b>设计意图：</b>{{ p.intent }}</div>
            </div>
          </div>
          <div class="sec" v-if="boardObj && (boardObj.title || boardObj.sections?.length)">
            <div class="sec-t">板书设计</div>
            <div class="bb" :class="'bb-' + (boardObj.layout || 'columns')">
              <div class="bb-title" v-if="boardObj.title">{{ boardObj.title }}</div>
              <div class="bb-grid">
                <div class="bb-col" v-for="(sc, i) in boardObj.sections" :key="i">
                  <div class="bb-h" v-if="sc.heading">{{ sc.heading }}</div>
                  <ul class="bb-pts">
                    <li v-for="(pt, j) in sc.points" :key="j">{{ pt }}</li>
                  </ul>
                </div>
              </div>
              <div class="bb-note" v-if="boardObj.notes">板书说明：{{ boardObj.notes }}</div>
            </div>
          </div>
          <div class="sec">
            <div class="sec-t">分层作业</div>
            <div class="sec-b">
              <div v-if="result.plan.homework.basic.length"><b>基础：</b>{{ result.plan.homework.basic.join('；') }}</div>
              <div v-if="result.plan.homework.improve.length"><b>提高：</b>{{ result.plan.homework.improve.join('；') }}</div>
              <div v-if="result.plan.homework.challenge.length"><b>挑战：</b>{{ result.plan.homework.challenge.join('；') }}</div>
            </div>
          </div>
        </div>

        <div class="r-card">
          <div class="r-head">
            <div class="r-title">配套练习题（{{ result.exercises.length }} 道）</div>
          </div>
          <div class="ex-layer" v-for="layer in layers" :key="layer">
            <template v-if="exBy(layer).length">
              <div class="layer-tag">{{ layer }}题</div>
              <div class="ex-item" v-for="(e, i) in exBy(layer)" :key="i">
                <div class="ex-stem">{{ e.stem }}<el-tag size="small" :type="e.difficulty === '易' ? 'success' : e.difficulty === '难' ? 'danger' : 'warning'">{{ e.difficulty }}</el-tag></div>
                <div class="ex-ans"><b>答案：</b>{{ e.answer }}</div>
                <div class="ex-ans"><b>解析：</b>{{ e.analysis }}<span v-if="e.point">（考查：{{ e.point }}）</span></div>
                <el-button link type="primary" size="small" @click="copyOne(e)">复制本题</el-button>
              </div>
            </template>
          </div>
        </div>
      </template>

      <el-empty v-else-if="!generating" description="填写参数后点击「生成教案与习题」；生成的教案会自动保存，可从下方历史回看" />

      <!-- 历史教案 -->
      <div class="r-card">
        <div class="r-title" style="margin-bottom: 8px">历史教案</div>
        <div class="hist-row" v-for="h in history" :key="h.id">
          <span class="hist-link" @click="loadOne(h.id)">{{ fmtDate(h.created_at) }} · {{ h.subject }} · {{ h.topic || '（按薄弱点生成）' }}</span>
          <el-tag size="small" type="info">{{ h.mode === 'prompt' ? '提示词' : '弱项分析' }}</el-tag>
          <el-popconfirm title="删除这份教案？" confirm-button-text="删除" cancel-button-text="取消" confirm-button-type="danger" width="180" @confirm="delOne(h.id)">
            <template #reference>
              <el-button link type="danger" size="small">删除</el-button>
            </template>
          </el-popconfirm>
        </div>
        <el-empty v-if="!history.length" description="暂无历史教案" :image-size="40" />
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { ElMessage } from 'element-plus'
import * as api from '../api.js'
import { state, lessonApi } from '../store.js'

const mode = ref('prompt') // prompt | weak（weak 内部再分班级/学生）
const classes = ref([])
const stuOptions = ref([])
const clsId = ref(null)
const stuId = ref(null)

const subject = ref(state.config.subject || '')
const grade = ref('')
const duration = ref(40)
const topic = ref('')
const extraReq = ref('')

const generating = ref(false)
const err = ref('')
const result = ref(null)
const meta = ref({})
const history = ref([])

const layers = ['基础', '提高', '拓展']
const modeText = computed(() => {
  if (meta.value.mode === 'prompt') return '提示词生成'
  const scope = (meta.value.mode || '').startsWith('weak_class') ? '班级弱项分析' : '学生弱项分析'
  return meta.value.name ? `${scope}（${meta.value.name}）` : scope
})
const totalMin = computed(() => (result.value?.plan?.process || []).reduce((s, p) => s + (p.minutes || 0), 0))

/** 板书对象：兼容旧记录（board 为纯文本） */
const boardObj = computed(() => {
  const b = result.value?.plan?.board
  if (!b) return null
  if (typeof b === 'string') {
    const lines = b.split('\n').map((x) => x.trim()).filter(Boolean)
    return lines.length
      ? { title: '', layout: 'columns', notes: '', sections: [{ heading: '', points: lines }] }
      : null
  }
  return b
})
const exBy = (layer) => (result.value?.exercises || []).filter((e) => e.layer === layer)

async function loadBase() {
  try {
    const c = await api.archiveClasses()
    classes.value = c.classes || []
  } catch { /* 档案服务不可用 */ }
  loadHistory()
}

async function onClassChange() {
  stuId.value = null
  stuOptions.value = []
  if (!clsId.value) return
  try {
    const r = await api.archiveStudents(clsId.value)
    stuOptions.value = r.students || []
  } catch { /* ignore */ }
}

async function loadHistory() {
  try {
    const r = await api.lessonList()
    history.value = r.lessons || []
  } catch { /* ignore */ }
}

async function generate() {
  const { baseUrl, apiKey, model } = lessonApi()
  if (!baseUrl || !model) {
    err.value = '请先在「服务设置」里填好大模型服务地址'
    return
  }
  if (mode.value === 'prompt' && !topic.value.trim()) {
    err.value = '请填写课题或知识点'
    return
  }
  if (mode.value === 'weak' && !clsId.value) {
    err.value = '弱项分析模式请先选择班级'
    return
  }
  err.value = ''
  generating.value = true
  result.value = null
  try {
    const r = await api.lessonGenerate({
      mode: mode.value === 'prompt' ? 'prompt' : (stuId.value ? 'weak_student' : 'weak_class'),
      ref_id: mode.value === 'weak' ? (stuId.value || clsId.value) : null,
      subject: subject.value,
      grade: grade.value,
      topic: topic.value,
      duration: duration.value,
      extra_req: extraReq.value,
      base_url: baseUrl,
      api_key: apiKey,
      model,
    })
    if (r.error) {
      err.value = r.error
    } else {
      result.value = r
      meta.value = r.meta || {}
      ElMessage.success('教案生成完成')
      loadHistory()
    }
  } catch (e) {
    err.value = '请求失败：' + e.message
  } finally {
    generating.value = false
  }
}

async function loadOne(id) {
  try {
    const r = await api.lessonGet(id)
    if (r.error) {
      ElMessage.error(r.error)
      return
    }
    result.value = r
    meta.value = r.meta || {}
    err.value = ''
  } catch (e) {
    ElMessage.error('加载失败：' + e.message)
  }
}

async function delOne(id) {
  const r = await api.lessonDelete(id)
  if (r.error) {
    ElMessage.error(r.error)
    return
  }
  if (result.value?.id === id) result.value = null
  ElMessage.success('已删除')
  loadHistory()
}

function copyText(t) {
  navigator.clipboard.writeText(t).then(
    () => ElMessage.success('已复制'),
    () => ElMessage.error('复制失败，请手动选择文本'),
  )
}

function copyOne(e) {
  copyText(`${e.stem}\n答案：${e.answer}\n解析：${e.analysis}${e.point ? `（考查：${e.point}）` : ''}`)
}

function copyAll() {
  if (result.value?.text) copyText(result.value.text)
}

// 导出可编辑 PPT（后端 python-pptx 按教案结构自动分页）
const pptxLoading = ref(false)
async function exportPptx() {
  if (!result.value?.plan) return
  pptxLoading.value = true
  try {
    const m = meta.value || {}
    const { blob, filename } = await api.lessonPptx({
      content: {
        plan: result.value.plan,
        exercises: result.value.exercises || [],
        weak_tags: result.value.weak_tags || [],
        mode: result.value.mode || '',
      },
      topic: m.topic || topic.value || '教案',
      subject: m.subject || subject.value,
      grade: m.grade || grade.value,
      duration: m.duration || duration.value,
      lesson_id: result.value.id || null,
    })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = filename
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 3000)
    ElMessage.success('PPT 已开始下载')
  } catch (e) {
    ElMessage.error('导出失败：' + e.message)
  } finally {
    pptxLoading.value = false
  }
}

function printPlan() {
  if (!result.value) return
  const p = result.value.plan
  const esc = (s) => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
  const m = meta.value
  const w = window.open('', '_blank')
  if (!w) {
    ElMessage.error('浏览器拦截了新窗口，请允许弹出窗口')
    return
  }
  w.document.write(`<html><head><title>教案：${esc(m.topic || '')}</title>
  <style>
    body{font-family:"Microsoft YaHei",sans-serif;max-width:760px;margin:24px auto;line-height:1.8;color:#111;font-size:14px}
    h1{font-size:20px} h2{font-size:15px;border-bottom:1px solid #ccc;padding-bottom:4px;margin-top:22px}
    .meta{color:#666;font-size:13px} .proc{border-left:3px solid #4a90d9;padding-left:10px;margin:10px 0}
    .ex{margin:12px 0;padding:8px 10px;border:1px solid #ddd;border-radius:6px} .tag{color:#888;font-size:12px}
    @media print{.noprint{display:none}}
  </style></head><body>
  <h1>教案：${esc(m.topic || m.name || '')}</h1>
  <div class="meta">${esc(m.subject || '')} · ${esc(m.grade || '')} · ${m.duration || 40} 分钟 · ${esc(modeText.value)}
  ${result.value.weak_tags?.length ? '｜依据薄弱点：' + esc(result.value.weak_tags.join('、')) : ''}</div>
  <h2>一、教材分析</h2><p>${esc(p.analysis)}</p>
  <h2>二、教学目标</h2>
  <p>1. 知识与技能：${esc(p.goals.knowledge)}<br>2. 过程与方法：${esc(p.goals.ability)}<br>3. 情感态度与价值观：${esc(p.goals.emotion)}</p>
  <h2>三、教学重点</h2><p>${p.key_points.map((k, i) => `${i + 1}. ${esc(k)}`).join('<br>')}</p>
  <h2>四、教学难点</h2><p>${p.difficulties.map((d, i) => `${i + 1}. ${esc(d)}`).join('<br>')}</p>
  ${p.preparation?.length ? `<h2>五、课前准备</h2><p>${esc(p.preparation.join('；'))}</p>` : ''}
  <h2>六、教学过程（共 ${totalMin.value} 分钟）</h2>
  ${p.process.map((s, i) => `<div class="proc"><b>（${i + 1}）${esc(s.stage)}（${s.minutes} 分钟）</b><br>教师活动：${esc(s.teacher)}<br>学生活动：${esc(s.students)}<br>设计意图：${esc(s.intent)}</div>`).join('')}
  <h2>七、板书设计</h2>${(() => {
    const b = boardObj.value
    if (!b) return '<p>—</p>'
    const secs = (b.sections || []).map((sc) =>
      `<div style="margin:0 0 8px"><b>${esc(sc.heading)}</b>${(sc.points || []).length
        ? `<ul style="margin:2px 0 0 20px;padding:0">${sc.points.map((pt) => `<li>${esc(pt)}</li>`).join('')}</ul>`
        : ''}</div>`).join('')
    return `<div style="border:1px solid #333;border-radius:6px;padding:10px 16px;background:#fafafa">
      ${b.title ? `<div style="text-align:center;font-weight:700;margin-bottom:8px">${esc(b.title)}</div>` : ''}
      ${secs}
      ${b.notes ? `<div style="font-size:12px;color:#555;border-top:1px dashed #bbb;padding-top:6px;margin-top:4px">板书说明：${esc(b.notes)}</div>` : ''}
    </div>`
  })()}
  <h2>八、分层作业</h2>
  <p>${['基础', '提高', '挑战'].map((n, i) => [p.homework.basic, p.homework.improve, p.homework.challenge][i].length ? `<b>${n}：</b>${esc([p.homework.basic, p.homework.improve, p.homework.challenge][i].join('；'))}` : '').filter(Boolean).join('<br>')}</p>
  <h2>九、配套练习题</h2>
  ${result.value.exercises.map((e, i) => `<div class="ex"><b>${i + 1}.［${esc(e.layer)}·${esc(e.difficulty)}］</b>${esc(e.stem)}<br><b>答案：</b>${esc(e.answer)}<br><b>解析：</b>${esc(e.analysis)}${e.point ? `<span class="tag">（考查：${esc(e.point)}）</span>` : ''}</div>`).join('')}
  <p class="noprint" style="color:#888;font-size:12px;margin-top:24px">本页由作业智能批改系统生成，直接 Ctrl+P 打印或另存为 PDF</p>
  </body></html>`)
  w.document.close()
}

function fmtDate(t) {
  return String(t || '').replace('T', ' ').slice(5, 16)
}

loadBase()
</script>

<style scoped>
.lesson-page { display: grid; grid-template-columns: 380px 1fr; gap: 16px; align-items: start; min-width: 0; }
@media (max-width: 980px) { .lesson-page { grid-template-columns: 1fr; } }
.lp-form { background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 10px; padding: 14px 16px; }
.lp-title { font-weight: 600; font-size: 15px; margin-bottom: 10px; }
.mode-row { margin-bottom: 10px; }
.weak-hint { font-size: 12px; color: var(--text-dim, #6b7280); background: #eff6ff; border-radius: 6px; padding: 6px 10px; margin-bottom: 10px; line-height: 1.6; }
.f-label { display: block; font-size: 12px; color: var(--text-dim, #6b7280); margin: 8px 0 4px; }
.row2 { display: flex; gap: 8px; }
.lp-err { color: #dc2626; font-size: 12px; margin-top: 8px; }
.lp-result { display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.r-card { background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 10px; padding: 14px 16px; }
.r-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.r-title { font-weight: 600; font-size: 15px; }
.r-sub { font-size: 12px; color: var(--text-dim, #6b7280); margin-top: 3px; }
.r-acts { display: flex; gap: 6px; }
.sec { margin-bottom: 12px; }
.sec-t { font-weight: 600; font-size: 13px; color: #1d4ed8; margin-bottom: 5px; }
.sec-b { font-size: 13px; line-height: 1.8; }
.cols { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
@media (max-width: 600px) { .cols { grid-template-columns: 1fr; } }
.proc-item { border-left: 3px solid #93c5fd; padding-left: 10px; margin: 8px 0; }
.proc-head { font-weight: 600; font-size: 13px; display: flex; align-items: center; gap: 8px; }
.proc-line { font-size: 13px; line-height: 1.7; margin-top: 3px; }
/* 板书：黑板质感 */
.bb { background: linear-gradient(160deg, #1B3A32 0%, #16302A 100%);
  border: 6px solid #C9A46A; border-radius: 10px; padding: 14px 16px 12px; color: #F1F5F9; }
.bb-title { text-align: center; font-size: 15px; font-weight: 700; letter-spacing: .5px;
  padding-bottom: 8px; border-bottom: 1px dashed rgba(255, 255, 255, .28); margin-bottom: 10px; }
.bb-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px 20px; }
.bb-h { font-size: 13px; font-weight: 600; color: #A7F3D0; margin-bottom: 4px; }
.bb-pts { margin: 0; padding-left: 16px; }
.bb-pts li { font-size: 12.5px; line-height: 1.8; color: #E2E8F0; }
.bb-note { margin-top: 10px; padding-top: 8px; border-top: 1px dashed rgba(255, 255, 255, .22);
  font-size: 11.5px; color: #CBD5E1; }
.bb-tree .bb-grid, .bb-steps .bb-grid { grid-template-columns: 1fr; }
.bb-tree .bb-col, .bb-steps .bb-col { border-left: 2px solid rgba(167, 243, 208, .45); padding-left: 10px; }
.bb-steps .bb-col { position: relative; }
@media (max-width: 720px) { .bb-grid { grid-template-columns: 1fr; } .bb { border-width: 4px; padding: 12px; } }
.ex-layer { margin-bottom: 10px; }
.layer-tag { font-size: 12px; font-weight: 600; color: #1d4ed8; margin-bottom: 6px; }
.ex-item { border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; font-size: 13px; }
.ex-stem { line-height: 1.7; display: flex; align-items: flex-start; gap: 6px; justify-content: space-between; }
.ex-ans { font-size: 12px; color: var(--text-dim, #6b7280); line-height: 1.7; margin-top: 4px; }
.hist-row { display: flex; align-items: center; gap: 8px; padding: 5px 0; font-size: 13px; border-bottom: 1px dashed var(--border, #e5e7eb); }
.hist-row:last-child { border-bottom: none; }
.hist-link { cursor: pointer; color: #2563eb; flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.hist-link:hover { text-decoration: underline; }
</style>
