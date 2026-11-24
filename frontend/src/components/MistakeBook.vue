<template>
  <div class="mkview layout layout-archive">
    <!-- 筛选 -->
    <div class="card-inner">
      <div class="sec-title">错题本（批改时自动归集错题，可还原题目、举一反三、组卷打印重练）</div>
      <div class="mk-filters">
        <el-select v-model="clsId" placeholder="班级（全部）" clearable size="small" style="width: 130px" @change="clsId && loadStudents()">
          <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-select v-model="stuId" placeholder="学生（全部）" clearable filterable size="small"
          style="width: 130px" :disabled="!clsId" @change="load">
          <el-option v-for="s in students" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
        <el-select v-model="subject" placeholder="科目（全部）" clearable filterable allow-create size="small" style="width: 120px" @change="load">
          <el-option v-for="s in subjects" :key="s" :label="s" :value="s" />
        </el-select>
        <el-select v-model="tag" placeholder="错因（全部）" clearable size="small" style="width: 130px" @change="load">
          <el-option v-for="t in tags" :key="t.tag" :label="`${t.tag}（${t.cnt}）`" :value="t.tag" />
        </el-select>
        <el-button size="small" :loading="loading" @click="load">查询</el-button>
        <el-button size="small" type="primary" plain @click="openManual">手动添加</el-button>
        <span class="mk-count" v-if="!error">共 {{ items.length }} 道错题</span>
      </div>
      <div v-if="error" class="mk-err">{{ error }}</div>
    </div>

    <!-- 错题列表 -->
    <div class="card-inner" v-if="items.length">
      <div v-for="it in items" :key="it.id" class="mk-item">
        <div class="mk-head">
          <el-checkbox :model-value="basket.has(it.id)" @change="toggleBasket(it)" />
          <span class="mk-no">题号 {{ it.problem_no || '-' }}</span>
          <el-tag size="small" type="info">{{ it.subject || '未设科目' }}</el-tag>
          <el-tag v-if="it.tag && it.tag !== '无'" size="small" type="danger">{{ it.tag }}</el-tag>
          <span class="mk-meta">{{ it.class_name || '未分班' }} · {{ it.student_name || '未署名' }}</span>
          <span class="mk-meta">{{ (it.created_at || '').replace('T', ' ').slice(0, 16) }} · {{ it.batch_name }}</span>
          <span class="mk-spacer" />
          <el-button link type="primary" size="small" :loading="busy.has('r' + it.id)" @click="restore(it)">还原题目</el-button>
          <el-button link type="primary" size="small" :loading="busy.has('v' + it.id)" @click="genVariants(it)">举一反三</el-button>
          <el-popconfirm title="移出错题本？不影响批改报告统计" confirm-button-text="移出" cancel-button-text="取消"
            confirm-button-type="danger" width="200" @confirm="delItem(it)">
            <template #reference>
              <el-button link type="danger" size="small">删除</el-button>
            </template>
          </el-popconfirm>
        </div>
        <div class="mk-body">
          <el-image v-if="it.img_path" :src="imgUrl(it.id)" fit="cover" class="mk-img"
            :preview-src-list="[imgUrl(it.id)]" preview-teleported hide-on-click-modal />
          <div class="mk-texts">
            <div v-if="it.q_clean" class="mk-clean">
              <span class="mk-label">题目还原</span>{{ it.q_clean }}
            </div>
            <div v-else-if="it.q_text" class="mk-ocr">
              <span class="mk-label">OCR 原文</span>{{ it.q_text }}
            </div>
            <div class="mk-comment">批改点评：{{ it.comment || '-' }}</div>
          </div>
        </div>
        <!-- 变式题 -->
        <div v-for="(v, vi) in it._variants" :key="vi" class="mk-variant">
          <div class="mk-v-head"><el-tag size="small" type="warning">变式 {{ vi + 1 }}</el-tag>
            <span v-if="it._kp" class="mk-kp">{{ it._kp }}</span></div>
          <div class="mk-v-q" v-html="md(v.question)" />
          <div class="mk-v-ans"><b>参考答案：</b><span v-html="md(v.answer)" /></div>
          <div class="mk-v-ans" v-if="v.analysis"><b>点拨：</b><span v-html="md(v.analysis)" /></div>
        </div>
      </div>
    </div>
    <el-empty v-else-if="!loading && !error" description="没有符合条件的错题。批改作业时选填班级/学生，错题会自动归集到这里" :image-size="60" />

    <!-- 组卷篮 -->
    <div v-if="items.length" class="mk-basket">
      <el-checkbox :model-value="allSelected" :indeterminate="someSelected" @change="toggleSelectAll">全选</el-checkbox>
      <span>已选 {{ basket.size }} 道错题</span>
      <span class="mk-basket-hint">（重练卷含错题{{ basketVariantsCnt ? '与其变式题' : '' }}，文末附参考答案）</span>
      <span class="mk-spacer" />
      <el-popconfirm title="将所选错题移出错题本？不影响批改报告统计" confirm-button-text="移出" cancel-button-text="取消"
        confirm-button-type="danger" width="220" @confirm="delSelected">
        <template #reference>
          <el-button size="small" type="danger" :disabled="!basket.size">删除</el-button>
        </template>
      </el-popconfirm>
      <el-button size="small" :disabled="!basket.size" @click="basket.clear()">清空选择</el-button>
      <el-button type="primary" size="small" :disabled="!basket.size" @click="printPaper">打印重练卷</el-button>
    </div>
    <!-- 手动录入错题 -->
    <el-dialog v-model="dlgVisible" title="手动添加错题" width="580px" :close-on-click-modal="false">
      <div class="md-tip">用于自动圈题覆盖不到的场景（整卷、讲评课、外来试卷等）。录入后自动进错题本，可还原/举一反三/组卷打印。</div>
      <el-form :model="form" label-width="78px" size="small">
        <el-form-item label="科目" required>
          <el-select v-model="form.subject" placeholder="选择或输入科目" filterable allow-create default-first-option style="width: 160px">
            <el-option v-for="s in subjectOptions" :key="s" :label="s" :value="s" />
          </el-select>
        </el-form-item>
        <el-form-item label="班级">
          <el-select v-model="form.class_id" placeholder="可不选" clearable style="width: 160px" @change="loadFormStudents">
            <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
          </el-select>
          <el-select v-model="form.student_id" placeholder="学生（可不选）" clearable filterable style="width: 160px; margin-left: 8px"
            :disabled="!form.class_id">
            <el-option v-for="s in formStudents" :key="s.id" :label="s.name" :value="s.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="题号">
          <el-input v-model="form.problem_no" placeholder="如 12 / 三.2，可不填" style="width: 160px" maxlength="32" />
        </el-form-item>
        <el-form-item label="错因">
          <el-select v-model="form.tag" placeholder="可选，也可自己输入" filterable allow-create default-first-option style="width: 200px">
            <el-option v-for="t in tags" :key="t.tag" :label="t.tag" :value="t.tag" />
          </el-select>
        </el-form-item>
        <el-form-item label="题目内容" required>
          <el-input v-model="form.q_text" type="textarea" :rows="5" maxlength="2000" show-word-limit
            placeholder="粘贴或输入完整题干。图形题可用文字描述图形要素，如“如图，三角形ABC中……”" />
        </el-form-item>
        <el-form-item label="批改点评">
          <el-input v-model="form.comment" type="textarea" :rows="2" maxlength="255"
            placeholder="可选：错在哪里、正确思路" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button size="small" @click="dlgVisible = false">取消</el-button>
        <el-button size="small" type="primary" :loading="saving" @click="saveManual">保存并加入错题本</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onActivated, ref, reactive, computed } from 'vue'
