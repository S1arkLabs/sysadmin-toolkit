"use strict";
const translations=JSON.parse(document.body.dataset.translations||"{}"),tr=key=>translations[key]||key;
const $=id=>document.getElementById(id);
const form=$("capture-form"), token=document.querySelector('meta[name="csrf-token"]').content;
const photos={}, previews={}; let fix=null, rawOCR="", stream=null, role=null, busy=false, generation=0, cameraVersion=0;
let activeIT=null, campaignList=[], flushing=false, sessionStale=false, initializing=true;
window.inventorySessionChanged=()=>{
  if(sessionStale)return;
  sessionStale=true;closeCamera();document.querySelector("main").hidden=true;
  $("quick-review").close();location.replace("/capture");
};
if("serviceWorker" in navigator)navigator.serviceWorker.register("/capture/offline-worker.js",{scope:"/capture"}).catch(()=>{});

const owner=document.body.dataset.operator, outbox=window.InventoryOutbox;
function replaceCampaign(record,value){
  record.fields=record.fields.map(([key,field])=>[key,key==="campaign_id"?value:field]);
}
async function outboxStatus(){
  const records=await outbox.list(owner), area=$("outbox-items");
  message("outbox-status",records.length?records.length+tr(" locally saved capture(s) awaiting sync."):tr("All captures synchronized."));
  area.replaceChildren();
  for(const record of records){
    if(!record.blocked||record.mode==="it"&&!record.state)continue;
    const item=document.createElement("article");item.className="observation";
    const title=document.createElement("strong"), fields=Object.fromEntries(record.fields);
    title.textContent=tr("Sync blocked")+" · "+new Date(record.created).toLocaleString()+" · "+fields.site_id;
    const reason=document.createElement("p");reason.textContent=record.blocked.message;
    item.append(title,reason);
    if(record.blocked.code==="campaign_unavailable"&&fields.campaign_id){
      const move=document.createElement("button");move.type="button";move.textContent=tr("Move to current inventory");
      move.addEventListener("click",()=>repairRecord(record.key,"move"));item.append(move);
    }
    const retry=document.createElement("button");retry.type="button";retry.textContent=tr("Retry this capture");
    retry.addEventListener("click",()=>repairRecord(record.key,"retry"));item.append(retry);
    const remove=document.createElement("button");remove.type="button";remove.textContent=tr("Remove local copy");
    remove.addEventListener("click",()=>repairRecord(record.key,"remove"));item.append(remove);
    area.append(item);
  }
  return records;
}
async function repairRecord(key,action){
  if(busy||flushing||sessionStale)return;
  busy=true;
  try{
    const record=(await outbox.list(owner)).find(r=>r.key===key);
    if(!record||!record.blocked||record.mode==="it"&&!record.state)return;
    if(action==="remove"){
      const receipt=await api("/api/capture/outbox/"+key);
      if(!confirm(tr(receipt.received?"The server has a record. Removing this local copy does not delete the server record. Continue?":"The server has no record. Removing the local copy permanently loses the unsent photos. Continue?")))return;
      await outbox.remove(key);await outboxStatus();return;
    }
    if(action==="move"){
      if(record.blocked.code!=="campaign_unavailable"||!confirm(tr("Move this capture out of its original campaign into current inventory?")))return;
      const fields=Object.fromEntries(record.fields);
      if(!fields.campaign_id)return;
      record.previousCampaign=fields.campaign_id;
      replaceCampaign(record,"");
    }
    delete record.blocked;await outbox.save(record);
  }catch(e){message("outbox-status",e.message,true);}
  finally{busy=false;}
  await flushOutbox();
}
async function rememberFailure(record,error){
  if(error.code==="capture_key_conflict"&&record.previousCampaign){
    // A lost acknowledgement for the original payload may have arrived after
    // the local edit. Revert to the exact original payload; never allocate a new key.
    replaceCampaign(record,record.previousCampaign);delete record.previousCampaign;
    delete record.blocked;await outbox.save(record);return;
  }
  if(error.code==="operator_changed")return;
  if([400,409,413,422].includes(error.status)){
    record.blocked={code:error.code||"invalid_capture",message:error.message};
    await outbox.save(record);
  }
}
async function uploadRecord(record){
  if(sessionStale)throw new Error("Session changed");
  if(!navigator.onLine)throw new Error("Offline");
  const payload=new FormData();
  for(const [key,value] of record.fields)payload.append(key,value);
  payload.append("client_key",record.key);payload.append("client_operator",owner);
  const result=await api("/api/capture/queue",{method:"POST",body:payload});
  if(record.mode==="it"){
    if(!record.state)return result;
    await api("/api/capture/"+result.id+"/state",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({...record.state,client_operator:owner})});
  }
  await outbox.remove(record.key);
  return result;
}
async function flushOutbox(){
  if(form.hidden||busy||flushing||sessionStale||initializing)return;
  flushing=true;
  try{
    let lastError=null;
    for(const record of await outbox.list(owner)){
      if(record.blocked||record.mode==="it"&&!record.state)continue;
      try{await uploadRecord(record);}catch(e){lastError=e;await rememberFailure(record,e);if(!e.status||e.status===401||e.status===403||e.status>=500||e.status===429||sessionStale)break;}
    }
    await outboxStatus();if(lastError)message("outbox-status",tr("Saved locally; sync pending: ")+lastError.message,true);else await history();
  }catch(e){message("outbox-status",tr("Local storage unavailable: ")+e.message,true);}
  finally{flushing=false;}
}
window.inventoryBeforeLogout=async()=>{
  if(busy||flushing||initializing)return false;
  if(!activeIT&&(photos.label||photos.overview||photos.extra)&&!confirm(tr("Unsubmitted photos will be lost. Sign out?")))return false;
  const records=await outbox.list(owner);
  if(!records.length)return true;
  return confirm(tr("Unsynchronized captures remain on this managed tablet for this account. Sign out without syncing?"));
};
$("sync-outbox").addEventListener("click",flushOutbox);
window.addEventListener("online",flushOutbox);

