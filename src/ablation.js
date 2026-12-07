import {marked} from 'marked';
import DOMPurify from 'dompurify';
import './comparison.css';

const API=import.meta.env.VITE_API_BASE||'http://127.0.0.1:5002/api';
const arms=[['legacy','V1 旧索引 + 相同新流程'],['compact','V2 增强索引 + 相同新流程']];
const money=n=>typeof n==='number'?'$'+n.toFixed(4):'未知';
const num=n=>typeof n==='number'?n.toLocaleString('zh-CN'):'未知';
const e=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
let report,selected,last='',signature='';
function md(text){const n=e('div','answer');n.innerHTML=DOMPurify.sanitize(marked.parse(text||'尚未生成答案'));return n;}
function metrics(side){const box=e('div','metrics'),u=side?.usage||{};
 for(const [label,value] of [['总 token',num(u.total_tokens)],['模型调用',num(u.api_requests)],['估算费用',money(u.estimated_cost_usd)],['去缓存优惠费用',money(side?.normalized_uncached_usd)],['耗时',side?.elapsed_s==null?'待完成':num(side.elapsed_s)+'秒'],['原文读取',side?.source?`${num(side.source.chapters)}章 / ${num(side.source.paragraphs)}段`:'待完成']]){const cell=e('div');cell.append(e('span','metric-label',label),e('strong','',value));box.append(cell);}
 const detail=e('details','usage-details');detail.append(e('summary','','输入、输出与费用明细'),e('p','',`输入 ${num(u.input_tokens)} · 输出 ${num(u.output_tokens)}（含推理 ${num(u.reasoning_tokens)}）· 缓存读 ${num(u.cached_input_tokens)} · 缓存写 ${num(u.cache_write_input_tokens)} token`));
 if(side)detail.append(e('p','',`已知费用及未决预留合计 ${money(side.cost_and_reservations_usd)}${u.usage_complete===false?'；存在未回传用量的请求':''}`));box.append(detail);return box;}
function detail(row){const main=document.getElementById('case-detail');main.replaceChildren(e('div','case-label',row.label),e('h2','question',row.question),e('p','provenance',`原稿顺序 ${row.scope.start}–${row.scope.end}；本题先运行 ${row.order[0]==='legacy'?'V1 旧索引':'V2 增强索引'}。`));
 const grid=e('div','answer-grid');for(const [key,title] of arms){const side=row[key],panel=e('article','answer-panel '+(key==='compact'?'v2':'v1')),head=e('div','panel-head');
  const status={answered:'已交付',partial:'已交付 · 有未决项',budget_exhausted:'预算中止',clarification:'需澄清'}[side?.harness?.outcome]||{running:'正在运行',failed:'失败'}[side?.status]||'待运行';
  head.append(e('h3','',title),e('span','tag',status));panel.append(head,e('p','model','gpt-6.1-sol · medium'),metrics(side),md(side?.response||side?.error));
  if(side?.coverage)panel.append(e('p','coverage',side.coverage));
  if(side?.harness?.steps?.length){const d=e('details','sources');d.append(e('summary','',`执行过程 · ${side.harness.steps.length}步`));for(const s of side.harness.steps)d.append(e('p','',`${s.tool} · ${s.label||s.id}${s.cache_hit?' · 本题内工具缓存':''}`));panel.append(d);}
  if(side?.audit){const d=e('details','sources');d.append(e('summary','','模型调用与上下文审计'));
   d.append(e('p','',`保存原文 ${side.audit.stored_passages}段；最后一轮可见 ${side.audit.final_visible_passages}段${side.audit.budget_final_delivery?'，使用预算收尾包':''}。`));
   for(const [i,r] of side.audit.requests.entries()){d.append(e('h4','',`第 ${i+1} 轮 · ${r.action||'输出未形成有效决策'} · ${num(r.usage_delta.total_tokens)} token · ${money(r.usage_delta.known_cost_usd)}`));for(const c of r.calls)d.append(e('p','',`${c.tool} ${JSON.stringify(c.arguments)}`));}
   for(const value of Object.values(side.audit.errors))d.append(e('p','',`过程异常：${value.error}`));panel.append(d);}
  grid.append(panel);}main.append(grid);
 const review=e('section','review');review.append(e('h3','','按原文逐项核对'));
 if(row.review?.summary)review.append(e('p','',row.review.summary));
 const table=e('table'),head=e('tr');for(const label of ['核对项','V1 旧索引','V2 增强索引','审阅说明'])head.append(e('th','',label));table.append(head);
 const grade=v=>v==null?'未审阅':v?'通过':'未通过';
 for(const item of row.review?.items||[]){const tr=e('tr');for(const text of [item.criterion,grade(item.legacy_pass),grade(item.compact_pass),item.note||''])tr.append(e('td','',text));table.append(tr);}const wrap=e('div','review-table');wrap.append(table);review.append(wrap);
 for(const finding of row.review?.extra_findings||[])review.append(e('p','',finding));
 if(row.review?.sources?.length){const d=e('details','sources');d.append(e('summary','','审阅依据原文'));for(const s of row.review.sources)d.append(e('h4','',`${s.ref} · ${s.title}`),e('blockquote','',s.text));review.append(d);}main.append(review);}
function render(){const totals=document.getElementById('totals');totals.replaceChildren();
 for(const [arm,title] of arms){const sides=report.cases.map(r=>r[arm]).filter(Boolean),u=sides.reduce((s,r)=>s+(r.usage?.known_cost_usd||0),0),token=sides.reduce((s,r)=>s+(r.usage?.total_tokens||0),0),card=e('div','total-card');
  const score=report.source_review?.[arm];card.append(e('span','metric-label',title),e('strong','',money(u)),e('small','',`${sides.filter(s=>s.status==='completed').length} / 5题 · ${num(token)} token${score!=null?' · 要点 '+score+'/'+report.source_review.total:''}`));totals.append(card);}
 const status=report.status==='awaiting_source_review'?'十个答案已生成，等待原文审阅':report.status==='completed'?'对照完成':report.status==='running'?`正在回答：${report.cases.find(r=>r.id===report.active?.case)?.label||''} · ${report.active?.arm==='legacy'?'V1 旧索引':'V2 增强索引'}`:report.status;
 document.getElementById('status').textContent=status;
 const notes=document.getElementById('validation-notes');document.getElementById('conclusion')?.remove();if(report.conclusion){const p=e('p','provenance',report.conclusion);p.id='conclusion';notes.append(p);}
 selected??=report.cases[0]?.id;const list=document.getElementById('case-list');list.replaceChildren();for(const row of report.cases){const button=e('button',selected===row.id?'selected':'',row.label);button.type='button';button.setAttribute('aria-pressed',String(selected===row.id));button.onclick=()=>{selected=row.id;render();};list.append(button);}
 const row=report.cases.find(r=>r.id===selected),next=JSON.stringify(row);if(row&&next!==signature){signature=next;detail(row);}}
async function refresh(){try{const r=await fetch(API+'/index-ablation');if(!r.ok)throw Error(r.status);const next=await r.json(),stable=JSON.stringify({...next,updated_at:null});if(stable===last)return;last=stable;report=next;render();}catch{document.getElementById('status').textContent='无法读取对照进度，请检查本地 V2 服务。';}}
refresh();setInterval(()=>{if(!document.hidden)refresh();},10000);
