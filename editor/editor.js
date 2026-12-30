// The note editor: TipTap (MIT) with a "/" menu, a formatting bar, drag handles, callouts and links between pages.
import { Editor, Extension, Node, mergeAttributes } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { TaskItem, TaskList } from '@tiptap/extension-list';
import { TableKit } from '@tiptap/extension-table';
import Image from '@tiptap/extension-image';
import Highlight from '@tiptap/extension-highlight';
import { Placeholder } from '@tiptap/extensions';
import { Details, DetailsContent, DetailsSummary } from '@tiptap/extension-details';
import { BubbleMenu } from '@tiptap/extension-bubble-menu';
import Suggestion from '@tiptap/suggestion';
import { NodeSelection, Plugin, TextSelection } from '@tiptap/pm/state';

const make = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };

const Callout = Node.create({
  name: 'callout', group: 'block', content: 'block+', defining: true,
  parseHTML: () => [{tag: 'div[data-callout]'}],
  renderHTML: ({HTMLAttributes}) => ['div', mergeAttributes(HTMLAttributes, {'data-callout': '', class: 'callout'}), 0],
});

// A link to another page. It stores only the id, so it always shows that page's current name.
const PageLink = host => Node.create({
  name: 'pageLink', group: 'block', atom: true, selectable: true, draggable: true,
  addAttributes: () => ({id: {default: ''}}),
  parseHTML: () => [{tag: 'div[data-page-link]', getAttrs: e => ({id: e.dataset.pageLink})}],
  renderHTML: ({node}) => ['div', {'data-page-link': node.attrs.id}],
  addNodeView: () => ({node}) => {
    const dom = make('button', {type: 'button', className: 'page-link', contentEditable: 'false'});
    dom.dataset.pageLink = node.attrs.id;
    const page = host.page(node.attrs.id);
    dom.append(make('span', {textContent: page ? page.icon || '📄' : '🗑️'}), make('b', {textContent: page ? page.title || 'Untitled' : 'Deleted page'}));
    dom.onclick = () => host.open(node.attrs.id);
    return {dom};
  },
});

// Only pictures kept on this Mac, so a pasted page can't make Jarvis load something from the web
const Picture = Image.extend({parseHTML: () => [{tag: 'img[src^="/picture/"]'}]});

const COMMANDS = [
  ['Text', 'Plain writing', '¶', 'text paragraph', c => c.setParagraph()],
  ['Heading 1', 'Big section title', 'H1', 'title h1 #', c => c.setHeading({level: 1})],
  ['Heading 2', 'Medium title', 'H2', 'h2 ##', c => c.setHeading({level: 2})],
  ['Heading 3', 'Small title', 'H3', 'h3 ###', c => c.setHeading({level: 3})],
  ['To-do list', 'Boxes you can check off', '☑', 'todo task check []', c => c.toggleTaskList()],
  ['Bulleted list', 'A simple list', '•', 'bullet ul -', c => c.toggleBulletList()],
  ['Numbered list', 'Steps in order', '1.', 'number ol', c => c.toggleOrderedList()],
  ['Toggle', 'Hide details under a line', '▸', 'toggle collapse fold details flashcard', c => c.setDetails()],
  ['Table', 'Rows and columns', '▦', 'table grid', c => c.insertTable({rows: 3, cols: 3, withHeaderRow: true})],
  ['Callout', 'Make something stand out', '!', 'callout important note box', c => c.wrapIn('callout')],
  ['Quote', 'Someone else\'s words', '❝', 'quote', c => c.toggleBlockquote()],
  ['Divider', 'A line across the page', '—', 'divider line hr', c => c.setHorizontalRule()],
  ['Code', 'For programming', '</>', 'code', c => c.toggleCodeBlock()],
  ['Picture', 'From your computer', '🖼', 'image photo picture', null, 'picture'],
  ['Page inside this one', 'A new page, linked here', '📄', 'page sub new', null, 'page'],
];

