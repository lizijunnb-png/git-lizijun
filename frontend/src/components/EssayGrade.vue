<template>
  <div class="esview layout layout-archive">
    <!-- 批改表单 -->
    <div class="card-inner">
      <div class="sec-title">作文批改（上传作文照片或粘贴原文，AI 四维评分 + 佳句病句点评）</div>
      <div class="es-form">
        <el-select v-model="clsId" placeholder="班级（可选）" clearable filterable size="small" style="width: 130px" @change="clsId && loadStudents()">
          <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-select v-model="stuId" placeholder="学生（可选）" clearable filterable size="small"
          style="width: 120px" :disabled="!clsId">
          <el-option v-for="s in students" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
        <el-input v-model="gradeLevel" placeholder="年级，如：三年级" size="small" style="width: 130px" />
        <el-input v-model="title" placeholder="作文题目（可留空自动识别）" size="small" style="flex: 1 1 160px" />
        <el-input-number v-model="totalScore" :min="10" :max="200" size="small" style="width: 110px" />
      </div>
      <div class="es-form" style="margin-top: 8px">
        <input ref="fileInput" type="file" accept="image/*" multiple hidden @change="onFiles" />
        <el-button size="small" @click="fileInput?.click()">添加作文照片（可多张）</el-button>
        <span class="es-tip">已选 {{ photos.length }} 张 · 拍照请从题目开始、字迹清晰</span>
      </div>
      <div v-if="photos.length" class="es-photos">
        <div v-for="(p, i) in photos" :key="p.id" class="es-photo">
          <img :src="p.url" />
          <el-button class="es-photo-del" link type="danger" size="small" @click="photos.splice(i, 1)">移除</el-button>
        </div>
      </div>
      <el-input v-model="text" type="textarea" :rows="4" placeholder="也可以直接粘贴作文原文（照片与原文至少填一项）"
        style="margin-top: 8px" />
      <div style="margin-top: 10px; display: flex; gap: 10px; align-items: center">
        <el-button type="primary" :loading="grading" @click="grade">
          {{ grading ? '批改中（约 1~2 分钟）…' : '开始批改' }}
        </el-button>
        <span v-if="statusText" class="es-tip">{{ statusText }}</span>
      </div>
      <div v-if="error" class="es-err">{{ error }}</div>
    </div>

    <!-- 批改结果 -->
    <div class="card-inner" v-if="result">
      <div class="es-score-head">
        <div class="es-score">
          <span class="es-score-num">{{ result.score }}</span>
          <span class="es-score-max">/ {{ totalScore }}</span>
        </div>
        <div class="es-score-info">
          <div class="es-title">{{ result.title || '未命名' }}</div>
          <div class="es-summary">{{ result.summary }}</div>
        </div>
      </div>
      <div class="es-dims">
        <div v-for="d in result.dims" :key="d.key" class="es-dim">
          <div class="es-dim-head">
            <span>{{ d.name }}</span>
            <span class="es-dim-score">{{ d.score }} / {{ d.max }}</span>
          </div>
          <el-progress :percentage="Math.round(d.score / d.max * 100)" :stroke-width="8"
            :color="d.score / d.max >= 0.8 ? '#10B981' : d.score / d.max >= 0.6 ? '#F59E0B' : '#EF4444'"
            :show-text="false" />
          <div class="es-dim-comment">{{ d.comment }}</div>
        </div>
      </div>
      <template v-if="result.good.length">
        <div class="sec-title" style="margin-top: 14px">佳句赏析</div>
        <div v-for="(g, i) in result.good" :key="'g' + i" class="es-good">
          <span class="es-quote">“{{ g.sentence }}”</span><span class="es-why">{{ g.why }}</span>
        </div>
      </template>
      <template v-if="result.bad.length">
        <div class="sec-title" style="margin-top: 14px">病句与问题句</div>
        <div v-for="(b, i) in result.bad" :key="'b' + i" class="es-bad">
          <div class="es-quote bad">“{{ b.sentence }}”</div>
          <div class="es-bad-line"><el-tag size="small" type="danger">{{ b.problem }}</el-tag>{{ b.suggestion }}</div>
        </div>
      </template>
      <template v-if="result.suggestions.length">
        <div class="sec-title" style="margin-top: 14px">改进建议</div>
        <ul class="es-sugg">
          <li v-for="(s, i) in result.suggestions" :key="i">{{ s }}</li>
        </ul>
      </template>
      <el-collapse style="margin-top: 12px">
        <el-collapse-item title="识别出的作文全文">
          <div class="es-content">{{ result.content }}</div>
        </el-collapse-item>
      </el-collapse>
    </div>

    <!-- 历史记录 -->
    <div class="card-inner">
      <div class="sec-title">历史批改（{{ essays.length }}）</div>
      <el-table v-if="essays.length" :data="essays" size="small">
        <el-table-column label="题目" min-width="140" show-overflow-tooltip>
          <template #default="{ row }">
            <el-link type="primary" @click="openEssay(row.id)">{{ row.title }}</el-link>
          </template>
        </el-table-column>
        <el-table-column label="学生" width="110">
          <template #default="{ row }">{{ row.class_name || '未分班' }} · {{ row.student_name || '未署名' }}</template>
        </el-table-column>
        <el-table-column label="得分" width="90">
          <template #default="{ row }">{{ row.score }} / {{ row.total_score }}</template>
        </el-table-column>
        <el-table-column label="时间" width="140">
          <template #default="{ row }">{{ (row.created_at || '').replace('T', ' ').slice(0, 16) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="70">
          <template #default="{ row }">
            <el-popconfirm title="删除这条批改记录？" confirm-button-text="删除" cancel-button-text="取消"
              confirm-button-type="danger" width="180" @confirm="delEssay(row)">
              <template #reference>
                <el-button link type="danger" size="small">删除</el-button>
              </template>
            </el-popconfirm>
          </template>
        </el-table-column>
      </el-table>
      <el-empty v-else description="还没有批改记录" :image-size="48" />
    </div>
  </div>