import { ElMessage } from 'element-plus'
import * as api from '../api.js'
import { state, lessonApi } from '../store.js'
import { renderMd } from '../utils/md.js'

const md = renderMd
const classes = ref([])
const students = ref([])
const subjects = ref([])
const tags = ref([])
const clsId = ref(null)
const stuId = ref(null)
const subject = ref('')
const tag = ref('')
const items = ref([])
const loading = ref(false)
const error = ref('')
const busy = reactive(new Set())
const basket = reactive(new Map()) // id -> {item, variants}

const basketVariantsCnt = computed(() =>
  [...basket.values()].reduce((n, b) => n + (b.variants?.length || 0), 0))

const imgUrl = (id) => api.mistakeImgUrl(id) + '?_=' + Date.now()

async function loadBase() {
  const rs = await Promise.allSettled([api.archiveClasses(), api.archiveSubjects()])
  if (rs[0].status === 'fulfilled') classes.value = rs[0].value.classes || []
  if (rs[1].status === 'fulfilled') subjects.value = rs[1].value.subjects || []
}

async function loadStudents() {
  stuId.value = null
  if (!clsId.value) { students.value = []; return }
  const r = await api.archiveStudents(clsId.value).catch(() => ({ students: [] }))
  students.value = r.students || []
  load()
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    const r = await api.mistakesList({ studentId: stuId.value, classId: clsId.value,
      subject: subject.value, tag: tag.value, limit: 200 })
    if (r.error) { error.value = r.error; items.value = []; tags.value = []; return }
    items.value = (r.items || []).map((it) => ({ ...it, _variants: [], _kp: '' }))
    tags.value = r.tags || []
  } catch (e) {
    error.value = '加载失败：' + e.message
  } finally {
    loading.value = false
  }
}

