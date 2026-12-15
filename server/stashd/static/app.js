// A thumbnail that fails to load disappears instead of showing a broken-image icon. (An inline onerror= attribute
// would be blocked by the Content-Security-Policy, and "error" events do not bubble, so listen in the capture phase.)
document.addEventListener("error", (e) => { if (e.target.tagName === "IMG") e.target.remove(); }, true);
const API="/api/v1";
const STAGES=["Queued","Extracting","Downloading","Processing","Done"];
const STAGE_IDX={queued:0,extracting:1,downloading:2,processing:3,done:4};
const ACTIVE=["queued","extracting","downloading","processing"];
const SITE_BY=[["youtube.com|youtu.be","YouTube"],["tiktok.com","TikTok"],["instagram.com","Instagram"],["facebook.com|fb.watch","Facebook"]];
let mode="video",qual="1080p",cur=null,bulk=null,jobs=new Map();
const XL={subs:"Subtitles",description:"Description",thumb:"Thumbnail",meta:"Info file (JSON)"};
const extras=new Set();try{JSON.parse(localStorage.getItem("stashd-extras")||"[]").forEach(x=>XL[x]&&extras.add(x))}catch{}
const xLabel=()=>extras.size?`${extras.size} selected`:"None";
const xNames=l=>(l||[]).filter(x=>XL[x]).map(x=>XL[x].toLowerCase()).join(", ");
function xHtml(){
  return `<div><span class="lbl">Extras</span><details class="xtra"><summary>${xLabel()}</summary><div class="xmenu" title="Saved next to the video: in the saved folder and in a ZIP">${
    Object.entries(XL).map(([k,n])=>`<label><input type="checkbox" data-x="${k}"${extras.has(k)?" checked":""}> ${n}</label>`).join("")}</div></details></div>`}
