import './account.css';
const BASE=import.meta.env.VITE_API_BASE||'http://localhost:5001/api';
let session;
async function api(path,options={}){
 const headers=new Headers(options.headers||{});
 if(session?.csrf)headers.set('X-CSRF-Token',session.csrf);
 const r=await fetch(new URL(BASE+path,location.origin),{...options,headers});
 const data=await r.json();if(!r.ok)throw Error(data.error||data.response||'请求未完成');return data;
}
const el=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
function input(form,label,type='text',name=label){const wrap=el('label',label),field=el('input');field.type=type;field.name=name;wrap.append(field);form.append(wrap);return field;}
async function start(){
 document.body.classList.add('account-loading');
 const loading=el('div','正在连接阅读空间…');loading.className='account-loading-note';document.body.append(loading);
 try{
  session=await api('/auth/session');loading.remove();
  if(session.mode==='local'){document.body.classList.remove('account-loading');await import('./main.js');return;}
  const hash=new URLSearchParams(location.hash.slice(1)),verify=hash.get('verify'),reset=hash.get('reset');
  if(verify||reset)history.replaceState(null,'',location.pathname);
  if(verify){try{const value=await api('/auth/verify',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:verify})});return auth('login',value.message);}catch(e){return auth('login',e.message);}}
  if(reset)return auth('reset','',reset);
  if(!session.user)return auth('login');
  window.LUMINA_ACCOUNT={...session,workspace:await api('/workspace')};document.body.classList.remove('account-loading');
  mountAccountControl();
  await import('./main.js');
 }catch(e){if(!loading.isConnected)document.body.append(loading);loading.textContent='暂时无法连接服务：'+e.message;const b=el('button','重试');b.onclick=()=>location.reload();loading.append(b);}
}
function auth(mode,message='',resetToken=''){
 document.body.classList.add('account-loading');document.getElementById('account-auth')?.remove();
 const card=el('section');card.id='account-auth';card.className='account-card';
 card.append(el('div','书间'),el('h1',{login:'与一本书对话',register:'创建阅读账号',forgot:'找回密码',reset:'设置新密码'}[mode]),el('p','私有文档、独立讨论，使用你自己的模型 API。'));
 const form=el('form'),status=el('p',message);status.setAttribute('role','status');status.className='account-status';
 const email=mode!=='reset'?input(form,'邮箱','email','email'):null;if(email){email.required=true;email.autocomplete='email';}
 const password=mode!=='forgot'?input(form,mode==='reset'?'新密码':'密码','password','password'):null;
 if(password){password.required=true;password.minLength=mode==='login'?1:12;password.maxLength=128;password.autocomplete=mode==='login'?'current-password':'new-password';}
 const submit=el('button',{login:'登录',register:'注册并发送验证邮件',forgot:'发送重置链接',reset:'更新密码'}[mode]);submit.type='submit';form.append(submit);
 if(!session.registration_ready&&['register','forgot'].includes(mode)){submit.disabled=true;status.textContent='邮箱验证服务正在配置，请稍后注册。';}
 form.onsubmit=async e=>{e.preventDefault();submit.disabled=true;status.textContent='正在处理…';try{
  const value=await api('/auth/'+mode,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:email?.value,password:password?.value,token:resetToken})});
  if(password)password.value='';if(mode==='login')location.reload();else if(mode==='reset')auth('login',value.message);else status.textContent=value.message;
 }catch(e){status.textContent=e.message;}finally{submit.disabled=false;}};
 card.append(form,status);
 for(const [target,text] of [['login','已有账号，去登录'],['register','注册新账号'],['forgot','忘记密码']])if(target!==mode){const b=el('button',text);b.className='account-link';b.onclick=()=>auth(target);card.append(b);}
 const resend=el('button','重新发送验证邮件');resend.className='account-link';resend.onclick=async()=>{try{const v=await api('/auth/resend',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({email:email?.value})});status.textContent=v.message;}catch(e){status.textContent=e.message;}};card.append(resend);
 document.body.append(card);
}
function mountAccountControl() {
  const email = session.user.email;
  const control = el('div');
  control.className = 'account-control';

  const button = el('button');
  button.type = 'button';
  button.className = 'account-trigger';
  button.setAttribute('aria-label', `账号：${email}`);
  button.setAttribute('aria-controls', 'account-panel');
  button.setAttribute('aria-expanded', 'false');

  const initial = el('span', Array.from(email)[0].toUpperCase());
  initial.className = 'account-initial';
  initial.setAttribute('aria-hidden', 'true');
  const emailLabel = el('span', email);
  emailLabel.className = 'account-trigger-email';
  button.append(initial, emailLabel);

  const panel = el('section');
  panel.id = 'account-panel';
  panel.className = 'account-panel';
  panel.setAttribute('aria-label', '当前账号');
  panel.hidden = true;

  const identity = el('div');
  identity.className = 'account-identity';
  identity.append(el('span', '当前登录邮箱'), el('strong', email));

  const settings = el('button', '模型与 API 设置');
  const logout = el('button', '退出登录');
  settings.type = logout.type = 'button';
  logout.className = 'account-logout';
  const status = el('p');
  status.className = 'account-panel-status';
  status.setAttribute('role', 'status');
  panel.append(identity, settings, logout, status);
  control.append(button, panel);
  document.querySelector('.header-actions').append(control);

  function setOpen(open) {
    panel.hidden = !open;
    button.setAttribute('aria-expanded', String(open));
    if (open) status.textContent = '';
  }
  button.addEventListener('click', () => setOpen(panel.hidden));
  document.addEventListener('click', event => {
    if (!control.contains(event.target)) setOpen(false);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.hidden) {
      setOpen(false);
      button.focus();
    }
  });
  settings.addEventListener('click', async () => {
    settings.disabled = true;
    status.textContent = '';
    try {
      await profile(() => button.focus());
      setOpen(false);
    } catch (error) {
      status.textContent = `无法打开模型设置：${error.message}`;
    } finally {
      settings.disabled = false;
    }
  });
  logout.addEventListener('click', async () => {
    logout.disabled = true;
    status.textContent = '';
    try {
      await api('/auth/logout', {method: 'POST'});
      location.reload();
    } catch (error) {
      status.textContent = `退出登录失败：${error.message}`;
      logout.disabled = false;
    }
  });
}
async function profile(onClose){
 const value=await api('/profile'),dialog=el('dialog');dialog.className='account-card account-settings';
 dialog.append(el('h2','模型与账号'),el('p',session.user.email));const form=el('form');
 const label=el('label','服务商'),provider=el('select');for(const [v,t] of [['openai','OpenAI'],['qwen','Qwen / 阿里云百炼'],['deepseek','DeepSeek'],['compatible','其他兼容接口']]){const o=el('option',t);o.value=v;provider.append(o);}provider.value=value.provider||'openai';label.append(provider);form.append(label);
 const base=input(form,'API Base URL','url');base.value=value.base_url||'https://api.openai.com/v1';base.required=true;
 const protocolLabel=el('label','接口协议'),protocol=el('select');for(const [v,t] of [['responses','Responses API'],['chat_completions','Chat Completions']]){const o=el('option',t);o.value=v;protocol.append(o);}protocol.value=value.protocol||'responses';protocolLabel.append(protocol);form.append(protocolLabel);
 provider.onchange=()=>{base.value={openai:'https://api.openai.com/v1',qwen:'https://dashscope.aliyuncs.com/compatible-mode/v1',deepseek:'https://api.deepseek.com/v1',compatible:''}[provider.value];protocol.value=provider.value==='openai'?'responses':'chat_completions';};
 const model=input(form,'模型名称');model.value=value.model||'';model.required=true;model.placeholder='填写你的账号可用的模型名';
 const key=input(form,'API Key','password');key.autocomplete='off';key.placeholder=value.has_key?'已加密保存；留空保留现有 Key':'填写你自己的 Key';
 const rates=el('details');rates.append(el('summary','可选：费用估算单价（美元 / 百万 token）'));const prices={};
 for(const [id,text] of [['input','输入'],['output','输出'],['cached','缓存读取'],['cache_write','缓存写入']]){const n=input(rates,text,'number');n.min='0';n.step='any';n.value=value.pricing?.[id]??'';prices[id]=n;}form.append(rates);
 form.append(el('p','回答时会将相关文档片段发送到你配置的模型服务。保存配置不会调用模型；Key 加密保存且不回显。未配置单价时费用未知，仅限制调用次数和输出量。'));
 const status=el('p');status.setAttribute('role','status');const save=el('button','保存配置');save.type='submit';form.append(save);
 form.onsubmit=async e=>{e.preventDefault();save.disabled=true;try{
  if(Object.values(prices).some(n=>n.value!=='')&&!Object.values(prices).every(n=>n.value!==''))throw Error('请补齐四项单价，或全部留空。');
  const pricing=Object.values(prices).every(n=>n.value!=='')?Object.fromEntries(Object.entries(prices).map(([id,n])=>[id,Number(n.value)])):null;
  await api('/profile',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider:provider.value,protocol:protocol.value,base_url:base.value,model:model.value,api_key:key.value,pricing})});key.value='';status.textContent='配置已保存。';document.getElementById('chat-model').textContent=model.value;
 }catch(e){status.textContent=e.message;}finally{save.disabled=false;}};
 const close=el('button','关闭');close.type='button';close.onclick=()=>dialog.close();const remove=el('button','移除保存的 API 配置');remove.type='button';remove.onclick=async()=>{await api('/profile',{method:'DELETE'});key.value='';status.textContent='配置已移除。';};
 dialog.addEventListener('close',()=>{dialog.remove();onClose();},{once:true});
 dialog.append(form,status,remove,close);document.body.append(dialog);dialog.showModal();
}
start();
