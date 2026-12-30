// Your pages, the sidebar, search and the School tab. Loaded before the main script in index.html, whose helpers it uses.
const ICONS = {home:'M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z', training:'M3 12h4l3-8 4 16 3-8h4', school:'M2 9l10-5 10 5-10 5zM6 11.5V17c3 2.5 9 2.5 12 0v-5.5M22 9v6', calendar:'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4',
  messages:'M4 5h16v11H9l-5 4z', web:'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18', setup:'M9 3v5M15 3v5M6 8h12v4a6 6 0 0 1-12 0zM12 18v3', search:'M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM15.5 15.5L21 21', trash:'M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13'};
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true'); svg.classList.add('icon'); path.setAttribute('d', ICONS[name]); svg.append(path); return svg;
}
const EMOJI = '📝 📄 📚 📖 🧠 ✅ 🗓️ 💡 ⭐ ❤️ 🎯 🔥 🧪 🧬 🔬 ⚗️ 🧮 📐 📊 💻 🌍 🏛️ ⚖️ 🎨 🎭 🎵 💃 🗣️ 👶 👪 🩺 🏃 🏋️ 🥗 🍳 🛒 💰 💼 🏠 🧺 ✈️ 🎉 🎁 📷 🎬 🎮 👋 🔑'.split(' ');
const INFO = {professor:'Professor', when:'Class time', where:'Room', office:'Office hours', email:'Email'};
const newId = () => [...crypto.getRandomValues(new Uint8Array(6))].map(b => b.toString(16).padStart(2, '0')).join('');
const live = () => S.pages.filter(p => !p.trashed), pageOf = id => S.pages.find(p => p.id === id), inside = id => live().filter(p => p.parent === id);
const named = p => p.title || 'Untitled', iconOf = p => p.icon || (p.kind === 'class' ? '📚' : '📄');
const classes = () => live().filter(p => p.kind === 'class');

// --- the page that's open. Each one keeps its own unsaved writing until the app has it.
let P = null, E = null, treeShown = '', headShown = '', schoolBy = 'date', opened = new Set(JSON.parse(localStorage.opened || '[]'));
const states = new Map();
let titleTimer = 0, titleWaiting = null;

function openPage(id, focus) {
  if (!pageOf(id) && focus !== 'title') return toast('That page was deleted.');
  if (tab === 'page' && P && P.id === id) return;
  flush(); shutEditor();
  P = {id, focus}; headShown = ''; go('page');
  for (let up = pageOf(id); up && up.parent; up = pageOf(up.parent)) opened.add(up.parent);
  localStorage.last = id; remember(); $('page-body').hidden = true;
  document.body.classList.remove('drawer');
  send({type:'page_open', id}); drawTree();
}
const remember = () => { localStorage.opened = JSON.stringify([...opened].slice(-200)); };
function shutEditor() { if (E) { E.destroy(); E = null; } $('editor').replaceChildren(); }
function leavePage() { flush(); shutEditor(); P = null; headShown = ''; }

function newPage({parent = '', kind = 'page', template = '', title = '', doc = null, stay = false, icon = ''} = {}) {
  const id = newId();
  send({type:'page_new', id, parent, kind, template, title, doc, icon});
  if (parent) { opened.add(parent); remember(); }
  if (!stay) openPage(id, 'title');
  return id;
}

function save(st) {
  clearTimeout(st.timer);
  if (st.sending || !st.dirty || ws.readyState !== 1) return;
  st.dirty = false; st.sending = true;
  send({type:'page_save', id:st.id, doc:st.doc, base:st.base, n:1});
}
function flush() {
  if (titleWaiting) { clearTimeout(titleTimer); send(titleWaiting); titleWaiting = null; }
  for (const st of states.values()) save(st);
}
const saying = text => { $('page-saved').textContent = text; };
function wrote(st, doc) {
  st.doc = doc; st.dirty = true; clearTimeout(st.timer); st.timer = setTimeout(() => save(st), 700); saying('Saving');
  if (P && P.id === st.id) $('starters').hidden = true;
}

