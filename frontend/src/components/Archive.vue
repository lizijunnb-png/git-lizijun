<template>
  <div class="archive layout layout-archive">
    <el-tabs v-model="tab">
      <el-tab-pane label="总览" name="ov" />
      <el-tab-pane label="班级档案" name="cls" />
      <el-tab-pane label="学生档案" name="stu" />
    </el-tabs>

    <!-- 总览 -->
    <div v-if="tab === 'ov'">
      <div class="stat-row">
        <div class="stat-box">
          <div class="stat-num">{{ ov.total_records ?? 0 }}</div>
          <div class="stat-label">累计批改记录</div>
        </div>
        <div class="stat-box" v-for="(r, i) in ov.by_class_subject?.slice(0, 3)" :key="i">
          <div class="stat-num" :class="scoreClass(r.avg_score)">{{ fmt(r.avg_score) }}</div>
          <div class="stat-label">{{ r.class_name }} · {{ r.subject }}（{{ r.cnt }} 次）</div>
        </div>
      </div>
      <div class="card-inner">
        <div class="sec-title">班级 × 科目 平均分（从低到高，越靠前越需要加强）</div>
        <el-table :data="ov.by_class_subject || []" size="small" empty-text="暂无数据，完成一次批改后自动生成">
          <el-table-column prop="class_name" label="班级" width="160" />
          <el-table-column prop="subject" label="科目" width="100" />
          <el-table-column prop="cnt" label="批改次数" width="90" />
          <el-table-column label="平均分" width="110">
            <template #default="{ row }">
              <span :class="scoreClass(row.avg_score)">{{ fmt(row.avg_score) }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="wrong_total" label="累计错误数" />
        </el-table>
        <div class="sec-title" style="margin-top: 16px">最近批改记录</div>
        <el-table :data="ov.recent || []" size="small">
          <el-table-column prop="created_at" label="时间" width="160">
            <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
          </el-table-column>
          <el-table-column prop="class_name" label="班级" width="110">
            <template #default="{ row }">{{ row.class_name || '-' }}</template>
          </el-table-column>
          <el-table-column prop="student_name" label="学生" width="110">
            <template #default="{ row }">{{ row.student_name || '-' }}</template>
          </el-table-column>
          <el-table-column prop="subject" label="科目" width="90" />
          <el-table-column prop="batch_name" label="批次" min-width="140" />
          <el-table-column label="得分率" width="110">
            <template #default="{ row }">
              <span :class="scoreClass(row.score)">{{ row.score }}%</span>
            </template>
          </el-table-column>
        </el-table>
      </div>
    </div>

    <!-- 班级档案 -->
    <div v-if="tab === 'cls'">
      <div class="filter-row">
        <el-select v-model="clsId" placeholder="选择班级" style="width: 200px" @change="loadClass">
          <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-select v-model="clsSubject" placeholder="全部科目" clearable style="width: 140px" @change="loadClass">
          <el-option v-for="s in subjects" :key="s" :label="s" :value="s" />
        </el-select>
        <el-button :icon="Refresh" @click="loadClass(true)" circle size="small" />
        <el-popconfirm
          title="删除班级会同时移除其学生；已有批改记录保留（班级/学生显示为空）。确定删除？"
          confirm-button-text="删除" cancel-button-text="取消" confirm-button-type="danger" width="260"
          @confirm="delClass">
          <template #reference>
            <el-button :icon="Delete" circle size="small" type="danger" plain :disabled="!clsId" />
          </template>
        </el-popconfirm>
      </div>
      <template v-if="clsRep">
        <!-- AI 教学分析（大模型基于多次批改数据生成） -->
        <div class="card-inner ai-card">
          <div class="sec-title ai-title">
            AI 教学分析（基于多次批改数据）
            <el-button size="small" type="primary" :loading="aiClsLoading" @click="genClsAi(true)">
              {{ clsAi ? '重新生成' : '生成分析' }}
            </el-button>
          </div>
          <div v-if="aiClsErr" class="ai-err">{{ aiClsErr }}</div>
          <template v-if="clsAi">
            <div class="ai-summary">{{ clsAi.summary }}</div>
            <div class="ai-block">
              <div class="ai-block-title">教学方案侧重方向</div>
              <ul class="advice-list">
                <li v-for="(f, i) in clsAi.focus" :key="i">{{ f }}</li>
              </ul>
            </div>
            <div class="ai-block">
              <div class="ai-block-title">具体教学措施</div>
              <ul class="advice-list">
                <li v-for="(a, i) in clsAi.actions" :key="i">{{ a }}</li>
              </ul>
            </div>
          </template>
          <el-empty v-else-if="!aiClsLoading && !aiClsErr" description="点击「生成分析」，大模型将结合历次批改记录给出教学侧重建议" :image-size="48" />
        </div>
        <div class="card-inner" v-if="clsRep.collective?.length">
          <div class="sec-title warn">集体出现问题（建议讲评课集中处理）</div>
          <div v-for="(t, i) in clsRep.collective" :key="i" class="collective-item">
            <el-tag type="danger" size="small">{{ t.tag }}</el-tag>
            <span>{{ t.stu_cnt }} 名学生共错 {{ t.wrong_cnt }} 处</span>
          </div>
        </div>
        <div class="card-inner" v-if="clsRep.advice?.length">
          <div class="sec-title">档案建议</div>
          <ul class="advice-list">
            <li v-for="(a, i) in clsRep.advice" :key="i">{{ a }}</li>
          </ul>
        </div>
        <div class="card-inner">
          <div class="sec-title">薄弱知识点（班级错误聚合）</div>
          <div v-if="clsRep.weak_tags?.length">
            <div v-for="t in clsRep.weak_tags" :key="t.tag" class="tag-row">
              <span class="tag-name">{{ t.tag }}</span>
              <el-progress :percentage="tagPct(t)" :color="'#DC2626'" :stroke-width="10" />
              <span class="tag-cnt">{{ t.wrong_cnt }} 处 / {{ t.stu_cnt }} 人</span>
            </div>
          </div>
          <el-empty v-else description="暂无错误记录" :image-size="48" />
        </div>
        <div class="card-inner" v-if="heat.kps?.length">
          <div class="sec-title">掌握热力图（知识点 × 学生；越绿越熟练，越红越薄弱）</div>
          <div class="heat-scroll">
            <table class="heat-table">
              <thead>
                <tr>
                  <th class="heat-kp">知识点</th>
                  <th v-for="s in heat.students" :key="s.id" class="heat-stu">{{ s.name }}</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="k in heat.kps" :key="k">
                  <td class="heat-kp">{{ k }}</td>
                  <td v-for="s in heat.students" :key="s.id" class="heat-cell"
                    :style="heatStyle(heat.cells[k + '|' + s.id])">
                    {{ heatLabel(heat.cells[k + '|' + s.id]) }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="card-inner">
          <div class="sec-title">学生表现（按平均分升序，靠前需重点关注）</div>
          <el-table :data="clsRep.students || []" size="small" empty-text="该班级暂无关联学生的批改记录">
            <el-table-column prop="name" label="学生" width="120" />
            <el-table-column prop="cnt" label="批改次数" width="90" />
            <el-table-column label="平均分" width="110">
              <template #default="{ row }">
                <span :class="scoreClass(row.avg_score)">{{ fmt(row.avg_score) }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="wrong_total" label="累计错误" width="100" />
            <el-table-column label="最近批改" width="160">
              <template #default="{ row }">{{ fmtTime(row.last_at) }}</template>
            </el-table-column>
            <el-table-column width="150">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="viewStudent(row.id)">查看学生档案</el-button>
                <el-popconfirm
                  :title="`删除学生「${row.name}」？其批改记录保留。`"
                  confirm-button-text="删除" cancel-button-text="取消" confirm-button-type="danger" width="220"
                  @confirm="delStudentRow(row.id)">
                  <template #reference>
                    <el-button link type="danger" size="small">删除</el-button>
                  </template>
                </el-popconfirm>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>
    </div>

    <!-- 学生档案 -->
    <div v-if="tab === 'stu'">
      <div class="filter-row">
        <el-select v-model="stuClsId" placeholder="选择班级" style="width: 180px" @change="onStuClassChange">
          <el-option v-for="c in classes" :key="c.id" :label="c.name" :value="c.id" />
        </el-select>
        <el-select v-model="stuId" placeholder="选择学生" style="width: 160px" @change="loadStudent">
          <el-option v-for="s in stuOptions" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
        <el-select v-model="stuSubject" placeholder="全部科目" clearable style="width: 140px" @change="loadStudent">
          <el-option v-for="s in subjects" :key="s" :label="s" :value="s" />
        </el-select>
        <el-button :icon="Refresh" @click="loadStudent(true)" circle size="small" />
        <el-popconfirm
          title="删除该学生？其批改记录会保留（学生显示为空）。"
          confirm-button-text="删除" cancel-button-text="取消" confirm-button-type="danger" width="220"
          @confirm="delStu">
          <template #reference>
            <el-button :icon="Delete" circle size="small" type="danger" plain :disabled="!stuId" />
          </template>
        </el-popconfirm>
      </div>
      <template v-if="stuRep && stuRep.student">
        <div class="stu-head">
          <span class="stu-name">{{ stuRep.student.name }}</span>
          <el-tag size="small">{{ stuRep.student.class_name }}</el-tag>
        </div>
        <!-- 学生弱项评估（知识点掌握）：手动录入为主，教案/教师助手会自动引用 -->
        <div class="card-inner">
          <div class="sec-title">
            学生弱项评估 · 知识点掌握
            <span class="sec-hint">手动录入，批改数据不可靠时以此为准；录入后教案生成与教师助手会自动引用</span>
          </div>
          <div class="mastery-form">
            <el-select v-model="mySubject" placeholder="科目" filterable allow-create default-first-option
              style="width: 96px" size="small">
              <el-option v-for="s in subjects" :key="s" :label="s" :value="s" />
            </el-select>
            <el-input v-model="myKp" placeholder="知识点，如：二次函数·图像性质" size="small" style="flex: 1" />
            <el-select v-model="myLevel" style="width: 104px" size="small">
              <el-option v-for="(n, v) in LEVEL_NAMES" :key="v" :label="n" :value="Number(v)" />
            </el-select>
            <el-button type="primary" size="small" :loading="mySaving" @click="saveMastery">录入</el-button>
          </div>
          <el-table v-if="masteryItems.length" :data="masteryItems" size="small" style="margin-top: 10px">
            <el-table-column prop="subject" label="科目" width="80" />
            <el-table-column prop="kp_name" label="知识点" min-width="160" show-overflow-tooltip />
            <el-table-column label="程度" width="96">
              <template #default="{ row }">
                <el-tag size="small" :type="levelTag(row.level)">{{ row.level_name }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="来源" width="88">
              <template #default="{ row }">
                <el-tag size="small" :type="row.source === 'manual' ? 'success' : 'warning'">
                  {{ row.source === 'manual' ? '手动' : 'AI待确认' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column prop="note" label="备注" min-width="110" show-overflow-tooltip />
            <el-table-column label="操作" width="110">
              <template #default="{ row }">
                <el-button v-if="row.source !== 'manual'" link type="primary" size="small"
                  @click="confirmMastery(row)">确认</el-button>
                <el-button link type="danger" size="small" @click="delMastery(row)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
          <div v-else class="mastery-empty">还没有录入记录。示例：数学 / 一元二次方程·判别式 / 薄弱 / 备注「配方法不熟」</div>
        </div>
        <!-- AI 学习分析（大模型基于该生历次批改数据生成） -->
        <div class="card-inner ai-card">
          <div class="sec-title ai-title">
            AI 学习分析（基于历次批改数据）
            <el-button size="small" type="primary" :loading="aiStuLoading" @click="genStuAi(true)">
              {{ stuAi ? '重新生成' : '生成分析' }}
            </el-button>
          </div>
          <div v-if="aiStuErr" class="ai-err">{{ aiStuErr }}</div>
          <template v-if="stuAi">
            <div class="ai-summary">{{ stuAi.summary }}</div>
            <div class="ai-block">
              <div class="ai-block-title">学习侧重点</div>
              <ul class="advice-list">
                <li v-for="(f, i) in stuAi.focus" :key="i">{{ f }}</li>
              </ul>
            </div>
            <div class="ai-block">
              <div class="ai-block-title">练习建议</div>
              <ul class="advice-list">
                <li v-for="(a, i) in stuAi.actions" :key="i">{{ a }}</li>
              </ul>
            </div>
          </template>
          <el-empty v-else-if="!aiStuLoading && !aiStuErr" description="点击「生成分析」，大模型将结合该生历次批改记录给出学习侧重点" :image-size="48" />
        </div>
        <div class="card-inner" v-if="stuRep.advice?.length">
          <div class="sec-title">档案建议</div>
          <ul class="advice-list">
            <li v-for="(a, i) in stuRep.advice" :key="i">{{ a }}</li>
          </ul>
        </div>
        <div class="card-inner">
          <div class="sec-title">薄弱知识点</div>
          <div v-if="stuRep.weak_tags?.length">
            <div v-for="t in stuRep.weak_tags" :key="t.tag" class="tag-row">
              <span class="tag-name">{{ t.tag }}</span>
              <el-progress :percentage="tagPct(t)" :color="'#DC2626'" :stroke-width="10" />
              <span class="tag-cnt">{{ t.wrong_cnt }} 处</span>
            </div>
          </div>
          <el-empty v-else description="暂无错误记录" :image-size="48" />
        </div>
        <div class="card-inner">
          <div class="sec-title">批改历史（最近 {{ stuRep.records?.length || 0 }} 次）</div>
          <el-table :data="stuRep.records || []" size="small" empty-text="暂无批改记录">
            <el-table-column prop="created_at" label="时间" width="160">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
            <el-table-column prop="subject" label="科目" width="90" />
            <el-table-column prop="batch_name" label="批次" min-width="140" />
            <el-table-column prop="total_problems" label="题数" width="70" />
            <el-table-column prop="wrong_problems" label="错题" width="70" />
            <el-table-column label="得分率" width="110">
              <template #default="{ row }">
                <span :class="scoreClass(row.score)">{{ row.score }}%</span>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup>
import { ref, watch } from 'vue'
import { Refresh, Delete } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { state } from '../store.js'
import * as api from '../api.js'

const tab = ref('ov')
const classes = ref([])
const subjects = ref([])

const ov = ref({})

const clsId = ref(null)
const clsSubject = ref('')
const clsRep = ref(null)

const stuClsId = ref(null)
const stuId = ref(null)
const stuSubject = ref('')
const stuOptions = ref([])
const stuRep = ref(null)

// AI 教学分析（大模型生成，带缓存）
const clsAi = ref(null)
const aiClsLoading = ref(false)
const aiClsErr = ref('')
const stuAi = ref(null)
const aiStuLoading = ref(false)
const aiStuErr = ref('')

// ---------------- 知识点掌握评估 ----------------

const LEVEL_NAMES = { 0: '未掌握', 1: '薄弱', 2: '基本掌握', 3: '熟练' }
const mySubject = ref('')
const myKp = ref('')
const myLevel = ref(1)
const mySaving = ref(false)
const masteryItems = ref([])
const heat = ref({ kps: [], students: [], cells: {} })

function levelTag(level) {
  return level <= 0 ? 'danger' : level === 1 ? 'warning' : level === 2 ? 'primary' : 'success'
}

async function loadMastery() {
  if (!stuId.value) return
  try {
    const r = await api.masteryStudent(stuId.value, stuSubject.value || '')
    masteryItems.value = r.items || []
  } catch { masteryItems.value = [] }
}

async function saveMastery() {
  if (!stuId.value) return
  if (!(mySubject.value || '').trim() || !(myKp.value || '').trim()) {
    ElMessage.warning('请填写科目和知识点')
    return
  }
  mySaving.value = true
  try {
    const r = await api.masterySave({
      student_id: stuId.value, subject: mySubject.value.trim(),
      kp_name: myKp.value.trim(), level: myLevel.value,
    })
    if (r.error) ElMessage.error(r.error)
    else {
      ElMessage.success('已录入，AI 生成（教案/教师助手）会自动引用')
      myKp.value = ''
      loadMastery()
      loadHeat()
    }
  } finally { mySaving.value = false }
}

async function confirmMastery(row) {
  const r = await api.masteryConfirm(row.id)
  if (r.error) ElMessage.error(r.error)
  else loadMastery()
}

async function delMastery(row) {
  const r = await api.masteryDelete(row.id)
  if (r.error) ElMessage.error(r.error)
  else { loadMastery(); loadHeat() }
}

async function loadHeat() {
  if (!clsId.value) return
  try {
    const r = await api.masteryClass(clsId.value, clsSubject.value || '')
    heat.value = r
  } catch { heat.value = { kps: [], students: [], cells: {} } }
}

const _HEAT_COLORS = { 0: '#FCA5A5', 1: '#FDBA74', 2: '#A7D8A0', 3: '#6FBF73' }

function heatStyle(level) {
  if (level == null) return { background: 'transparent', color: 'var(--text-dim, #9ca3af)' }
  return { background: _HEAT_COLORS[level] || 'transparent', color: level <= 1 ? '#7f1d1d' : '#173404' }
}

function heatLabel(level) {
  return level == null ? '·' : (['未', '弱', '基', '熟'][level] || '·')
}

async function loadBase() {
  // 两个请求各自兜底：一个失败不能把另一个的结果一起吞掉
  const [c, s] = await Promise.allSettled([
    api.archiveClasses(),
    api.archiveSubjects().catch(() => ({ subjects: [] })),
  ])
  if (c.status === 'fulfilled') classes.value = c.value.classes || []
  if (s.status === 'fulfilled') subjects.value = s.value.subjects || []
}

async function loadOverview() {
  try {
    ov.value = await api.archiveOverview()
  } catch {
    ov.value = {}
  }
}

async function loadClass(reloadBase = false) {
  if (reloadBase) await loadBase()
  if (!clsId.value) return
  try {
    clsRep.value = await api.archiveClass(clsId.value, clsSubject.value || '')
    genClsAi(false) // 有缓存直接回显，无缓存提示手动生成
    loadHeat()
  } catch {
    clsRep.value = null
  }
}

const _clsAiKey = ref('')
const _stuAiKey = ref('')

async function genClsAi(force) {
  if (!clsId.value) return
  const key = clsId.value + '|' + (clsSubject.value || '')
  const isNew = key !== _clsAiKey.value
  if (isNew) { clsAi.value = null; aiClsErr.value = ''; _clsAiKey.value = key }
  const { baseUrl, apiKey, model } = state.config
  if (!baseUrl || !model) {
    aiClsErr.value = '请先在「服务设置」里填好大模型服务地址'
    return
  }
  aiClsLoading.value = true
  aiClsErr.value = ''
  try {
    const r = await api.archiveAiAnalysis({
      scope: 'class', id: clsId.value, subject: clsSubject.value || '',
      baseUrl, apiKey, model,
    })
    if (r.error) {
      aiClsErr.value = r.error
      if (r.summary) clsAi.value = r // 部分成功也回显
    } else {
      clsAi.value = r
    }
  } catch (e) {
    aiClsErr.value = '请求失败：' + e.message
  } finally {
    aiClsLoading.value = false
  }
}

async function onStuClassChange() {
  stuId.value = null
  stuRep.value = null
  stuOptions.value = []
  if (!stuClsId.value) return
  try {
    const r = await api.archiveStudents(stuClsId.value)
    stuOptions.value = r.students || []
  } catch { /* ignore */ }
}

async function loadStudent(reloadBase = false) {
  if (reloadBase) await loadBase()
  if (!stuId.value) return
  try {
    stuRep.value = await api.archiveStudent(stuId.value, stuSubject.value || '')
    genStuAi(false)
    loadMastery()
  } catch {
    stuRep.value = null
  }
}

async function genStuAi(force) {  if (!stuId.value) return
  const key = stuId.value + '|' + (stuSubject.value || '')
  const isNew = key !== _stuAiKey.value
  if (isNew) { stuAi.value = null; aiStuErr.value = ''; _stuAiKey.value = key }
  const { baseUrl, apiKey, model } = state.config
  if (!baseUrl || !model) {
    aiStuErr.value = '请先在「服务设置」里填好大模型服务地址'
    return
  }
  aiStuLoading.value = true
  aiStuErr.value = ''
  try {
    const r = await api.archiveAiAnalysis({
      scope: 'student', id: stuId.value, subject: stuSubject.value || '',
      baseUrl, apiKey, model,
    })
    if (r.error) {
      aiStuErr.value = r.error
      if (r.summary) stuAi.value = r
    } else {
      stuAi.value = r
    }
  } catch (e) {
    aiStuErr.value = '请求失败：' + e.message
  } finally {
    aiStuLoading.value = false
  }
}

// ---------------- 删除 ----------------

async function delClass() {
  if (!clsId.value) return
  const r = await api.archiveDeleteClass(clsId.value)
  if (r.error) {
    ElMessage.error(r.error)
    return
  }
  ElMessage.success(r.deleted_students ? `班级已删除（含 ${r.deleted_students} 名学生）` : '班级已删除')
  clsId.value = null
  clsRep.value = null
  clsAi.value = null
  aiClsErr.value = ''
  loadBase()
}

async function delStu() {
  if (!stuId.value) return
  const r = await api.archiveDeleteStudent(stuId.value)
  if (r.error) {
    ElMessage.error(r.error)
    return
  }
  ElMessage.success('学生已删除（批改记录保留）')
  stuId.value = null
  stuRep.value = null
  stuAi.value = null
  aiStuErr.value = ''
  onStuClassChange()
}

async function delStudentRow(studentId) {
  const r = await api.archiveDeleteStudent(studentId)
  if (r.error) {
    ElMessage.error(r.error)
    return
  }
  ElMessage.success('学生已删除（批改记录保留）')
  if (stuId.value === studentId) { stuId.value = null; stuRep.value = null; stuAi.value = null }
  loadClass()
}

function viewStudent(id) {
  stuClsId.value = clsId.value
  stuSubject.value = clsSubject.value
  tab.value = 'stu'
  onStuClassChange().then(() => {
    stuId.value = id
    loadStudent()
  })
}

function fmt(v) {
  return v == null ? '-' : Number(v).toFixed(1)
}

function fmtTime(t) {
  if (!t) return '-'
  return String(t).replace('T', ' ').slice(0, 16)
}

function scoreClass(v) {
  if (v == null) return ''
  return v >= 85 ? 'score-good' : v >= 70 ? 'score-mid' : 'score-bad'
}

const _maxWrong = ref(1)
function tagPct(t) {
  const max = Math.max(...(clsRep.value?.weak_tags || stuRep.value?.weak_tags || [{ wrong_cnt: 1 }]).map((x) => x.wrong_cnt), 1)
  return Math.round((t.wrong_cnt / max) * 100)
}

async function refreshAll() {
  await loadBase()
  _maxWrong.value = 1
  if (tab.value === 'ov') await loadOverview()
  if (tab.value === 'cls') await loadClass()
  if (tab.value === 'stu') await loadStudent()
}

// 每次切换 tab 都重新拉基础数据（班级/科目列表）：
// 首次加载若恰逢后端重启，静默失败会导致下拉框永远为空
watch(tab, (t) => {
  if (t === 'ov') loadOverview()
  if (t === 'cls' || t === 'stu') loadBase()
})

// 页面挂载即拉取
loadBase().then(loadOverview)
</script>

<style scoped>
.archive { display: flex; flex-direction: column; gap: 8px; min-width: 0; max-width: 100%; }
/* 宽表格在窄屏内横向滚动而不是撑破页面 */
.archive :deep(.el-table) { width: 100%; }
.filter-row { display: flex; gap: 8px; margin-bottom: 12px; align-items: center; }
.card-inner { background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 14px 16px; margin-bottom: 12px; }
.sec-title { font-weight: 600; font-size: 14px; margin-bottom: 10px; }
.sec-hint { font-weight: 400; font-size: 12px; color: var(--text-dim, #9ca3af); margin-left: 8px; }
.sec-title.warn { color: #DC2626; }
.stat-row { display: flex; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; }
.stat-box { background: var(--card-bg, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 8px; padding: 14px 22px; min-width: 150px; }
.stat-num { font-size: 26px; font-weight: 700; }
.stat-label { font-size: 12px; color: var(--text-dim, #6b7280); margin-top: 4px; }
.advice-list { margin: 0; padding-left: 18px; }
.advice-list li { font-size: 13px; line-height: 1.9; }
.collective-item { display: flex; align-items: center; gap: 10px; padding: 6px 0; font-size: 13px; }
.tag-row { display: flex; align-items: center; gap: 12px; padding: 5px 0; }
.tag-name { width: 90px; font-size: 13px; text-align: right; flex-shrink: 0; }
.tag-cnt { font-size: 12px; color: var(--text-dim, #6b7280); width: 84px; flex-shrink: 0; }
.tag-row .el-progress { flex: 1; }
.stu-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.stu-name { font-size: 18px; font-weight: 700; }
.score-good { color: #16A34A; font-weight: 600; }
.score-mid { color: #D97706; font-weight: 600; }
.score-bad { color: #DC2626; font-weight: 600; }
.ai-card { border-left: 3px solid #2563EB; }
.ai-title { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ai-summary { font-size: 13px; line-height: 1.8; color: #374151; background: #EFF6FF; border-radius: 6px; padding: 10px 12px; margin-bottom: 10px; }
.ai-block { margin-bottom: 8px; }
.ai-block-title { font-size: 13px; font-weight: 600; color: #1D4ED8; margin: 6px 0 4px; }
.ai-err { font-size: 12px; color: #DC2626; margin-bottom: 8px; }

/* 知识点掌握评估 */
.mastery-form { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.mastery-empty { font-size: 12px; color: var(--text-dim, #9ca3af); margin-top: 8px; }
.heat-scroll { overflow-x: auto; }
.heat-table { border-collapse: collapse; font-size: 12px; min-width: 100%; }
.heat-table th, .heat-table td { border: 1px solid var(--border, #e5e7eb); padding: 4px 8px; text-align: center; }
.heat-table th { background: var(--light, #f5f7fa); font-weight: 500; white-space: nowrap; }
.heat-kp { text-align: left !important; white-space: nowrap; max-width: 220px; overflow: hidden;
  text-overflow: ellipsis; }
.heat-stu { min-width: 44px; }
.heat-cell { min-width: 44px; cursor: default; }

/* 移动端适配 */
@media (max-width: 720px) {
  .filter-row { flex-wrap: wrap; }
  .filter-row .el-select { flex: 1 1 46%; }
  .card-inner { padding: 12px 10px; }
  .stat-box { min-width: 0; flex: 1 1 44%; padding: 10px 14px; }
  .stat-num { font-size: 20px; }
  .tag-row { gap: 8px; }
  .tag-name { width: 76px; font-size: 12px; }
  .tag-cnt { width: auto; font-size: 11px; }
  .ai-title { flex-wrap: wrap; gap: 6px; }
}
</style>
