const API = window.location.origin;
const $ = (id) => document.getElementById(id);
let accessToken = localStorage.getItem('documind_access') || '';
let refreshToken = localStorage.getItem('documind_refresh') || '';
let authMode = 'login';
let docsTimer;

function toast(message){const el=$('toast');el.textContent=message;el.classList.add('show');setTimeout(()=>el.classList.remove('show'),3000)}
function escapeHtml(s=''){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function api(path, options={}) {
  const headers = new Headers(options.headers || {});
  if(accessToken) headers.set('Authorization','Bearer '+accessToken);
  const response = await fetch(API+path,{...options,headers});
  if(response.status===401 && refreshToken && path!='/auth/refresh'){
    const rr=await fetch(API+'/auth/refresh',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({refresh_token:refreshToken})});
    if(rr.ok){const t=await rr.json();saveTokens(t);headers.set('Authorization','Bearer '+accessToken);return fetch(API+path,{...options,headers})}
    clearSession();showAuth();
  }
  return response;
}
function saveTokens(t){accessToken=t.access_token;refreshToken=t.refresh_token||refreshToken;localStorage.setItem('documind_access',accessToken);if(refreshToken)localStorage.setItem('documind_refresh',refreshToken)}
function clearSession(){accessToken='';refreshToken='';localStorage.removeItem('documind_access');localStorage.removeItem('documind_refresh');clearInterval(docsTimer)}
function showAuth(){ $('auth-panel').hidden=false;$('app-panel').hidden=true;$('user-email').textContent='Not signed in'}
function showApp(){ $('auth-panel').hidden=true;$('app-panel').hidden=false;const email=localStorage.getItem('documind_email')||'Signed in';$('user-email').textContent=email;$('profile-label').textContent=email;$('profile-avatar').textContent=(email[0]||'U').toUpperCase();$('avatar').textContent=(email[0]||'U').toUpperCase();loadDocs();clearInterval(docsTimer);docsTimer=setInterval(loadDocs,5000)}
function setAuthMode(mode){authMode=mode;document.querySelectorAll('[data-auth]').forEach(b=>b.classList.toggle('active',b.dataset.auth===mode));$('auth-submit').innerHTML=(mode==='login'?'Continue':'Create account')+' <span>→</span>';$('password').autocomplete=mode==='login'?'current-password':'new-password';$('password').placeholder=mode==='login'?'Enter your password':'Create a password (8+ characters)';$('auth-error').textContent=''}
document.querySelectorAll('[data-auth]').forEach(b=>b.addEventListener('click',()=>setAuthMode(b.dataset.auth)));
$('auth-form').addEventListener('submit',async e=>{e.preventDefault();const btn=$('auth-submit');btn.disabled=true;$('auth-error').textContent='';try{const email=$('email').value.trim().toLowerCase();const r=await fetch(API+'/auth/'+(authMode==='login'?'login':'register'),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email,password:$('password').value})});const data=await r.json();if(!r.ok)throw Error(data.detail||'Authentication failed');saveTokens(data);localStorage.setItem('documind_email',email);showApp()}catch(err){$('auth-error').textContent=err.message}finally{btn.disabled=false}});
$('logout').addEventListener('click',async()=>{if(refreshToken)try{await fetch(API+'/auth/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({refresh_token:refreshToken})})}catch{}clearSession();showAuth()});
document.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>switchView(b.dataset.view)));
function switchView(view){$('library-view').hidden=view!=='library';$('assistant-view').hidden=view!=='assistant';$('page-title').textContent=view==='library'?'Library':'Ask documents';document.querySelectorAll('.nav-item[data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===view))}
$('upload-trigger').addEventListener('click',()=>$('file-input').click());
$('hero-upload').addEventListener('click',()=>$('file-input').click());
document.querySelectorAll('[data-prompt]').forEach(b=>b.addEventListener('click',()=>{$('question').value=b.dataset.prompt;switchView('assistant');$('question').focus()}));
const hero=$('library-view').querySelector('.hero-strip');['dragenter','dragover'].forEach(ev=>hero.addEventListener(ev,e=>{e.preventDefault();hero.classList.add('drag-over')}));['dragleave','drop'].forEach(ev=>hero.addEventListener(ev,e=>{e.preventDefault();hero.classList.remove('drag-over')}));hero.addEventListener('drop',e=>{const f=e.dataTransfer.files[0];if(f){const dt=new DataTransfer();dt.items.add(f);$('file-input').files=dt.files;$('file-input').dispatchEvent(new Event('change'))}});
$('file-input').addEventListener('change',async e=>{const file=e.target.files[0];if(!file)return;if(file.type!=='application/pdf'&&!file.name.toLowerCase().endsWith('.pdf')){toast('Please select a PDF file');return}if(file.size>50*1024*1024){toast('PDF exceeds the 50 MB frontend limit');return}const fd=new FormData();fd.append('file',file);toast('Uploading '+file.name+'…');try{const r=await api('/documents',{method:'POST',body:fd});const data=await r.json();if(!r.ok)throw Error(data.detail||'Upload failed');toast('PDF uploaded. Processing started.');loadDocs()}catch(err){toast(err.message)}finally{e.target.value=''}});
$('refresh-docs').addEventListener('click',loadDocs);
async function loadDocs(){if(!accessToken)return;try{const r=await api('/documents');if(!r.ok)throw Error((await r.json()).detail||'Could not load documents');const docs=await r.json();const ready=docs.filter(d=>d.status==='ready').length,processing=docs.filter(d=>d.status==='processing').length,failed=docs.filter(d=>d.status==='failed').length;$('stat-total').textContent=docs.length;$('stat-ready').textContent=ready;$('stat-processing').textContent=processing+failed;$('file-count').textContent=docs.length+' FILE'+(docs.length===1?'':'S');$('total-bar').style.width=docs.length?'100%':'0%';$('ready-bar').style.width=docs.length?(ready/docs.length*100)+'%':'0%';$('processing-bar').style.width=docs.length?((processing+failed)/docs.length*100)+'%':'0%';renderDocs(docs)}catch(err){if(err.message)toast(err.message)}}
function renderDocs(docs){if(!docs.length){$('documents').innerHTML='<div class="empty"><div class="empty-icon">▤</div><b>Your library is ready when you are.</b><span>Upload your first PDF to get started.</span></div>';return}$('documents').innerHTML=docs.map(d=>'<div class="doc-row"><div class="pdf-icon">PDF</div><div class="doc-info"><div class="doc-name">'+escapeHtml(d.filename)+'</div><div class="doc-meta">'+(d.pages||0)+' pages · '+(d.chunks||0)+' chunks'+(d.error?' · '+escapeHtml(d.error):'')+'</div></div><span class="pill '+escapeHtml(d.status)+'">'+escapeHtml(d.status)+'</span>'+(d.status==='failed'?'<button class="text-btn retry-doc" data-retry="'+escapeHtml(d.id)+'">Retry</button>':'')+'<button class="delete-doc" title="Delete document" data-delete="'+escapeHtml(d.id)+'">×</button></div>').join('');document.querySelectorAll('[data-delete]').forEach(b=>b.addEventListener('click',()=>deleteDoc(b.dataset.delete)));document.querySelectorAll('[data-retry]').forEach(b=>b.addEventListener('click',()=>retryDoc(b.dataset.retry)))}
async function retryDoc(id){try{const r=await api('/documents/'+encodeURIComponent(id)+'/retry',{method:'POST'});if(!r.ok)throw Error((await r.json()).detail||'Retry failed');toast('Document processing restarted');loadDocs()}catch(e){toast(e.message)}}
async function deleteDoc(id){if(!confirm('Delete this document and its indexed content?'))return;try{const r=await api('/documents/'+encodeURIComponent(id),{method:'DELETE'});if(!r.ok)throw Error((await r.json()).detail||'Delete failed');toast('Document deleted');loadDocs()}catch(e){toast(e.message)}}
$('question-form').addEventListener('submit',async e=>{e.preventDefault();const question=$('question').value.trim();if(!question)return;const btn=$('ask-button');btn.disabled=true;addMessage('user',question);$('question').value='';const pending=addMessage('assistant','Searching your documents…');try{const r=await api('/query',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({question})});const data=await r.json();if(!r.ok)throw Error(data.detail||'Query failed');pending.querySelector('.answer').textContent=data.answer||data.response||'No answer returned.';if(data.error)toast(data.error);const sources=data.sources||data.citations||[];if(sources.length){const box=document.createElement('div');box.className='sources';sources.forEach((s,i)=>{const tag=document.createElement('span');tag.className='source';tag.textContent='['+(i+1)+'] '+(s.filename||s.document_name||s.source||'Document')+(s.page?' · p. '+s.page:'');box.append(tag)});pending.querySelector('.body').append(box)}$('chat-messages').scrollTop=$('chat-messages').scrollHeight}catch(err){pending.querySelector('.answer').textContent=err.message}finally{btn.disabled=false;$('question').focus()}});
function addMessage(role,text){const welcome=document.querySelector('.welcome-message');if(welcome)welcome.remove();const wrap=document.createElement('div');wrap.className=role==='user'?'user-message':'assistant-message';if(role==='user'){const p=document.createElement('p');p.textContent=text;wrap.append(p)}else{wrap.innerHTML='<div class="message-icon">✳</div><div class="body"><b>DocuMind</b><p class="answer"></p></div>';wrap.querySelector('.answer').textContent=text}$('chat-messages').append(wrap);$('chat-messages').scrollTop=$('chat-messages').scrollHeight;return wrap}
$('question').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('question-form').requestSubmit()}});
if(accessToken)showApp();else showAuth();
$('avatar').textContent='U';