/** 题目还原：VLM 把裁剪图转写成干净题目（批改配置，需视觉模型） */
async function restore(it) {
  busy.add('r' + it.id)
  try {
    const r = await api.mistakeRestore(it.id, { baseUrl: state.config.baseUrl,
      apiKey: state.config.apiKey, model: state.config.model })
    if (r.error) ElMessage.error(r.error)
    else {
      it.q_clean = r.question
      ElMessage.success(r.cached ? '已使用缓存题目' : '题目还原完成')
    }
  } catch (e) {
    ElMessage.error('还原失败：' + e.message)
  } finally {
    busy.delete('r' + it.id)
  }
}

/** 举一反三：教材 RAG + 教案模型（纯文本生成，速度更快） */
async function genVariants(it) {
  busy.add('v' + it.id)
  try {
    const cfg = lessonApi()
    const r = await api.mistakeVariants(it.id, { ...cfg, count: 3 })
    if (r.error) { ElMessage.error(r.error); return }
    it._variants = r.variants || []
    it._kp = r.kp || ''
    if (!basket.has(it.id)) toggleBasket(it) // 生成后自动加入组卷篮
    ElMessage.success(`已生成 ${it._variants.length} 道变式题`)
  } catch (e) {
    ElMessage.error('生成失败：' + e.message)
  } finally {
    busy.delete('v' + it.id)
  }
}

function toggleBasket(it) {
  if (basket.has(it.id)) basket.delete(it.id)
  else basket.set(it.id, { item: it, variants: it._variants })
}

/** 移出错题本（软删除，批改报告不受影响） */
async function delItem(it) {
  try {
    const r = await api.mistakeDelete(it.id)
    if (r.error) { ElMessage.error(r.error); return }
    basket.delete(it.id)
    items.value = items.value.filter((x) => x.id !== it.id)
    ElMessage.success('已移出错题本')
  } catch (e) {
    ElMessage.error('删除失败：' + e.message)
  }
}

// ---- 全选 / 批量删除（复用组卷篮选择） ----
const allSelected = computed(() =>
  items.value.length > 0 && items.value.every((it) => basket.has(it.id)))
const someSelected = computed(() =>
  basket.size > 0 && !allSelected.value)

function toggleSelectAll(checked) {
  basket.clear()
  if (checked) items.value.forEach((it) => basket.set(it.id, { item: it, variants: it._variants }))
}

/** 删除组卷篮里选中的错题（软删除，批改报告不受影响） */
async function delSelected() {
  const ids = [...basket.keys()]
  if (!ids.length) return
  try {
    const r = await api.mistakeBatchDelete(ids)
    if (r.error) { ElMessage.error(r.error); return }
    const idsSet = new Set(ids)
    items.value = items.value.filter((x) => !idsSet.has(x.id))
    basket.clear()
    ElMessage.success(`已移出 ${r.deleted ?? ids.length} 道错题`)
  } catch (e) {
    ElMessage.error('批量删除失败：' + e.message)
  }
}