const mode=()=>form.elements.capture_mode.value;
const currentState=()=>({usage:form.elements.usage.value,condition:form.elements.condition.value});
const ready=()=>mode()==="it"?!!photos.label:!!photos.overview&&(!!photos.label||$("no-label").checked);
const quickJobs=new Map();let historySignature="", polling=false, refreshRequested=false, activeJobs=false, lastPoll=0;
function message(id,text,error=false){$(id).textContent=text;$(id).classList.toggle("error",error);}
async function api(url,options={}){
  const res=await fetch(url,{signal:AbortSignal.timeout(15000),...options,headers:{...(options.headers||{}),"X-CSRF-Token":token,"X-Inventory-Operator":encodeURIComponent(owner)}});
  const body=await res.json().catch(()=>({error:"Unexpected response"}));
  if(body.code==="operator_changed"||(res.status===401&&owner!=="local-demo"))window.inventorySessionChanged();
  if(!res.ok){const e=new Error(body.error||"Request failed");e.status=res.status;e.code=body.code;throw e;}return body;
}
function setPhoto(key,file){
  if(!file)return;
  if(!file.size||file.size>20*1024*1024){message("save-status","Photo must be nonempty and up to 20 MiB.",true);return;}
  if(previews[key])URL.revokeObjectURL(previews[key]);
  photos[key]=file;previews[key]=URL.createObjectURL(file);
  $(key+"-preview").src=previews[key];$(key+"-preview").hidden=false;
  generation++;rawOCR="";$("recognized").hidden=true;message("analysis","");
  if((key==="overview"||mode()==="it")&&!$("site").value&&!$("gps").disabled)$("gps").click();
  if(ready()&&!busy){if($("batch-mode").checked&&mode()==="it")maybeQueue();else if(!$("batch-mode").checked&&!$("analyze").disabled)$("analyze").click();}
}
for(const key of ["overview","label","extra"]){$(key+"-file").addEventListener("change",e=>setPhoto(key,e.target.files[0]));}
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
function photoData(){if(!ready())throw new Error(tr("Take the required photos first."));const data=new FormData();for(const key of ["overview","label","extra"])if(photos[key])data.append(key,photos[key]);data.append("capture_mode",mode());data.append("property_category",form.elements.property_category.value);data.append("no_label",String($("no-label").checked));data.append("quantity",form.elements.quantity.value);data.append("confirm_group",String($("confirm-group").checked));for(const [k,v] of Object.entries(currentState()))data.append(k,v);return data;}
function syncCampaigns(){const old=$("campaign").value;$("campaign").replaceChildren(new Option(tr("Current inventory"),""));for(const row of campaignList.filter(c=>c.site_id===$("site").value&&c.status==="open"))$("campaign").add(new Option(row.name,row.id));if([...$("campaign").options].some(o=>o.value===old))$("campaign").value=old;}
async function loadCampaigns(){try{campaignList=await api("/api/campaigns");syncCampaigns();}catch(e){message("gps-status",e.message,true);}}
function syncMode(){const it=mode()==="it",bulk=mode()==="bulk";$("overview-area").hidden=it;$("extra-area").hidden=it;$("it-fields").hidden=!it;$("category-wrap").hidden=it;$("bulk-fields").hidden=!bulk;$("no-label-wrap").hidden=it||bulk;$("label-title").textContent=it?tr("Identification label"):tr("2. Identification label");$("manual-details").hidden=$("batch-mode").checked;$("save").textContent=$("batch-mode").checked?(it?tr("Next item"):tr("Save and continue")):tr("Save inventory observation");}
for(const radio of form.querySelectorAll('[name="capture_mode"]'))radio.addEventListener("change",()=>{clearPair();syncMode();});
function lockIT(value){for(const el of form.querySelectorAll(".camera-open,input[type=file],#mode-controls input,#site,#campaign,#gps,input[name=room],#batch-mode"))el.disabled=value;}

