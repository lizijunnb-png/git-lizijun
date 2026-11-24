<template>
  <div class="copilot layout layout-archive">
    <!-- 模块切换：教学设计 / 家校共育 / 专业成长 -->
    <div class="cp-modules">
      <el-radio-group v-model="module" size="small">
        <el-radio-button value="design">教学设计</el-radio-button>
        <el-radio-button value="home">家校共育</el-radio-button>
        <el-radio-button value="growth">专业成长</el-radio-button>
      </el-radio-group>
      <span class="cp-tip">场景会自动注入学习档案的真实学情数据</span>
    </div>

    <!-- 场景 chips -->
    <div class="cp-chips">
      <button
        v-for="sc in moduleScenarios" :key="sc.id"
        :class="['chip', { active: scId === sc.id }]"
        @click="pick(sc.id)"
      >{{ sc.name }}</button>
    </div>

    <div v-if="scenario" class="cp-main">
      <!-- 左：参数面板 -->
      <div class="cp-form">
        <div class="cp-desc">{{ scenario.desc }}</div>
        <div v-if="scenario.data" class="cp-data-row">
          <template v-if="scenario.data === 'class'">
            <el-select v-model="clsId" placeholder="选择班级（自动注入学情）" filterable style="width: 100%" size="small">
              <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
            <el-input v-model="subject" placeholder="科目（可留空）" size="small" style="width: 40%" />
          </template>
          <template v-else>
            <el-select v-model="clsId" placeholder="先选班级" filterable size="small"
              style="width: 45%" @change="onClsChange">
              <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
            <el-select v-model="stuId" placeholder="再选学生" filterable size="small" style="width: 55%">
              <el-option v-for="s in students" :key="s.id"
                :label="s.name + '（' + s.class_name + '）'" :value="s.id" />
            </el-select>
          </template>
          <el-tag size="small" type="info">将自动读取档案数据</el-tag>
        </div>
        <div v-for="i in scenario.inputs" :key="i.key" class="cp-field">
          <div class="cp-label">{{ i.label }}<span v-if="i.required" class="req">*</span></div>
          <el-input
            v-if="i.rows" v-model="inputs[i.key]" type="textarea" :rows="i.rows"
            :placeholder="i.ph" />
          <el-input v-else v-model="inputs[i.key]" :placeholder="i.ph" size="small" />
        </div>
        <el-button type="primary" size="small" :loading="generating" @click="gen" style="width: 100%">
          {{ generating ? '生成中（约 1~2 分钟）' : '生成' }}
        </el-button>
        <div v-if="err" class="cp-err">{{ err }}</div>
      </div>

      <!-- 右：结果 -->
      <div class="cp-result">
        <template v-if="output">
          <div class="cp-out-head">
            <span class="cp-out-title">{{ outTitle }}</span>
            <el-button size="small" @click="copyOut">复制全文</el-button>
          </div>
          <!-- LLM 输出含 Markdown 与 LaTeX 公式，渲染后展示 -->
          <div class="cp-out cp-md" v-html="renderedOutput"></div>
        </template>
        <el-empty v-else description="选择场景并填写参数后点击生成" :image-size="90" />

        <div v-if="history.length" class="cp-hist">
          <div class="cp-hist-t">本场景历史记录</div>
          <div v-for="h in history" :key="h.id" class="cp-hist-item" @click="viewHist(h)">
            <span class="cp-hist-title">{{ h.title }}</span>
            <span class="cp-hist-time">{{ (h.created_at || '').slice(0, 16) }}</span>
            <el-button link size="small" @click.stop="delHist(h)">删除</el-button>
          </div>
        </div>
      </div>
    </div>

    <el-empty v-else description="点击上方场景开始" :image-size="110" />
  </div>
</template>

<script setup>
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import * as api from '../api.js'
import { lessonApi } from '../store.js'
import { renderMd } from '../utils/md.js'

const module = ref('design')
const scenarios = ref([])
const scId = ref('')
const classes = ref([])
const students = ref([])
const clsId = ref(null)
const stuId = ref(null)
const subject = ref('')
const inputs = ref({})
const generating = ref(false)
const err = ref('')
const output = ref('')
const outTitle = ref('')
const history = ref([])

const scenario = computed(() => scenarios.value.find((s) => s.id === scId.value))
const moduleScenarios = computed(() => scenarios.value.filter((s) => s.module === module.value))
const renderedOutput = computed(() => renderMd(output.value))

async function loadScenarios() {
  try {
    const r = await api.copilotScenarios()
    scenarios.value = r.scenarios || []
    if (scenarios.value.length && !scId.value) pick(scenarios.value[0].id)
  } catch { /* 后端未重启时静默 */ }
}

async function loadBase() {
  try {
    const c = await api.archiveClasses().catch(() => ({ classes: [] }))
    classes.value = c.classes || []
  } catch { /* 档案不可用时静默 */ }
}

async function onClsChange() {
  stuId.value = null
  students.value = []
  if (!clsId.value) return
  try {
    const r = await api.archiveStudents(clsId.value)
    students.value = r.students || []
  } catch { students.value = [] }
}

function pick(id) {
  scId.value = id
  inputs.value = {}
  output.value = ''
  outTitle.value = ''
  err.value = ''
  loadHistory()
}

async function loadHistory() {
  if (!scId.value) return
  try {
    const r = await api.copilotHistory(scId.value)
    history.value = r.history || []
  } catch { history.value = [] }
}

