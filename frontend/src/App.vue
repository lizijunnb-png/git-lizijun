<template>
  <div>
    <header class="app-header">
      <div class="logo">批</div>
      <div>
        <h1>作业智能批改系统</h1>
        <div class="sub">OCR 定位 · 大模型判错 · 程序画圈（v3）</div>
      </div>
      <div class="spacer"></div>
      <span :class="['conn-dot', serverClass]"></span>
      <span style="font-size: 13px; color: var(--text-dim)">{{ serverText }}</span>
      <el-radio-group v-model="state.view" size="small">
        <el-radio-button value="grade">批改</el-radio-button>
        <el-radio-button value="mistakes">错题本</el-radio-button>
        <el-radio-button value="essay">作文批改</el-radio-button>
        <el-radio-button value="archive">学习档案</el-radio-button>
        <el-radio-button value="lesson">教案生成</el-radio-button>
        <el-radio-button value="copilot">教师助手</el-radio-button>
        <el-radio-button value="kb">知识库</el-radio-button>
      </el-radio-group>
      <el-button :icon="Setting" @click="state.showConfig = true">服务设置</el-button>
    </header>

    <div v-if="statusText" class="status-banner">
      <span class="spinner"></span>{{ statusText }}
    </div>

    <!-- KeepAlive：切走再切回时保留各视图的组件状态（表单/结果/选择不再丢失） -->
    <KeepAlive>
      <GradeView v-if="state.view === 'grade'" />
      <MistakeBook v-else-if="state.view === 'mistakes'" />
      <EssayGrade v-else-if="state.view === 'essay'" />
      <Archive v-else-if="state.view === 'archive'" />
      <TeacherCopilot v-else-if="state.view === 'copilot'" />
      <KnowledgeBase v-else-if="state.view === 'kb'" />
      <LessonPlan v-else />
    </KeepAlive>

    <ConfigDialog />
    <MarkView />
  </div>
</template>

<script setup>
import { computed, onMounted } from 'vue'
import { Setting } from '@element-plus/icons-vue'
import { state, testServer, testOcr } from './store.js'
import ConfigDialog from './components/ConfigDialog.vue'
import GradeView from './components/GradeView.vue'
import MarkView from './components/MarkView.vue'
import Archive from './components/Archive.vue'
import LessonPlan from './components/LessonPlan.vue'
import TeacherCopilot from './components/TeacherCopilot.vue'
import KnowledgeBase from './components/KnowledgeBase.vue'
import MistakeBook from './components/MistakeBook.vue'
import EssayGrade from './components/EssayGrade.vue'

const serverClass = computed(() =>
  state.server.ok ? 'ok' : state.server.hint ? 'bad' : 'off',
)
const serverText = computed(() =>
  state.server.ok ? '服务已连接' : state.server.hint || '未连接',
)
const statusText = computed(() => state.statusText)

onMounted(() => {
  testServer()
  testOcr()
})
</script>
