# AIStudy 伴学阅读器

安装 Linux AppImage/deb 或 Windows x64 安装包后，从书架选择「导入目录」或「导入 ZIP」。支持单章、多个章节和全书阅读器，每个入口需含 `index.html`、`data/data.js` 及配套资源。打开教材后，划选文字或公式，点「问桌宠」。在「设置」填写 API Key、Base URL 和文本模型。模型需要支持流式 Chat Completions 和工具调用。

「导入课件」接受 PDF 和 PPTX。完整工作台可逐页对照教材，答案里的出处能定位到原文或课件页。若希望分析扫描页，在设置中填写当前服务支持的视觉模型。普通阅读可离线使用。

教材和上传课件保存在当前用户的应用数据目录。密钥经 Electron 的系统密钥存储加密后保存。阅读器首选 `http://127.0.0.1:47891`。若端口被占用，日志会报告临时使用的下一端口。关闭占用该端口的程序后重新打开阅读器，即可访问首选 Origin 下的笔记。

## 静态书源

在设置中填写 HTTP(S) 书源清单地址，从「在线书源」选择章节或整书。ZIP URL 可以相对清单，使用实际 ZIP 的 SHA-256 替换示例占位符。各章节的 id 与 ZIP 中的入口名一致，书籍 id 与 data.js 中的 book 一致。改动已发布章节时使用新版本号。

```json
{
  "books": [{
    "id": "linear-algebra-trial",
    "title": "线性代数",
    "version": "v1",
    "archive": {"url": "all.zip", "sha256": "<整书 ZIP 的 SHA-256>"},
    "chapters": [{
      "id": "CH01", "title": "向量",
      "url": "CH01.zip", "sha256": "<本章 ZIP 的 SHA-256>"
    }]
  }]
}
```

## 开发和打包

使用 Node 24 和 npm，在 `desktop/` 运行：

```sh
npm ci
npm test
npm start
```

Linux x64 执行 `npm run package:linux`，Windows x64 执行 `npm run package:win`，分发文件位于 `release/`。两种构建分别使用目标平台的 Electron、Canvas 和图片处理库。Windows CI 可在 Azure Pipelines 中选择本目录的 `azure-pipelines.yml`，手动运行测试、静默安装和启动检查。

`npm run probe-dsh` 通过本地 HTTP 回放验证两轮工具调用。已设置 `DEEPSEEK_API_KEY` 时，可运行 `npm run probe-dsh -- --live`。图形验收脚本使用临时用户目录：

```sh
node scripts/check-reader.mjs /路径/含公式和视频的多单元教材
node scripts/check-study.mjs /路径/教材 tests/fixtures/comparison.pptx tests/fixtures/handout.pdf
node scripts/check-errors.mjs /路径/教材
```

`check-study.mjs` 使用真实 DeepSeek 凭据。可设置 `AIFS_VISION_MODEL` 验证扫描页。设置 `AIFS_DESKTOP_EXECUTABLE` 可将阅读和问答验收指向安装后的可执行文件。
