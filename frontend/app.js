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
