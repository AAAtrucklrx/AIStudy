const showcaseButtons = document.querySelectorAll(".showcase-switch button");
for (const button of showcaseButtons) {
  button.addEventListener("click", () => {
    const source = "/static/showcase/" + button.dataset.image;
    const image = document.querySelector("#showcase-image");
    image.src = source;
    image.alt = button.dataset.alt;
    document.querySelector("#showcase-full").href = source;
    for (const other of showcaseButtons) {
      other.setAttribute("aria-pressed", String(other === button));
    }
  });
}

function element(tag, className = "", text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function link(href, text, className = "") {
  const node = element("a", className, text);
  node.href = href;
  return node;
}

async function getJson(path) {
  const response = await fetch(path, { cache: "no-cache" });
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

function coverInk(hex) {
  const channels = hex.slice(1).match(/../g).map(pair => parseInt(pair, 16) / 255);
  const linear = channels.map(c => c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4);
  const luminance = linear[0] * .2126 + linear[1] * .7152 + linear[2] * .0722;
  return luminance > .179 ? "#000000" : "#ffffff";
}

function chapterDetails(book, readerUrl) {
  const details = element("details");
  details.append(element("summary", "", "章节目录与 ZIP 下载"));
  if (book.archive) {
    const row = element("div", "contents-row");
    row.append(link("/" + book.archive.url, "下载整书 ZIP"));
    details.append(row);
  }
  const downloads = new Map(book.chapters.map(chapter => [chapter.id, chapter]));
  const readers = new Map(book.reader_chapters.map(chapter => [chapter.id, chapter]));
  for (const id of new Set([...readers.keys(), ...downloads.keys()])) {
    const row = element("div", "contents-row");
    const chapter = readers.get(id);
    const archive = downloads.get(id);
    if (chapter) {
      row.append(link(readerUrl + "?chapter=" + encodeURIComponent(id), chapter.title));
    } else {
      row.append(element("span", "", archive.title));
    }
    if (archive) {
      const download = link("/" + archive.url, "单章 ZIP ↓");
      download.setAttribute("aria-label", "下载" + archive.title + " ZIP");
      row.append(download);
    }
    details.append(row);
  }
  return details;
}

function bookCard(book) {
  const article = element("article", "book-card");
  const main = element("div", "book-main");
  const cover = element("div", "cover");
  const color = /^#[a-f0-9]{6}$/i.test(book.cover_color) ? book.cover_color : "#274e3d";
  cover.style.setProperty("--cover", color);
  cover.style.color = coverInk(color);
  cover.append(element("h3", "", book.title));

  const info = element("div", "book-info");
  const meta = element("div", "book-meta");
  if (book.subject) meta.append(element("span", "subject", book.subject));
  meta.append(element("span", "", "版本 " + book.version));
  const count = new Set([...book.reader_chapters, ...book.chapters].map(chapter => chapter.id)).size;
  meta.append(element("span", "", count ? "收录 " + count + " 章" : "整书收录"));
  info.append(meta);
  if (book.description) info.append(element("p", "", book.description));
  const readerUrl = "/read/" + encodeURIComponent(book.id);
  if (book.ready || book.preview_pending) {
    info.append(link(readerUrl, book.ready ? "在线阅读 →" : "准备在线阅读 →", "read-link"));
  } else {
    info.append(element("p", "", "在线预览暂不可用"));
  }
  main.append(cover, info);
  article.append(main, chapterDetails(book, readerUrl));
  return article;
}

async function loadBooks() {
  const container = document.querySelector("#book-list");
  try {
    const { books } = await getJson("/api/library");
    container.replaceChildren(...books.map(bookCard));
    if (!books.length) container.append(element("p", "state", "书库暂无已上架教材。"));
  } catch {
    container.replaceChildren(element("p", "state", "书目暂时无法载入，请刷新重试。"));
  }
}

const platforms = {
  "win-nsis": "Windows", "win-x64": "Windows x64",
  "linux-appimage": "Linux · AppImage", "linux-deb": "Linux · Debian / Ubuntu",
  "macos-arm64": "macOS · Apple Silicon", "macos-x64": "macOS · Intel",
};

function preferredArtifact(artifacts) {
  const agent = navigator.userAgent;
  if (navigator.userAgentData?.mobile || /Android|iPad|iPhone|Mobile/i.test(agent)) return;
  if (/Windows/i.test(agent)) return artifacts.find(item => item.platform.startsWith("win-"));
  if (/Linux/i.test(agent)) {
    return artifacts.find(item => item.platform === "linux-appimage")
      ?? artifacts.find(item => item.platform === "linux-deb");
  }
}

function fileSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + " KiB";
  return (bytes / 1024 ** 2).toFixed(1) + " MiB";
}

function releaseCard(item, recommended) {
  const card = element("article", "release-card" + (recommended ? " recommended" : ""));
  const top = element("div", "release-top");
  top.append(element("h3", "", platforms[item.platform] ?? item.platform));
  if (recommended) top.append(element("span", "recommend-tag", "当前系统推荐"));
  const meta = element("p", "artifact-meta", item.filename + " · " + fileSize(item.size_bytes));
  const installer = link("/" + item.url, "下载安装包 ↓", "installer");
  installer.setAttribute("aria-label", "下载 " + (platforms[item.platform] ?? item.platform) + " 安装包");
  const digest = element("details", "digest");
  digest.append(element("summary", "", "SHA-256 · " + item.sha256.slice(0, 12) + "…"), element("code", "", item.sha256));
  card.append(top, meta, installer, digest);
  return card;
}

async function loadReleases() {
  const meta = document.querySelector("#release-meta");
  try {
    const data = await getJson("/releases/latest.json");
    if (!data.version || !data.artifacts.length) {
      meta.textContent = "暂未发布桌面端安装包。";
      return;
    }
    meta.textContent = "最新版本 " + data.version;
    const recommended = preferredArtifact(data.artifacts);
    if (recommended) {
      const cta = document.querySelector("#download-cta");
      cta.href = "/" + recommended.url;
      cta.lastElementChild.textContent = "下载桌面端 · " + (recommended.platform.startsWith("linux-") ? "Linux" : "Windows");
    }
    const list = document.querySelector("#release-list");
    list.replaceChildren(...data.artifacts.map(item => releaseCard(item, item === recommended)));
    if (data.notes) {
      const notes = document.querySelector("#release-notes");
      notes.hidden = false;
      notes.textContent = "更新日志　" + data.notes;
    }
  } catch {
    meta.textContent = "版本信息暂时无法载入，请刷新重试。";
  }
}

loadBooks();
loadReleases();
