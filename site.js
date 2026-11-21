/* site.js — the theme menu, copy buttons, the world-tree lead. Every page reads fine without it. */
(()=>{
const $=(s,r=document)=>r.querySelector(s),$$=(s,r=document)=>[...r.querySelectorAll(s)],root=document.documentElement;
const BG={aether:'#080810',terminus:'#100c14',drift:'#ece8f8',divergence:'#071a33',transcendence:'#170c2a',control:'#1a1709',utopia:'#e9efd8',stagnation:'#1d2126'};
function setTheme(t,save){if(!BG[t])t='aether';root.classList.add('swap');root.dataset.theme=t;
  const m=$('meta[name=theme-color]');if(m)m.setAttribute('content',BG[t]);
  $$('#theme-menu [data-t]').forEach(b=>b.setAttribute('aria-checked',b.dataset.t===t));
  requestAnimationFrame(()=>root.classList.remove('swap'));
  if(save)try{localStorage.setItem('veraldar-theme',t)}catch(e){}}
setTheme(root.dataset.theme,false);
$$('#theme-menu [data-t]').forEach(b=>b.addEventListener('click',()=>{setTheme(b.dataset.t,true);const d=b.closest('details');if(d)d.open=false}));
document.addEventListener('click',e=>{const d=$('details.thm[open]');if(d&&!d.contains(e.target))d.open=false});
/* copy: the command exactly as shown */
$$('.cmd').forEach(c=>{const pre=$('pre',c);if(!pre||!navigator.clipboard)return;
  const b=document.createElement('button');b.type='button';b.textContent='copy';
  b.onclick=()=>navigator.clipboard.writeText(pre.textContent.trim()).then(()=>{b.textContent='copied';setTimeout(()=>b.textContent='copy',1600)});
  c.appendChild(b)});
/* the world-tree lead follows the live realm weights (realms.json, written by pipeline/) */
if($('#wt-realm'))fetch('realms.json?v='+Date.now()).then(r=>r.json()).then(d=>{
  const w=d&&d.weights;if(!w||/^seed/.test(d.window||''))return;
  const top=Object.keys(w).reduce((a,b)=>w[b]>w[a]?b:a);
  $('#wt-realm').textContent=top;$('#wt-pct').textContent=w[top]+'%';
  $('#wt-realm').style.color=top==='terminus'?'var(--oz-danger)':'var(--oz-text)';
}).catch(()=>{});
/* the films speak: when one starts, the others stop */
document.addEventListener('play',e=>{$$('video').forEach(v=>{if(v!==e.target)v.pause()})},true);
if('serviceWorker' in navigator)navigator.serviceWorker.register('sw.js').catch(()=>{});
})();