function menu(items, pick) {  // the list used by both "/" and the drag handle
  let at = 0;
  const box = make('div', {className: 'block-menu'});
  const draw = () => {
    box.replaceChildren(...items.map((x, n) => { const b = make('button', {type: 'button', className: n === at ? 'on' : '', onmousedown: e => { e.preventDefault(); pick(x); }},
      make('i', {textContent: x[2]}), make('span', {}, x[0], x[1] ? make('small', {textContent: x[1]}) : '')); return b; }),
      ...(items.length ? [] : [make('p', {textContent: 'Nothing matches'})]));
    box.querySelector('.on')?.scrollIntoView({block: 'nearest'});
  };
  draw();
  return {box, set(next, onPick) { items = next; pick = onPick || pick; at = 0; draw(); },
    key(e) { if (!items.length) return false;
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { at = (at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length; draw(); return true; }
      if (e.key === 'Enter' || e.key === 'Tab') { pick(items[at]); return true; }
      return false; }};
}

function put(box, rect) {  // beside a spot, kept on screen
  document.body.append(box);
  const below = rect.bottom + 6 + box.offsetHeight < innerHeight - 90;
  box.style.left = Math.min(rect.left, innerWidth - box.offsetWidth - 12) + 'px';
  box.style.top = (below ? rect.bottom + 6 : Math.max(8, rect.top - box.offsetHeight - 6)) + 'px';
}

const Slash = host => Extension.create({
  name: 'slash',
  addProseMirrorPlugins() {
    return [Suggestion({
      editor: this.editor, char: '/', allowSpaces: false,
      allow: ({state, range}) => { const type = state.doc.resolve(range.from).parent.type; return !type.spec.code && type.name !== 'detailsSummary'; },
      items: ({query}) => COMMANDS.filter(([name,,, words]) => (name + ' ' + words).toLowerCase().includes(query.toLowerCase())),
      command: ({editor, range, props}) => {
        const chain = editor.chain().focus().deleteRange(range);
        if (props[4]) return props[4](chain).run();
        chain.run();
        host[props[5] === 'page' ? 'newPage' : 'choosePicture'](props[5] === 'page' ? id => editor.chain().focus().insertContent({type: 'pageLink', attrs: {id}}).run() : undefined);
      },
      render: () => { let m; return {
        onStart: p => { m = menu(p.items, x => p.command(x)); put(m.box, p.clientRect()); },
        onUpdate: p => { m.set(p.items, x => p.command(x)); put(m.box, p.clientRect()); },
        onKeyDown: ({event}) => event.key === 'Escape' ? (m.box.remove(), true) : m.box.isConnected && m.key(event),
        onExit: () => m && m.box.remove()}; },
    })];
  },
});

// The dots beside each block: drag to move it, click for more.
const Handle = Extension.create({
  name: 'handle',
  addProseMirrorPlugins() {
    const editor = this.editor;
    let block = null, open = null;
    const grip = make('button', {type: 'button', className: 'grip', draggable: true, hidden: true, title: 'Drag to move. Click for more.', ariaLabel: 'Move or change this block', textContent: '⠿'});
    const plus = make('button', {type: 'button', className: 'grip plus', hidden: true, title: 'Add below', ariaLabel: 'Add a block below', textContent: '+'});
    const position = view => { // where the hovered block starts, in the document
      const inside = view.posAtDOM(block, 0), $p = view.state.doc.resolve(inside);
      for (let d = $p.depth; d > 0; d--) if (view.nodeDOM($p.before(d)) === block) return $p.before(d);
      return $p.depth ? $p.before(1) : inside;
    };
    const close = () => { open && open.remove(); open = null; };
    return [new Plugin({
      view(view) {
        const shell = view.dom.parentElement; shell.append(plus, grip);
        grip.onmousedown = () => close();
        grip.ondragstart = e => {
          const selection = NodeSelection.create(view.state.doc, position(view));
          view.dispatch(view.state.tr.setSelection(selection));
          e.dataTransfer.clearData(); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/html', view.serializeForClipboard(selection.content()).dom.innerHTML);
          e.dataTransfer.setDragImage(block, 0, 0);
          view.dragging = {slice: selection.content(), move: true, node: selection};
        };
        plus.onclick = () => { const p = position(view), end = p + view.state.doc.nodeAt(p).nodeSize; editor.chain().insertContentAt(end, {type: 'paragraph'}).setTextSelection(end + 1).focus().insertContent('/').run(); };
        grip.onclick = () => {
          const p = position(view), node = view.state.doc.nodeAt(p), inner = Math.min(p + 1, view.state.doc.content.size);
          const turn = COMMANDS.slice(0, 7).filter(() => node.isTextblock).map(([name,, icon,, run]) => ['Turn into ' + name.toLowerCase(), '', icon, '', () => run(editor.chain().setTextSelection(inner)).run()]);
          const m = menu([['Copy below', '', '⧉', '', () => editor.commands.insertContentAt(p + node.nodeSize, node.toJSON())],
            ['Delete', '', '✕', '', () => view.dispatch(view.state.tr.delete(p, p + node.nodeSize))], ...turn], x => { close(); x[4](); view.focus(); });
          open = m.box; put(open, grip.getBoundingClientRect());
        };
        const away = e => { if (open && !open.contains(e.target) && e.target !== grip) close(); };
        document.addEventListener('mousedown', away);
        return {destroy() { close(); grip.remove(); plus.remove(); document.removeEventListener('mousedown', away); }};
      },
      props: {handleDOMEvents: {
        mousemove(view, e) {
          if (open || !editor.isEditable) return false;
          let at = e.target.closest?.('li, .tiptap > *');
          if (!at || at === view.dom || !view.dom.contains(at)) return false;
          block = at;
          const shell = view.dom.parentElement.getBoundingClientRect(), r = at.getBoundingClientRect(), left = (at.tagName === 'LI' ? r.left - (at.dataset.checked != null ? 0 : 22) : r.left) - shell.left;
          grip.hidden = plus.hidden = false;
          for (const [b, dx] of [[grip, 24], [plus, 46]]) { b.style.top = r.top - shell.top + (parseFloat(getComputedStyle(at).lineHeight) || 26) / 2 - 12 + 'px'; b.style.left = left - dx + 'px'; }
          return false;
        },
        keydown() { grip.hidden = plus.hidden = true; return false; },
      }},
    })];
  },
});

const Moves = Extension.create({  // Option and an arrow moves the block you're in
  name: 'moves',
  addKeyboardShortcuts() {
    const move = up => () => this.editor.commands.command(({state, tr, dispatch}) => {
      const $f = state.selection.$from; let d = 1;
      for (let n = $f.depth; n > 0; n--) if (['listItem', 'taskItem'].includes($f.node(n).type.name)) { d = n; break; }
      if (!$f.depth) return false;
      const parent = $f.node(d - 1), index = $f.index(d - 1), start = $f.before(d), node = $f.node(d);
      if (up ? index === 0 : index === parent.childCount - 1) return true;
      if (dispatch) { const to = up ? start - parent.child(index - 1).nodeSize : start + parent.child(index + 1).nodeSize, offset = state.selection.from - start;
        tr.delete(start, start + node.nodeSize).insert(to, node); tr.setSelection(TextSelection.near(tr.doc.resolve(to + offset))).scrollIntoView(); }
      return true;
    });
    return {'Alt-ArrowUp': move(true), 'Alt-ArrowDown': move(false)};
  },
});

function toolbar(getEditor) {
  const bar = make('div', {className: 'format-bar'}), marks = [['B', 'bold', 'Bold'], ['I', 'italic', 'Italic'], ['U', 'underline', 'Underline'], ['S', 'strike', 'Cross out'], ['H', 'highlight', 'Highlight'], ['</>', 'code', 'Code']];
  const input = make('input', {type: 'text', placeholder: 'Paste a link, then press Return', hidden: true, ariaLabel: 'Link address'});
  const buttons = marks.map(([text, mark, title]) => { const b = make('button', {type: 'button', textContent: text, title, ariaLabel: title, className: 'is-' + mark, onmousedown: e => { e.preventDefault(); getEditor().chain().focus().toggleMark(mark).run(); }}); b.dataset.mark = mark; return b; });
  const link = make('button', {type: 'button', textContent: 'Link', onmousedown: e => { e.preventDefault(); const ed = getEditor(); if (ed.isActive('link')) return ed.chain().focus().unsetLink().run(); input.hidden = false; input.value = ''; input.focus(); }});
  input.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); let to = input.value.trim(); input.hidden = true; if (to && !/^(https?:|mailto:)/i.test(to)) to = 'https://' + to; to ? getEditor().chain().focus().setLink({href: to}).run() : getEditor().commands.focus(); } if (e.key === 'Escape') { input.hidden = true; getEditor().commands.focus(); } };
  link.dataset.mark = 'link';
  bar.append(...buttons, link, input);
  return {bar, update: () => { for (const b of bar.querySelectorAll('button')) b.setAttribute('aria-pressed', String(getEditor().isActive(b.dataset.mark))); }};
}

