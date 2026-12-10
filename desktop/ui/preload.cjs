const { contextBridge, ipcRenderer } = require('electron');

async function invoke(channel, ...args) {
  try {
    return await ipcRenderer.invoke(channel, ...args);
  } catch (error) {
    throw new Error(error.message.replace(/^Error invoking remote method '[^']+': (?:Error: )?/, ''));
  }
}

function listen(channel, callback) {
  const handler = (_event, value) => callback(value);
  ipcRenderer.on(channel, handler);
  return () => ipcRenderer.removeListener(channel, handler);
}

if (process.isMainFrame) {
  contextBridge.exposeInMainWorld('desktop', {
    listSlides: bookId => invoke('slides:list', bookId),
    pagePreview: (bookId, id, page) => invoke('slides:page', bookId, id, page),
    importSlides: bookId => invoke('slides:import', bookId),
    onTool: callback => listen('companion:tool', callback),
    bookUpdates: () => invoke('shelf:updates'),
    updateBook: id => invoke('shelf:update', id),
    checkRelease: () => invoke('update:check'),
    openRelease: platform => invoke('update:open', platform),
    onPrepareClose: (prepare, resume) => {
      listen('workspace:prepare-close', async requestId => {
        let problem = null;
        try { await prepare(); } catch (error) { problem = error.message || String(error); }
        try { await invoke('workspace:finish-close',requestId,problem); } finally { resume(); }
      });
      return invoke('workspace:watch-close');
    },
    copyText: text => invoke('clipboard:write-text', text),
    loadSessions: (book, unit) => invoke('sessions:load', book, unit),
    saveSessions: (book, unit, state) => invoke('sessions:save', book, unit, state),
    loadBoard: (book, unit) => invoke('board:load', book, unit),
    saveBoard: board => invoke('board:save', board),
    saveBoardImage: (book, bytes) => invoke('board:save-image', book, bytes),
    readBoardImage: (book, path) => invoke('board:read-image', book, path),
    exportBoards: book => invoke('board:export', book),
    importBoards: book => invoke('board:import', book),
    submitFeedback: input => invoke('feedback:submit', input),
    settings: () => invoke('companion:settings'),
    testConnection: values => invoke('companion:test-connection', values),
    saveSettings: values => invoke('companion:save', values),
    catalog: () => invoke('shelf:catalog'),
    download: (bookId, entry) => invoke('shelf:download', bookId, entry),
    chat: question => invoke('companion:chat', question),
    cancel: () => invoke('companion:cancel'),
    onText: callback => listen('companion:text', callback),
    onControl: callback => listen('reader:control', callback),
    controlResult: (id, ok, error) => invoke('reader:result', id, ok, error),
    state: () => invoke('shelf:state'),
    removeBook: id => invoke('shelf:remove', id),
    importBook: kind => invoke('shelf:import', kind)
  });
}
