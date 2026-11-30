# 课程资料导入与阅读

共享阅读器的“课程资料”按钮展示用户显式导入的本地资料，可按课程、学年/网页年份、类型和目录文字筛选，按章或顶层题号跳到 PDF 物理页。读取不请求研究服务，也不依赖原导入目录。

准备 `ustc-exams/manifest.json`、`textbook/homework-index.json` 及引用的 PDF，用已安装 PyMuPDF 的项目环境执行：

```sh
python tools/import_course_materials.py \
  --materials /path/to/materials \
  --index /path/to/materials/course-material-index.json \
  --output data/parse/BOOK_ID/course-library
```

`--index` 可省略；指定时须与两份原清单的规范化结果一致。导入检查 PDF 哈希、真实页数、页范围和课程/角色来源，保存清单与 PDF 快照，再原子更新 `current.json`。失败不改变有效资料，历史快照保留。

生产从 `<parse-root>/course-library` 读取；准备阶段复制资料并计入目录指纹，Reader 将 PDF 作为内容寻址的 `source_assets` 复制到 `book/assets/source`，全部来源计入快照指纹。没有资料时按钮隐藏；导入不改变原书目录资料及审核结果。

源码包不含这些清单或 PDF，移机须重新导入；独立交付页已包含 PDF。此功能不执行 OCR、题目理解、答案验证或成绩预测。页跳转使用 `#page=N`，查看器不支持时按显示页码手动输入；来源网址仅在用户主动点击时访问。

验证：

```sh
python -m pytest tests/test_course_library.py tests/test_source_material_reader.py \
  tests/test_source_materials.py tests/contracts/test_source_material_snapshot.py \
  tests/integration/test_source_materials_preparation_v7.py -q
node --test tests/ui/course_library.test.cjs tests/ui/source_material_reader.test.cjs
```
