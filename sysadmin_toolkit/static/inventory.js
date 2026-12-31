"use strict";
const $ = id => document.getElementById(id);
const csrf = document.querySelector('meta[name="csrf-token"]').content;
let assets = [], photo = null, bitmap = null, detections = [], editId = null, generation = 0, analyzing = false;
const labels = {computer:"Computer",laptop:"Laptop",display_candidate:"Display candidate",monitor:"Monitor",printer:"Printer","thin-client":"Thin client",server:"Server",network:"Network equipment",cell_phone:"Mobile phone",keyboard:"Keyboard",mouse:"Mouse",other:"Other"};
const label = k => labels[k] || k;
function node(tag, value, cls) { const el=document.createElement(tag); if(value!==undefined)el.textContent=value; if(cls)el.className=cls; return el; }
function status(id, message="", error=false) { const el=$(id); el.textContent=message; el.classList.toggle("error",error); }
async function api(path, options={}) {
  const headers=new Headers(options.headers||{});
  if(options.method && options.method!=="GET")headers.set("X-CSRF-Token",csrf);
  const response=await fetch(path,{...options,headers});
  const data=await response.json().catch(()=>({error:"Unexpected server response"}));
  if(!response.ok)throw new Error(data.error||"Request failed");
  return data;
}
function jsonOptions(method,data){return {method,headers:{"Content-Type":"application/json"},body:JSON.stringify(data)};}
function renderRegistry(){
  $("total-count").textContent=assets.length;
  $("type-count").textContent=new Set(assets.map(a=>a.kind)).size;
  $("location-count").textContent=new Set(assets.map(a=>a.location.trim().toLowerCase()).filter(Boolean)).size;
  const term=$("search").value.toLowerCase().trim(), kind=$("kind-filter").value;
  const visible=assets.filter(a=>(!kind||a.kind===kind)&&Object.values(a).some(v=>String(v).toLowerCase().includes(term)));
  $("filtered-count").textContent=visible.length+" shown";
  const body=$("registry-body");body.replaceChildren();
  if(!visible.length){const tr=node("tr"),td=node("td",assets.length?"No records match your filters.":"No confirmed equipment yet. Add equipment or analyze a photo.","empty-table");td.colSpan=15;tr.append(td);body.append(tr);}
  for(const a of visible){
    const tr=node("tr");
    for(const v of [a.asset_id,label(a.kind),a.name,a.location,a.address,a.serial_number,a.manufacturer,a.model,a.description,a.mac_addresses,a.property_category,a.quantity,a.usage,a.condition])tr.append(node("td",v||"—"));
    const td=node("td"),button=node("button","Edit","text-button");button.type="button";button.addEventListener("click",()=>openAsset(a,true));if(document.body.dataset.canEdit==="true")td.append(button);tr.append(td);body.append(tr);
  }
}
async function loadAssets(){try{assets=await api("/api/assets");renderRegistry();}catch(e){status("registry-status",e.message,true);}}
$("search").addEventListener("input",renderRegistry);$("kind-filter").addEventListener("change",renderRegistry);
const dialog=$("asset-dialog"),form=$("asset-form");
function openAsset(initial={},editing=false){
  form.reset();editId=editing?initial.asset_id:null;
  $("asset-heading").textContent=editing?"Edit equipment":"Add equipment";
  status("asset-status");
  for(const key of ["asset_id","kind","name","location","address","serial_number","manufacturer","model","description","mac_addresses","property_category","quantity","usage","condition"]){
    if(initial[key]!==undefined&&initial[key]!==null)form.elements[key].value=initial[key];
  }
  form.elements.asset_id.readOnly=editing;
  dialog.showModal();
}
$("new-asset").addEventListener("click",()=>openAsset());
$("close-dialog").addEventListener("click",()=>dialog.close());$("cancel-dialog").addEventListener("click",()=>dialog.close());
form.addEventListener("submit",async e=>{
  e.preventDefault();const button=form.querySelector('button[type="submit"]');button.disabled=true;status("asset-status");
  try{
    const payload=Object.fromEntries(new FormData(form));const path=editId?"/api/assets/"+encodeURIComponent(editId):"/api/assets";
    await api(path,jsonOptions(editId?"PUT":"POST",payload));dialog.close();await loadAssets();status("registry-status","Equipment saved to local registry.");$("registry").scrollIntoView({block:"start"});
  }catch(err){status("asset-status",err.message,true);}finally{button.disabled=false;}
});
function paint(){
  if(!bitmap)return;
  const canvas=$("photo-canvas"),ratio=Math.min(1,1100/bitmap.width,750/bitmap.height);
  canvas.width=Math.max(1,Math.round(bitmap.width*ratio));canvas.height=Math.max(1,Math.round(bitmap.height*ratio));
  const ctx=canvas.getContext("2d");ctx.drawImage(bitmap,0,0,canvas.width,canvas.height);
  const sx=canvas.width/bitmap.width,sy=canvas.height/bitmap.height;
  ctx.lineWidth=2;ctx.font="bold 13px system-ui";
  for(const d of detections){
    const [x,y,r,b]=d.box,tx=x*sx,ty=y*sy,w=(r-x)*sx,h=(b-y)*sy;
    ctx.strokeStyle="#38f4b4";ctx.strokeRect(tx,ty,w,h);
    const title=label(d.kind)+" "+Math.round(d.score*100)+"%",tw=ctx.measureText(title).width+12,py=Math.max(0,ty-22);
    ctx.fillStyle="#123b36";ctx.fillRect(tx,py,tw,21);ctx.fillStyle="#fff";ctx.fillText(title,tx+6,py+15);
  }
}
function emptyResults(){
  const area=$("results");area.replaceChildren();area.className="empty-state";area.append(node("div","◎","empty-symbol"),node("strong","Start with a photo"),node("p","Detected objects and label matches will appear here. Review each candidate before adding it."));$("result-count").textContent="Not analyzed";
}
function updateAnalyze(){ $("analyze-button").disabled=analyzing||!photo||!($("use-detection").checked||$("use-ocr").checked); }
async function selectPhoto(file){
  if(!file)return;
  if(file.size===0||file.size>20*1024*1024){status("scan-status","Select a nonempty image up to 20 MB.",true);return;}
  const token=++generation;
  try{
    const image=await createImageBitmap(file,{imageOrientation:"from-image"});
    if(token!==generation){image.close();return;}
    if(image.width*image.height>40000000){image.close();throw new Error("Image exceeds 40 million pixels.");}
    if(bitmap)bitmap.close();bitmap=image;photo=file;detections=[];
    $("drop-zone").hidden=true;$("preview").hidden=false;$("photo-name").textContent=file.name;paint();emptyResults();status("scan-status");updateAnalyze();
  }catch(e){status("scan-status","Cannot preview image: "+e.message,true);}
}
$("image-input").addEventListener("change",e=>selectPhoto(e.target.files[0]));
const drop=$("drop-zone");drop.addEventListener("dragover",e=>{e.preventDefault();drop.classList.add("dragging")});drop.addEventListener("dragleave",()=>drop.classList.remove("dragging"));drop.addEventListener("drop",e=>{e.preventDefault();drop.classList.remove("dragging");selectPhoto(e.dataTransfer.files[0]);});
$("clear-photo").addEventListener("click",()=>{generation++;photo=null;detections=[];if(bitmap)bitmap.close();bitmap=null;$("image-input").value="";$("preview").hidden=true;drop.hidden=false;emptyResults();status("scan-status");updateAnalyze();});
for(const id of ["use-detection","use-ocr"])$(id).addEventListener("change",updateAnalyze);
$("confidence").addEventListener("input",()=>$("score-output").textContent=$("confidence").value+"%");
function showResults(result){
  const area=$("results");area.replaceChildren();area.className="result-list";
  detections=result.detection?.detections||[];paint();
  $("result-count").textContent=detections.length+" object candidate(s)";
  if(result.detection&&!detections.length){area.append(node("p","No supported objects were detected at this confidence. Try a clearer photo."));}
  for(const d of detections){
    const card=node("article",undefined,"det-card"),info=node("div");
    info.append(node("strong",label(d.kind)),node("small","Model score "+(d.score*100).toFixed(1)+"%"));
    const add=node("button","Review & add","secondary");add.type="button";add.addEventListener("click",()=>openAsset({kind:d.kind,name:label(d.kind)}));card.append(info,add);area.append(card);
  }
  if(result.ocr){
    const o=result.ocr,card=node("article",undefined,"ocr-card");
    card.append(node("h4","Label OCR"),node("p","Status: "+o.status.replaceAll("_"," ")));
    if(o.candidate_asset_ids.length){
      card.append(node("p","Registry candidates: "+o.candidate_asset_ids.join(", ")));
      for(const id of o.candidate_asset_ids){
        const found=assets.find(a=>a.asset_id.toLowerCase()===id.toLowerCase());
        if(found){const edit=node("button","Review "+id,"secondary");edit.type="button";edit.addEventListener("click",()=>openAsset(found,true));card.append(edit);}
      }
    }
    if(o.serial_candidates.length){card.append(node("p","Serial candidates: "+o.serial_candidates.join(", ")));const add=node("button","Review label as new asset","secondary");add.type="button";add.addEventListener("click",()=>openAsset({serial_number:o.serial_candidates.length===1?o.serial_candidates[0]:"",kind:"other",...o.metadata}));card.append(add);}
    if(o.ocr_text)card.append(node("pre",o.ocr_text));
    card.append(node("p","OCR is image-level; a serial is not automatically associated with any bounding box."));area.append(card);
  }
  if(!area.children.length)area.append(node("p","No results. Try a clearer photo."));
}
$("scan-form").addEventListener("submit",async e=>{
  e.preventDefault();if(!photo||analyzing)return;analyzing=true;updateAnalyze();const token=generation;
  status("scan-status","Analyzing locally…");
  const data=new FormData();data.append("image",photo);data.append("detection",String($("use-detection").checked));data.append("ocr",String($("use-ocr").checked));data.append("confidence",String(Number($("confidence").value)/100));data.append("lang",$("ocr-lang").value);
  try{const result=await api("/api/analyze",{method:"POST",body:data});if(token===generation){showResults(result);status("scan-status","Analysis complete. Verify candidates before saving.");}}
  catch(err){if(token===generation)status("scan-status",err.message,true);}
  finally{analyzing=false;updateAnalyze();}
});
loadAssets();updateAnalyze();