let siteGeneration=0;
$("site").addEventListener("change",()=>{siteGeneration++;fix=null;message("gps-status",tr("Branch selected manually."));syncCampaigns();if(mode()==="it")maybeQueue();});
$("room-qr").addEventListener("change",async e=>{
  const file=e.target.files[0];if(!file)return;
  const data=new FormData();data.append("photo",file);
  try{
    const room=await api("/api/capture/room-qr",{method:"POST",body:data});
    if(activeIT||busy)return;
    if($("site").value&&$("site").value!==room.site_id&&!confirm("Room QR indicates a different branch. Switch branch?"))return;
    siteGeneration++;fix=null;$("site").value=room.site_id;form.elements.room.value=room.room;
    syncCampaigns();message("gps-status",tr("Room selected from configured QR. Confirm before saving."));if(mode()==="it")maybeQueue();
  }catch(e){message("gps-status",e.message,true);}
  finally{e.target.value="";}
});
form.elements.asset_id.addEventListener("input",()=>{$("confirm-existing").checked=false;$("existing-wrap").hidden=true;});
$("gps").addEventListener("click",()=>{
  if(!navigator.geolocation){message("gps-status",tr("GPS unavailable. Select branch manually."),true);return;}
  $("gps").disabled=true;const requestGeneration=siteGeneration;
  navigator.geolocation.getCurrentPosition(async pos=>{
    const current={latitude:pos.coords.latitude,longitude:pos.coords.longitude,accuracy:pos.coords.accuracy};
    try{const r=await api("/api/capture/locate",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(current)});
      if(requestGeneration!==siteGeneration||activeIT||busy)return;
      if(r.site_id){$("site").value=r.site_id;fix=current;message("gps-status",tr("Branch located by GPS."));syncCampaigns();if(mode()==="it")maybeQueue();}
      else{fix=null;message("gps-status",tr("No confident match. Select branch manually."),true);}
    }catch(e){fix=null;message("gps-status",e.message,true);}finally{$("gps").disabled=!!activeIT||busy;}
  },()=>{$("gps").disabled=false;message("gps-status",tr("GPS unavailable. Select branch manually."),true);},{enableHighAccuracy:true,timeout:10000,maximumAge:0});
});
function clearPair(){
  for(const key of ["overview","label","extra"]){delete photos[key];if(previews[key])URL.revokeObjectURL(previews[key]);delete previews[key];$(key+"-preview").removeAttribute("src");$(key+"-preview").hidden=true;$(key+"-file").value="";}
  const site=$("site").value, room=form.elements.room.value, batch=$("batch-mode").checked, selectedMode=mode(),campaign=$("campaign").value,category=form.elements.property_category.value;
  form.reset();$("batch-mode").checked=batch;form.elements.capture_mode.value=selectedMode;form.elements.property_category.value=category;$("site").value=site;$("campaign").value=campaign;form.elements.room.value=room;syncMode();fix=null;rawOCR="";$("recognized").hidden=true;message("analysis","");
}
async function maybeQueue(explicit=false){
  if(form.hidden||sessionStale||initializing||!$("batch-mode").checked||busy||activeIT||!ready()||(!explicit&&mode()!=="it"))return;
  if(!$("site").value){message("save-status",tr("Select a branch; room is optional."));return;}
  busy=true;$("save").disabled=true;$("analyze").disabled=true;
  lockIT(true);
  const started=performance.now();
  try{
    const data=photoData();data.append("site_id",$("site").value);data.append("room",form.elements.room.value);data.append("campaign_id",$("campaign").value);
    if(fix){data.append("source","gps");for(const [k,v] of Object.entries(fix))data.append(k,String(v));}
    if(mode()==="bulk"&&(!$("confirm-group").checked||Number(form.elements.quantity.value)<2||!form.elements.quantity.checkValidity()))throw new Error(tr("Confirm group quantity and shared inventory number."));
    const record={key:outbox.key(),owner,fields:[...data.entries()],mode:mode(),created:Date.now(),state:null};
    await outbox.save(record);
    if(mode()==="it")activeIT={record,started};
    let result=null;
    try{result=await uploadRecord(record);}catch(e){await rememberFailure(record,e);await outboxStatus();message("outbox-status",tr("Saved locally; sync pending: ")+e.message,true);}
    if(activeIT){activeIT.id=result?.id;lockIT(true);message("save-status",tr("Label saved locally. Choose usage and condition, then Next item."));}
    else{if(result)quickJobs.set(result.id,started);clearPair();message("save-status",result?tr("Photos saved. You can capture the next item."):tr("Photos saved on this device. Continue capturing."));}
    if(result){await outboxStatus();await history();}
  }catch(e){message("save-status",e.message,true);}
  finally{busy=false;$("save").disabled=false;$("analyze").disabled=false;lockIT(!!activeIT);}
}
$("batch-mode").addEventListener("change",()=>{syncMode();if($("batch-mode").checked&&mode()==="it")maybeQueue();});
$("no-label").addEventListener("change",()=>{if($("no-label").checked){delete photos.label;if(previews.label)URL.revokeObjectURL(previews.label);delete previews.label;$("label-preview").hidden=true;$("label-file").value="";}});

