<template>
  <div class="kbview layout layout-archive">
    <!-- 服务状态 -->
    <div :class="['kb-status', kbOk ? 'ok' : 'bad']">
      <template v-if="kbOk">向量库（Qdrant {{ st.qdrant_url }}）与向量化服务（{{ st.embed_url }} · {{ st.model }}）均已连接</template>
      <template v-else>
        {{ st.error || '服务未就绪' }}
        <span v-if="!st.embed && st.qdrant" class="kb-hint">
          ——向量化服务未就绪：docker run -d --name vllm-bge-m3 --restart unless-stopped --gpus all
          -p 8004:8000 vllm/vllm-openai:latest --model BAAI/bge-m3 --runner pooling --convert embed
          --gpu-memory-utilization 0.08
        </span>
      </template>
    </div>

    <!-- 上传 -->
    <div class="card-inner">
      <div class="sec-title">上传教材（PDF / DOCX / TXT / MD，自动切片并向量化入库）</div>
      <div class="kb-form">
        <input ref="fileInput" type="file" accept=".pdf,.docx,.txt,.md" hidden @change="onFileChange" />
        <el-select v-model="subject" placeholder="科目" filterable allow-create default-first-option size="small" style="width: 110px">
          <el-option v-for="s in subjectOptions" :key="s" :label="s" :value="s" />
        </el-select>
        <el-input v-model="grade" placeholder="年级（可选）" size="small" style="width: 130px" />
        <el-button type="primary" size="small" :loading="uploading" @click="pickFile">
          {{ uploading ? '解析入库中…' : '选择文件并上传' }}
        </el-button>
        <span class="kb-note">标题自动取文件名（不含扩展名）</span>
      </div>
      <div v-if="uploadMsg" :class="['kb-msg', uploadMsg.ok ? '' : 'bad']">{{ uploadMsg.text }}</div>
    </div>

    <!-- 文档列表 -->
    <div class="card-inner">
      <div class="sec-title">已入库文档（{{ docs.length }}）</div>
      <el-table :data="docs" size="small" empty-text="暂无文档，先上传一份教材试试">
        <el-table-column prop="title" label="标题" min-width="180" show-overflow-tooltip />
        <el-table-column prop="subject" label="科目" width="80" />
        <el-table-column prop="grade" label="年级" width="90" />
        <el-table-column prop="chunk_cnt" label="切片数" width="80" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === 'ok' ? 'success' : row.status === 'processing' ? 'info' : 'danger'">
              {{ row.status === 'ok' ? '已入库' : row.status === 'processing' ? '处理中' : '失败' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="入库时间" width="150">
          <template #default="{ row }">{{ (row.created_at || '').replace('T', ' ').slice(0, 16) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="{ row }">
            <el-button link type="primary" size="small" :disabled="busyRows.has(row.id)"
                       @click="rebuildDoc(row)">
              {{ busyRows.has(row.id) ? '重建中…' : '重建' }}
            </el-button>
            <el-popconfirm :title="`删除「${row.title}」？其向量切片与文件一并删除。`"
              confirm-button-text="删除" cancel-button-text="取消" confirm-button-type="danger" width="220"
              @confirm="delDoc(row)">
              <template #reference>
                <el-button link type="danger" size="small">删除</el-button>
              </template>
            </el-popconfirm>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 检索测试 -->
    <div class="card-inner">
      <div class="sec-title">检索测试（教案/教师助手生成时会自动检索以下片段注入 AI）</div>
      <div class="kb-form">
        <el-input v-model="q" placeholder="如：一元二次方程的判别式" size="small" style="flex: 1"
          @keyup.enter="doSearch" />
        <el-button size="small" :loading="searching" @click="doSearch">检索</el-button>
      </div>
      <div v-for="(h, i) in hits" :key="i" class="hit">
        <div class="hit-head">
          <el-tag size="small" type="info">{{ h.title }}</el-tag>
          <span class="hit-score">相似度 {{ h.score }}</span>
        </div>
        <div class="hit-text">{{ h.text }}</div>
      </div>
      <el-empty v-if="!hits.length && searched" description="没有匹配的片段" :image-size="48" />
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import * as api from '../api.js'

const st = ref({})
const docs = ref([])
const subject = ref('')
const grade = ref('')
const uploading = ref(false)
const uploadMsg = ref(null)
const fileInput = ref(null)
let pickedFile = null

const q = ref('')
const hits = ref([])
const searching = ref(false)
const searched = ref(false)

const subjectOptions = ['数学', '语文', '英语', '物理', '化学', '生物', '历史', '地理', '政治']
const kbOk = computed(() => st.value.qdrant && st.value.embed)

async function load() {
  try {
    const r = await api.kbDocs()
    docs.value = r.docs || []
    st.value = r.status || {}
  } catch { /* 后端未重启时静默 */ }
}

function pickFile() {
  fileInput.value?.click()
}

function onFileChange(e) {
  pickedFile = e.target.files?.[0] || null
  if (pickedFile) doUpload()
}

/** 文档标题统一取文件名（去掉扩展名） */
function docTitleOf(file) {
  return (file?.name || '').replace(/\.[^.]+$/, '').trim() || '未命名文档'
}

async function doUpload() {
  if (!pickedFile) return
  const docTitle = docTitleOf(pickedFile)
  uploading.value = true
  uploadMsg.value = null
  try {
    const r = await api.kbUpload({ file: pickedFile, title: docTitle, subject: subject.value, grade: grade.value })
    if (r.error) uploadMsg.value = { ok: false, text: r.error }
    else {
      uploadMsg.value = { ok: true, text: `「${r.title || docTitle}」已入库，切分为 ${r.chunks} 个片段` }
      pickedFile = null
      load()
    }
  } catch (e) {
    uploadMsg.value = { ok: false, text: '上传失败：' + e.message }
  } finally {
    uploading.value = false
    if (fileInput.value) fileInput.value.value = ''
  }
}

async function doSearch() {
  if (!q.value.trim()) return
  searching.value = true
  searched.value = true
  try {
    const r = await api.kbSearch(q.value.trim(), subject.value || '')
    hits.value = r.hits || []
    if (r.error) ElMessage.error(r.error)
  } catch (e) {
    ElMessage.error('检索失败：' + e.message)
  } finally {
    searching.value = false
  }
}

async function delDoc(row) {
  const r = await api.kbDelete(row.id)
  if (r.error) ElMessage.error(r.error)
  else { ElMessage.success('已删除'); load() }
}

const busyRows = ref(new Set())
async function rebuildDoc(row) {
  busyRows.value = new Set([...busyRows.value, row.id])
  ElMessage.info(`正在重建「${row.title}」（坏文字层页会走 OCR，可能需要几分钟）…`)
  try {
    const r = await api.kbReingest(row.id)
    if (r.error) ElMessage.error(r.error)
    else ElMessage.success(`重建完成，共 ${r.chunks} 片`)
  } finally {
    const s = new Set(busyRows.value); s.delete(row.id); busyRows.value = s
    load()
  }
}

onMounted(load)
</script>

<style scoped>
.kbview { display: flex; flex-direction: column; gap: 8px; min-width: 0; max-width: 100%; }
.kb-status { font-size: 13px; border-radius: 8px; padding: 10px 14px; line-height: 1.7; }
.kb-status.ok { background: #ECFDF5; color: #065F46; border: 1px solid #A7F3D0; }
.kb-status.bad { background: #FEF2F2; color: #991B1B; border: 1px solid #FECACA; }
.kb-hint { display: block; font-size: 12px; color: #991B1B; opacity: 0.8; }
.card-inner { background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb);
  border-radius: 8px; padding: 14px 16px; }
.sec-title { font-weight: 600; font-size: 14px; margin-bottom: 10px; }
.kb-form { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.kb-msg { font-size: 13px; margin-top: 8px; color: #065F46; }
.kb-msg.bad { color: #DC2626; }
.kb-note { font-size: 12px; color: var(--text-dim, #6b7280); }
.hit { margin-top: 10px; border-top: 1px dashed var(--border, #e5e7eb); padding-top: 8px; }
.hit-head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
.hit-score { font-size: 12px; color: var(--text-dim, #6b7280); }
.hit-text { font-size: 13px; line-height: 1.7; color: #374151; white-space: pre-wrap; }
@media (max-width: 720px) { .kb-form .el-input, .kb-form .el-select { width: 100% !important; flex: 1 1 100%; } }
</style>
