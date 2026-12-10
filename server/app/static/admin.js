const byId = id => document.getElementById(id);
const tokenInput = byId('token-input');
const login = byId('login-form');
const workspace = byId('workspace');
const statusLine = byId('global-status');
const feedbackFilter = byId('feedback-filter');
const platforms = Object.fromEntries(Array.from(byId('release-form').elements.platform.options, option => [option.value, option.textContent]));
let token = sessionStorage.getItem('starry_admin_token') || '';
let feedbackRequest = 0;
let booksById = new Map();
let editingId = '';

function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (className) el.className = className;
  return el;
}

async function api(path, options = {}) {
  const response = await fetch('/api/admin/' + path, {
    ...options, cache: 'no-store', headers: { Authorization: 'Bearer ' + token, ...options.headers }
  });
  const data = await response.json();
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map(row => row.msg).join('，') : data.detail;
    throw new Error(detail || 'HTTP ' + response.status);
  }
  return data;
}

function patch(path, fields) {
  return api(path, {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(fields)});
}

function action(label, fn, className) {
  const button = node('button', label, className);
  button.type = 'button';
  button.onclick = async () => {
    button.disabled = true;
    try { await fn(); }
    catch (err) { statusLine.textContent = err.message; }
    finally { button.disabled = false; }
  };
  return button;
}

function badge(text, active) {
  return node('span', text, active ? 'badge' : 'badge off');
}

function managementActions(path, title, published, labels) {
  const toggle = action(published ? labels[0] : labels[1], async () => {
    await patch(path, {published: !published});
    await refresh();
  });
  const remove = action('删除', async () => {
    if (confirm('确定删除「' + title + '」？')) {
      await api(path, {method: 'DELETE'});
      await refresh();
    }
  }, 'danger');
  return [toggle, remove];
}

function renderBooks(books) {
  const list = byId('books-list');
  list.replaceChildren();
  byId('books-count').textContent = books.length + ' 本';
  if (!books.length) list.append(node('p', '暂无教材，可上传整书或单章 ZIP。', 'empty'));
  for (const book of books) {
    const article = node('article', null, 'book');
    const head = node('div', null, 'book-head');
    const glyph = node('span', null, 'book-glyph');
    glyph.style.backgroundColor = /^#[0-9a-f]{6}$/i.test(book.cover_color) ? book.cover_color : '#274e3d';
    glyph.setAttribute('aria-hidden', 'true');
    const label = node('div');
    const summary = [book.subject, book.version, book.archive_relpath && '含整书', book.chapters.length + ' 章'].filter(Boolean).join(' · ');
    label.append(node('h3', book.title), node('p', summary, 'meta'));
    head.append(glyph, label, badge(book.published ? '已上架' : '已下架', book.published));
    article.append(head);
    if (book.description) article.append(node('p', book.description, 'desc'));
    const actions = node('div', null, 'actions');
    const path = 'books/' + encodeURIComponent(book.id);
    if (book.published && (book.archive_relpath || book.chapters.some(ch => ch.published))) {
      const link = node('a', '打开在线阅读 ↗');
      link.href = '/read/' + encodeURIComponent(book.id);
      actions.append(link);
    } else if (book.published) {
      actions.append(node('span', '无已上架内容', 'meta'));
    }
    const edit = action('编辑书目', () => {
      const form = byId('edit-form');
      editingId = book.id;
      for (const name of ['title', 'subject', 'description', 'cover_color']) form.elements[name].value = book[name];
      openDialog('edit-dialog');
    });
    actions.append(edit, ...managementActions(path, book.title, book.published, ['下架', '上架']));
    article.append(actions);
    list.append(article);
  }
}

function renderReleases(releases) {
  const body = byId('releases-tbody');
  body.replaceChildren();
  byId('releases-count').textContent = releases.length + ' 个';
  if (!releases.length) {
    const cell = node('td', '暂无安装包，可按平台上传。', 'empty');
    cell.colSpan = 4;
    body.insertRow().append(cell);
  }
  for (const release of releases) {
    const row = body.insertRow();
    row.insertCell().textContent = platforms[release.platform] || release.platform;
    const filename = row.insertCell();
    filename.append(document.createTextNode(release.filename), node('small', release.version));
    row.insertCell().append(badge(release.published ? '已发布' : '已隐藏', release.published));
    const actions = node('div', null, 'actions');
    actions.append(...managementActions('releases/' + release.id, release.filename, release.published, ['隐藏', '发布']));
    row.insertCell().append(actions);
  }
}