$("quick-close").addEventListener("click",()=>$("quick-review").close());
$("quick-review").addEventListener("close",()=>{if(!$("quick-review").open)$("quick-content").replaceChildren();});
const params=new URLSearchParams(location.search);
if(!form.hidden&&params.has("site")&&[...$("site").options].some(o=>o.value===params.get("site"))){
  $("site").value=params.get("site");form.elements.room.value=(params.get("room")||"").slice(0,250);
  message("gps-status","Branch supplied by room link. Confirm before saving.");
}
$("analyze").addEventListener("click",async()=>{
  if(busy)return;if($("batch-mode").checked){await maybeQueue(true);return;}busy=true;$("analyze").disabled=true;$("save").disabled=true;const current=generation;
  try{
    message("analysis","Analyzing locally…");
    const result=await api("/api/capture/analyze",{method:"POST",body:photoData()});
    if(current!==generation)return;
    const detections=result.detection?.detections||[],ocr=result.ocr;
    if(detections.length===1||ocr?.label_kind){const kind=detections.length===1?detections[0].kind:ocr.label_kind;if([...form.elements.kind.options].some(o=>o.value===kind)){form.elements.kind.value=kind;if(!form.elements.name.value)form.elements.name.value=kind.replaceAll("_"," ");}}
    rawOCR=ocr?.ocr_text||"";$("recognized").textContent=rawOCR;$("recognized").hidden=!rawOCR;
    for(const key of ["manufacturer","model","description","mac_addresses"]){if(ocr?.metadata?.[key]&&!form.elements[key].value)form.elements[key].value=ocr.metadata[key];}
    if(ocr?.serial_candidates.length===1&&!form.elements.serial_number.value)form.elements.serial_number.value=ocr.serial_candidates[0];
    if(!form.elements.asset_id.value){
      if(ocr?.metadata?.asset_id)form.elements.asset_id.value=ocr.metadata.asset_id;
      else if(ocr?.candidate_asset_ids.length===1)form.elements.asset_id.value=ocr.candidate_asset_ids[0];
    }
    message("analysis","Analysis complete. Edit any field if necessary, then save."+(ocr?.barcodes?.corroborated?.length?" Barcode verification: "+ocr.barcodes.corroborated.join(", "):""));
  }catch(e){message("analysis",e.message,true);}finally{busy=false;$("analyze").disabled=false;$("save").disabled=false;}
});
// Only open the original images when reviewing one record, not while listing history.
function reviewEvidence(row){
  const section=document.createElement("section");section.className="review-evidence";
  for(const [role,title] of [["label",tr("Label photo")],["overview",tr("Equipment photo")],["extra",tr("Additional photo")]]){
    if(!row[role+"_sha256"])continue;
    const url="/api/capture/"+row.id+"/"+role;
    const details=document.createElement("details"), summary=document.createElement("summary");
    summary.textContent=title;details.append(summary);
    const link=document.createElement("a");link.href=url;link.target="_blank";link.rel="noopener noreferrer";link.textContent=tr("Open original photo");
    const img=document.createElement("img");img.alt=title;img.decoding="async";
    details.append(img,link);
    const load=()=>{if(details.open&&!img.hasAttribute("src"))img.src=url;};
    details.addEventListener("toggle",load);
    details.open=section.childElementCount===0;section.append(details);load();
  }
  return section;
}
function showReview(row){
  if(sessionStale||$("quick-review").open||$("camera-dialog").open)return;
  $("quick-content").replaceChildren(reviewEvidence(row),makeReviewForm(row));
  $("quick-review").showModal();
}
function makeReviewForm(row){
  const review=document.createElement("form");review.className="form-grid";
  for(const [key,title] of [["asset_id",tr("Asset ID")],["name",tr("Name")],["serial_number",tr("Serial")],["manufacturer",tr("Manufacturer")],["model",tr("Model")],["description",tr("Description")],["mac_addresses",tr("MAC addresses")]]){
    const label=document.createElement("label");label.textContent=title;
    const input=document.createElement(key==="description"?"textarea":"input");input.name=key;input.value=row[key]||"";input.maxLength=key==="description"?2000:key==="asset_id"?64:250;input.required=key==="name"||(key==="asset_id"&&row.capture_mode==="legacy");label.append(input);review.append(label);
  }
  const kindLabel=document.createElement("label");kindLabel.textContent=tr("Category");const kindSelect=form.elements.kind.cloneNode(true);kindSelect.value=row.kind;kindLabel.append(kindSelect);review.append(kindLabel);
  function choice(key,title,values){const l=document.createElement("label");l.textContent=title;const sel=document.createElement("select");sel.name=key;sel.required=true;for(const [v,t] of values)sel.add(new Option(t,v));sel.value=row[key]||"";l.append(sel);review.append(l);}
  if(row.capture_mode==="it"){choice("usage",tr("Usage"),[["",tr("Choose")],["used",tr("In use")],["unused",tr("Not in use")]]);choice("condition",tr("Condition"),[["working",tr("Working")],["broken",tr("Not working")],["unknown",tr("Uncertain")]]);}
  const group=document.createElement("input");group.type="checkbox";
  if(row.capture_mode==="bulk"){const l=document.createElement("label");l.textContent=tr("Quantity");const q=document.createElement("input");q.name="quantity";q.type="number";q.min=2;q.max=999999;q.value=row.quantity;q.required=true;group.checked=true;q.addEventListener("input",()=>{group.checked=false;});l.append(q);review.append(l);const c=document.createElement("label");c.className="check full";c.append(group,document.createTextNode(tr("All items share one inventory number")));review.append(c);}
  const unlabeled=document.createElement("input");unlabeled.type="checkbox";
  if(["it","ordinary"].includes(row.capture_mode)){const l=document.createElement("label");l.className="check full";l.append(unlabeled,document.createTextNode(tr("No inventory number — assign temporary ID")));review.append(l);}
  const check=document.createElement("input");check.type="checkbox";
  if(document.body.dataset.canReview==="true"){const label=document.createElement("label");label.className="check full";label.append(check,document.createTextNode(tr("Match an existing asset (if appropriate)")));review.append(label);}
  const button=document.createElement("button");button.className="primary full";button.textContent=tr("Confirm reviewed record");review.append(button);
  const feedback=document.createElement("p");feedback.setAttribute("role","status");review.append(feedback);
  review.addEventListener("submit",async e=>{e.preventDefault();button.disabled=true;try{const data=Object.fromEntries(new FormData(review));data.confirm_existing=check.checked;data.confirm_group=group.checked;data.unlabeled=unlabeled.checked;await api("/api/capture/"+row.id+"/resolve",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});button.blur();$("quick-review").close();await history(true);}catch(e){feedback.textContent=e.message;button.disabled=false;}});
  return review;
}
const statusLabels={processing:tr("Recognizing"),failed:tr("Not recognized"),pending:tr("Needs confirmation"),confirmed:tr("Confirmed")};
async function history(force=false){
  if(polling){if(force)refreshRequested=true;return;}polling=true;lastPoll=Date.now();
  try{
    const rows=await api("/api/capture"), area=$("history");activeJobs=rows.some(row=>row.status==="processing");
    for(const row of rows){
      if(quickJobs.has(row.id)&&row.status!=="processing"){
        const elapsed=performance.now()-quickJobs.get(row.id);quickJobs.delete(row.id);
        if(row.status==="pending"&&row.can_resolve&&elapsed<=2000&&!activeIT&&!Object.keys(photos).length&&!area.contains(document.activeElement)&&(!form.contains(document.activeElement)||document.activeElement===$("save"))){
          showReview(row);
        }
      }
    }
    const signature=JSON.stringify(rows);
    if(!force&&(signature===historySignature||area.contains(document.activeElement)))return;
    historySignature=signature;area.replaceChildren();
    if(!rows.length)area.textContent=tr("No observations yet.");
    for(const row of rows){
      const item=document.createElement("article");item.className="observation";const head=document.createElement("strong");head.textContent=(row.asset_id||tr("Unidentified asset"))+" · "+(row.name||tr("No category"));
      const badge=document.createElement("span");badge.className="job-status "+row.status;badge.textContent=statusLabels[row.status]||row.status;
      const meta=document.createElement("p");meta.textContent=[row.site_name,row.room,new Date(row.recorded_at).toLocaleString(),row.operator].filter(Boolean).join(" · ");item.append(head,badge,meta);
      const details=document.createElement("p");details.textContent=[row.manufacturer,row.model,row.description,row.mac_addresses,row.barcode_summary,row.quantity!=="1"?"Qty: "+row.quantity:"",row.usage,row.condition,row.job_error].filter(Boolean).join(" · ");if(details.textContent)item.append(details);
      const links=document.createElement("div");for(const [role,title] of [["overview",tr("Equipment photo")],["label",tr("Label photo")],["extra",tr("Additional photo")]]){if(!row[role+"_sha256"])continue;const a=document.createElement("a");a.href="/api/capture/"+row.id+"/"+role;a.textContent=title;a.target="_blank";a.rel="noopener noreferrer";links.append(a);}item.append(links);
      if(row.status==="failed"&&row.can_resolve){const retry=document.createElement("button");retry.textContent=tr("Retry recognition");retry.addEventListener("click",async()=>{retry.disabled=true;try{await api("/api/capture/"+row.id+"/retry",{method:"POST"});retry.blur();await history();}catch(e){message("save-status",e.message,true);retry.disabled=false;}});item.append(retry);}
      if(["pending","failed"].includes(row.status)&&row.can_resolve&&row.id!==activeIT?.id){
        const reviewButton=document.createElement("button");reviewButton.type="button";reviewButton.className="primary";
        reviewButton.textContent=tr("Review equipment");reviewButton.addEventListener("click",()=>showReview(row));item.append(reviewButton);
      }
      area.append(item);
    }
  }catch(e){if(navigator.onLine)message("outbox-status","History unavailable: "+e.message,true);}finally{polling=false;if(refreshRequested){refreshRequested=false;void history(true);}}
}
form.addEventListener("submit",async e=>{
  e.preventDefault();if(busy||sessionStale||initializing)return;
  if(activeIT){if(!currentState().usage){message("save-status",tr("Choose whether equipment is in use."),true);return;}busy=true;try{const job=activeIT;job.record.state=currentState();delete job.record.blocked;await outbox.save(job.record);activeIT=null;lockIT(false);clearPair();try{const result=await uploadRecord(job.record);quickJobs.set(result.id,performance.now());historySignature="";message("save-status",tr("Status saved. You can capture the next item."));await outboxStatus();await history();}catch(e){await rememberFailure(job.record,e);await outboxStatus();message("save-status",tr("Status saved locally. Continue capturing."));message("outbox-status",tr("Sync pending: ")+e.message,true);}}catch(e){message("save-status",e.message,true);}finally{busy=false;}return;}
  if($("batch-mode").checked){await maybeQueue(true);return;}busy=true;$("save").disabled=true;
  try{
    const data=photoData();for(const [k,v] of new FormData(form))if(!data.has(k))data.append(k,v);
    data.append("defer_duplicates","true");data.append("ocr_text",rawOCR);data.append("confirm_existing",String($("confirm-existing").checked));
    if(fix){data.append("source","gps");for(const [k,v] of Object.entries(fix))data.append(k,String(v));}
    const result=await api("/api/capture",{method:"POST",body:data});
    clearPair();message("gps-status","Branch retained for next item; update if you move.");$("existing-wrap").hidden=true;
    message("save-status",result.status==="pending"?"Photos saved for later review. Ready for the next item.":"Saved "+result.asset_id+". Ready for the next item.");await history();
  }catch(err){if(err.status===409)$("existing-wrap").hidden=false;message("save-status",err.message,true);}finally{busy=false;$("save").disabled=false;}
});
async function initializeOutbox(){
  if(form.hidden){initializing=false;return;}
  lockIT(true);$("save").disabled=true;
  try{
    const records=await outboxStatus(), draft=records.find(r=>r.mode==="it"&&!r.state);
    if(draft){
      const fields=Object.fromEntries(draft.fields);
      form.elements.capture_mode.value="it";syncMode();
      $("site").value=fields.site_id;form.elements.room.value=fields.room||"";
      activeIT={record:draft,started:performance.now()};
      if(fields.label)setPhoto("label",fields.label);
      lockIT(true);message("save-status",tr("Recovered locally saved IT capture. Choose usage and condition."));
    }
  }catch(e){message("outbox-status",tr("Local storage unavailable: ")+e.message,true);}
  finally{initializing=false;$("save").disabled=false;lockIT(!!activeIT);await flushOutbox();}
}
syncMode();loadCampaigns();history();initializeOutbox();
window.addEventListener("pageshow",event=>{if(event.persisted&&owner!=="local-demo")api("/api/me").catch(()=>{});});
setInterval(flushOutbox,15000);

setInterval(()=>{if(activeJobs||quickJobs.size||Date.now()-lastPoll>10000)history();},750);