</template>

<script setup>
import { onActivated, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import * as api from '../api.js'
import { state } from '../store.js'
import { compressImage } from '../utils/image.js'

const classes = ref([])
const students = ref([])
const essays = ref([])
const clsId = ref(null)
const stuId = ref(null)
const gradeLevel = ref('')
const title = ref('')
const totalScore = ref(100)
const photos = ref([])
const text = ref('')
const grading = ref(false)
const statusText = ref('')
const error = ref('')
const result = ref(null)
const fileInput = ref(null)

async function loadBase() {
  const r = await api.archiveClasses().catch(() => ({ classes: [] }))
  classes.value = r.classes || []
}

async function loadStudents() {
  stuId.value = null
  if (!clsId.value) { students.value = []; return }
  const r = await api.archiveStudents(clsId.value).catch(() => ({ students: [] }))
  students.value = r.students || []
}

async function loadHistory() {
  const r = await api.essayList({ studentId: stuId.value || undefined, classId: clsId.value || undefined })
    .catch(() => ({ essays: [] }))
  essays.value = r.essays || []
}

async function onFiles(e) {
  for (const f of e.target.files || []) {
    if (!f.type.startsWith('image/')) continue
    const compressed = (await compressImage(f)) || f
    photos.value.push({ id: 'p' + Math.random().toString(36).slice(2), file: compressed,
      url: URL.createObjectURL(compressed) })
  }
  if (fileInput.value) fileInput.value.value = ''
}

async function grade() {
  if (!photos.value.length && !text.value.trim()) {
    ElMessage.warning('请先添加作文照片或粘贴原文')
    return
  }
  const c = state.config
  if (!c.baseUrl || !c.model) { ElMessage.error('请先在批改页配置大模型服务'); return }
  grading.value = true
  error.value = ''
  result.value = null
  statusText.value = 'AI 正在识别作文并逐维度评阅，请稍候…'
  try {
    const r = await api.essayGrade({
      files: photos.value.map((p) => p.file), text: text.value,
      baseUrl: c.baseUrl, apiKey: c.apiKey, model: c.model,
      subject: '语文', totalScore: totalScore.value, gradeLevel: gradeLevel.value,
      title: title.value,
      className: classes.value.find((x) => x.id === clsId.value)?.name || '',
      studentName: students.value.find((x) => x.id === stuId.value)?.name || '',
    })
    if (r.error) { error.value = r.error; return }
    result.value = r
    ElMessage.success('批改完成')
    loadHistory()
  } catch (e) {
    error.value = '批改请求失败：' + e.message
  } finally {
    grading.value = false
    statusText.value = ''
  }
}

async function openEssay(id) {
  const r = await api.essayGet(id)
  if (r.error) { ElMessage.error(r.error); return }
  result.value = { ...r, score: r.score, dims: r.dims || [], good: r.good || [],
    bad: r.bad || [], suggestions: r.suggestions || [] }
  totalScore.value = r.total_score || 100
  window.scrollTo({ top: 0, behavior: 'smooth' })
}

async function delEssay(row) {
  const r = await api.essayDelete(row.id)
  if (r.error) ElMessage.error(r.error)
  else { ElMessage.success('已删除'); loadHistory() }
}

onMounted(() => { loadBase(); loadHistory() })
onActivated(() => loadHistory())
</script>

<style scoped>
.esview { display: flex; flex-direction: column; gap: 8px; min-width: 0; max-width: 100%; }
.card-inner { background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb);
  border-radius: 8px; padding: 14px 16px; }