async function refreshFeedback() {
  const request = ++feedbackRequest;
  const list = byId('feedback-list');
  const status = byId('feedback-status');
  status.textContent = '';
  try {
    const query = feedbackFilter.value ? '?status=' + encodeURIComponent(feedbackFilter.value) : '';
    const {feedback} = await api('feedback' + query);
    if (request !== feedbackRequest) return;
    list.replaceChildren();
    if (!feedback.length) list.append(node('p', '暂无符合条件的反馈。', 'empty'));
    for (const report of feedback) {
      const article = node('article', null, 'feedback');
      const book = booksById.get(report.book_id);
      const chapter = book?.version === report.version ? book.chapters.find(ch => ch.chapter_id === report.entry) : null;
      const source = [book?.title || report.book_id, chapter?.title || report.entry].filter(Boolean).join(' · ');
      article.append(node('strong', source), node('p', report.note));
      const details = node('details');
      const context = [
        '教材 / 版本 / 入口　' + [report.book_id, report.version, report.entry || '—'].join(' / '),
        '单元 / 正文块　' + [report.unit_id, report.block_id].map(s => s || '—').join(' / '),
        '选中原文　' + (report.selected_text || '—'), '客户端　' + (report.client_version || '—'),
        '提交时间　' + report.created_at, report.resolved_at && '处理时间　' + report.resolved_at
      ];
      details.append(node('summary', '查看出处与详情'), node('p', context.filter(Boolean).join('\n'), 'context'));
      const open = report.status === 'open';
      const controls = node('div', null, 'actions');
      controls.append(details, action(open ? '标记已处理' : '重新打开', async () => {
        await patch('feedback/' + report.id, {status: open ? 'resolved' : 'open'});
        await refreshFeedback();
      }));
      article.append(controls);
      list.append(article);
    }
  } catch (err) {
    if (request === feedbackRequest) {
      list.replaceChildren();
      status.textContent = err.message;
    }
  }
}

function showWorkspace(authenticated) {
  workspace.hidden = !authenticated;
  login.hidden = authenticated;
  byId('clear-btn').hidden = !authenticated;
}

async function refresh() {
  const requestedToken = token;
  const {books, releases} = await api('overview');
  if (requestedToken !== token) return;
  booksById = new Map(books.map(book => [book.id, book]));
  renderBooks(books);
  renderReleases(releases);
  showWorkspace(true);
  await refreshFeedback();
}

async function connect() {
  token = tokenInput.value.trim();
  if (!token) return;
  statusLine.textContent = '正在连接…';
  byId('connect-btn').disabled = true;
  try {
    await refresh();
    if (!token) return;
    sessionStorage.setItem('starry_admin_token', token);
    statusLine.textContent = '管理员已连接';
  } catch (err) {
    sessionStorage.removeItem('starry_admin_token');
    showWorkspace(false);
    statusLine.textContent = err.message;
  } finally { byId('connect-btn').disabled = false; }
}

login.onsubmit = e => { e.preventDefault(); connect(); };
byId('clear-btn').onclick = () => {
  ++feedbackRequest;
  booksById.clear();
  token = tokenInput.value = '';
  sessionStorage.removeItem('starry_admin_token');
  ['books-list', 'releases-tbody', 'feedback-list'].forEach(id => byId(id).replaceChildren());
  showWorkspace(false);
  statusLine.textContent = '已退出管理';
  tokenInput.focus();
};
feedbackFilter.onchange = refreshFeedback;

function openDialog(id) {
  const dialog = byId(id);
  dialog.querySelector('[role=status]').textContent = '';
  dialog.showModal();
}
for (const button of document.querySelectorAll('[data-open]')) {
  button.onclick = () => openDialog(button.dataset.open);
}
for (const close of document.querySelectorAll('.close')) close.onclick = () => close.closest('dialog').close();
for (const fields of document.querySelectorAll('.metadata')) {
  fields.append(byId('metadata-fields').content.cloneNode(true));
  const color = fields.querySelector('[name=cover_color]');
  color.oninput = color.onchange = () => { color.dataset.edited = 'true'; };
  color.form.addEventListener('reset', () => { delete color.dataset.edited; });
  for (const swatch of fields.querySelectorAll('[data-color]')) {
    swatch.style.setProperty('--swatch', swatch.dataset.color);
    swatch.onclick = () => {
      color.value = swatch.dataset.color;
      color.dataset.edited = 'true';
    };
  }
}

function handleForm(id, send, successMessage) {
  const form = byId(id);
  form.onsubmit = async event => {
    event.preventDefault();
    const submit = form.querySelector('.primary');
    const status = form.querySelector('[role=status]');
    submit.disabled = true;
    status.textContent = '正在保存…';
    try {
      await send(new FormData(form));
      form.reset();
      form.closest('dialog').close();
      await refresh();
      statusLine.textContent = successMessage;
    } catch (err) {
      (form.closest('dialog').open ? status : statusLine).textContent = err.message;
    } finally { submit.disabled = false; }
  };
}
handleForm('edit-form', data => patch('books/' + encodeURIComponent(editingId), Object.fromEntries(data)), '书目已更新');
handleForm('book-form', data => {
  // The same upload form adds chapters to existing books. Send only optional metadata the editor supplied.
  for (const name of ['description', 'subject']) {
    if (!data.get(name).trim()) data.delete(name);
  }
  if (!byId('book-form').elements.cover_color.dataset.edited) data.delete('cover_color');
  return api('books/upload', {method: 'POST', body: data});
}, '教材已上传');
handleForm('release-form', data => api('releases/upload', {method: 'POST', body: data}), '安装包已上传');
if (token) { tokenInput.value = token; connect(); }