function syncExtras(){
  try{localStorage.setItem("stashd-extras",JSON.stringify([...extras]))}catch{}
  document.querySelectorAll("[data-x]").forEach(i=>{i.checked=extras.has(i.dataset.x)});
  document.querySelectorAll(".xtra summary").forEach(s=>{s.textContent=xLabel()});
}
const ago=t=>{const s=Math.max(0,Date.now()/1000-t);return s<90?"just now":s<5400?Math.round(s/60)+" min ago":s<129600?Math.round(s/3600)+" h ago":Math.round(s/86400)+" days ago"};
const $=s=>document.querySelector(s);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const q_label=q=>/^\d/.test(q)?q:q.toUpperCase();
const dur=s=>{s=Math.floor(s);const h=Math.floor(s/3600),m=Math.floor(s%3600/60),r=String(s%60).padStart(2,"0");return h?h+":"+String(m).padStart(2,"0")+":"+r:m+":"+r};
const size=b=>b?mb(b):"0 MB";
const spd=b=>b?(b/1e6).toFixed(1)+" MB/s":"–";
const nf=new Intl.NumberFormat(undefined,{notation:"compact",maximumFractionDigits:1});
const fdate=d=>d&&/^\d{8}$/.test(d)?new Date(+d.slice(0,4),+d.slice(4,6)-1,+d.slice(6,8)).toLocaleDateString(undefined,{day:"numeric",month:"short",year:"numeric"}):"";
const pdate=t=>t?new Date(t*1000).toLocaleDateString(undefined,{day:"numeric",month:"short"}):"";
const hue=n=>{let h=0;for(const c of String(n))h=(h*31+c.charCodeAt(0))%360;return h};
const deb=(f,ms)=>{let t;return()=>{clearTimeout(t);t=setTimeout(f,ms)}};
const mb=b=>b==null?"?":b>=1e9?(b/1e9).toFixed(1)+" GB":Math.max(1,Math.round(b/1e6))+" MB";
const days=t=>Math.max(0,Math.ceil((t*1000-Date.now())/864e5));
const urlsIn=t=>[...new Set((t.match(/https?:\/\/[^\s"'<>]+/g)||[]).map(u=>u.replace(/[),.;]+$/,"")))];
function siteOf(u){try{const h=new URL(u).hostname;for(const[p,n]of SITE_BY)if(p.split("|").some(d=>h===d||h.endsWith("."+d)))return n}catch{}return "Other"}
function grow(){const t=$("#url");t.style.height="auto";t.style.height=Math.min(t.scrollHeight,160)+"px"}

async function api(path,opt={}){
  let r;
  try{r=await fetch(API+path,{...opt,headers:{"Content-Type":"application/json",...(opt.headers||{})}})}
  catch{throw {title:"Server unreachable",message:"Could not reach the server. Check that it is running."}}
  if(r.status===204)return null;
  let body=null;try{body=await r.json()}catch{}
  if(!r.ok)throw body?.error||{title:"Request failed",message:typeof body?.detail==="string"?body.detail:"HTTP "+r.status};
  return body;
}
function showErr(e,sel="#err"){$(sel).innerHTML=e?`<p class="err"><strong>${esc(e.title)}.</strong> ${esc(e.message)}</p>`:""}
function busy(b,on,txt){b.disabled=on;b.dataset.t=b.dataset.t||b.textContent;b.textContent=on&&txt!=null?txt:b.dataset.t}

async function check(){
  const text=$("#url").value.trim();if(!text)return;
  const urls=urlsIn(text);showErr(null);
  if(urls.length>1){bulk=urls;cur=null;mode="video";qual="720p";renderBulk();return}
  bulk=null;
  const b=$("#check");busy(b,true,"Checking…");
  try{const url=urls[0]||text;cur={url,...await api("/probe",{method:"POST",body:JSON.stringify({url})})};
    mode="video";qual=cur.video_qualities[0]||"720p";renderPreview()}
  catch(e){cur=null;$("#preview").hidden=true;showErr(e)}
  finally{busy(b,false)}
}
function seg(label,id,items,sel,attr){
  return `<div><span class="lbl" id="${id}">${label}</span><div class="seg" role="group" aria-labelledby="${id}">
    ${items.map(o=>`<button data-${attr}="${o}" aria-pressed="${o===sel}">${/mode$/.test(attr)?o[0].toUpperCase()+o.slice(1):q_label(o)}</button>`).join("")}</div></div>`}
function renderPreview(){
  const pv=$("#preview");pv.hidden=false;pv.className="preview";
  const opts=mode==="video"?cur.video_qualities:cur.audio_qualities;
  if(!opts.includes(qual))qual=opts[0];
  const est=cur.est_bytes?.[qual];
  const th=cur.thumbnail&&/^https:/.test(cur.thumbnail)?`<img class="pth" src="${esc(cur.thumbnail)}" alt="" referrerpolicy="no-referrer">`:"";
  pv.innerHTML=`<div class="pv-head">${th}<div><h3>${esc(cur.title)}</h3><p class="meta">${esc(cur.site_name)}${cur.uploader?" · "+esc(cur.uploader):""}${cur.duration?" · "+dur(cur.duration):""}</p></div></div>
  <div class="opts">${seg("Type","l1",["video","audio"],mode,"mode")}${seg("Quality","l2",opts,qual,"q")}${xHtml()}
    <button class="btn primary" id="go">Download${est?" · about "+mb(est):""}</button></div>`;
}
function renderBulk(){
  const pv=$("#preview");pv.hidden=false;pv.className="preview";
  const opts=mode==="video"?["1080p","720p","480p"]:["mp3","m4a"];
  if(!opts.includes(qual))qual=opts[0];
  const c={};bulk.forEach(u=>{const n=siteOf(u);c[n]=(c[n]||0)+1});
  pv.innerHTML=`<div><h3>${bulk.length} links</h3><p class="meta">${Object.entries(c).map(([n,k])=>esc(n)+" "+k).join(" · ")}. Each one is checked when its turn comes.</p></div>
  <div class="opts">${seg("Type","l1",["video","audio"],mode,"mode")}${seg("Quality","l2",opts,qual,"q")}${xHtml()}
    <button class="btn primary" id="goall">Add all ${bulk.length}</button></div>`;
}
function clearForm(sent){if($("#url").value!==sent)return;  // the user already pasted something new
  $("#url").value="";grow();cur=null;bulk=null;$("#preview").hidden=true;showErr(null)}
async function addJob(){
  const b=$("#go"),sent=$("#url").value;b.disabled=true;
  try{const j=await api("/jobs",{method:"POST",body:JSON.stringify({url:cur.url,kind:mode,quality:qual,extras:[...extras]})});
    jobs.set(j.id,j);render();clearForm(sent)}
  catch(e){showErr(e);b.disabled=false}
}
async function addAll(){
  const b=$("#goall"),sent=$("#url").value;b.disabled=true;
  try{
    const r=await api("/jobs/bulk",{method:"POST",body:JSON.stringify({urls:bulk,kind:mode,quality:qual,extras:[...extras]})});
    r.results.forEach(x=>x.job&&jobs.set(x.job.id,x.job));render();
    const bad=r.results.filter(x=>x.error);
    if(!bad.length){clearForm(sent);return}
    $("#url").value=bad.map(x=>x.url).join("\n");grow();bulk=bad.map(x=>x.url);renderBulk();
    $("#err").innerHTML=`<p class="err"><strong>${bad.length} of ${r.results.length} skipped.</strong> ${esc(bad.slice(0,3).map(x=>x.error.title+" ("+x.url.slice(0,40)+")").join("; "))}${bad.length>3?"…":""}. They are left in the box.</p>`;
  }catch(e){showErr(e);b.disabled=false}
}
async function addChannel(url,btn,errSel){
  if(!url){showErr({title:"One link needed",message:"Paste a single channel, profile or playlist link first."},errSel);return}
  busy(btn,true,"Adding…");showErr(null,errSel);
  try{const d=await api("/channels",{method:"POST",body:JSON.stringify({url})});
    $("#churl").value="";chans=null;location.hash="#channel/"+d.id}
  catch(e){showErr(e,errSel)}finally{busy(btn,false)}
}

function render(){
  const list=[...jobs.values()].sort((a,b)=>b.created_at-a.created_at);
  const act=list.filter(j=>ACTIVE.includes(j.state)).length;
  $("#count").textContent=list.length?`${act} active, ${list.length} total`:"";
  $("#n-queue").textContent=act?String(act):"";
  $("#queue").innerHTML=list.length?list.map(jobHtml).join("")
    :`<li class="empty"><strong>Nothing in the queue.</strong></li>`;
}
function jobHtml(j){
  const failed=j.state==="failed",done=j.state==="done"||j.state==="expired";
  const st=done?4:(STAGE_IDX[j.stage]??0);
  const rail=STAGES.map((_,i)=>{
    const d=i<st||done,isCur=i===st&&!done;
    const w=isCur&&i===2&&!failed?` style="width:${Math.round(j.percent)}%"`:isCur&&!failed?` style="width:50%"`:"";
    return `<i class="${d?"done":""}${isCur?" cur":""}"><b${w}></b></i>`}).join("");
  const names=STAGES.map((s,i)=>`<span class="${i===st?"on":""}">${s}</span>`).join("");
  let stat;
  if(j.state==="done")stat=`<span>Saved · ${mb(j.size_bytes)}${j.kept?" · copy kept":""}</span><span>Deleted in ${days(j.expires_at)} days</span>`;
  else if(j.state==="expired")stat=`<span>File deleted</span>`;
  else if(failed)stat=`<span>Stopped while ${(j.stage||"working").replace("queued","waiting")}</span>`;
  else if(j.state==="cancelled")stat=`<span>Cancelled</span>`;
  else if(j.state==="downloading")stat=`<span>${Math.round(j.percent)}% · ${mb(j.bytes)} of ${mb(j.total)}</span><span>${j.speed_bps?(j.speed_bps/1e6).toFixed(1)+" MB/s":""}</span>`;
  else stat=`<span>${STAGES[STAGE_IDX[j.state]]}…${j.attempt>1?" (attempt "+j.attempt+")":""}</span>`;
  const btns=j.state==="done"?`<a class="btn sm" href="${API}/jobs/${j.id}/file" download>Save file</a>${xNames(j.extras)?`<a class="btn sm" href="${API}/jobs/${j.id}/zip" download>Save all (ZIP)</a>`:""}<button class="btn sm" data-del="${j.id}">Remove</button>`
    :["failed","cancelled","expired"].includes(j.state)?`<button class="btn sm" data-retry="${j.id}">Retry</button><button class="btn sm" data-del="${j.id}">Remove</button>`
    :`<button class="btn sm" data-cancel="${j.id}">Cancel</button>`;
  const e=j.error;
  const th=j.thumb?`<img class="jth" src="${API}/jobs/${j.id}/thumb" alt="" loading="lazy">`:"";
  return `<li class="job ${failed?"failed":""}"><div class="row1"><div class="jl">${th}<div><div class="t">${esc(j.title||"Fetching details…")}</div>
    <div class="s">${esc(j.site_name)} · ${esc(q_label(j.quality))}${xNames(j.extras)?" + "+esc(xNames(j.extras)):""}</div></div></div><div class="acts">${btns}</div></div>
    <div class="rail" aria-hidden="true">${rail}</div><div class="names" aria-hidden="true">${names}</div>
    <div class="stat">${stat}</div>${e?`<div class="fail"><strong>${esc(e.title)}.</strong> ${esc(e.message)}</div>`:""}</li>`;
}

let tab="queue",chId=null,chData=null,chans=null,sel=new Set(),chMode="video",chQual="720p",chSig="",chBusy=false,raf=0;
const TAG={new:["Not downloaded","new"],queued:["Queued","act"],extracting:["Starting…","act"],downloading:["Downloading","act"],processing:["Processing…","act"],done:["Downloaded","ok"],failed:["Failed","bad"],cancelled:["Cancelled","bad"],expired:["File expired","new"]};
const tagOf=v=>{let[t,c]=TAG[v.state]||TAG.new;if(v.state==="downloading")t+=" "+Math.round(v.percent)+"%";if(v.state==="done"&&v.kept)t+=" · saved";return[t,c]};
function avHtml(c,big){
  const l=esc((c.name||"?").replace(/^@/,"").trim().charAt(0).toUpperCase()||"?");
  const img=c.has_avatar?`<img src="${API}/channels/${c.id}/avatar?v=${Math.floor(c.updated_at)}" alt="" loading="lazy">`:"";
  return `<span class="cav${big?" big":""}" style="--h:${hue(c.name)}"><span>${l}</span>${img}</span>`;
}
function route(){
  const h=location.hash.replace(/^#\/?/,""),m=h.match(/^channel\/([0-9a-f]{32})$/);
  if(m){tab="channels";if(chId!==m[1]){chId=m[1];chData=null;sel.clear();$("#vq").value="";$("#chmsg").innerHTML=""}}
  else{tab=h==="channels"?"channels":"queue";chId=null;chData=null}
  for(const t of["queue","channels"]){$("#tab-"+t).setAttribute("aria-selected",String(tab===t));$("#pane-"+t).hidden=tab!==t}
  $("#ch-list").hidden=!!chId;$("#ch-view").hidden=!chId;
  if(tab==="channels")chId?openChannel():loadChannels();
}
async function loadChannels(){
  try{
    const l=await api("/channels");chans=l;
    $("#n-ch").textContent=l.length?String(l.length):"";
    $("#chcount").textContent=l.length?`${l.length} channel${l.length>1?"s":""}`:"";
    $("#cgrid").innerHTML=l.length?l.map(c=>`<button class="cc" data-open="${c.id}">${avHtml(c)}<span class="cn">${esc(c.name)}</span><span class="cm">${esc(c.site_name)} · ${c.video_count} video${c.video_count===1?"":"s"}${c.downloaded?" · "+c.downloaded+" downloaded":""}${c.following?" · following":""}</span></button>`).join("")
      :`<p class="empty"><strong>No channels yet.</strong>Paste a channel link above, or download any video and its channel appears here.</p>`;
  }catch{}
}
async function openChannel(){
  const id=chId;
  try{const d=await api("/channels/"+id);if(id!==chId)return;chData=d;paintChannel()}
  catch(e){if(e.code==="not_found")location.hash="#channels";else msg(e.title+". "+e.message,true)}
}
function paintChannel(){
  const d=chData;if(!d)return;
  $("#chavw").innerHTML=avHtml(d,true);$("#chname").textContent=d.name;
  $("#chrefresh").hidden=!d.can_refresh;$("#chmore").hidden=!d.can_more;
  renderGrid();paintOpts();paintFollow();paintBar();
}
function paintMeta(){const d=chData,n=d.videos.length,k=d.videos.filter(v=>v.state==="done").length;
  $("#chmeta").textContent=`${d.site_name} · ${n} video${n===1?"":"s"} · ${k} downloaded`}
function visible(){
  const q=$("#vq").value.trim().toLowerCase(),idx=new Map(chData.videos.map((v,i)=>[v.id,i]));
  const by={new:(a,b)=>idx.get(a.id)-idx.get(b.id),old:(a,b)=>idx.get(b.id)-idx.get(a.id),
    long:(a,b)=>(b.duration||0)-(a.duration||0),short:(a,b)=>(a.duration||1e9)-(b.duration||1e9),
    views:(a,b)=>(b.views||0)-(a.views||0),todo:(a,b)=>(a.state==="done")-(b.state==="done")||idx.get(a.id)-idx.get(b.id)};
  return chData.videos.filter(v=>!q||(v.title||"").toLowerCase().includes(q)).sort(by[$("#vsort").value]||by.new);
}
function vHtml(v){
  const th=v.thumb?`<img src="${API}/channel-videos/${v.id}/thumb" alt="" loading="lazy">`:"";
  const meta=[fdate(v.upload_date),v.views!=null?nf.format(v.views)+" views":"",v.state==="done"&&v.size_bytes?mb(v.size_bytes):""].filter(Boolean).join(" · ");
  const on=sel.has(v.id);
  return `<label class="vc${on?" sel":""}" data-vid="${v.id}"><span class="vt">${th}<input type="checkbox" class="vck" data-vid="${v.id}"${on?" checked":""} aria-label="Select ${esc(v.title||"video")}">${v.duration?`<span class="vd">${dur(v.duration)}</span>`:""}<span class="vbar" hidden><b></b></span></span>
    <span class="vb"><span class="vtt">${esc(v.title||"Untitled")}</span><span class="vm">${esc(meta)}</span><span class="vtag" data-st></span></span></label>`;
}
function renderGrid(){
  const l=visible();chSig=l.map(v=>v.id+(v.thumb?"t":"")).join();
  $("#vgrid").innerHTML=l.length?l.map(vHtml).join(""):`<p class="empty">${chData.videos.length?"No videos match your search.":"This channel has no videos yet."}</p>`;
  $("#vcount").textContent=chData.videos.length?`Showing ${l.length} of ${chData.videos.length}`:"";
  patchGrid();
}
function patchGrid(){
  const by=new Map(chData.videos.map(v=>[v.id,v]));
  $("#vgrid").querySelectorAll(".vc").forEach(el=>{
    const v=by.get(el.dataset.vid);if(!v)return;
    const[t,c]=tagOf(v),tag=el.querySelector("[data-st]");tag.textContent=t;tag.className="vtag "+c;
    const act=["queued","extracting","downloading","processing"].includes(v.state),bar=el.querySelector(".vbar");
    bar.hidden=!act;bar.firstElementChild.style.width=(v.state==="downloading"?Math.round(v.percent):v.state==="queued"?0:100)+"%";
  });
  paintMeta();
}
function paintOpts(){
  const opts=chMode==="video"?["1080p","720p","480p"]:["mp3","m4a"];
  if(!opts.includes(chQual))chQual=opts[0];
  $("#abopts").innerHTML=seg("Type","cl1",["video","audio"],chMode,"cmode")+seg("Quality","cl2",opts,chQual,"cq")+xHtml();
}
function paintBar(){
  const n=sel.size,total=chData?chData.videos.length:0;
  $("#asel").textContent=n?`${n} selected`:"None selected";
  $("#bt-dl").textContent=n?`Download ${n} selected`:"Download selected";
  $("#bt-dl").disabled=$("#bt-save").disabled=$("#bt-rm").disabled=chBusy||!n;
  $("#bt-all").disabled=chBusy||!total;
  $("#bt-zip").disabled=chBusy||!chData||!chData.videos.some(v=>v.state==="done");
  $("#bt-zip").textContent=n?`ZIP of ${n} selected`:"ZIP of all downloaded";
}
function msg(t,bad){$("#chmsg").innerHTML=t?`<p class="${bad?"err":"okmsg"}">${esc(t)}</p>`:""}
const plural=(n,w)=>n+" "+w+(n===1?"":"s");
async function pick(all,save){
  if(chBusy||!chData)return;
  const count=all?chData.videos.length:sel.size;if(!count)return;
  if(all&&count>25&&!confirm(`Add all ${count} videos to the download queue?`))return;
  chBusy=true;paintBar();msg("");
  try{
    const r=await api(`/channels/${chId}/download`,{method:"POST",body:JSON.stringify({video_ids:all?null:[...sel],kind:chMode,quality:chQual,save,extras:[...extras]})});
    const p=[];
    if(r.queued)p.push("Queued "+plural(r.queued,"video"));
    if(r.existing)p.push(plural(r.existing,"video")+" already queued or downloaded");
    if(r.failed)p.push(plural(r.failed,"video")+" could not be added"+(r.error?" ("+r.error.title+")":""));
    if(r.queued&&r.saved&&r.saved_to)p.push("Copies are kept in "+r.saved_to);
    msg(p.join(". ")+".",!!r.failed&&!r.queued);
    if(!all){sel.clear();renderGrid()}
  }catch(e){msg(e.title+". "+e.message,true)}
  finally{chBusy=false;paintBar()}
}
async function removeSel(){
  if(chBusy||!chData)return;
  const have=chData.videos.filter(v=>sel.has(v.id)&&v.state!=="new").length;
  if(!have){msg("Nothing to remove. None of the selected videos has been downloaded or queued.",true);return}
  if(!confirm(`Remove ${plural(have,"download")}? The files are deleted from the server. The videos stay in this list.`))return;
  chBusy=true;paintBar();
  try{const r=await api(`/channels/${chId}/remove`,{method:"POST",body:JSON.stringify({video_ids:[...sel]})});
    msg(`Removed ${plural(r.removed,"download")}.`);sel.clear();renderGrid()}
  catch(e){msg(e.title+". "+e.message,true)}
  finally{chBusy=false;paintBar()}
}
function paintFollow(){
  const d=chData,f=d&&d.follow,el=$("#follow");
  if(!f||!d.can_refresh){el.hidden=true;return}
  el.hidden=false;
  const m=f.interval_min,every=m%60===0&&m>=60?plural(m/60,"hour"):plural(m,"minute");
  const opt=`${f.kind==="video"?"Video":"Audio"} ${q_label(f.quality)}${xNames(f.extras)?" + "+xNames(f.extras):""}${f.save?", saved copy":""}`;
  const fo=f.on?"":" disabled";
  el.innerHTML=`<label><input type="checkbox" id="fo-on"${f.on?" checked":""}> <strong>Follow this channel</strong> <span class="meta">${m>0?"Checks for new videos every "+every+".":"Automatic checking is off on this server. Refresh still works."}</span></label>
    <label><input type="checkbox" id="fo-dl"${f.auto_download?" checked":""}${fo}> Download new videos automatically <span class="meta">Only videos that appear after you turn this on.</span></label>
    <label><input type="checkbox" id="fo-save"${f.save?" checked":""}${fo}> Keep a saved copy of automatic downloads</label>
    <p class="meta">${f.auto_download?"Automatic downloads use: "+esc(opt)+". ":""}${f.last_checked?"Last checked "+ago(f.last_checked)+". ":""}${f.last_error?"Last check failed: "+esc(f.last_error)+". ":""}${f.on&&f.auto_download?'<button class="btn sm" id="fo-use" type="button">Use the options below</button>':""}</p>`;
}
async function saveFollow(useCurrent){
  if(!chData||chBusy)return;
  const f=chData.follow,on=$("#fo-on").checked,dl=on&&$("#fo-dl").checked,keep=!useCurrent&&f.auto_download&&dl;
  chBusy=true;paintBar();
  try{
    chData=await api(`/channels/${chId}/follow`,{method:"POST",body:JSON.stringify({follow:on,auto_download:dl,save:$("#fo-save").checked,
      kind:keep?f.kind:chMode,quality:keep?f.quality:chQual,extras:keep?f.extras:[...extras]})});
    msg(!on?"No longer following this channel.":dl?"New videos will be downloaded automatically.":"Following. New videos will be listed here.");
  }catch(e){msg(e.title+". "+e.message,true)}
  finally{chBusy=false;paintFollow();paintBar()}
}
async function zipDl(){
  if(chBusy||!chData)return;
  chBusy=true;paintBar();msg("");
  try{
    const r=await api(`/channels/${chId}/zip`,{method:"POST",body:JSON.stringify({video_ids:sel.size?[...sel]:null})});
    msg(`Your browser is downloading a ZIP of ${plural(r.videos,"video")} (${plural(r.files,"file")}).`);
    const a=document.createElement("a");a.href=r.url;a.download="";document.body.appendChild(a);a.click();a.remove();
  }catch(e){msg(e.title+". "+e.message,true)}
  finally{chBusy=false;paintBar()}
}
async function refreshRemote(more,btn){
  busy(btn,true,more?"Loading…":"Checking…");msg("");
  try{const before=chData.videos.length;chData=await api(`/channels/${chId}/refresh`,{method:"POST",body:JSON.stringify({more})});
    paintChannel();const add=chData.videos.length-before;
    msg(add>0?`Found ${plural(add,"new video")}.`:(more?"That is every video the channel lists.":"No new videos."))}
  catch(e){msg(e.title+". "+e.message,true)}
  finally{busy(btn,false)}
}
async function reloadChannel(){
  const id=chId;if(!id)return;
  try{
    const d=await api("/channels/"+id);if(id!==chId)return;chData=d;
    for(const x of[...sel])if(!d.videos.some(v=>v.id===x))sel.delete(x);
    $("#chavw").innerHTML=avHtml(d,true);$("#chrefresh").hidden=!d.can_refresh;$("#chmore").hidden=!d.can_more;paintFollow();
    visible().map(v=>v.id+(v.thumb?"t":"")).join()!==chSig?renderGrid():patchGrid();paintBar();
  }catch(e){if(e.code==="not_found"&&chId===id)location.hash="#channels"}
}
const reloadChannelSoon=deb(reloadChannel,400),loadChannelsSoon=deb(()=>loadChannels(),700),loadSideSoon=deb(()=>loadSide(),1500);
function schedPatch(){if(raf)return;raf=requestAnimationFrame(()=>{raf=0;if(chData)patchGrid()})}
function applyJob(j){
  if(!chData)return;let hit=false;
  for(const v of chData.videos)if(v.url===j.url){hit=true;Object.assign(v,{state:j.state,stage:j.stage,percent:j.percent,job_id:j.id,size_bytes:j.size_bytes,kind:j.kind,quality:j.quality,kept:j.kept})}
  if(hit)schedPatch();
}
function applyRemoved(id){
  if(!chData)return;let hit=false;
  for(const v of chData.videos)if(v.job_id===id){hit=true;Object.assign(v,{state:"new",stage:null,percent:0,job_id:null,size_bytes:null,kept:false})}
  if(hit)schedPatch();
}

async function loadSide(){
  try{
    const [p,s]=await Promise.all([api("/platforms/health"),api("/system")]);
    $("#plat").innerHTML=p.map(x=>{const st=x.stats||{};
      const line=st.done?`<small>${st.done} downloaded · ${size(st.bytes)} · peak ${spd(st.peak_bps)}</small>`:"";
      return `<li><div>${esc(x.name)}<small>${esc(x.detail)}</small>${line}</div><span class="badge ${x.status}">${esc(x.label)}</span></li>`}).join("");
    if(s.allow_any_site)$("#url").placeholder="Paste a link, or several links (one per line)";
    const t=s.totals||{};
    $("#sys").innerHTML=`<dt>Download workers</dt><dd>${s.workers.busy} of ${s.workers.total} busy</dd>
      <dt>Extractor</dt><dd>${esc(s.engine.name)} ${esc(s.engine.version)}</dd>
      <dt>Files deleted after</dt><dd>${s.retention_days} days</dd>
      <dt>Storage used</dt><dd>${mb(s.storage.used_bytes)} of ${mb(s.storage.total_bytes)}</dd>
      <dt>Total downloads</dt><dd>${t.done||0}</dd>
      <dt>Total downloaded</dt><dd>${size(t.bytes)}</dd>
      <dt>Peak speed</dt><dd>${spd(t.peak_bps)}${t.peak_at?" · "+pdate(t.peak_at):""}</dd>
      <dt>Failed</dt><dd>${t.failed||0}</dd>`;
  }catch{}
}
async function loadJobs(){try{const l=await api("/jobs");jobs=new Map(l.map(j=>[j.id,j]));render()}catch{}}
function connect(){
  const es=new EventSource(API+"/events");
  es.addEventListener("job",e=>{const j=JSON.parse(e.data);jobs.set(j.id,j);render();applyJob(j);
    if(j.state==="done"||j.state==="failed"){loadSideSoon();if(j.state==="done")loadChannelsSoon()}});
  es.addEventListener("removed",e=>{const id=JSON.parse(e.data).id;jobs.delete(id);render();applyRemoved(id);loadChannelsSoon()});
  es.addEventListener("channel",e=>{const d=JSON.parse(e.data);if(chId&&d.id===chId)reloadChannelSoon();else{chans=null;loadChannelsSoon()}});
  es.onopen=()=>{loadJobs();loadChannels();if(chId)reloadChannel()};  // refetch after every (re)connect so nothing is missed
}

$("#check").onclick=check;
$("#expand").onclick=()=>{const u=urlsIn($("#url").value);addChannel(u.length===1?u[0]:"",$("#expand"),"#err")};
$("#chadd").onclick=()=>addChannel(urlsIn($("#churl").value)[0]||$("#churl").value.trim(),$("#chadd"),"#cherr");
$("#churl").addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();$("#chadd").click()}});
$("#chback").onclick=()=>{location.hash="#channels"};
$("#chrefresh").onclick=e=>refreshRemote(false,e.currentTarget);
$("#chmore").onclick=e=>refreshRemote(true,e.currentTarget);
$("#chdel").onclick=async()=>{
  if(!chData||!confirm(`Remove "${chData.name}" from your library? Downloaded files are not deleted.`))return;
  try{await api("/channels/"+chId,{method:"DELETE"});chans=null;location.hash="#channels"}catch(e){msg(e.title+". "+e.message,true)}
};
$("#vq").addEventListener("input",()=>chData&&renderGrid());
$("#vsort").addEventListener("change",()=>chData&&renderGrid());
$("#vall").onclick=()=>{if(!chData)return;visible().forEach(v=>sel.add(v.id));renderGrid();paintBar()};
$("#vnone").onclick=()=>{sel.clear();if(chData)renderGrid();paintBar()};
document.addEventListener("change",e=>{
  const x=e.target.closest&&e.target.closest("[data-x]");
  if(x){x.checked?extras.add(x.dataset.x):extras.delete(x.dataset.x);syncExtras();return}
  if(e.target.id==="fo-on"||e.target.id==="fo-dl"||e.target.id==="fo-save"){saveFollow(false);return}
  const k=e.target.closest&&e.target.closest(".vck");if(!k)return;
  k.checked?sel.add(k.dataset.vid):sel.delete(k.dataset.vid);
  k.closest(".vc").classList.toggle("sel",k.checked);paintBar();
});
document.addEventListener("click",e=>document.querySelectorAll("details.xtra[open]").forEach(d=>{if(!d.contains(e.target))d.open=false}));
window.addEventListener("hashchange",route);
$("#url").addEventListener("input",grow);
$("#url").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey){e.preventDefault();check()}});
document.addEventListener("click",async e=>{
  const b=e.target.closest("button");if(!b)return;const d=b.dataset;
  try{
    if(d.tab)location.hash=d.tab==="channels"?"#channels":"#queue";
    else if(d.open)location.hash="#channel/"+d.open;
    else if(d.cmode){chMode=d.cmode;chQual=d.cmode==="video"?"720p":"mp3";paintOpts()}
    else if(d.cq){chQual=d.cq;paintOpts()}
    else if(d.themeSet)setTheme(d.themeSet);
    else if(b.id==="bt-dl")await pick(false,false);
    else if(b.id==="bt-all")await pick(true,false);
    else if(b.id==="bt-save")await pick(false,true);
    else if(b.id==="bt-rm")await removeSel();
    else if(b.id==="bt-zip")await zipDl();
    else if(b.id==="fo-use")await saveFollow(true);
    else if(b.id==="resetstats"){if(confirm("Reset the download totals and peak speed? Platform health is not affected.")){await api("/stats/reset",{method:"POST"});await loadSide()}}
    else if(d.mode){mode=d.mode;if(bulk){qual=mode==="video"?"720p":"mp3";renderBulk()}else{qual=mode==="video"?cur.video_qualities[0]:cur.audio_qualities[0];renderPreview()}}
    else if(d.q){qual=d.q;bulk?renderBulk():renderPreview()}
    else if(b.id==="go")await addJob();
    else if(b.id==="goall")await addAll();
    else if(d.del)await api("/jobs/"+d.del,{method:"DELETE"});
    else if(d.cancel)await api("/jobs/"+d.cancel+"/cancel",{method:"POST"});
    else if(d.retry)jobs.set(d.retry,await api("/jobs/"+d.retry+"/retry",{method:"POST"})),render();
  }catch(err){showErr(err)}
});
$("#host").textContent=location.host;
const THEMES=["light","system","dark"];
let theme="system";try{const t=localStorage.getItem("stashd-theme");if(t==="light"||t==="dark")theme=t}catch{}
function applyTheme(){  // "system" sets no data-theme, so the CSS follows the device setting and changes with it
  const r=document.documentElement;
  if(theme==="system")delete r.dataset.theme;else r.dataset.theme=theme;
  document.querySelectorAll("[data-theme-set]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.themeSet===theme)));
}
function setTheme(t){if(!THEMES.includes(t))return;theme=t;try{if(t==="system")localStorage.removeItem("stashd-theme");else localStorage.setItem("stashd-theme",t)}catch{}applyTheme()}
applyTheme();
render();loadJobs();loadChannels();loadSide();connect();route();setInterval(loadSide,30000);
setInterval(render,60000);
