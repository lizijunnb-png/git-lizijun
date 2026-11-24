# 作业智能批改系统

把学生作业照片交给系统，自动定位题目、调用大模型判错，并在原图上圈注、给出评分与面向家长的评语。

## 架构（v5：可选 YOLO 检测模型切题，检测 > 行分组 > 几何 三级回退）

之前由视觉大模型（VLM）同时负责"看图定位 + 判断正误"，但能长时间稳定服务的 `qwen2.5-32b-vl` 视觉定位精度有限，常把正确题标错或框偏。v3/v4 改成 OCR 定位 + LLM 判错/行分组后，**手写题的题号与题目边界仍是薄弱环节**——于是加入方案 C：自训练 YOLO 题目检测模型，直接输出"每道题的区域框"。

**切题三级策略（自动选择，互为回退）：**

| 优先级 | 方式 | 条件 |
| --- | --- | --- |
| 1 | **YOLO 检测模型**（`models/problem_det.onnx`） | 模型文件存在即自动启用，最准 |
| 2 | 大模型行分组 | 无检测模型时；LLM 不可靠时回退 3 |
| 3 | 几何切题（题号锚点 + 空白带） | 兜底，始终可用 |

| 角色 | 引擎 | 职责 |
| --- | --- | --- |
| 定位 | **YOLO 检测模型**（onnxruntime 推理，无需 torch）→ RapidOCR | 检测每题区域框；OCR 提供文本行坐标与内容 |
| 判错 | **qwen2.5-32b-vl**（纯文本调用，不传图片） | 只接收题目文字，逐题判断正误，输出结构化 JSON |
| 画圈 | **程序** | 检测框/OCR 合并框生成批改圈注（红=需改进；默认只圈需改进项），等权计分 |

关键点：**坐标永远来自检测模型或 OCR**，大模型只做"判错"这一件纯文本的事。
标注 → 训练 → 上线闭环见 `tools/TRAIN.md`：每批新作业标注后都能再训练，模型越用越准。

## 一、部署大模型（vLLM，在 GPU 服务器上执行）

本机**内置 OCR 引擎（RapidOCR）**，但**不内置判错大模型**——判错需你自行部署的 vLLM 服务。

能长时间稳定服务的推荐：

```bash
pip install vllm
vllm serve Qwen/Qwen2.5-VL-32B-Instruct --port 8000 --max-model-len 8192
# 如显存有限可用 7B；追求更高精度可用 72B-AWQ
```

启动后访问 `http://<服务器IP>:8000/v1/models` 能返回模型列表即可。

## 二、启动本项目

### 后端

```bash
cd backend
pip install -r requirements.txt
python main.py          # 监听 0.0.0.0:8100，自动挂载 frontend/dist
```

首次运行会联网下载 RapidOCR 模型（几十 MB），之后本地缓存。

### 前端（开发模式）

```bash
cd frontend
npm install
npm run dev             # Vite 开发服务器（默认 5173，代理 /api 到 8100）
```

生产构建：`npm run build` —— 产物在 `frontend/dist`，由后端直接托管，访问 `http://<机器IP>:8100` 即可使用完整 UI。

## 三、配置大模型

在前端「设置」中填写：

- **服务地址**：vLLM 的 OpenAI 兼容地址，**填到端口即可，不带 `/v1`**（如 `http://127.0.0.1:8000`）。代码会自动补全 `/v1/chat/completions` 与 `/v1/models`。
- **模型名**：如 `qwen2.5-32b-vl`
- **API Key**：若服务需要鉴权则填写，否则留空
- **学科 / 满分 / 额外批改要求**：按实际作业填写

## 四、使用方法

1. 在「设置」填写 vLLM 地址与模型名，点「测试连接」（会列出可用模型）；
2. 新建批次（=一名同学一科作业），拖拽/选择照片（可多张），支持旋转纠偏；
3. 点「开始批改」，系统逐批切题（检测模型/行分组/几何 三级）→ 送大模型判错 → 程序画圈；
4. 点「标注视图」查看双栏批注（左侧原图圈注 + 右侧文字清单），可编辑/改类型/拖动/删除；
5. 导出 CSV 或在标注视图导出画好圈的 PNG。

## 四·五、题目检测模型（标注 + 训练 + 上线）

切题不准时的根治方案：标注作业图 → 训练 YOLO 检测模型 → 把 `best.onnx` 放进 `models/` 即自动启用。