// ---- 手动录入错题 ----
const dlgVisible = ref(false)
const saving = ref(false)
const formStudents = ref([])
const form = reactive({ subject: '', class_id: null, student_id: null,
  problem_no: '', tag: '', comment: '', q_text: '' })
const subjectOptions = computed(() => {
  const set = new Set(subjects.value)
  if (state.config.subject) set.add(state.config.subject)
  return [...set]
})

function openManual() {
  Object.assign(form, {
    subject: subject.value || state.config.subject || '',
    class_id: clsId.value || null, student_id: null,
    problem_no: '', tag: tag.value || '', comment: '', q_text: '',
  })
  formStudents.value = []
  if (form.class_id) loadFormStudents()
  dlgVisible.value = true
}

async function loadFormStudents() {
  form.student_id = null
  formStudents.value = []
  if (!form.class_id) return
  const r = await api.archiveStudents(form.class_id).catch(() => ({ students: [] }))
  formStudents.value = r.students || []
}

async function saveManual() {
  const subj = (form.subject || '').trim()
  const text = (form.q_text || '').trim()
  if (!subj) { ElMessage.warning('请选择或输入科目'); return }
  if (!text) { ElMessage.warning('题目内容不能为空'); return }
  saving.value = true
  try {
    const r = await api.mistakeManual({
      subject: subj, q_text: text, problem_no: form.problem_no,
      tag: form.tag || '', comment: form.comment || '',
      class_id: form.class_id || null, student_id: form.student_id || null,
    })
    if (r.error) { ElMessage.error(r.error); return }
    ElMessage.success('已加入错题本')
    dlgVisible.value = false
    load()
  } catch (e) {
    ElMessage.error('保存失败：' + e.message)
  } finally {
    saving.value = false
  }
}

/** 打印重练卷：题目在前，参考答案附后 */
function printPaper() {
  const list = [...basket.values()]
  const origin = window.location.origin
  const esc = (s) => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
  // 题干开头是否已带原卷题号（10. / 第3题 / 二、 等）——带了就不再加新编号，避免"1. 10."双题号
  const HAS_QNUM = /^\s*(?:第\s*\d+\s*题|\d{1,3}\s*[.．、)）]|[一二三四五六七八九十]{1,3}\s*[、.．])/
  let qHtml = '', aHtml = ''
  let no = 0
  for (const b of list) {
    const it = b.item
    no += 1
    const stem = (it.q_clean || it.q_text || '').trim()
    const head = HAS_QNUM.test(stem) ? esc(stem) : `${no}. ${esc(stem || '（题目见下图）')}`
    qHtml += `<div class="q"><div class="qt">${head}</div>`
    if (it.img_path) qHtml += `<img class="qimg" src="${origin}/api/mistakes/img/${it.id}">`
    qHtml += `<div class="qblank">　</div>`
    ;(b.variants || []).forEach((v, i) => {
      qHtml += `<div class="qt vq">${no}.${i + 1} ${esc(v.question)}</div><div class="qblank">　</div>`
      aHtml += `<div class="a"><b>${no}.${i + 1}</b> ${esc(v.answer)}${v.analysis ? `<span class="an">（点拨：${esc(v.analysis)}）</span>` : ''}</div>`
    })
    aHtml += `<div class="a"><b>${no}</b> 原题错因：${esc(it.tag || '未归类')} —— ${esc(it.comment || '')}</div>`
    qHtml += `</div>`
  }
  const today = new Date().toLocaleDateString('zh-CN')
  const w = window.open('', '_blank')
  if (!w) { ElMessage.error('浏览器拦截了打印窗口，请允许弹窗'); return }
  w.document.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>错题重练卷 ${today}</title>
