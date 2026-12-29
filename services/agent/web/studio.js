"use strict";
const $ = id => document.getElementById(id);
const examples = [
  ["牛顿第二定律","合外力等于质量乘以加速度。","该表达式适用于质量恒定的物体，并要求在惯性参考系中使用。","加速度的方向与合外力方向相同。"],
  ["二分查找","每次比较中间元素，缩小搜索区间。","使用二分查找前，待查的序列必须有序。","当目标值大于升序数组的中间元素时，继续搜索右半区间。"],
  ["事务的原子性","一组操作要作为整体执行。","事务的原子性要求所有操作全部完成或全部撤销。","转账时，如果转入操作失败，转出操作也需要回滚。"]
];
const materials = [
  ["note","我的笔记","第 1 页"],["pdf","课堂讲义","第 2 页"],["caption","课堂字幕","00:35"]
];
const modes = {ask:"开始提问",compare:"开始查漏",cards:"生成卡片"};
const labels = {quantity_rule:"核对数量关系",order_rule:"核对顺序规则",no_new_evidence:"重查未补充依据",single_example_value:"核对例题数值",card_topic_match:"匹配制卡主题",search:"检索",read:"读取原文",rrf:"融合检索",pgvector:"向量检索",recall_evidence:"沿用相关证据",scope_filter:"筛选范围",plan_use:"选择来源",plan_search:"重查",plan_clarify:"追问",select_evidence:"选取证据",model:"模型处理",source_rerank:"校正来源",verified_quote:"核实摘录",source_fallback:"回退原文",validate_sources:"检查引用",clarify:"请求补充",insufficient_evidence:"证据不足",lexical_fallback:"关键词检索"};
let mode="compare",code="",active=null,card=null;
const docs=[];
function el(tag,text,cls){
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  if(cls)node.className=cls;
  return node;
}
function refresh(){
  const n=docs.filter(d=>d.use.checked).length;
  $("count").textContent="已选 "+n+" 份";
  $("chars").textContent=docs.reduce((a,d)=>a+(d.use.checked?d.text.value.length:0),0)+" 字";
}
function clear(){
  if(active)active.abort();
  active=null;card=null;
  $("empty").hidden=false;$("out").hidden=true;
  $("timing").textContent=$("status").textContent="";
  $("answer").textContent=$("trace").textContent="";
  $("result-title").textContent="学习结果";$("sourcesUsed").textContent="";
  $("refs").replaceChildren();$("save").hidden=true;
  $("go").textContent=modes[mode]+"  ↗";
  docs.forEach(d=>d.panel.classList.remove("marked"));
}
function questions(){
  const t=examples[$("example").selectedIndex][0];
  return {ask:t+"有哪些要点？",compare:"对照讲义和字幕，我的"+t+"笔记漏了什么？",cards:"根据讲义，为"+t+"做一张复习卡。"};
}
function changeMode(next,reset=false){
  const suggested=Object.values(questions()).includes($("query").value);
  mode=next;clear();
  for(const b of document.querySelectorAll("[data-mode]"))b.setAttribute("aria-pressed",String(b.dataset.mode===mode));
  if(reset||suggested||!$("query").value.trim())$("query").value=questions()[mode];
  $("engine").textContent=(code&&mode==="cards")?"生成后暂存草稿，确认后入库":$("engine").dataset.defaultText||"仅使用本机摘录";
  $("empty").querySelector("strong").textContent={ask:"从资料里查一个知识点",compare:"选好材料后，试着找找漏记的条件",cards:"把课堂重点整理成复习卡"}[mode];
}
materials.forEach(([kind,name,page],i)=>{
  const panel=el("div",undefined,"source s"+i),head=el("div",undefined,"sourceHead"),label=el("label"),use=el("input"),text=el("textarea");
  use.type="checkbox";text.rows=3;text.maxLength=1600;text.setAttribute("aria-label",name+"原文");
  label.append(use,el("span","0"+(i+1),"badge"),name);
  head.append(label,el("small",page));panel.append(head,text);$("docs").append(panel);
  use.onchange=()=>{text.disabled=!use.checked;refresh();clear();};
  text.oninput=()=>{refresh();clear();};
  docs.push({kind,name,page,panel,use,text,id:"s"+i});
});
function sample(){
  const [t,n,p,c]=examples[$("example").selectedIndex];
  docs.forEach((d,i)=>{
    d.text.disabled=false;d.use.checked=true;
    d.text.value=t+"："+[n,p,c][i];
  });
  refresh(); changeMode(mode,true);
}
$("example").onchange=sample;$("reset").onclick=sample;
$("query").oninput=clear;
for(const b of document.querySelectorAll("[data-mode]"))b.onclick=()=>changeMode(b.dataset.mode);
async function request(path,body,signal,access=code){
  const headers={};
  if(access)headers.Authorization="Bearer "+access;
  if(body)headers["Content-Type"]="application/json";
  const r=await fetch(path,{method:body?"POST":"GET",body:body?JSON.stringify(body):undefined,headers,signal,cache:"no-store",redirect:"error"});
  if(!r.ok)throw Error(({401:"访问码无效，请重新连接。",404:"草稿已失效，请重新生成。",413:"内容太长，请精简资料。",422:"请检查输入内容和材料。",409:"资料或草稿已更新，请重新生成。"})[r.status]||"暂时无法完成，请检查本机服务。");
  return r.json();
}
function display(r){
  $("out").hidden=false;$("empty").hidden=true;
  $("timing").textContent=(r.policy==="model"?"模型模式":"本机摘录")+" · "+r.duration_ms+" ms";
  $("answer").textContent=r.answer;
  const names=ids=>ids.map(id=>docs.find(x=>x.id===id)?.name).filter(Boolean).join("、")||"无";
  $("sourcesUsed").textContent="首轮检索　"+names(r.first_retrieval||[])+"\n最终引用　"+names(r.citations);
  $("result-title").textContent=({needs_input:"请补充资料",stopped:"本次未完成",draft:"复习卡草稿"})[r.status]||"学习结果";
  $("trace").textContent=r.steps.map(s=>(labels[s.tool]||s.tool)+(s.hits?" ("+s.hits+")":"")+(s.elapsed_ms?" · "+s.elapsed_ms+"ms":"")).join(" → ");
  for(const id of r.citations){
    const d=docs.find(x=>x.id===id);if(!d)continue;
    const b=el("button",d.name+" · "+d.page);
    b.onclick=()=>{docs.forEach(o=>o.panel.classList.toggle("marked",d===o));d.text.focus();d.panel.scrollIntoView({block:"center",behavior:"smooth"});};
    $("refs").append(b);
  }
  if(r.status==="draft"&&code){card=r;$("save").hidden=false;}
  if(window.innerWidth<=800)$("result-title").scrollIntoView({block:"center",behavior:"smooth"});
}
$("go").onclick=async()=>{
  if(active){clear();$("status").textContent="已停止等待结果。";return;}
  clear();
  const sources=docs.filter(d=>d.use.checked&&d.text.value.trim()).map(d=>({id:d.id,kind:d.kind,page:d.page,text:d.text.value,...(d.kind==="caption"?{seconds:35}:{})}));
  const query=$("query").value.trim();
  if(!sources.length||!query){$("status").textContent="请填写问题并选择至少一份非空资料。";return;}
  if(mode==="compare"&&(!sources.some(s=>s.kind==="note")||!sources.some(s=>s.kind!=="note"))){$("status").textContent="查漏需要选中笔记及至少一份讲义或字幕。";return;}
  const ctl=new AbortController();active=ctl;
  $("go").textContent="停止等待";$("empty").hidden=true;$("timing").textContent="正在查阅所选资料…";
  try{
    const path=code?"/v1/runs"+(mode==="cards"?"?keep_draft=true":""):"/demo/run";
    const r=await request(path,{query,mode,sources},ctl.signal);
    if(active===ctl)display(r);
  }catch(e){if(active===ctl){$("timing").textContent="";$("status").textContent=e.message;}}
  finally{if(active===ctl){active=null;$("go").textContent=modes[mode]+"  ↗";}}
};
$("copy").onclick=async()=>{
  try{await navigator.clipboard.writeText($("answer").textContent);$("status").textContent="已复制";}catch{$("status").textContent="请选中结果后手动复制。";}
};
$("save").onclick=async()=>{
  const current=card;if(!current)return;
  $("save").disabled=true;
  try{
    await request("/v1/cards/"+current.run_id+"/approve",{version:current.version,confirm:true});
    if(current===card){$("save").hidden=true;$("status").textContent="已保存至个人服务。";}
  }catch(e){if(current===card)$("status").textContent=e.message;}
  finally{$("save").disabled=false;}
};
function session(token,policy){
  clear();code=token;$("connect").classList.toggle("connected",!!code);
  $("conn").textContent=code?"已连接个人服务":"体验模式";
  $("engine").textContent=code?(policy==="model"?"模型模式 · 仅发送已选资料":"个人服务 · 摘录"):"仅使用本机摘录";
  $("engine").dataset.defaultText=$("engine").textContent;
  changeMode(mode);
  $("settings").close();
}
$("connect").onclick=()=>{$("loginMessage").textContent="";$("settings").showModal();};
$("settings").onclose=()=>{$("code").value="";};
$("close").onclick=()=>$("settings").close();
$("logout").onclick=()=>session("");
$("login").onclick=async()=>{
  const t=$("code").value.trim();if(!t){$("loginMessage").textContent="请填写访问码。";return;}
  $("login").disabled=true;
  try{
    await request("/v1/preferences",null,null,t);
    const health=await request("/health",null,null,"");
    if($("settings").open&&$("code").value.trim()===t)session(t,health.policy);
  }catch(e){$("loginMessage").textContent=e.message;}
  finally{$("login").disabled=false;}
};
sample();