// Everything the app says that isn't a fresh copy of the whole screen
function heard(m) {
  if (m.now === 'oops') return toast(m.text);
  if (m.now === 'found') return found(m);
  const st = states.get(m.id || (m.page && m.page.id));
  if (m.now === 'page') {
    if (!P || P.id !== m.page.id) return;
    const kept = st && (st.dirty || st.sending) ? st : null;
    states.set(P.id, kept || {id:P.id, base:m.page.version, doc:m.page.doc, dirty:false, sending:false});
    P.history = m.page.history;
    if (E && P.ready) { if (!kept) E.set(m.page.doc); return; }
    const mine = states.get(P.id);
    $('page-body').hidden = false; saying('');
    E = JarvisEditor.create($('editor'), mine.doc, {
      page: pageOf, open: openPage, link: url => send({type:'link', url}), changed: doc => wrote(mine, doc), choosePicture: () => $('picture').click(), addFiles: attach,
      newPage: done => { const parent = P.id, id = newPage({parent, stay:true}); done(id); setTimeout(() => openPage(id, 'title'), 0); },
    });
    P.ready = true; headShown = ''; drawPage();
    if (P.focus === 'title') $('page-title').focus(); else if (E.empty()) E.focus('end');
  }
  if (m.now === 'saved' && st) {
    st.sending = false;
    if (m.ok) st.base = m.version;
    else if (m.version) { st.base = m.version; st.dirty = true; }
    if (st.dirty) save(st);
    else { if (P && P.id === m.id) saying('Saved'); else states.delete(m.id); }
  }
  if (m.now === 'changed' && st) {  // Jarvis or another window changed this page
    const showing = P && P.id === m.id && E;
    if (m.added && showing) { st.base = m.version; E.append(m.added); st.doc = E.json(); }
    else if (st.dirty || st.sending) { st.base = m.version; toast('This page also changed somewhere else. I kept what you\'re typing.'); }
    else if (showing) send({type:'page_open', id:m.id}); else states.delete(m.id);
  }
}
function reconnected() { for (const st of states.values()) if (st.sending) { st.sending = false; st.dirty = true; } setTimeout(flush, 50); }

async function attach(list) {
  const id = P && P.id; if (!id) return;
  for (const f of list) {
    const form = new FormData(); form.append('file', f, f.name || 'picture.png');
    const r = await fetch('/upload?page=' + id, {method:'POST', body:form}).catch(() => null), said = r ? await r.json().catch(() => ({})) : {};
    if (!r || !r.ok) toast(said.error || 'That file didn\'t work.');
    else if (said.picture) { if (E && P && P.id === id) E.picture(said.picture); }
    else toast(`Added ${said.name}`);
  }
}

// --- little menus
let popup = null;
const shut = () => { if (popup) { popup.remove(); popup = null; } };
function pop(at, ...kids) {
  shut(); popup = el('div', {className:'popup'}, ...kids); document.body.append(popup);
  const r = at.getBoundingClientRect(), below = r.bottom + 6 + popup.offsetHeight < innerHeight - 8;
  popup.style.left = Math.max(8, Math.min(r.left, innerWidth - popup.offsetWidth - 12)) + 'px';
  popup.style.top = (below ? r.bottom + 6 : Math.max(8, r.top - popup.offsetHeight - 6)) + 'px';
  const first = popup.querySelector('input, button'); if (first) first.focus();
}
const choice = (label, run, cls = '') => el('button', {type:'button', className:cls, textContent:label, onclick: () => { shut(); run(); }});

function trashPage(p) {
  const n = live().filter(x => { for (let up = x; up; up = pageOf(up.parent)) if (up.id === p.id) return true; return false; });
  if (P && n.some(x => x.id === P.id)) { leavePage(); go(p.kind === 'class' ? 'school' : 'home'); if (S) render(); }
  send({type:'page_trash', id:p.id});
  toast(`Deleted ${named(p)}` + (n.length > 1 ? ` and ${n.length - 1} inside it` : ''), () => send({type:'page_restore', id:p.id}));
}
function movePage(p) {
  const under = x => { for (let up = x; up; up = pageOf(up.parent)) if (up.id === p.id) return true; return false; };
  picker(`Move ${named(p)} into`, [{icon:'⤴', title:'The top, not inside anything', run: () => send({type:'page_change', id:p.id, parent:''})},
    ...live().filter(x => !under(x) && x.id !== p.parent).map(x => ({icon:iconOf(x), title:named(x), small:x.parent && pageOf(x.parent) ? 'in ' + named(pageOf(x.parent)) : '', run: () => { opened.add(x.id); remember(); send({type:'page_change', id:p.id, parent:x.id}); }}))]);
}
const pageMenu = (p, at) => pop(at, choice('New page inside', () => newPage({parent:p.id})), choice(p.star ? 'Remove from favorites' : 'Add to favorites', () => send({type:'page_change', id:p.id, star:!p.star})),
  choice('Move to…', () => movePage(p)), choice(p.kind === 'class' ? 'Turn into a normal page' : 'Turn into a class', () => send({type:'page_change', id:p.id, kind:p.kind === 'class' ? 'page' : 'class'})),
  ...(P && P.id === p.id && P.ready ? [choice('Make a copy', () => newPage({parent:p.parent, title:named(p) + ' copy', icon:p.icon, doc:E.json()})), choice('Earlier versions', earlier)] : []), choice('Delete', () => trashPage(p), 'bad'));