// Buttons over a table for adding and removing rows and columns
function tableBar(editor) {
  const b = (text, run) => make('button', {type: 'button', textContent: text, onmousedown: e => { e.preventDefault(); run(editor().chain().focus()).run(); }});
  return make('div', {className: 'format-bar'}, b('+ Row', c => c.addRowAfter()), b('+ Column', c => c.addColumnAfter()), b('− Row', c => c.deleteRow()), b('− Column', c => c.deleteColumn()), b('Delete table', c => c.deleteTable()));
}

/** host: page(id), open(id), newPage(done), choosePicture(), addFiles(files), changed(doc) */
export function create(element, doc, host) {
  let editor; const bar = toolbar(() => editor), grid = tableBar(() => editor);
  const taken = files => { const list = [...files || []]; if (!list.length) return false; host.addFiles(list); return true; };
  editor = new Editor({
    element, content: doc || {type: 'doc', content: [{type: 'paragraph'}]},
    extensions: [StarterKit.configure({heading: {levels: [1, 2, 3]}, link: {openOnClick: false, autolink: true, protocols: ['mailto'], HTMLAttributes: {rel: 'noreferrer', target: '_blank'}}, dropcursor: {color: '#5fd4f4', width: 3}}),
      TaskList, TaskItem.configure({nested: true}), TableKit.configure({table: {resizable: false}}), Picture, Highlight,
      Details.configure({persist: true, HTMLAttributes: {class: 'toggle'}}), DetailsSummary, DetailsContent, Callout, PageLink(host), Slash(host), Handle, Moves,
      Placeholder.configure({includeChildren: true, placeholder: ({node, editor}) => node.type.name === 'heading' ? 'Heading ' + node.attrs.level : node.type.name === 'detailsSummary' ? 'Toggle title' : editor.isEmpty ? 'Start writing, or type / for lists, tables and more' : 'Type / for more'}),
      BubbleMenu.configure({pluginKey: 'format', element: bar.bar, updateDelay: 60, appendTo: () => document.body, options: {strategy: 'fixed'}, shouldShow: ({editor: e, state}) => bar.bar.contains(document.activeElement) || (!state.selection.empty && !(state.selection instanceof NodeSelection) && !e.isActive('codeBlock'))}),
      BubbleMenu.extend({name: 'tableMenu'}).configure({pluginKey: 'grid', element: grid, updateDelay: 60, appendTo: () => document.body, options: {placement: 'top-start', strategy: 'fixed'}, shouldShow: ({editor: e, state}) => state.selection.empty && e.isActive('table') && e.isFocused,
        getReferencedVirtualElement: () => { const at = editor.view.domAtPos(editor.state.selection.from).node, t = (at.nodeType === 1 ? at : at.parentElement).closest('table'); return t ? {getBoundingClientRect: () => t.getBoundingClientRect()} : null; }})],
    editorProps: {
      attributes: {class: 'tiptap', 'aria-label': 'Page text', spellcheck: 'true'},
      handlePaste: (_, e) => !e.clipboardData.getData('text/plain') && taken(e.clipboardData.files),  // Word and Excel send a picture along with the text
      handleDrop: (_, e, __, moved) => { if (moved || !e.dataTransfer.files.length) return false; e.preventDefault(); e.stopPropagation(); document.body.classList.remove('dragging'); return taken(e.dataTransfer.files); },
      handleClick: (_, __, e) => { const a = e.target.closest('a[href]'); if (a && (e.metaKey || e.ctrlKey || !editor.isFocused)) { host.link(a.href); return true; } return false; },
    },
    onUpdate: ({transaction}) => { bar.update(); if (!transaction.getMeta('quiet')) host.changed(editor.getJSON()); },
    onSelectionUpdate: bar.update,
  });
  return {
    json: () => editor.getJSON(), focus: where => editor.commands.focus(where), empty: () => editor.isEmpty, destroy: () => { editor.destroy(); bar.bar.remove(); grid.remove(); },
    set: doc => { const at = editor.state.selection.from; editor.chain().setMeta('quiet', true).setContent(doc, {emitUpdate: true}).run(); if (editor.isFocused) editor.commands.setTextSelection(Math.min(at, editor.state.doc.content.size)); },
    append: nodes => editor.chain().setMeta('quiet', true).insertContentAt(editor.state.doc.content.size, nodes, {updateSelection: false}).run(),
    picture: src => {  // below the block you're in, or in its place when it's an empty line
      const $at = editor.state.selection.$to, line = $at.depth === 1 && $at.parent.type.name === 'paragraph' && !$at.parent.content.size;
      editor.chain().focus().insertContentAt(line ? {from: $at.before(1), to: $at.after(1)} : $at.depth ? $at.after(1) : $at.pos, [{type: 'image', attrs: {src}}, {type: 'paragraph'}]).run();
    },
  };
}