async function gen() {
  const sc = scenario.value
  if (!sc) return
  for (const i of sc.inputs) {
    if (i.required && !(inputs.value[i.key] || '').trim()) {
      err.value = `请填写「${i.label}」`
      return
    }
  }
  const cfg = lessonApi()
  if (!cfg.baseUrl || !cfg.model) {
    err.value = '请先在「服务设置」里配置大模型服务'
    return
  }
  if (sc.data === 'class' && !clsId.value) { err.value = '请选择班级'; return }
  if (sc.data === 'student' && !stuId.value) { err.value = '请选择学生'; return }

  err.value = ''
  generating.value = true
  output.value = ''
  try {
    const r = await api.copilotGenerate({
      scenario: sc.id,
      inputs: inputs.value,
      data: { class_id: clsId.value, student_id: stuId.value, subject: subject.value },
      base_url: cfg.baseUrl,
      api_key: cfg.apiKey,
      model: cfg.model,
    })
    if (r.error) err.value = r.error
    else { output.value = r.output; outTitle.value = r.title; loadHistory() }
  } catch (e) {
    err.value = '请求失败：' + e.message
  } finally {
    generating.value = false
  }
}

async function viewHist(h) {
  try {
    const r = await api.copilotHistoryGet(h.id)
    if (r.error) { ElMessage.error(r.error); return }
    output.value = r.output
    outTitle.value = r.title + '（历史）'
    inputs.value = r.inputs ? JSON.parse(r.inputs) : {}
  } catch (e) {
    ElMessage.error('读取失败：' + e.message)
  }
}

async function delHist(h) {
  await api.copilotHistoryDelete(h.id)
  loadHistory()
}

function copyOut() {
  navigator.clipboard.writeText(output.value)
    .then(() => ElMessage.success('已复制'))
    .catch(() => ElMessage.warning('复制失败，请手动选择文本'))
}

onMounted(() => { loadScenarios(); loadBase() })
// KeepAlive 激活时兜底：若首次场景加载失败，回来时自动重试
onActivated(() => {
  if (!scenarios.value.length) loadScenarios()
})
watch(module, () => {
  const first = moduleScenarios.value[0]
  if (first) pick(first.id)
})
</script>

<style scoped>
.copilot { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.cp-modules { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.cp-tip { font-size: 12px; color: var(--text-dim); }
.cp-chips { display: flex; gap: 8px; flex-wrap: wrap; }
.chip { border: 1px solid var(--border, #dcdfe6); background: #fff; border-radius: 16px;
  padding: 5px 14px; font-size: 13px; cursor: pointer; color: var(--text, #303133); transition: all .15s; }
.chip:hover { border-color: var(--accent, #1D4ED8); color: var(--accent, #1D4ED8); }
.chip.active { background: var(--accent, #1D4ED8); border-color: var(--accent, #1D4ED8); color: #fff; }
.cp-main { display: grid; grid-template-columns: 380px 1fr; gap: 16px; align-items: start; min-width: 0; }
.cp-form { background: var(--card-bg, #fff); border: 1px solid var(--border, #ebeef5);
  border-radius: 10px; padding: 14px; display: flex; flex-direction: column; gap: 10px; min-width: 0; }
.cp-desc { font-size: 13px; color: var(--text-dim, #909399); line-height: 1.5; }
.cp-data-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.cp-data-row .el-select { flex: 1; min-width: 150px; }
.cp-field { display: flex; flex-direction: column; gap: 4px; }
.cp-label { font-size: 13px; color: var(--text, #303133); }
.req { color: #DC2626; margin-left: 3px; }
.cp-err { font-size: 12px; color: #DC2626; }
.cp-result { background: var(--card-bg, #fff); border: 1px solid var(--border, #ebeef5);
  border-radius: 10px; padding: 14px; min-width: 0; }
.cp-out-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px; }
.cp-out-title { font-weight: 600; font-size: 15px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cp-out { font-size: 13.5px; line-height: 1.75; word-break: break-word;
  color: var(--text, #303133); max-height: 62vh; overflow: auto; }
/* Markdown 渲染样式 */
.cp-md :is(h1, h2, h3, h4) { font-size: 14.5px; margin: 14px 0 6px; color: var(--accent, #1D4ED8); }
.cp-md h1:first-child, .cp-md h2:first-child, .cp-md h3:first-child { margin-top: 0; }
.cp-md p { margin: 6px 0; }
.cp-md ul, .cp-md ol { margin: 6px 0; padding-left: 22px; }
.cp-md li { margin: 3px 0; }
.cp-md strong { color: var(--text, #303133); }
.cp-md code { background: var(--light, #f5f7fa); border-radius: 4px; padding: 1px 5px; font-size: 12.5px; }
.cp-md blockquote { margin: 8px 0; padding: 4px 12px; border-left: 3px solid var(--accent, #1D4ED8);
  background: var(--light, #f5f7fa); color: var(--text-dim, #606266); }
.cp-md .katex-display { margin: 8px 0; overflow-x: auto; overflow-y: hidden; }
.cp-md .katex { font-size: 1.05em; }
.cp-hist { margin-top: 14px; border-top: 1px dashed var(--border, #ebeef5); padding-top: 10px; }
.cp-hist-t { font-size: 12px; color: var(--text-dim, #909399); margin-bottom: 6px; }
.cp-hist-item { display: flex; align-items: center; gap: 8px; padding: 4px 6px; border-radius: 6px;
  cursor: pointer; font-size: 13px; }
.cp-hist-item:hover { background: var(--light, #f5f7fa); }
.cp-hist-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.cp-hist-time { font-size: 12px; color: var(--text-dim, #909399); }
@media (max-width: 980px) { .cp-main { grid-template-columns: 1fr; } }
</style>