function earlier() {
  const id = P.id;
  flush(); picker('Go back to', P.history.length ? P.history.slice().reverse().map(at => ({icon:'↺', title:new Date(at * 1000).toLocaleString([], {weekday:'short', month:'short', day:'numeric', hour:'numeric', minute:'2-digit'}), small:'What you have now is kept too', run: () => send({type:'page_back', id, at})})) : [{icon:'·', title:'No earlier versions yet. I keep one every ten minutes while you write.', run() {}}]);
}
function emojiMenu(p, at) {
  const type = el('input', {placeholder:'Or paste any emoji', maxLength:8, ariaLabel:'Any emoji'});
  type.onkeydown = e => { if (e.key === 'Enter' && type.value.trim()) { send({type:'page_change', id:p.id, icon:type.value.trim()}); shut(); } };
  pop(at, el('div', {className:'emoji'}, ...EMOJI.map(x => choice(x, () => send({type:'page_change', id:p.id, icon:x})))), type);
}

// --- the sidebar
let dragged = '';
function drawTree() {
  const now = JSON.stringify([S.pages.map(p => [p.id, p.title, p.icon, p.parent, p.kind, p.star, p.trashed, p.order]), P && P.id, [...opened], tab]);
  if (now === treeShown || dragged) return;
  treeShown = now;
  const row = (p, depth) => {
    const kids = inside(p.id), open = opened.has(p.id);
    const line = el('div', {className:'leaf' + (tab === 'page' && P && P.id === p.id ? ' on' : ''), draggable:true, style:`padding-left:${6 + depth * 14}px`},
      el('button', {className:'twist' + (open ? ' open' : ''), textContent:'›', ariaLabel:(open ? 'Close ' : 'Open ') + named(p), ariaExpanded:String(open), style:kids.length ? '' : 'visibility:hidden', onclick: () => { open ? opened.delete(p.id) : opened.add(p.id); remember(); drawTree(); }}),
      el('button', {className:'name', onclick: () => openPage(p.id)}, el('span', {textContent:iconOf(p)}), el('b', {textContent:named(p)})),
      el('button', {className:'act', textContent:'•••', title:'More', ariaLabel:'More for ' + named(p), onclick: e => pageMenu(p, e.target)}), el('button', {className:'act', textContent:'+', title:'New page inside', ariaLabel:'New page inside ' + named(p), onclick: () => newPage({parent:p.id})}));
    line.ondragstart = e => { dragged = p.id; e.dataTransfer.setData('text/plain', named(p)); e.dataTransfer.effectAllowed = 'move'; };
    line.ondragend = () => { dragged = ''; treeShown = ''; drawTree(); };
    const spot = e => { const r = line.getBoundingClientRect(), y = (e.clientY - r.top) / r.height; return y < .28 ? 'before' : y > .72 && !(open && kids.length) ? 'after' : 'into'; };
    line.ondragover = e => { if (!dragged || dragged === p.id) return; e.preventDefault(); line.dataset.drop = spot(e); };
    line.ondragleave = () => delete line.dataset.drop;
    line.ondrop = e => {
      if (!dragged || dragged === p.id) return;
      e.preventDefault(); e.stopPropagation();
      const where = spot(e), id = dragged; dragged = ''; delete line.dataset.drop;
      if (where === 'into') { opened.add(p.id); remember(); return send({type:'page_change', id, parent:p.id}); }
      const beside = live().filter(x => x.parent === p.parent && x.id !== id), at = beside.findIndex(x => x.id === p.id), prev = where === 'before' ? beside[at - 1] : p, next = where === 'before' ? p : beside[at + 1];
      send({type:'page_change', id, parent:p.parent, order: prev && next ? (prev.order + next.order) / 2 : prev ? prev.order + 1 : next.order - 1});
    };
    return [line, ...(open ? kids.flatMap(k => row(k, depth + 1)) : [])];
  };
  const part = (name, add, rows, blank) => el('section', {}, el('h3', {}, el('span', {textContent:name}), add ? el('button', {className:'act', textContent:'+', title:add[0], ariaLabel:add[0], onclick:add[1]}) : ''), ...(rows.length ? rows : blank ? [el('p', {className:'small dim', textContent:blank})] : []));
  const stars = live().filter(p => p.star), top = live().filter(p => !p.parent || !pageOf(p.parent) || pageOf(p.parent).trashed), gone = S.pages.filter(p => p.trashed);
  $('tree').replaceChildren(...(stars.length ? [part('Favorites', null, stars.flatMap(p => row(p, 0)))] : []),
    part('Classes', ['New class', newClass], top.filter(p => p.kind === 'class').flatMap(p => row(p, 0)), 'Connect Canvas or click + to add one.'),
    part('Pages', ['New page', () => newPage()], top.filter(p => p.kind !== 'class').flatMap(p => row(p, 0)), 'Click + to start one.'));
  $('trash-button').replaceChildren(icon('trash'), 'Trash', ...(gone.length ? [el('small', {textContent:gone.length})] : []));
  for (const link of document.querySelectorAll('.page-link')) { const p = pageOf(link.dataset.pageLink), ok = p && !p.trashed; link.firstChild.textContent = ok ? iconOf(p) : '🗑️'; link.lastChild.textContent = ok ? named(p) : 'Deleted page'; }
}
function newClass() {
  const name = el('input', {placeholder:'Class name, like CHEM 103', ariaLabel:'Class name'});
  const add = () => { if (name.value.trim()) { shut(); newPage({kind:'class', title:name.value.trim()}); } };
  name.onkeydown = e => { if (e.key === 'Enter') add(); };
  sheet('New class', name, el('div', {className:'actions'}, el('button', {className:'main', textContent:'Add class', onclick: () => { if (name.value.trim()) { $('sheet').close(); newPage({kind:'class', title:name.value.trim()}); } }}), el('button', {textContent:'Cancel', onclick: () => $('sheet').close()})));
  name.onkeydown = e => { if (e.key === 'Enter' && name.value.trim()) { $('sheet').close(); newPage({kind:'class', title:name.value.trim()}); } };
}
function trashList() {
  const gone = S.pages.filter(p => p.trashed).sort((a, b) => b.trashed - a.trashed);
  sheet('Trash', gone.length ? el('div', {}, ...gone.map(p => { const row = el('div', {className:'row'}, el('div', {className:'grow'}, `${iconOf(p)} ${named(p)}`, el('div', {className:'dim small', textContent:'Deleted ' + new Date(p.trashed * 1000).toLocaleDateString([], {month:'short', day:'numeric'})})),
    el('button', {className:'tool', textContent:'Put back', onclick: () => { send({type:'page_restore', id:p.id}); row.remove(); }}),
    el('button', {className:'tool bad', textContent:'Delete forever', onclick: e => { if (e.target.dataset.sure) { send({type:'page_destroy', id:p.id}); row.remove(); } else { e.target.dataset.sure = 1; e.target.textContent = 'Really delete?'; } }})); return row; })) : none('Nothing in the trash.'),
    el('div', {className:'actions'}, el('button', {textContent:'Close', onclick: () => $('sheet').close()})));
}
function sheet(title, ...kids) { $('sheet').replaceChildren(el('h2', {textContent:title}), ...kids); if (!$('sheet').open) $('sheet').showModal(); const first = $('sheet').querySelector('input:not([type=checkbox])'); if (first) first.focus(); }