```bash
# 1) 启动本地标注工具（零依赖，浏览器打开 http://127.0.0.1:8300）
python tools/label.py --port 8300
#    支持 OCR 预标注（先批量生成初始框，人工只修正）、快捷键、自动保存

# 2) 导出 YOLO 数据集（也可点界面上的「导出数据集」）
python tools/export_dataset.py

# 3) 到 GPU 服务器训练（详见 tools/TRAIN.md）
python tools/train.py --data data/dataset/data.yaml --model yolov8s.pt --imgsz 960

# 4) 把训练产物 best.onnx 拷到 models/problem_det.onnx，重启后端自动生效
#    /api/health 的 mode 会显示 yolo-detect + ocr-text + llm-judge
```

推理端只依赖 onnxruntime（与 OCR 同款依赖），生产后端**不需要安装 torch**。

## 五、接口

- `GET  /api/health`      健康检查（返回当前模式）
- `GET  /api/ocr-status`  OCR 引擎是否就绪
- `POST /api/check`       测试 vLLM 连通性并列出可用模型（自动补 `/v1/models`）
- `POST /api/grade`       批改一批作业（multipart：`files` 多张图 + `base_url`/`model`/`subject`/`total_score`/`extra_req`/`batch_name`）

## 六、项目结构

```
homework-grader/
├── backend/
│   ├── main.py              # FastAPI：批改流水线 + 接口（生产挂载 dist）
│   ├── detector.py          # YOLO ONNX 检测推理（题目框）+ 框-行组装
│   ├── ocr.py               # OCR 出行 + 分栏 / 边缘栏剔除 + 几何切题（兜底）
│   ├── grouper.py           # 大模型「行分组」切题（提示词 + 校验 + 回退）
│   ├── grader.py            # 大模型判错（提示词 + 鲁棒 JSON 解析）
│   ├── requirements.txt
│   ├── test_detector.py         # 检测模块离线测试（NMS/letterbox/组装）
│   ├── test_grader.py           # 判错模块离线测试
│   ├── test_grouper.py          # 行分组解析与容错测试
│   ├── test_pipeline_offline.py # OCR 定位 + 程序画圈 + 计分离线测试
│   └── test_stub_llm.py         # 本地 stub LLM（端到端验证用，含分组与判错）
├── tools/
│   ├── label.py             # 本地标注工具服务（零依赖，内嵌 OCR 预标注）
│   ├── label_ui.html        # 标注工具界面（canvas 画框/快捷键/自动保存）
│   ├── export_dataset.py    # 标注 JSON -> YOLO 数据集（train/val + data.yaml）
│   ├── train.py             # YOLO 训练脚本（GPU 服务器执行，训练完导出 ONNX）
│   ├── TRAIN.md             # 标注/训练/上线完整指南
│   └── test_label_ui.mjs    # 标注工具浏览器冒烟
├── data/
│   ├── raw/                 # 待标注作业图
│   ├── annotations/         # 标注 JSON（自动生成）
│   └── dataset/             # 导出的 YOLO 数据集
├── models/                  # problem_det.onnx 放这里（训练产物）
└── frontend/                # Vue3 + Vite + Element Plus 工程
    └── src/                 # 组件 App / ConfigDialog / BatchPanel / ResultTable / MarkView
```

## 七、测试（不需要真实 GPU 大模型）

```bash
# 1) 判错模块：提示词构造 + 三种输出格式的 JSON 解析
python test_grader.py

# 2) 行分组：正常 / 跨栏混组 / 编造行号 / 低覆盖率回退
python test_grouper.py

# 3) OCR 定位 + 程序画圈 + 等权计分（模拟判错结果）
python test_pipeline_offline.py

# 4) 端到端批改（files 传任意作业照片，可多张）
curl -F "files=@作业照片.jpg" -F "base_url=http://192.168.2.44:8001" \
      -F "model=/model" -F "subject=数学" -F "total_score=100" \
      -F "batch_name=test" http://127.0.0.1:8100/api/grade
```

## 八、常见问题

- **连接失败 / 404**：确认 vLLM 已启动；服务地址填到端口即可，**不要带 `/v1`**（代码自动补）。
- **OCR 首次慢**：首次需联网下载 RapidOCR 模型，之后缓存本地。
- **切题不准**：系统先用大模型做"行分组"，失败/不可靠时自动回退几何切题（题号 + 空白带）。若仍不准，可在 `backend/grouper.py` 的提示词里补充该学科/版式的分组约定；文本行超过 260 条会跳过大模型分组。
- **判错偏严/偏松**：调整 `backend/grader.py` 的 `build_judge_prompt` 提示词（已内置"无法判断时不武断判错"约束）。
