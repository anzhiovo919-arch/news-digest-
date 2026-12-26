const input = document.getElementById('q');
const results = document.getElementById('results');
const countEl = document.getElementById('count');
let DATA = [];

const esc = s => (s || '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

function show(list) {
  if (countEl) countEl.textContent = `匹配 ${list.length} 条`;
  results.innerHTML = list.map(x => `
    <article class="hit">
      <a href="digest/${x.date}.html#${x.key}">${esc(x.title)}</a>
      <p>${esc(x.summary || '')}</p>
      <p class="meta">${x.date} · ${esc((x.sources || []).join(' · '))}</p>
    </article>`).join('') || '<p class="sub">没有匹配结果</p>';
}

fetch('data/search.json').then(r => r.json()).then(d => { DATA = d; show(DATA.slice(0, 60)); });

input.addEventListener('input', () => {
  const q = input.value.trim().toLowerCase();
  if (!q) return show(DATA.slice(0, 60));
  show(DATA.filter(x => [x.title, x.summary, x.date, (x.sources || []).join(' '), x.category || '']
    .join(' ').toLowerCase().includes(q)).slice(0, 60));
});