// --- find anything, with Command and K
let choices = [], chosen = 0, picking = null, foundPages = {words:'', pages:[]};
function picker(title, list) {
  picking = list; $('find-words').value = ''; $('find-words').placeholder = list ? title : 'Find a page, class or date, or type what to do';
  chosen = 0; if (!$('find').open) $('find').showModal(); $('find-words').focus(); drawFound();
}
function found(m) { foundPages = m; if ($('find').open && !picking) drawFound(); }
function drawFound() {
  const words = $('find-words').value.trim(), low = words.toLowerCase(), hit = x => low.split(/\s+/).every(w => x.title.toLowerCase().includes(w));
  if (picking) choices = picking.filter(hit);
  else {
    const tabs = [...document.querySelectorAll('nav [data-tab]')].map(b => ({icon:'→', title:b.dataset.name, small:'Go to', run: () => { go(b.dataset.tab); render(); }}));
    const does = [{icon:'+', title:'New page', run: () => newPage()}, {icon:'+', title:'New class', run:newClass}, {icon:'+', title:'New assignment', run: () => editItem({kind:'assignment'})}, {icon:'+', title:'New exam', run: () => editItem({kind:'exam'})}];
    const pages = words && foundPages.words === words ? foundPages.pages.map(p => ({icon:p.icon || '📄', title:p.title, small:p.bit, run: () => openPage(p.id)})) : (words ? live().map(p => ({icon:iconOf(p), title:named(p), run: () => openPage(p.id)})).filter(hit)
      : live().sort((a, b) => b.updated - a.updated).slice(0, 6).map(p => ({icon:iconOf(p), title:named(p), small:'Recent', run: () => openPage(p.id)})));
    const dates = words ? [...S.school.exams, ...S.school.todo].map(i => ({icon:i.kind === 'assignment' ? '☐' : '✎', title:i.title, small:short(i.start), run: () => i.class ? openPage(i.class) : (go('school'), render())})).filter(hit).slice(0, 6) : [];
    choices = [...pages, ...dates, ...tabs.filter(hit), ...does.filter(hit), ...(words ? [{icon:'◉', title:`Ask Jarvis: ${words}`, run: () => ask(words)}] : [])];
  }
  chosen = Math.max(0, Math.min(chosen, choices.length - 1));
  $('find-list').replaceChildren(...choices.map((c, n) => el('button', {type:'button', className:n === chosen ? 'on' : '', onclick: () => choose(n)}, el('i', {textContent:c.icon}), el('span', {}, c.title, c.small ? el('small', {textContent:c.small}) : ''))), ...(choices.length ? [] : [none('Nothing matches.')]));
  const on = $('find-list').querySelector('.on'); if (on) on.scrollIntoView({block:'nearest'});
}
const choose = n => { const c = choices[n]; $('find').close(); if (c) c.run(); };

