'use strict';
const data = JSON.parse(document.querySelector('#data').textContent);
const $ = selector => document.querySelector(selector);
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
const tag = value => el('span', value, 'tag ' + value.toLowerCase());
const runs = data.runs, source = data.source, files = data.git?.files || [];
const rowsWith = (items, key, value) => items.filter(item => item[key] === value).length;
const views = {
  runs: {
    title:'Run history', intro:'Saved test attempts across sessions, benchmarks and synthetic checks.',
    items:runs, filter:'status', all:'All outcomes', placeholder:'Search cases or runs',
    stats: [['Total attempts',runs.length],['Passed',rowsWith(runs,'status','Passed')],['Failed or blocked',runs.filter(r=>['Failed','Blocked'].includes(r.status)).length],['Unverified',rowsWith(runs,'status','Unverified')]],
    columns:['Run','Saved · UTC','Outcome','Cases','Evidence'],
    cells(r) {
      const title = el('div',r.group + ' · ' + r.path.split('/').at(-1));
      title.append(el('span',r.path.split('/').slice(0,-1).join('/'),'sub'));
      const details = el('details');
      const summary = el('summary',(r.counts.passed || 0) + ' of ' + r.cases.length + ' passed');
      const bar = el('span',undefined,'bar');
      for (const status of ['passed','failed','blocked','skipped']) {
        if (!r.counts[status]) continue;
        const part = el('i',undefined,status);
        part.style.flex = r.counts[status];
        part.title = r.counts[status] + ' ' + status;
        bar.append(part);
      }
      summary.append(bar); details.append(summary);
      for(const c of r.cases) details.append(el('div',c.id + ' · ' + c.status));
      const link = el('a','Report ↗');
      if(r.href) link.href = r.href;
      return [title,r.date,tag(r.status),r.cases.length ? details : 'Excluded',r.href ? link : 'Missing'];
    },
    empty:'No attempts found. Run the benchmark and rebuild this page.',
    note:'Expand a case count to see individual outcomes. Unverified attempts have missing or inconsistent artifacts. Counts describe attempts, including deliberate negative tests, and do not measure product quality.'
  },
  source: {
    title:'Tauri source', intro:data.project ? data.project + ' · Current working tree' : 'No source directory selected.',
    items:source,filter:'kind',all:'All kinds',placeholder:'Search symbols or paths',
    stats:[['Locations',source.length],['Commands',rowsWith(source,'kind','command')],['Invocations',rowsWith(source,'kind','invoke')],['Uncertain',rowsWith(source,'kind','uncertain')]],
    columns:['Name','Kind','File and line','Observation'],
    cells:r=>[r.name,tag(r.kind),r.path + ':' + r.line,r.note || '—'],
    empty:data.project ? 'No Tauri symbols found in scanned files.' : 'Rebuild with --repo PATH to inspect local Tauri source.',
    note:'These are lexical matches. Matching names do not establish runtime registration, permissions or reachability.'
  },
  git: {
    title:'Git impact',intro:data.git ? data.project + ' · ' + data.git.base.slice(0,12) + ' → ' + data.git.head.slice(0,12) : 'No Git comparison selected.',
    items:files,filter:'status',all:'All changes',placeholder:'Search files or cases',
    stats:[['Changed files',files.length],['Mapped files',files.filter(f=>f.cases.length).length],['Suggested cases',new Set(files.flatMap(f=>f.cases)).size],['Unmapped files',files.filter(f=>!f.cases.length).length]],
    columns:['File','Change','Commands','Suggested cases','Reason'],
    cells:r=>[r.old_path ? r.old_path + ' → ' + r.path : r.path,tag(({A:'Added',M:'Modified',D:'Deleted',R:'Renamed',T:'Type changed'})[r.status] || r.status),r.commands.join(', ') || '—',r.cases.join(', ') || 'Unmapped',r.reason || 'Manual review'],
    empty:data.git ? 'No changed files between these commits.' : 'Supply --repo PATH --base REF --head REF and optionally --cases FILE.',
    note:'Suggestions use both committed versions of each changed file, including removed commands. Review unmapped files and suggestions before selecting regression tests. No tests run from this page.'
  }
};
let view;
function draw() {
  const search = $('input').value.toLowerCase().trim(), filter = $('select').value;
  const matches = view.items.filter(r=>(!filter || r[view.filter]===filter) && (!search || JSON.stringify(r).toLowerCase().includes(search)));
  $('#count').textContent = matches.length + (matches.length===1?' record':' records');
  const table = el('table'), head = table.createTHead().insertRow(), body = table.createTBody();
  for(const column of view.columns) head.append(el('th',column));
  for(const item of matches) {
    const row = body.insertRow();
    for(const cell of view.cells(item)) row.insertCell().append(cell);
  }
  const scroll = el('div',undefined,'scroll'); scroll.append(table);
  $('#table').replaceChildren(matches.length ? scroll : el('div',view.items.length ? 'No matching records.' : view.empty,'empty'));
}
function openView(key) {
  view = views[key];
  for(const button of document.querySelectorAll('nav button')) button.setAttribute('aria-current',button.dataset.view===key);
  $('#title').textContent = view.title;
  $('#intro').textContent = view.intro;
  $('#note').textContent = view.note;
  $('#stats').replaceChildren(...view.stats.map(([label,n])=>{const card = el('article',label); card.append(el('b',n)); return card;}));
  $('input').value=''; $('input').placeholder=view.placeholder;
  $('select').replaceChildren(new Option(view.all,''), ...Array.from(new Set(view.items.map(r=>r[view.filter]))).sort().map(v=>new Option(v,v)));
  draw();
}
for(const button of document.querySelectorAll('nav button')) button.onclick=()=>openView(button.dataset.view);
$('input').oninput=draw;
$('select').onchange=draw;
openView('runs');
