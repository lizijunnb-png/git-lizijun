# 题目检测模型训练指南（远端 GPU 服务器）

目标：训练一个 YOLO 检测模型，输入作业照片，输出**每道题的区域框**。
训练完成后只需把 `best.onnx` 一个文件拷回本机，批改服务即可用"模型检测框"切题
（替代不稳定的 OCR 题号切分），坐标精度由检测模型决定。

## 整体流程

```
本机标注（浏览器） ──导出──> data/dataset ──上传──> 服务器训练 ──best.onnx──> 拷回本机 ──> 批改服务自动生效
```

## 一、本机：标注

```bash
# 1. 把作业照片放进 data/raw/（jpg/png 均可，中文名没问题）
# 2. 启动标注工具
python tools/label.py --port 8300
# 3. 浏览器打开 http://127.0.0.1:8300
```

推荐操作节奏：

1. 先点「批量预标注」——用现有 OCR 结果给所有图生成初始框（多数图只需微调）；
2. 逐张检查：拖动修正偏移的框、删除多余/误拍的框、拖拽补画漏掉的题；
3. 改动自动保存，`A`/`D` 快速切图。

**标注原则（直接决定模型质量）：**

- 一个框 = **一道完整的题**：题号 + 题干 + 学生解答 + 占据的全部行；
- 两道题不要框在一起；一题不要拆成两个框；
- 手写口算左右分栏的：每栏内一道题一个框（分栏的栏间留白不用管）；
- **跨页题（第1页末尾放不下、续到第2页开头）：每一页各画一个框**——第1页框住题的前半段（框到页底），第2页框住续的后半段。两页都是独立图片，模型要能分别检出这两段；系统批改时会自动把两段拼回同一道题（判错一次、两页各画一个圈，第二圈标"接上张"）；
- 误拍的邻页/边缘碎题：**不要框**（模型会学到"这种内容不检测"）；
- 框边缘可以留少量空白，稍微"框松一点"比"框太紧"好。

## 二、本机：导出数据集

点界面上的「导出数据集」按钮，或命令行：

```bash
python tools/export_dataset.py
# 输出: data/dataset/{images,labels}/{train,val} + data.yaml
```

同一张图的多次导出划分一致（固定随机种子），不会出现验证集泄漏。

## 三、上传到服务器

```bash
# 打包（在本机项目根目录执行）
cd data && tar czf dataset.tgz dataset
# 上传（scp / 面板均可）
scp dataset.tgz user@服务器:/home/user/hw/
# 服务器解压
ssh user@服务器 "cd /home/user/hw && tar xzf dataset.tgz"
```

## 四、服务器：安装环境 + 训练

```bash
# 1. 建议 Python 3.10~3.12 的独立环境
python -m venv ~/hwenv && source ~/hwenv/bin/activate

# 2. 安装（GPU 版 torch 按 pytorch.org 官网命令装；CUDA 12.x 示例）
pip install torch --index-url https://download.pytorch.org/whl/cu121
pip install ultralytics

# 3. 训练（把 tools/train.py 也上传，或只在服务器执行以下命令）
cd /home/user/hw   # 含 dataset/ 和 tools/train.py
python tools/train.py --data data/dataset/data.yaml --model yolov8s.pt --imgsz 960 --epochs 120

# 无 GPU / 显存小时
python tools/train.py --data data/dataset/data.yaml --device cpu --imgsz 640 --batch 4
```

**参数建议**

| 数据量 | 模型 | imgsz | 说明 |
|---|---|---|---|
| < 100 张 | yolov8s | 960 | 别用更大模型，会过拟合 |
| 100~500 张 | yolov8s / yolov8m | 960~1024 | 推荐，够准且训练快 |
| > 1000 张 | yolov8m | 1024 | 追求极致再上 m |

训练结束后自动导出 ONNX 并复制为 `models/problem_det.onnx`（脚本同目录）。

## 五、拷回本机并生效

```bash
scp user@服务器:/home/user/hw/models/problem_det.onnx E:/AI/homework-grader/models/
# 重启批改服务
cd backend && python main.py
```

服务启动时若发现 `backend/models/problem_det.onnx`（也支持项目根 `models/`），
`/api/health` 的 mode 会显示 `yolo-detect + ocr-text + llm-judge`，批改切题即切换为检测模型；
模型不存在时自动回退"大模型行分组 / 几何切题"，不影响现有功能。

## 六、验证与迭代

- 本机快速检验模型效果（需要 ultralytics 的环境）：
  ```bash
  yolo predict model=models/problem_det.onnx source=data/raw/某张图.jpg conf=0.4 save
  ```
- 标注视图里如果某类版式切错，把该图**标注后加进训练集**重新导出训练即可——
  这就是这套流程最大的价值：每批新作业都是免费的训练数据，模型越用越准。

## 常见问题

| 现象 | 处理 |
|---|---|
| 训练 loss 不降 | 检查标注质量（框是否 consistent），小数据量用 yolov8n/s |
| 显存 OOM | `--batch 4 --imgsz 640`，或换 n 模型 |
| 验证集 mAP 低但看图框挺准 | 正常，框位置评价别只看 mAP，实际跑几张图看效果 |
| ONNX 导出失败 | 加 `--no-export` 训练，再单独执行 `yolo export model=runs/problem_det/weights/best.pt format=onnx imgsz=960 opset=12` |