// --- one page on screen
const chip = (text, ...cls) => el('span', {className:'tag ' + cls.join(' '), textContent:text});
function fileRow(name, page) {
  return el('span', {className:'file'}, el('button', {textContent:'📎 ' + name, onclick: e => pop(e.target, choice('Open it', () => send({type:'file_open', name})), choice('Quiz me on it', () => ask(`Open ${name} and quiz me on it.`)), choice('Find dates in it', () => ask(`Open ${name}, find every date in it and propose them.`)),
    ...(page ? [choice('Take off this page', () => send({type:'page_change', id:page.id, files:page.files.filter(f => f !== name)}))] : [choice('Use as my training plan', () => usePlan(name))]), choice('Delete the file', () => dropFile(name), 'bad'))}));
}
function dropFile(name) { send({type:'file_off', name}); toast(`Deleted ${name}`, () => send({type:'file_back', name})); }
function drawPage() {
  drawTree();
  if (tab !== 'page' || !P || !P.ready) return;
  const p = pageOf(P.id); if (!p) return;
  if (p.trashed) { leavePage(); go('home'); return; }
  $('page-star').textContent = p.star ? '★' : '☆'; $('page-star').ariaLabel = p.star ? 'Remove from favorites' : 'Add to favorites';
  if (document.activeElement !== $('page-title') && !(titleWaiting && titleWaiting.id === p.id)) { $('page-title').value = p.title; grow(); }
  $('page-quiz').disabled = S.mode !== 'idle';
  const lists = p.kind === 'class' ? [S.school.todo, S.school.finished, S.school.exams].map(l => l.filter(i => i.class === p.id)) : [[], [], []], files = [...new Set([...p.files, ...(S.school.files[p.id] || [])])].filter(f => S.files.includes(f)), kids = inside(p.id);
  const now = JSON.stringify([p.id, p.icon, p.title, p.kind, p.info, lists, files, kids.map(k => [k.id, k.title, k.icon, k.updated]), p.parent, S.mode === 'idle', S.pages.length]);
  if (now === headShown || $('class-info').contains(document.activeElement)) return;
  headShown = now;
  const trail = []; for (let up = pageOf(p.parent); up; up = pageOf(up.parent)) trail.unshift(up);
  $('trail').replaceChildren(...(p.kind === 'class' && !trail.length ? [el('button', {textContent:'School', onclick: () => { go('school'); render(); }}), '/'] : []), ...trail.flatMap(x => [el('button', {textContent:`${iconOf(x)} ${named(x)}`, onclick: () => openPage(x.id)}), '/']), el('span', {textContent:named(p)}));
  $('page-icon').textContent = iconOf(p);
  const [todo, finished, exams] = lists, isClass = p.kind === 'class';
  $('class-info').hidden = !isClass; $('class-parts').hidden = !isClass;
  if (isClass) {
    const syllabus = files.find(f => /syllabus/i.test(f)), missing = Object.keys(INFO).some(k => !p.info[k]);
    $('class-info').replaceChildren(...Object.entries(INFO).map(([key, label]) => { const box = el('input', {value:p.info[key] || '', placeholder:'Add', ariaLabel:label}); box.onchange = () => send({type:'page_change', id:p.id, info:{[key]:box.value}}); box.onkeydown = e => { if (e.key === 'Enter') box.blur(); }; return el('label', {}, el('span', {textContent:label}), box); }),
      ...(syllabus && missing ? [button('Fill in from my syllabus', `Read ${syllabus} and fill in the details on my ${named(p)} class page.`)] : []));
    $('class-parts').replaceChildren(el('section', {}, heading('Assignments', 'Add', () => editItem({kind:'assignment', course:named(p)})), ...(todo.length ? todo.slice(0, 12).map(i => workRow(i, false)) : [none('Nothing due.')]), ...(finished.length ? [fold(`${finished.length} finished`, finished.map(i => workRow(i, false)))] : [])),
      el('section', {}, heading('Exams', 'Add', () => editItem({kind:'exam', course:named(p)})), ...(exams.length ? exams.map(e => examRow(e, false)) : [none('No exams yet.')])),
      el('section', {className:'whole'}, heading('Notes', 'New notes', () => newPage({parent:p.id, template:'Class notes', title:new Date().toLocaleDateString([], {month:'long', day:'numeric'}) + ' notes'})), kids.length ? el('div', {className:'cards'}, ...kids.map(pageCard)) : none('Make one for each lecture. They all stay here.')));
  }
  $('page-files').replaceChildren(...files.map(f => fileRow(f, p.files.includes(f) ? p : null)), el('button', {className:'tool', textContent:'+ File', onclick: () => $('attach').click()}));
  $('page-kids').replaceChildren(...(!isClass && kids.length ? [el('h2', {textContent:'Pages inside'}), el('div', {className:'cards'}, ...kids.map(pageCard))] : []));
  $('starters').hidden = isClass || !E.empty();
  $('starters').replaceChildren(el('span', {className:'dim small', textContent:'Start with'}), ...S.templates.map(([name, face]) => el('button', {className:'tool', textContent:`${face} ${name}`, onclick: () => { const id = p.id; send({type:'page_fill', id, template:name}); $('starters').hidden = true; }})));
}
const pageCard = p => el('button', {className:'page-card', onclick: () => openPage(p.id)}, el('span', {textContent:iconOf(p)}), el('b', {textContent:named(p)}), el('small', {textContent:'Edited ' + new Date(p.updated * 1000).toLocaleDateString([], {month:'short', day:'numeric'})}));
const heading = (text, add, run) => el('div', {className:'head'}, el('h2', {textContent:text}), add ? el('button', {className:'tool', textContent:'+ ' + add, onclick:run}) : '');
const fold = (label, rows) => el('details', {className:'fold'}, el('summary', {textContent:label}), ...rows);
const grow = () => { const t = $('page-title'); t.style.height = 'auto'; t.style.height = t.scrollHeight + 'px'; };