(() => {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const gs = !reduceMotion && window.gsap ? window.gsap : null;
  const canAnimate = !reduceMotion;

  document.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button || button.disabled || !canAnimate) return;
    const rect = button.getBoundingClientRect();
    const diameter = Math.max(rect.width, rect.height) * 1.7;
    const ripple = document.createElement('span');
    ripple.className = 'ui-ripple';
    ripple.style.width = ripple.style.height = diameter + 'px';
    ripple.style.left = (event.clientX ? event.clientX - rect.left : rect.width / 2) - diameter / 2 + 'px';
    ripple.style.top = (event.clientY ? event.clientY - rect.top : rect.height / 2) - diameter / 2 + 'px';
    button.appendChild(ripple);
    if (gs) {
      gs.fromTo(ripple, { scale: 0, opacity: .18 }, { scale: 1, opacity: 0, duration: .52, ease: 'power2.out', onComplete: () => ripple.remove() });
      gs.fromTo(button, { scale: .985 }, { scale: 1, duration: .28, ease: 'back.out(2)', overwrite: true });
    } else {
      ripple.animate([{transform:'scale(0)',opacity:.18},{transform:'scale(1)',opacity:0}], {duration:520,easing:'cubic-bezier(.2,.7,.2,1)'}).onfinish = () => ripple.remove();
    }
  });

  const originalSwitchView = switchView;
  switchView = function(view) {
    if (!gs) {
      originalSwitchView(view);
      const active = view === 'library' ? $('library-view') : $('assistant-view');
      if (canAnimate && active.animate) active.animate([{opacity:0,transform:'translateY(8px)'},{opacity:1,transform:'translateY(0)'}],{duration:260,easing:'cubic-bezier(.2,.7,.2,1)'});
      return;
    }
    const current = view === 'library' ? $('assistant-view') : $('library-view');
    const next = view === 'library' ? $('library-view') : $('assistant-view');
    if (current.hidden || current === next) { originalSwitchView(view); return; }
    gs.to(current, {opacity:0, y:-5, duration:.13, ease:'power1.out', onComplete:() => {
      originalSwitchView(view);
      gs.fromTo(next, {opacity:0, y:10}, {opacity:1, y:0, duration:.38, ease:'power3.out', clearProps:'all'});
    }});
  };

  const originalToast = toast;
  toast = function(message) {
    originalToast(message);
    const el = $('toast');
    if (gs && el) gs.fromTo(el, {y:14, opacity:0, scale:.98}, {y:0, opacity:1, scale:1, duration:.3, ease:'power3.out', overwrite:true});
  };

  const list = $('documents');
  if (list && gs) {
    const observer = new MutationObserver(() => {
      const rows = list.querySelectorAll('.doc-row');
      if (rows.length) gs.fromTo(rows, {opacity:0, y:12}, {opacity:1, y:0, duration:.34, stagger:.055, ease:'power2.out', clearProps:'all'});
    });
    observer.observe(list, {childList:true});
  }

  if (gs && window.matchMedia('(hover:hover) and (pointer:fine)').matches) {
    document.addEventListener('pointerover', event => {
      const button = event.target.closest('button:not(:disabled)');
      if (button && !button.contains(event.relatedTarget)) gs.to(button, {y:-1, duration:.16, ease:'power1.out', overwrite:'auto'});
    });
    document.addEventListener('pointerout', event => {
      const button = event.target.closest('button');
      if (button && !button.contains(event.relatedTarget)) gs.to(button, {y:0, duration:.2, ease:'power1.out', overwrite:'auto'});
    });
  }
})();
