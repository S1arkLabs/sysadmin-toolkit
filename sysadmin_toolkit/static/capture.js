"use strict";
const $=id=>document.getElementById(id);
const form=$("capture-form"), token=document.querySelector('meta[name="csrf-token"]').content;
const photos={}, previews={}; let fix=null, rawOCR="", stream=null, role=null, busy=false, generation=0, cameraVersion=0;
const quickJobs=new Map();let historySignature="", polling=false, activeJobs=false, lastPoll=0;
function message(id,text,error=false){$(id).textContent=text;$(id).classList.toggle("error",error);}
async function api(url,options={}){
  const res=await fetch(url,{...options,headers:{...(options.headers||{}),"X-CSRF-Token":token}});
  const body=await res.json().catch(()=>({error:"Unexpected response"}));
  if(!res.ok){const e=new Error(body.error||"Request failed");e.status=res.status;throw e;}return body;
}
function setPhoto(key,file){
  if(!file)return;
  if(!file.size||file.size>20*1024*1024){message("save-status","Photo must be nonempty and up to 20 MiB.",true);return;}
  if(previews[key])URL.revokeObjectURL(previews[key]);
  photos[key]=file;previews[key]=URL.createObjectURL(file);
  $(key+"-preview").src=previews[key];$(key+"-preview").hidden=false;
  generation++;rawOCR="";$("recognized").hidden=true;message("analysis","");
  if(key==="overview"&&!$("site").value&&!$("gps").disabled)$("gps").click();
  if(photos.overview&&photos.label&&!busy){if($("batch-mode").checked)maybeQueue();else if(!$("analyze").disabled)$("analyze").click();}
}
for(const key of ["overview","label"]){$(key+"-file").addEventListener("change",e=>setPhoto(key,e.target.files[0]));}
function closeCamera(){cameraVersion++;if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;$("camera-video").srcObject=null;$("camera-shot").disabled=true;if($("camera-dialog").open)$("camera-dialog").close();}
$("camera-close").addEventListener("click",closeCamera);
$("camera-dialog").addEventListener("close",()=>{if(stream)stream.getTracks().forEach(t=>t.stop());stream=null;$("camera-video").srcObject=null;cameraVersion++;});
for(const button of document.querySelectorAll(".camera-open"))button.addEventListener("click",async()=>{
  role=button.dataset.role;const current=++cameraVersion;
  try{
    if(!navigator.mediaDevices?.getUserMedia)throw new Error("Camera not available");
    $("camera-dialog").showModal();
    const opened=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:"environment"}},audio:false});
    if(current!==cameraVersion||!$("camera-dialog").open){opened.getTracks().forEach(t=>t.stop());return;}
    stream=opened;$("camera-video").srcObject=stream;await $("camera-video").play();$("camera-shot").disabled=false;
  }catch(e){if(current===cameraVersion){closeCamera();message("save-status","Browser camera unavailable. Use Choose photo to take a picture.",true);}}
});
$("camera-shot").addEventListener("click",()=>{
  const video=$("camera-video"), canvas=document.createElement("canvas"), target=role;
  if(!video.videoWidth||!video.videoHeight)return;
  canvas.width=video.videoWidth;canvas.height=video.videoHeight;canvas.getContext("2d").drawImage(video,0,0);
  canvas.toBlob(blob=>{if(blob)setPhoto(target,new File([blob],target+".jpg",{type:"image/jpeg"}));},"image/jpeg",.92);
  closeCamera();
});
function photoData(){if(!photos.overview||!photos.label)throw new Error("Take both photographs first.");const data=new FormData();for(const key of ["overview","label"])data.append(key,photos[key]);return data;}
let siteGeneration=0;
$("site").addEventListener("change",()=>{siteGeneration++;fix=null;message("gps-status","Branch selected manually.");maybeQueue();});
form.elements.asset_id.addEventListener("input",()=>{$("confirm-existing").checked=false;$("existing-wrap").hidden=true;});
$("gps").addEventListener("click",()=>{
  if(!navigator.geolocation){message("gps-status","GPS unavailable. Select branch manually.",true);return;}
  $("gps").disabled=true;const requestGeneration=siteGeneration;
  navigator.geolocation.getCurrentPosition(async pos=>{
    const current={latitude:pos.coords.latitude,longitude:pos.coords.longitude,accuracy:pos.coords.accuracy};
    try{const r=await api("/api/capture/locate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(current)});
      if(requestGeneration!==siteGeneration)return;
      if(r.site_id){$("site").value=r.site_id;fix=current;message("gps-status","Branch located by GPS.");maybeQueue();}
      else{fix=null;message("gps-status","No confident match. Select branch manually.",true);}
    }catch(e){fix=null;message("gps-status",e.message,true);}finally{$("gps").disabled=false;}
  },()=>{$("gps").disabled=false;message("gps-status","GPS unavailable. Select branch manually.",true);},{enableHighAccuracy:true,timeout:10000,maximumAge:0});
});
function clearPair(){
  for(const key of ["overview","label"]){delete photos[key];if(previews[key])URL.revokeObjectURL(previews[key]);delete previews[key];$(key+"-preview").removeAttribute("src");$(key+"-preview").hidden=true;$(key+"-file").value="";}
  const site=$("site").value, room=form.elements.room.value, batch=$("batch-mode").checked;
  form.reset();$("batch-mode").checked=batch;$("site").value=site;form.elements.room.value=room;fix=null;rawOCR="";$("recognized").hidden=true;message("analysis","");
}
async function maybeQueue(){
  if(form.hidden||!$("batch-mode").checked||busy||!photos.overview||!photos.label)return;
  if(!$("site").value){message("save-status","Select a branch; room is optional.");return;}
  busy=true;$("save").disabled=true;$("analyze").disabled=true;
  for(const el of form.querySelectorAll(".camera-open,input[type=file]"))el.disabled=true;
  const started=performance.now();
  try{
    const data=photoData();data.append("site_id",$("site").value);data.append("room",form.elements.room.value);
    if(fix){data.append("source","gps");for(const [k,v] of Object.entries(fix))data.append(k,String(v));}
    message("save-status","Uploading both photos…");
    const result=await api("/api/capture/queue",{method:"POST",body:data});
    quickJobs.set(result.id,started);clearPair();message("save-status","Photos saved. You can capture the next item.");await history();
  }catch(e){message("save-status",e.message,true);}
  finally{busy=false;$("save").disabled=false;$("analyze").disabled=false;for(const el of form.querySelectorAll(".camera-open,input[type=file]"))el.disabled=false;}
}
$("batch-mode").addEventListener("change",()=>{if($("batch-mode").checked)maybeQueue();});
$("quick-close").addEventListener("click",()=>$("quick-review").close());
const params=new URLSearchParams(location.search);
if(!form.hidden&&params.has("site")&&[...$("site").options].some(o=>o.value===params.get("site"))){
  $("site").value=params.get("site");form.elements.room.value=(params.get("room")||"").slice(0,250);
  message("gps-status","Branch supplied by room link. Confirm before saving.");
}
$("analyze").addEventListener("click",async()=>{
  if(busy)return;if($("batch-mode").checked){await maybeQueue();return;}busy=true;$("analyze").disabled=true;$("save").disabled=true;const current=generation;
  try{
    message("analysis","Analyzing locally…");
    const result=await api("/api/capture/analyze",{method:"POST",body:photoData()});
    if(current!==generation)return;
    const detections=result.detection?.detections||[],ocr=result.ocr;
    if(detections.length===1){const kind=detections[0].kind;if([...form.elements.kind.options].some(o=>o.value===kind)){form.elements.kind.value=kind;if(!form.elements.name.value)form.elements.name.value=kind.replaceAll("_"," ");}}
    rawOCR=ocr?.ocr_text||"";$("recognized").textContent=rawOCR;$("recognized").hidden=!rawOCR;
    for(const key of ["manufacturer","model","description"]){if(ocr?.metadata?.[key]&&!form.elements[key].value)form.elements[key].value=ocr.metadata[key];}
    if(ocr?.serial_candidates.length===1&&!form.elements.serial_number.value)form.elements.serial_number.value=ocr.serial_candidates[0];
    if(!form.elements.asset_id.value){
      if(ocr?.metadata?.asset_id)form.elements.asset_id.value=ocr.metadata.asset_id;
      else if(ocr?.candidate_asset_ids.length===1)form.elements.asset_id.value=ocr.candidate_asset_ids[0];
    }
    message("analysis","Analysis complete. Edit any field if necessary, then save.");
  }catch(e){message("analysis",e.message,true);}finally{busy=false;$("analyze").disabled=false;$("save").disabled=false;}
});
function makeReviewForm(row){
  const review=document.createElement("form");review.className="form-grid";
  for(const [key,title] of [["asset_id","Asset ID"],["name","Name"],["serial_number","Serial"],["manufacturer","Manufacturer"],["model","Model"],["description","Description"]]){
    const label=document.createElement("label");label.textContent=title;
    const input=document.createElement(key==="description"?"textarea":"input");input.name=key;input.value=row[key]||"";input.maxLength=key==="description"?2000:key==="asset_id"?64:250;input.required=key==="asset_id"||key==="name";label.append(input);review.append(label);
  }
  const kindLabel=document.createElement("label");kindLabel.textContent="Category";const kindSelect=form.elements.kind.cloneNode(true);kindSelect.value=row.kind;kindLabel.append(kindSelect);review.append(kindLabel);
  const check=document.createElement("input");check.type="checkbox";
  if(document.body.dataset.canReview==="true"){const label=document.createElement("label");label.className="check full";label.append(check,document.createTextNode("Match an existing asset (if appropriate)"));review.append(label);}
  const button=document.createElement("button");button.className="primary full";button.textContent="Confirm reviewed record";review.append(button);
  const feedback=document.createElement("p");feedback.setAttribute("role","status");review.append(feedback);
  review.addEventListener("submit",async e=>{e.preventDefault();button.disabled=true;try{const data=Object.fromEntries(new FormData(review));data.confirm_existing=check.checked;await api("/api/capture/"+row.id+"/resolve",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});if($("quick-review").open)$("quick-review").close();button.blur();await history();}catch(e){feedback.textContent=e.message;button.disabled=false;}});
  return review;
}
const statusLabels={processing:"Recognizing",failed:"Not recognized",pending:"Needs confirmation",confirmed:"Confirmed"};
async function history(){
  if(polling)return;polling=true;lastPoll=Date.now();
  try{
    const rows=await api("/api/capture"), area=$("history");activeJobs=rows.some(row=>row.status==="processing");
    for(const row of rows){
      if(quickJobs.has(row.id)&&row.status!=="processing"){
        const elapsed=performance.now()-quickJobs.get(row.id);quickJobs.delete(row.id);
        if(row.status==="pending"&&row.can_resolve&&elapsed<=2000&&!photos.overview&&!photos.label&&!$("camera-dialog").open&&!$("quick-review").open){
          $("quick-content").replaceChildren(makeReviewForm(row));$("quick-review").showModal();
        }
      }
    }
    const signature=JSON.stringify(rows);
    if(signature===historySignature||area.contains(document.activeElement))return;
    historySignature=signature;area.replaceChildren();
    if(!rows.length)area.textContent="No observations yet.";
    for(const row of rows){
      const item=document.createElement("article");item.className="observation";const head=document.createElement("strong");head.textContent=(row.asset_id||"Unidentified asset")+" · "+(row.name||"No category");
      const badge=document.createElement("span");badge.className="job-status "+row.status;badge.textContent=statusLabels[row.status]||row.status;
      const meta=document.createElement("p");meta.textContent=[row.site_name,row.room,new Date(row.recorded_at).toLocaleString(),row.operator].filter(Boolean).join(" · ");item.append(head,badge,meta);
      const details=document.createElement("p");details.textContent=[row.manufacturer,row.model,row.description,row.job_error].filter(Boolean).join(" · ");if(details.textContent)item.append(details);
      const links=document.createElement("div");for(const [role,title] of [["overview","Equipment photo"],["label","Label photo"]]){const a=document.createElement("a");a.href="/api/capture/"+row.id+"/"+role;a.textContent=title;a.target="_blank";a.rel="noopener noreferrer";links.append(a);}item.append(links);
      if(row.status==="failed"&&row.can_resolve){const retry=document.createElement("button");retry.textContent="Retry recognition";retry.addEventListener("click",async()=>{retry.disabled=true;try{await api("/api/capture/"+row.id+"/retry",{method:"POST"});retry.blur();await history();}catch(e){message("save-status",e.message,true);retry.disabled=false;}});item.append(retry);}
      if(["pending","failed"].includes(row.status)&&row.can_resolve)item.append(makeReviewForm(row));
      area.append(item);
    }
  }catch(e){message("save-status",e.message,true);}finally{polling=false;}
}
form.addEventListener("submit",async e=>{
  e.preventDefault();if(busy)return;if($("batch-mode").checked){await maybeQueue();return;}busy=true;$("save").disabled=true;
  try{
    const data=photoData();for(const [k,v] of new FormData(form))data.append(k,v);
    data.append("defer_duplicates","true");data.append("ocr_text",rawOCR);data.append("confirm_existing",String($("confirm-existing").checked));
    if(fix){data.append("source","gps");for(const [k,v] of Object.entries(fix))data.append(k,String(v));}
    const result=await api("/api/capture",{method:"POST",body:data});
    for(const key of ["overview","label"]){delete photos[key];if(previews[key])URL.revokeObjectURL(previews[key]);delete previews[key];$(key+"-preview").removeAttribute("src");$(key+"-preview").hidden=true;$(key+"-file").value="";}
    const site=$("site").value, room=form.elements.room.value;form.reset();$("site").value=site;form.elements.room.value=room;fix=null;message("gps-status","Branch retained for next item; update if you move.");rawOCR="";$("recognized").hidden=true;message("analysis","");$("existing-wrap").hidden=true;
    message("save-status",result.status==="pending"?"Photos saved for later review. Ready for the next item.":"Saved "+result.asset_id+". Ready for the next item.");await history();
  }catch(err){if(err.status===409)$("existing-wrap").hidden=false;message("save-status",err.message,true);}finally{busy=false;$("save").disabled=false;}
});
history();

setInterval(()=>{if(activeJobs||quickJobs.size||Date.now()-lastPoll>10000)history();},750);