// --- school: add, change and delete
const tools = (i, ...more) => el('div', {className:'edit'}, ...more, ...(i.kind === 'calendar' ? [] : [el('button', {className:'tool', textContent:'Edit', ariaLabel:'Edit ' + i.title, onclick: () => editItem(i)})]), el('button', {className:'tool', textContent:'Delete', ariaLabel:'Delete ' + i.title, onclick: () => dropItem(i)}));
function dropItem(i) { send({type:'item_off', id:i.id}); toast(`Deleted ${i.title}` + (i.id.startsWith('canvas:') || i.kind === 'calendar' ? ' from Jarvis' : ''), () => send({type:'item_back', id:i.id})); }
const classTag = i => { const p = i.class && pageOf(i.class); return p ? el('button', {className:'tag link', textContent:`${iconOf(p)} ${named(p)}`, onclick: () => openPage(p.id)}) : i.course ? chip(i.course) : ''; };
function workRow(i, tagged = true) {
  const box = el('input', {type:'checkbox', checked:i.done, ariaLabel:'Done: ' + i.title, onchange: e => { send({type:'done', id:i.id, done:e.target.checked}); if (e.target.checked) toast(`Finished ${i.title}`, () => send({type:'done', id:i.id, done:false})); }});
  return el('div', {className:'row item' + (i.done ? ' done' : '')}, box, el('div', {className:'grow'}, i.url ? el('a', {href:i.url, target:'_blank', rel:'noreferrer', textContent:i.title}) : i.title,
    el('div', {className:'small meta'}, el('span', {className:i.done ? 'dim' : i.days < 0 ? 'bad' : i.days <= 2 ? 'hot' : 'dim', textContent:away(i.days)}), el('span', {className:'dim', textContent:short(i.start)}), tagged ? classTag(i) : ''), i.notes ? el('div', {className:'dim small', textContent:i.notes}) : ''), tools(i));
}
const examRow = (e, tagged = true) => el('div', {className:'row item'}, el('div', {className:'count' + (e.days <= 7 ? ' hot' : ''), textContent:e.days}), el('div', {className:'grow'}, e.title, el('div', {className:'small meta'}, el('span', {className:'dim', textContent:(e.days === 1 ? 'day' : 'days') + ', ' + short(e.start)}), tagged ? classTag(e) : ''),
  e.notes || e.location ? el('div', {className:'dim small', textContent:e.notes || e.location}) : ''), tools(e, button('Quiz me', `Quiz me for ${e.title}. Use my notes for that class if I have any.`), button('Plan studying', `Make me a study plan for ${e.title} that fits my week.`)));
