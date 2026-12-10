export type SessionMessage = {role:'user'|'assistant'; content:string; citations?:string[]; tools?:string[]};
type Session = {id:string; title:string; updatedAt:number; messages:SessionMessage[]};
type State = {activeId:string; sessions:Session[]};
type Binding = {book:string; unit:string; state?:State; writing?:boolean};
export interface SessionsAPI {
  loadSessions(book:string, unit:string):Promise<State>;
  saveSessions(book:string, unit:string, state:State):Promise<unknown>;
}

const messageOf = (error:unknown) => error instanceof Error ? error.message : String(error);
function newSession(): Session {
  return {id:'s-' + crypto.randomUUID(), title:'新对话',updatedAt:Date.now(),messages:[]};
}

export class SessionHistory {
  private binding?: Binding;
  private loading: Promise<void> = Promise.resolve();
  private writing: Promise<void> = Promise.resolve();
  constructor(private api:SessionsAPI, private changed:(switched:boolean)=>void, private error:(text:string)=>void) {}

  get state() { return this.binding?.state; }
  ready() { return Boolean(this.binding?.state && !this.binding.writing); }
  private active() { return this.state?.sessions.find(row=>row.id === this.state!.activeId); }
  messages() { return this.active()?.messages.slice() ?? []; }
  leave() {
    this.binding = undefined;
    this.changed(true);
  }

  bind(book:string, unit:string) {
    if (this.binding?.book === book && this.binding.unit === unit) return this.loading;
    const scope:Binding = {book, unit};
    this.binding = scope;
    this.changed(true);
    this.loading = this.writing.then(async () => {
      if (scope !== this.binding) return;
      try {
        const state = await this.api.loadSessions(book,unit);
        if (scope !== this.binding) return;
        scope.state = state;
        this.changed(true);
      } catch (error) {
        if (scope === this.binding) {
          this.binding = undefined;
          this.error('无法读取本节对话：' + messageOf(error));
        }
      }
    });
    return this.loading;
  }

  private save(state:State, switched:boolean) {
    const scope = this.binding;
    if (!scope?.state || scope.writing) throw Error('请等待会话读写完成。');
    scope.writing = true;
    this.changed(false);
    const run = (async () => {
      let saved = false;
      try {
        await this.api.saveSessions(scope.book,scope.unit,state);
        scope.state = state;
        saved = true;
      } finally {
        scope.writing = false;
        if (this.binding === scope) this.changed(switched && saved);
      }
    })();
    this.writing = run.catch(()=>{});
    return run;
  }

  async append(messages:SessionMessage[]) {
    const active = this.active();
    if (!active || !this.state) throw Error('当前书节的会话尚未就绪。');
    const question = messages.find(m=>m.role === 'user');
    const title = active.title === '新对话' && !active.messages.length && question
      ? Array.from(question.content.trim().replace(/\s+/g,' ')).slice(0,32).join('') : active.title;
    const updated = {...active,title,updatedAt:Date.now(),messages:[...active.messages,...messages]};
    return this.save({...this.state,sessions:this.state.sessions.map(row=>row.id === active.id ? updated : row)},false);
  }

  async create() {
    if (!this.state) return;
    const row = newSession();
    return this.save({activeId:row.id,sessions:[...this.state.sessions,row]},true);
  }

  async select(id:string) {
    if (!this.state || id === this.state.activeId || !this.state.sessions.some(row=>row.id === id)) return;
    return this.save({...this.state,activeId:id},true);
  }

  async rename(title:string) {
    if (!this.state || !title.trim()) return;
    const activeId = this.state.activeId;
    return this.save({activeId,sessions:this.state.sessions.map(row=>row.id === activeId
      ? {...row,title:title.trim(),updatedAt:Date.now()} : row)},false);
  }

  async remove() {
    if (!this.state) return;
    const rows = this.state.sessions.filter(row=>row.id !== this.state!.activeId);
    if (!rows.length) rows.push(newSession());
    return this.save({activeId:rows.at(-1)!.id,sessions:rows},true);
  }
}

export function initSessions(api:SessionsAPI, onSwitch:(messages:SessionMessage[])=>void, onError:(text:string)=>void) {
  const select = document.getElementById('session-select') as HTMLSelectElement;
  const create = document.getElementById('new-session') as HTMLButtonElement;
  const more = document.getElementById('session-more') as HTMLButtonElement;
  const menu = document.getElementById('session-menu')!;
  const rename = document.getElementById('rename-session') as HTMLButtonElement;
  const remove = document.getElementById('delete-session') as HTMLButtonElement;
  const dialog = document.createElement('dialog');
  const form = document.createElement('form');
  dialog.className = 'session-dialog';
  const title = document.createElement('h3'), label = document.createElement('label');
  label.textContent = '对话名称';
  const input = document.createElement('input');
  input.maxLength = 150;
  label.append(input);
  const actions = document.createElement('div');
  actions.className = 'dialog-actions';
  const confirm = document.createElement('button'), cancel = document.createElement('button');
  cancel.textContent = '取消'; cancel.type = 'button'; cancel.onclick = () => dialog.close();
  confirm.type = 'submit'; confirm.className = 'primary';
  actions.append(cancel,confirm); form.append(title,label,actions); dialog.append(form); document.body.append(dialog);
  let busy = false;
  let action:'rename'|'delete' = 'rename';
  const history = new SessionHistory(api, (switched) => {
    if (switched) {
      if (dialog.open) dialog.close();
      onSwitch(history.messages());
    }
    render();
  },onError);
  function render() {
    const options = history.state?.sessions.map(row=>new Option(row.title,row.id)) ?? [];
    select.replaceChildren(...options);
    select.value = history.state?.activeId ?? '';
    select.title = select.selectedOptions[0]?.textContent || '本节历史会话';
    select.disabled = create.disabled = more.disabled = rename.disabled = remove.disabled = busy || !history.ready();
  }
  function report(run:Promise<void>) {
    void run.catch(error=>onError('无法保存会话：' + messageOf(error)));
  }
  function open(next:typeof action) {
    const current = history.state?.sessions.find(row=>row.id === history.state!.activeId);
    if (!current) return;
    menu.hidePopover();
    action = next;
    const editing = next === 'rename';
    title.textContent = editing ? '重命名对话' : '删除「' + current.title + '」及其中的消息？';
    label.hidden = !editing; input.required = editing; input.value = current.title;
    confirm.textContent = editing ? '保存' : '删除';
    dialog.showModal();
    if (editing) input.select(); else cancel.focus();
  }
  select.onchange = () => report(history.select(select.value));
  create.onclick = () => report(history.create());
  rename.onclick = () => open('rename');
  remove.onclick = () => open('delete');
  form.onsubmit = event => {
    event.preventDefault();
    if (action === 'rename' && !input.value.trim()) { input.focus(); return; }
    dialog.close();
    report(action === 'rename' ? history.rename(input.value) : history.remove());
  };
  render();
  return {
    bind:(book:string,unit:string)=>history.bind(book,unit), leave:()=>history.leave(),
    messages:()=>history.messages(), append:(messages:SessionMessage[])=>history.append(messages), ready:()=>history.ready(),
    setBusy(value:boolean) { busy = value; render(); },
  };
}
