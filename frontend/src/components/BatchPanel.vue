<template>
  <div class="card">
    <div class="card-title">
      <el-icon><Files /></el-icon>
      <span>作业批次</span>
      <div style="flex: 1"></div>
      <el-button size="small" :icon="Plus" @click="onNewEmpty">新建批次</el-button>
    </div>

    <div
      class="dropzone"
      :class="{ drag: dragOver }"
      @click="pickNew"
      @dragover.prevent="dragOver = true"
      @dragleave="dragOver = false"
      @drop.prevent="onDropNew"
    >
      拖拽作业照片到此处，或点击创建批次
    </div>
    <input ref="newInput" type="file" accept="image/*" multiple hidden @change="onNewFiles" />
    <input ref="camInput" type="file" accept="image/*" capture="environment" hidden @change="onNewFiles" />

    <div v-for="b in state.batches" :key="b.id" class="batch-card">
      <div class="row">
        <el-input v-model="b.name" size="small" class="name-input" />
        <el-button size="small" type="danger" plain :icon="Delete" @click="delBatch(b)" />
      </div>
      <div class="row">
        <el-input v-model="b.subject" size="small" placeholder="学科" style="max-width: 120px" />
        <span style="font-size: 12px; color: var(--text-dim)">满分</span>
        <el-input-number
          v-model="b.totalScore"
          :min="1"
          :max="1000"
          size="small"
          controls-position="right"
          style="width: 110px"
        />
      </div>
      <el-input
        v-model="b.extraReq"
        size="small"
        placeholder="额外批改要求（可选）"
        style="margin-bottom: 8px"
      />
      <div class="row" style="margin-bottom: 8px">
        <el-radio-group v-model="b.mode" size="small">
          <el-radio-button value="smart">切题批改</el-radio-button>
          <el-radio-button value="fullpage">整页直读</el-radio-button>
        </el-radio-group>
      </div>
      <div class="row" style="margin-bottom: 8px">
        <el-select
          v-model="b.className"
          size="small"
          filterable
          allow-create
          default-first-option
          clearable
          placeholder="班级（可选，入档案）"
          style="flex: 1"
          @change="onClassChange(b)"
          @visible-change="(v) => v && loadClasses()"
        >
          <el-option v-for="c in classOptions" :key="c.id" :label="c.name" :value="c.name" />
        </el-select>
        <el-select
          v-model="b.studentName"
          size="small"
          filterable
          allow-create
          default-first-option
          clearable
          :disabled="!b.className"
          :placeholder="b.className ? '学生（可选）' : '先选班级'"
          style="flex: 1"
          @visible-change="(v) => v && b.className && loadStudents(b.className)"
        >
          <el-option v-for="s in studentOptions" :key="s.id" :label="s.name" :value="s.name" />
        </el-select>
      </div>

      <div class="thumbs">
        <div v-for="p in b.photos" :key="p.id" class="thumb">
          <img :src="p.url" />
          <div class="acts">
            <button title="旋转 90°" @click="rotate(b, p)">&#8635;</button>
            <button title="删除" @click="rm(b, p)">&#215;</button>
          </div>
        </div>
        <div
          v-if="!b.photos.length"
          style="grid-column: 1 / -1; font-size: 12px; color: var(--text-dim); padding: 8px"
        >
          暂无照片
        </div>
      </div>
      <div class="batch-tools">
        <el-button size="small" :icon="Upload" @click="pickAdd(b)">添加照片</el-button>
        <el-button size="small" :icon="Camera" @click="pickCam(b)">拍照</el-button>
        <input
          :ref="(el) => (addInputs[b.id] = el)"
          type="file"
          accept="image/*"
          multiple
          hidden
          @change="(e) => onAddFiles(b, e)"
        />
        <input
          :ref="(el) => (camAddInputs[b.id] = el)"
          type="file"
          accept="image/*"
          capture="environment"
          hidden
          @change="(e) => onAddFiles(b, e)"
        />
      </div>
    </div>

    <el-button
      type="primary"
      style="width: 100%; margin-top: 8px"
      :loading="state.grading"
      :disabled="!hasPhotos"
      :icon="EditPen"
      @click="gradeAll"
    >
      开始批改
    </el-button>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { Files, Plus, Delete, Upload, Camera, EditPen } from '@element-plus/icons-vue'
import {
  state,
  newBatch,
  addPhotos,
  removePhoto,
  rotatePhoto,
  gradeAll,
} from '../store.js'
import * as api from '../api.js'

const dragOver = ref(false)
const newInput = ref(null)
const camInput = ref(null)
const addInputs = {}
const camAddInputs = {}

// 学习档案：班级/学生下拉（可选填，输入新名字即自动创建）
const classOptions = ref([])
const studentOptions = ref([])
let _clsCache = null

async function loadClasses() {
  if (_clsCache) {
    classOptions.value = _clsCache
    return
  }
  try {
    const r = await api.archiveClasses()
    classOptions.value = r.classes || []
    _clsCache = classOptions.value
  } catch { /* 档案服务不可用时静默降级 */ }
}

async function loadStudents(className) {
  const c = classOptions.value.find((x) => x.name === className)
  if (!c) {
    studentOptions.value = []
    return
  }
  try {
    const r = await api.archiveStudents(c.id)
    studentOptions.value = r.students || []
  } catch {
    studentOptions.value = []
  }
}

function onClassChange(b) {
  b.studentName = ''
  studentOptions.value = []
  _clsCache = null // 新建班级后刷新缓存
}

const hasPhotos = computed(() => state.batches.some((b) => b.photos.length > 0))

function onNewEmpty() {
  state.batches.push(newBatch())
}
function pickNew() {
  newInput.value.click()
}
function onNewFiles(e) {
  const files = e.target.files
  if (files && files.length) {
    const b = newBatch()
    state.batches.push(b)
    addPhotos(b, files)
  }
  e.target.value = ''
}
async function onDropNew(e) {
  const files = e.dataTransfer.files
  dragOver.value = false
  if (files && files.length) {
    const b = newBatch()
    state.batches.push(b)
    await addPhotos(b, files)
  }
}
function pickAdd(b) {
  addInputs[b.id]?.click()
}
function pickCam(b) {
  camAddInputs[b.id]?.click()
}
async function onAddFiles(b, e) {
  if (e.target.files && e.target.files.length) await addPhotos(b, e.target.files)
  e.target.value = ''
}
function rm(b, p) {
  removePhoto(b, p)
}
async function rotate(b, p) {
  await rotatePhoto(b, p)
}
function delBatch(b) {
  const i = state.batches.indexOf(b)
  if (i > -1) state.batches.splice(i, 1)
}

loadClasses() // 首次进入即拉取班级列表
</script>