.sec-title { font-weight: 600; font-size: 14px; margin-bottom: 10px; }
.es-form { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.es-tip { font-size: 12px; color: var(--text-dim, #6b7280); }
.es-err { font-size: 13px; color: #DC2626; margin-top: 8px; }
.es-photos { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
.es-photo { position: relative; }
.es-photo img { width: 96px; height: 128px; object-fit: cover; border-radius: 6px;
  border: 1px solid var(--border, #e5e7eb); display: block; }
.es-photo-del { position: absolute; right: 2px; bottom: 2px; background: rgba(255,255,255,0.85);
  border-radius: 4px; }
.es-score-head { display: flex; gap: 16px; align-items: center; margin-bottom: 14px; }
.es-score { text-align: center; flex: none; }
.es-score-num { font-size: 40px; font-weight: 700; color: #0891B2; }
.es-score-max { font-size: 14px; color: var(--text-dim, #6b7280); }
.es-score-info { min-width: 0; }
.es-title { font-weight: 600; font-size: 15px; margin-bottom: 4px; }
.es-summary { font-size: 13px; color: #374151; line-height: 1.7; }
.es-dims { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; }
.es-dim-head { display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 4px; }
.es-dim-score { color: #0891B2; font-weight: 600; }
.es-dim-comment { font-size: 12px; color: var(--text-dim, #6b7280); margin-top: 4px; line-height: 1.6; }
.es-good, .es-bad { font-size: 13px; margin-bottom: 8px; line-height: 1.7; }
.es-quote { color: #065F46; background: #ECFDF5; border-radius: 4px; padding: 1px 6px; }
.es-quote.bad { color: #991B1B; background: #FEF2F2; display: inline-block; }
.es-why { color: var(--text-dim, #6b7280); margin-left: 8px; font-size: 12px; }
.es-bad-line { margin-top: 4px; display: flex; gap: 8px; align-items: baseline; color: #374151; }
.es-sugg { margin: 0; padding-left: 20px; font-size: 13px; line-height: 1.9; color: #374151; }
.es-content { font-size: 13px; line-height: 1.9; white-space: pre-wrap; color: #374151; }
@media (max-width: 720px) { .es-dims { grid-template-columns: 1fr; } }
</style>