function editItem(i) {
  const [day, at] = (i.start || '').split('T'), until = (i.end || '').split('T')[1] || '';
  const f = (label, box) => el('label', {}, el('span', {textContent:label}), box), title = el('input', {value:i.title || '', placeholder:i.kind === 'exam' ? 'Exam 1' : 'Problem set 3'}), date = el('input', {type:'date', value:day || ''}), time = el('input', {type:'time', value:at || ''}), end = el('input', {type:'time', value:until}), notes = el('input', {value:i.notes || '', placeholder:'Room, chapters, anything'});
  const names = classes().map(named), mine = i.class && pageOf(i.class) ? named(pageOf(i.class)) : i.course || '', course = el('select', {}, el('option', {value:'', textContent:'No class'}), ...[...new Set([...names, ...(mine ? [mine] : [])])].map(n => el('option', {value:n, textContent:n})));
  course.value = mine;
  const same = i.id && i.class && course.value === mine;
  const wrong = el('p', {className:'small bad'});
  const form = el('form', {className:'fields'}, f('Name', title), f('Class', course), f(i.kind === 'exam' ? 'Day' : 'Due', date), f('Time (optional)', time), ...(i.kind === 'exam' ? [f('Ends (optional)', end)] : []), f('Notes', notes), wrong,
    el('div', {className:'actions'}, el('button', {className:'main', textContent:i.id ? 'Save' : 'Add'}), el('button', {type:'button', textContent:'Cancel', onclick: () => $('sheet').close()}), ...(i.id ? [el('button', {type:'button', className:'bad push', textContent:'Delete', onclick: () => { $('sheet').close(); dropItem(i); }})] : [])));
  form.onsubmit = e => {
    e.preventDefault();
    if (!title.value.trim() || !date.value) return void (wrong.textContent = title.value.trim() ? 'Pick a day first.' : 'Give it a name first.');
    if (end.value && time.value && end.value <= time.value) return void (wrong.textContent = 'It ends before it starts.');
    send({type:'item_save', id:i.id || '', kind:i.kind, title:title.value.trim(), course:same && course.value === mine ? i.course : course.value, day:date.value, at:time.value, until:end.value, notes:notes.value.trim()}); $('sheet').close();
  };
  sheet((i.id ? 'Edit ' : 'New ') + (i.kind === 'exam' ? 'exam' : 'assignment'), ...(i.id && i.id.startsWith('canvas:') ? [el('p', {className:'small dim', textContent:'This came from Canvas. Your changes stay in Jarvis.'})] : []), form);
}
let schoolShown = '';
function drawSchool() {
  const s = S.school, now = JSON.stringify([s, schoolBy, S.files, S.mode === 'idle', S.pages.map(p => [p.id, p.title, p.icon, p.kind, p.trashed])]);
  if (now === schoolShown) return; schoolShown = now;
  const due = id => s.todo.filter(i => i.class === id), test = id => s.exams.find(e => e.class === id);
  $('class-cards').replaceChildren(...classes().map(p => { const n = due(p.id).length, e = test(p.id); return el('button', {className:'class-card', onclick: () => openPage(p.id)}, el('span', {className:'face', textContent:iconOf(p)}), el('b', {textContent:named(p)}), el('small', {textContent:p.info.when || p.info.professor || '\u00a0'}), el('small', {className:n ? 'hot' : 'dim', textContent:n ? `${n} due` : 'Nothing due'}), el('small', {className:'dim', textContent:e ? `${e.kind === 'calendar' ? 'Exam' : e.title.length < 22 ? e.title : 'Exam'} in ${e.days} day${e.days === 1 ? '' : 's'}` : 'No exams'})); }),
    el('button', {className:'class-card new', onclick:newClass}, el('span', {className:'face', textContent:'+'}), el('b', {textContent:'New class'}), el('small', {className:'dim', textContent:'Notes, files and dates in one place'})));
  const groups = schoolBy === 'class' ? [...new Set(s.todo.map(i => i.class || ''))].map(id => [id ? named(pageOf(id)) : 'No class', s.todo.filter(i => (i.class || '') === id)])
    : [['Late', i => i.days < 0], ['Today', i => i.days === 0], ['Tomorrow', i => i.days === 1], ['This week', i => i.days > 1 && i.days < 7], ['Later', i => i.days >= 7]].map(([n, fits]) => [n, s.todo.filter(fits)]);
  $('all-due').replaceChildren(...(s.todo.length ? groups.filter(g => g[1].length).flatMap(([name, rows]) => [el('h3', {className:'group' + (name === 'Late' ? ' bad' : '')}, name, el('small', {textContent:rows.length})), ...rows.map(i => workRow(i, schoolBy === 'date'))]) : [none(S.canvas.connected || S.canvas_site ? 'Nothing due. Enjoy it.' : 'Add your own with the button above, or connect Canvas to fill this in.')]),
    ...(s.finished.length ? [fold(`${s.finished.length} finished`, s.finished.map(i => workRow(i)))] : []), ...(s.hidden.length ? [fold(`${s.hidden.length} deleted from Canvas or your calendar`, s.hidden.map(i => el('div', {className:'row'}, el('div', {className:'grow dim'}, i.title), el('button', {className:'tool', textContent:'Put back', onclick: () => send({type:'item_back', id:i.id})}))))] : []));
  for (const b of document.querySelectorAll('[data-by]')) b.setAttribute('aria-pressed', String(b.dataset.by === schoolBy));
  $('all-exams').replaceChildren(...(s.exams.length ? s.exams.map(e => examRow(e)) : [none('No exams yet. Add one, or drop in a syllabus and I\'ll find them.')]));
  $('files').replaceChildren(...S.files.map(f => fileRow(f)));
}
function drawHomePages() {
  const list = live().filter(p => p.kind !== 'class').sort((a, b) => b.star - a.star || b.updated - a.updated).slice(0, 5);
  $('home-pages').replaceChildren(...(list.length ? list.map(p => el('button', {className:'plain', onclick: () => openPage(p.id)}, `${iconOf(p)} ${named(p)}`)) : [none('Your notes and lists show up here.')]));
}