<style>
  body { font-family: 'Microsoft YaHei', serif; color: #111; max-width: 720px; margin: 0 auto; padding: 24px 32px; }
  h1 { font-size: 18px; text-align: center; } .sub { text-align: center; color: #555; font-size: 12px; margin-bottom: 20px; }
  .q { margin-bottom: 18px; padding-bottom: 12px; border-bottom: 1px dashed #bbb; page-break-inside: avoid; }
  .qt { font-size: 14px; line-height: 1.8; white-space: pre-wrap; }
  .qimg { max-width: 100%; max-height: 260px; display: block; margin: 8px 0; }
  .qblank { border-bottom: 1px solid #999; height: 56px; }
  .vq { margin-top: 10px; }
  h2 { font-size: 15px; margin-top: 28px; page-break-before: always; }
  .a { font-size: 13px; line-height: 1.7; margin: 6px 0; }
  .an { color: #555; font-size: 12px; }
  @media print { body { padding: 0; } }
</style></head><body>
<h1>错题重练卷</h1>
<div class="sub">${today} · 共 ${list.length} 道错题 · ${basketVariantsCnt.value} 道变式题</div>
${qHtml}
<h2>参考答案与点拨</h2>
${aHtml || '<div class="a">无</div>'}
<script>window.onload = () => setTimeout(() => window.print(), 600)<\/script>
</body></html>`)
  w.document.close()
}

// App.vue 用 KeepAlive 缓存视图，onMounted 只在首次挂载执行一次；
// onActivated 每次切入本视图都会触发，保证刚批改出的错题即时可见
onActivated(() => { loadBase(); load() })
</script>

<style scoped>
.mkview { display: flex; flex-direction: column; gap: 8px; min-width: 0; max-width: 100%; }
.card-inner { background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb);
  border-radius: 8px; padding: 14px 16px; }
.sec-title { font-weight: 600; font-size: 14px; margin-bottom: 10px; }
.mk-filters { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.mk-count { font-size: 12px; color: var(--text-dim, #6b7280); }
.mk-err { font-size: 13px; color: #DC2626; margin-top: 8px; }
.mk-item { padding: 12px 0; border-top: 1px dashed var(--border, #e5e7eb); }
.mk-item:first-child { border-top: none; padding-top: 2px; }
.mk-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.mk-no { font-weight: 600; font-size: 13px; }
.mk-meta { font-size: 12px; color: var(--text-dim, #6b7280); }
.mk-spacer { flex: 1; }
.mk-body { display: flex; gap: 12px; }
.mk-img { width: 200px; height: 120px; border-radius: 6px; border: 1px solid var(--border, #e5e7eb); flex: none; }
.mk-texts { flex: 1; min-width: 0; font-size: 13px; line-height: 1.7; }
.mk-label { display: inline-block; font-size: 11px; color: #0891B2; border: 1px solid #67E8F9;
  background: #ECFEFF; border-radius: 4px; padding: 0 6px; margin-right: 6px; }
.mk-ocr .mk-label { color: #6B7280; border-color: #D1D5DB; background: #F9FAFB; }
.mk-clean, .mk-ocr { margin-bottom: 6px; }
.mk-comment { color: #B45309; font-size: 12px; }
.mk-variant { margin: 10px 0 0 26px; padding: 10px 12px; background: #FFFBEB;
  border: 1px solid #FDE68A; border-radius: 8px; }
.mk-v-head { display: flex; gap: 8px; align-items: center; margin-bottom: 6px; }
.mk-kp { font-size: 12px; color: #92400E; }
.mk-v-q { font-size: 13px; line-height: 1.8; }
.mk-v-ans { font-size: 12px; color: #374151; margin-top: 4px; line-height: 1.7; }
.mk-basket { position: sticky; bottom: 12px; display: flex; align-items: center; gap: 10px;
  background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 10px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.1); padding: 10px 16px; font-size: 13px; z-index: 5; }
.mk-basket-hint { font-size: 12px; color: var(--text-dim, #6b7280); }
.md-tip { font-size: 12px; color: #6B7280; line-height: 1.7; margin: -4px 0 12px; }
@media (max-width: 720px) { .mk-body { flex-direction: column; } .mk-img { width: 100%; height: auto; } }
</style>
