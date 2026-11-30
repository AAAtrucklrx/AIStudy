# 课程资料导入与阅读（可选）

用于把本地试卷、作业索引或讲义 PDF 导入到指定教材的阅读器里（点击阅读器右上角“课程资料”查看，支持按课程、学年、类型和目录筛选并跳转到 PDF 页码）。没有导入资料时该按钮自动隐藏。

## 导入命令

准备好 `ustc-exams/manifest.json`、`textbook/homework-index.json` 和对应的 PDF 文件后，执行：

```sh
./.venv-linux/bin/python tools/import_course_materials.py \
  --materials /path/to/materials \
  --index /path/to/materials/course-material-index.json \
  --output data/parse/BOOK_ID/course-library
```

- `--index` 可省略；传入时会校验其与两份原清单一致。
- 导入会校验 PDF 哈希与页数并复制快照，原子更新 `current.json`；失败不会破坏已有资料。
- 阅读器打包时会把 PDF 一并打进 `book/assets/source`，成品不依赖原导入目录；该功能只做展示和跳页，不做 OCR 或自动解题。

## 验证命令

```sh
./.venv-linux/bin/python -m pytest \
  tests/test_course_library.py tests/test_source_material_reader.py \
  tests/test_source_materials.py tests/contracts/test_source_material_snapshot.py \
  tests/integration/test_source_materials_preparation_v7.py -q
node --test tests/ui/course_library.test.cjs tests/ui/source_material_reader.test.cjs
```