function startPages() {
  for (const b of document.querySelectorAll('nav [data-tab]')) { b.dataset.name = b.textContent; b.replaceChildren(icon(b.dataset.tab), el('span', {textContent:b.dataset.name})); }
  $('find-button').prepend(icon('search'));
  $('find-button').onclick = () => S && picker(); $('trash-button').onclick = () => S && trashList();
  $('new-page').onclick = () => S && newPage();
  const side = shown => { document.body.classList.toggle('closed', !shown); localStorage.side = shown ? '' : 'closed'; place(); };
  $('side-close').onclick = () => { if (innerWidth < 960) document.body.classList.remove('drawer'); else side(false); };
  $('side-open').onclick = () => { if (innerWidth < 960) document.body.classList.add('drawer'); else side(true); };
  $('shade').onclick = () => document.body.classList.remove('drawer');
  if (localStorage.side === 'closed') document.body.classList.add('closed');
  $('page-title').oninput = () => { grow(); titleWaiting = {type:'page_change', id:P.id, title:$('page-title').value.replace(/\n/g, ' ')}; clearTimeout(titleTimer); titleTimer = setTimeout(() => { if (titleWaiting) { send(titleWaiting); titleWaiting = null; } }, 400); };
  $('page-title').onkeydown = e => { if (e.key === 'Enter' || (e.key === 'ArrowDown' && !e.shiftKey)) { e.preventDefault(); if (E) E.focus('start'); } };
  $('page-icon').onclick = e => P && emojiMenu(pageOf(P.id), e.target); $('page-more').onclick = e => P && pageMenu(pageOf(P.id), e.target);
  $('page-star').onclick = () => P && send({type:'page_change', id:P.id, star:!pageOf(P.id).star});
  $('page-quiz').onclick = () => { const p = pageOf(P.id); ask(`Quiz me on this page${p.kind === 'class' ? ' and the notes inside it' : ''}. Ask me to explain things in my own words, one at a time.`); };
  $('page-space').onclick = () => E && E.focus('end');
  for (const id of ['picture', 'attach']) $(id).onchange = e => { attach([...e.target.files]); e.target.value = ''; };
  $('add-work').onclick = () => editItem({kind:'assignment'}); $('add-exam').onclick = () => editItem({kind:'exam'}); $('add-class').onclick = newClass;
  for (const b of document.querySelectorAll('[data-by]')) b.onclick = () => { schoolBy = b.dataset.by; drawSchool(); };
  $('jot').onsubmit = e => { e.preventDefault(); const text = $('jot-text').value.trim(); if (text) { send({type:'jot', text}); $('jot-text').value = ''; toast('Added to Quick notes'); } };
  let looking = 0;
  $('find-words').oninput = () => { chosen = 0; drawFound(); clearTimeout(looking); const words = $('find-words').value.trim(); if (words && !picking) looking = setTimeout(() => send({type:'find', words}), 120); };
  $('find-words').onkeydown = e => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); chosen = (chosen + (e.key === 'ArrowDown' ? 1 : -1) + choices.length) % Math.max(1, choices.length); drawFound(); } if (e.key === 'Enter') { e.preventDefault(); choose(chosen); } };
  $('find').onclick = e => { if (e.target === $('find')) $('find').close(); };
  addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k' && S) { e.preventDefault(); picker(); }
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') { e.preventDefault(); flush(); }
    if (e.key === 'Escape' && popup) { e.preventDefault(); e.stopImmediatePropagation(); shut(); }
  }, true);
  document.addEventListener('mousedown', e => { if (popup && !popup.contains(e.target)) shut(); });
  addEventListener('beforeunload', flush); addEventListener('blur', flush);
}
